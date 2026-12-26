"""Import of STM32 MCUs which nobody has described by hand

One MCU is one CMSIS device header of ST. Each of its peripherals gets a block
which is already described and used by another chip (reference). Three sources
say which one, always as a difference between the MCU and the reference, so known
errors of the sources, which both of them have, don't matter:

    SVD         registers and bits of fields of the instance, one file can be
                shared by more MCUs
    header      registers and bits of macros of its type, shared by all
                instances
    versions    name and version of the peripheral in STM32_open_pin_data

Optional parts of the block (features) are the ones of the reference, changed
when registers and bits of such a part appeared or disappeared in the sources.
What none of the sources says (features which only instances differ in, meaning
of constants) is as in the most similar MCU.

Peripheral which differs too much from all blocks isn't imported. It is listed in
the comment of the chip, which is then `incomplete`, and needs a new block made by
hand (tools/draft.py).

Usage:
    python3 -m tools.importer STM32F4           import all MCUs of a series
    python3 -m tools.importer STM32F405         or only some of them
    python3 -m tools.importer --dry-run F4      only print what would be done
    python3 -m tools.importer --check           hide each described chip, import
                                                it and compare with our data
    python3 -m tools.importer --check STM32F407 only one of them

Only chips with `imported = true` are written again. The ones made by hand and the
ones with `imported = "changed"` (somebody has fixed them) never.

Sources are looked for next to this repository: ../svd-stm32/svd and ../_sources.
"""

import argparse
import collections
import dataclasses
import fnmatch
import functools
import json
import pathlib
import re
import sys
import textwrap
import tomllib
import xml.etree.ElementTree as ET
from concurrent import futures

from io_data import reader as _reader
from io_data import svd as _svd
from tools import compare as _compare
from tools import header as _header
from tools import pins as _pins

_ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
_SVD_DIR = _ROOT / 'svd-stm32' / 'svd'
_SOURCES = _ROOT / '_sources'
_PINS = _SOURCES / 'STM32_open_pin_data' / 'mcu'
_BY_MANUAL = (
    pathlib.Path(__file__).resolve().parent.parent / 'docs' / 'import')
_REQUESTS = _BY_MANUAL / 'dma_requests.toml'
_MEMORIES = _BY_MANUAL / 'memories.toml'

# stm32f303xc.h, stm32l152xba.h, stm32f410cx.h
_HEADER_NAME = re.compile(r'stm32([a-z]\d[0-9a-z]\d)([0-9a-z]{2,3})')
# STM32F303CB, STM32L151CB-A
_DEVICE = re.compile(r'STM32(\w{4})(\w)(\w)(?:-([AX]))?')
# STM32F303C(B-C)Tx, STM32L151C(6-8-B)TxA
_PIN_DEVICE = re.compile(r'STM32(\w{4})(\w)(?:\(([^)]+)\)|(\w))\w*?x([A-Z]?)')
# codes of FLASH size, ordered by the size
_FLASH_CODES = '3468BZCDEYFGHI'
# attributes of chip tables which are written as hexadecimal numbers
_ADDRESSES = ('base', 'address', 'aliases')
_HEXADECIMAL = (*_ADDRESSES, 'reset_value')
# a part of a peripheral with an own instance in the header
_PART = re.compile(
    r'(\w+?)_(Channel|Stream|Bank|Block|RequestGen|Filter|Layer|Monitor|Tim[A-F]'
    r'|Common$|D[12]$)\w*', re.I)
# instances in headers which are not peripherals: option bytes in FLASH
# HASH_DIGEST is a part of HASH
_NOT_PERIPHERALS = {'OB', 'HASH_DIGEST'}
# peripherals of the core with an interrupt of the vendor
_CORE_PERIPHERALS = {'FPU'}
_XMLNS = '{http://dummy.com}'
# names of peripherals in STM32_open_pin_data which differ from headers
_PIN_NAMES = {'HDMI_CEC': 'CEC', 'SPDIFRX1': 'SPDIFRX', 'HRTIM': 'HRTIM1'}
_PORT = re.compile(r'P([A-K])\d')
# macro of a header with all instances of SPI which have I2S, up to its last line
_WITH_I2S = re.compile(
    r'#define IS_I2S_ALL_INSTANCE\(\w+\)((?:.*\\\r?\n)*.*)')
# registers of one peripheral are searched up to this distance
_SPAN = 0x400
# parts of one peripheral (COMP1, COMP2) are nearer than this
_NEAR = 0x40
# differences of headers are limited, names of macros are often changed
_MAX_HEADER = 40
# how many differences a block can have to be used, and which part of its size
_MAX_DIFFERENCE = 4
_MAX_PART = 0.1
# header of another MCU in the same series must be similar, too
_MAX_HEADER_PART = 0.25
# how many changes is a missing feature which all variants of the block have
_MISSING_PART = 4
# how many differences is another instance of the same series (TIM16 for TIM17)
_OTHER_NAME = 4
# number of interrupts of NVIC which can't be selected by the vendor
_FIXED_INTERRUPTS = {'cm0': 32, 'cm0plus': 32}
# chip includes another one when its table is then at most this part of the full one
_MAX_INCLUDED_PART = 0.5
# how our data say that the chip was imported, the second one was changed by hand
_IMPORTED = True
# what sources have wrong: {(chip, peripheral): block}
_BLOCKS_BY_MANUAL = {
    # 5 backup registers in the header, 20 in RM0038 20.3.13 and DocID024330 3.5
    ('STM32L152xBA', 'RTC'): 'rtc_v2_l1_bkp20',
    # 20 of them in headers, five in DS9895 3.16, DS9896 3.16 and RM0365 27.3
    ('STM32F301', 'RTC'): 'rtc_v2_f3_bkp5',
    ('STM32F302x8', 'RTC'): 'rtc_v2_f3_bkp5',
    ('STM32F318', 'RTC'): 'rtc_v2_f3_bkp5',
    # one channel (RM0365 16.9, RM0366 13.9), headers have also DHR12RD, DHR12LD and
    # DHR8RD with only a half of their bits
    **{(chip, 'DAC1'): 'dac_v1_1ch' for chip in (
        'STM32F301', 'STM32F302x8', 'STM32F302xC', 'STM32F302xE', 'STM32F318')},
    # the same as F373, without PVD
    ('STM32F378', 'EXTI'): 'exti_f4',
    # two groups of lines (RM0366 11.3), the SVD file has only the first one
    ('STM32F301', 'EXTI'): 'exti_f3',
    ('STM32F318', 'EXTI'): 'exti_f3',
    # CR2 is missing in old SVD files, RM0091 21.4.2 has it
    ('STM32F051', 'TIM6'): 'tim_v1_basic',
    ('STM32F058', 'TIM6'): 'tim_v1_basic',
    # Compared in the manuals named in these blocks. Too much of RCC and others is
    # different from F407 to select them by a vote, and headers have more than these MCUs
    # (common registers for three ADC, NAND in FSMC).
    **{(f'STM32F4{chip}', name): f'{block}_{suffix}'
       for chips, suffixes in (
           (('01xC', '01xE'), ('f401', 'f401', 'f401', 'f401', 'f401')),
           (('11',), ('f411', 'f411', 'f401', 'f401', 'f401')),
           (('10Cx', '10Rx', '10Tx'), ('f410', 'f410', 'f410', 'f401', 'f410')),
           (('12Cx', '12Rx', '12Vx', '12Zx'),
            ('f412', 'f410', 'f412', 'f401', 'f412')),
           (('13', '23'), ('f413', 'f410', 'f413', 'f413', 'f413')),
           (('46',), ('f446', 'f446', 'f446', 'f401', 'f412')))
       for chip in chips
       for (name, block), suffix in zip((
           ('RCC', 'rcc_f4'), ('PWR', 'pwr_f4'), ('SYSCFG', 'syscfg_f4'),
           ('FLASH', 'flash_f4'), ('DBGMCU', 'dbgmcu_f4')), suffixes)},
    **{(f'STM32F4{chip}', 'ADC1_COMMON'): 'adc_common_f4_1adc'
       for chip in (
           '01xC', '01xE', '10Cx', '10Rx', '10Tx', '11', '12Cx', '12Rx', '12Vx',
           '12Zx', '13', '23')},
    **{(f'STM32F4{chip}', 'FSMC'): 'fsmc_f4_f412'
       for chip in ('12Rx', '12Vx', '12Zx', '13', '23')},
    # RM0430 9.5.5 and the header: 4 bits of CHSEL
    **{(f'STM32F4{chip}', name): 'dma_v1_f413'
       for chip in ('13', '23') for name in ('DMA1', 'DMA2')},
    # RM0360 9.1.1 and the header: remap of USART3
    ('STM32F070xB', 'SYSCFG'): 'syscfg_f03_f070xb',
    # RM0091 9.1 and 15.5, the header has two types for COMP
    **{(chip, name): block
       for chip in ('STM32F091', 'STM32F098')
       for name, block in (('SYSCFG', 'syscfg_f0_f09x'), ('COMP', 'comp_f0'))},
    # RM0038 8.4 and 14.9: ports F and G and channel acquisition are only in Cat.3 to
    # Cat.6
    **{(f'STM32L1{chip}', name): block
       for chip in ('00xB', '00xBA', '51xB', '51xBA', '52xB', '52xBA')
       for name, block in (('RI', 'ri_l1_cat1'), ('COMP', 'comp_l1_cat1'))},
    # RM0038 12.15, all L1 have the same registers, old headers only other names
    **{(f'STM32L1{chip}', 'ADC1_COMMON'): 'adc_common_l1'
       for chip in (
           '00xB', '00xBA', '00xC', '51xB', '51xBA', '52xB', '52xBA', '52xC',
           '62xC')},
    # RM0351 3.7, 5.4, 6.4, 9.2, 18.7 and 48.16
    **{(chip, name): f'{block}_l4_l49x'
       for chip in ('STM32L496', 'STM32L4A6')
       for name, block in (
           ('RCC', 'rcc'), ('PWR', 'pwr'), ('FLASH', 'flash'),
           ('SYSCFG', 'syscfg'), ('DBGMCU', 'dbgmcu'), ('ADC1', 'adc'),
           ('ADC2', 'adc'), ('ADC3', 'adc'))},
    # RM0394 and headers, L476 is the only described L4
    **{(f'STM32L4{chip}', name): block
       for chips, rcc, pwr, syscfg in (
           (('12', '22'), 'l41x', 'l41x', 'l43x'),
           (('31', '33', '43'), 'l43x', 'l43x', 'l43x'),
           (('32', '42'), 'l43x', 'l432', 'l43x'),
           (('51', '52', '62'), 'l45x', 'l43x', 'l45x'))
       for chip in chips
       for name, block in (
           ('RCC', f'rcc_l4_{rcc}'), ('PWR', f'pwr_l4_{pwr}'),
           ('SYSCFG', f'syscfg_l4_{syscfg}'), ('FLASH', 'flash_l4_l43x'),
           ('DBGMCU', 'dbgmcu_l4_l43x'))},
    **{(f'STM32L4{chip}', name): block
       for chip in ('31', '32', '33', '42', '43', '51', '52', '62')
       for name, block in (
           ('ADC1_COMMON', 'adc_common_l4_1adc'), ('TSC', 'tsc_v1_7g'))},
    **{(f'STM32L4{chip}', name): block
       for chip in ('51', '52', '62')
       for name, block in (('ADC1', 'adc_l4_l49x'), ('DAC1', 'dac_l4_1ch'))},
    **{(f'STM32L4{chip}', name): block
       for chip in ('12', '22')
       for name, block in (
           ('ADC1', 'adc_l4_l49x'), ('ADC2', 'adc_l4_l49x'),
           ('LPTIM1', 'lptim_v1_l41x'), ('LPTIM2', 'lptim_v1_l41x'),
           ('TSC', 'tsc_v1_4g'))},
    # Compared in the manuals named in these blocks, F303xC is the only described F3
    **{(f'STM32F3{chip}', name): f'{name.lower()}_f3_{suffix}'
       for chips, suffixes in (
           (('01', '02x8', '18'), ('f301', 'f301', 'f303x8')),
           (('02xC',), (None, 'f302xc', 'f302xc')),
           (('02xE',), ('f303xe', 'f302xe', 'f302xc')),
           (('03xE', '98'), ('f303xe', 'f303xe', 'f303xe')),
           (('03x8', '28', '34'), ('f303x8', 'f303x8', 'f303x8')),
           (('73', '78'), ('f373', 'f373', 'f373')))
       for chip in chips
       for name, suffix in zip(('RCC', 'SYSCFG', 'COMP'), suffixes)
       if suffix},
    # RM0313 6.4, 12.12 and 31.16
    **{(f'STM32F3{chip}', name): block
       for chip in ('73', '78')
       for name, block in (
           ('PWR', 'pwr_f3_f373'), ('ADC1', 'adc_f3_f373'),
           ('DBGMCU', 'dbgmcu_f3_f373'))},
    # two groups of lines (RM0364 12.3), the SVD file has only the first one
    ('STM32F334', 'EXTI'): 'exti_f3',
}
# Blocks of peripherals which no described chip has: {(chip, peripheral): (block,
# features)}. Sources can't be compared with a reference, so it is by the manual.
_BLOCKS_WITHOUT_REFERENCE = {
    # RM0090 23.6 and 25.4, SVD and header of F41x have also registers of GCM, but not
    # its bits
    **{(chip, name): (block, ())
       for chip in ('STM32F415', 'STM32F417')
       for name, block in (('CRYP', 'cryp_f4'), ('HASH', 'hash_f4'))},
    # RM0090 37, F407 has FSMC without SDRAM
    **{(chip, 'FMC'): ('fmc_f4', ())
       for chip in ('STM32F427', 'STM32F429', 'STM32F437', 'STM32F439')},
    # RM0386 12, F446 has the same registers in its header
    **{(chip, 'FMC'): ('fmc_f446', ())
       for chip in ('STM32F446', 'STM32F469', 'STM32F479')},
    # RM0386 18.15 and 18.16, it isn't in SVD
    ('STM32F469', 'DSI'): ('dsi_f4', ()),
    ('STM32F479', 'DSI'): ('dsi_f4', ()),
    # RM0090 23.6 and 25.4, RM0386 20.7 and 21.6
    **{(chip, name): (block, features)
       for chip in ('STM32F437', 'STM32F439', 'STM32F479')
       for name, block, features in (
           ('CRYP', 'cryp_f4', ('gcm',)), ('HASH', 'hash_f4', ('sha2',)))},
    # RM0401 22.9, RM0402 23.9, RM0430 26.9 and RM0390 23.9: I2C of newer series
    # without wake up from Stop mode
    **{(chip, 'FMPI2C1'): ('i2c_v2', ('smbus',))
       for chip in (
           'STM32F410Cx', 'STM32F410Rx', 'STM32F410Tx', 'STM32F412Cx',
           'STM32F412Rx', 'STM32F412Vx', 'STM32F412Zx', 'STM32F413',
           'STM32F423', 'STM32F446')},
    # RM0390 27.5, the header has less bits of DIR.THI
    ('STM32F446', 'SPDIFRX'): ('spdifrx_h7', ()),
    # RM0402 14.8 and RM0430 15.8, L476 is the nearest one, but from another series
    **{(f'STM32F4{chip}', 'DFSDM1'): ('dfsdm_v1_f4', ())
       for chip in ('12Cx', '12Rx', '12Vx', '12Zx', '13', '23')},
    # RM0430 24.7, RM0351 28.7, RM0394 25.7
    **{(chip, 'AES'): ('aes_f4', ())
       for chip in (
           'STM32F423', 'STM32L422', 'STM32L442', 'STM32L443', 'STM32L462',
           'STM32L486', 'STM32L4A6')},
    # RM0394 35.6 and 36.6, L476 has an older RTC. USB is the same as in L43x, which is
    # compared with other series, but its registers have other names in SVD
    **{(chip, name): (block, features)
       for chip in ('STM32L412', 'STM32L422')
       for name, block, features in (
           ('RTC', 'rtc_v3', ()), ('TAMP', 'tamp_v1', ()),
           ('USB', 'usb_v1', ('lpm', 'bcd')))},
    # RM0038 23.12
    **{(f'STM32L162{chip}', 'AES'): ('aes_l1', ())
       for chip in ('xC', 'xCA', 'xD', 'xDx', 'xE')},
    # RM0038 25.5.6, only Cat.4 has it
    **{(chip, 'FSMC'): ('fsmc_l1', ())
       for chip in ('STM32L151xD', 'STM32L152xD', 'STM32L162xD')},
    # RM0351 29.6
    ('STM32L4A6', 'HASH'): ('hash_f4', ('sha2',)),
    # RM0316 10.5.6 and 10.6.8
    **{(chip, 'FMC'): ('fmc_f3', ())
       for chip in ('STM32F302xE', 'STM32F303xE', 'STM32F398')},
    # RM0313 13.6
    **{(chip, name): ('sdadc_f3', features)
       for chip in ('STM32F373', 'STM32F378')
       for name, features in (
           ('SDADC1', ('master',)), ('SDADC2', ()), ('SDADC3', ()))},
}
# features which the SVD file doesn't have: {(chip, peripheral): features}
_FEATURES_BY_MANUAL = {
    # RM0038 18.5.2 has SMCR of both timers in all L1
    **{(chip, name): {'etr'}
       for chip in ('STM32L100xB', 'STM32L100xBA')
       for name in ('TIM10', 'TIM11')},
    # the same header and DEV_ID as STM32F410Rx
    ('STM32F410Tx', 'TIM11'): {'ti1_rmp'},
    # manuals named in the blocks, F318, F328, F378 and F398 have no regulator and PVD
    **{(f'STM32F3{chip}', 'RCC'): {'v18'}
       for chip in ('01', '02x8', '02xE', '03x8', '03xE', '34', '73')},
    **{(f'STM32F3{chip}', 'SYSCFG'): features
       for chip, features in (
           ('01', {'pvd'}), ('02x8', {'usb', 'pvd'}), ('03x8', {'pvd'}),
           ('03xE', {'usb', 'pvd'}), ('34', {'pvd', 'hrtim'}), ('73', {'pvd'}))},
    **{(f'STM32F3{chip}', 'COMP'): features
       for chip, features in (
           ('01', {'inp_dac'}), ('02x8', {'inp_dac', 'tim3'}), ('02xC', {'mode'}),
           ('03x8', {'dac2', 'tim3'}), ('18', {'inp_dac'}),
           ('28', {'dac2', 'tim3'}), ('34', {'dac2', 'tim3'}))},
    ('STM32F373', 'PWR'): {'pvd'},
    # RM0351 18.7.4
    **{(chip, name): {'dfsdm'}
       for chip in ('STM32L496', 'STM32L4A6')
       for name in ('ADC1', 'ADC2', 'ADC3')},
    # manual and headers named in the blocks
    **{(f'STM32L4{chip}', name): features
       for chips, names in (
           (('12', '22'), {
               'PWR': {'usb'}, 'SYSCFG': {'i2c2'}, 'DBGMCU': {'i2c2'},
               'LPTIM1': {'encoder', 'rst', 'or'}, 'LPTIM2': {'rst', 'or'}}),
           (('31',), {
               'SYSCFG': {'i2c2', 'port_e'}, 'DBGMCU': {'tim7', 'i2c2', 'can'}}),
           (('33', '43'), {
               'PWR': {'usb'}, 'SYSCFG': {'i2c2', 'port_e'},
               'DBGMCU': {'tim7', 'i2c2', 'can'}}),
           (('32', '42'), {'PWR': {'usb'}, 'DBGMCU': {'tim7', 'can'}}),
           (('51',), {
               'SYSCFG': {'i2c2', 'port_e'}, 'ADC1': {'dfsdm'},
               'DBGMCU': {'tim3', 'i2c2', 'i2c4', 'can'}}),
           (('52', '62'), {
               'PWR': {'usb'}, 'SYSCFG': {'i2c2', 'port_e'}, 'ADC1': {'dfsdm'},
               'DBGMCU': {'tim3', 'i2c2', 'i2c4', 'can'}}))
       for chip in chips
       for name, features in names.items()},
}
# reset values which the reference has different: {(chip, peripheral): values}
_RESET_VALUES_BY_MANUAL = {
    # RM0351 8.5.1, L476 has only two pins of port H and no port I
    (chip, port): {'MODER': value}
    for chip in ('STM32L496', 'STM32L4A6')
    for port, value in (('GPIOH', 0xFFFFFFFF), ('GPIOI', 0x00FFFFFF))
} | {
    # RM0090 25.4.8, it is 0 in F415, F417 and F479 (RM0386 21.6.7)
    (chip, 'HASH'): {'CSR2': 0x20000000}
    for chip in ('STM32F437', 'STM32F439')
} | {
    # RM0401 3.8.6 and RM0402 3.8.6, F401, F411 and F446 with the same block have
    # 0x0FFFAAED
    (f'STM32F4{chip}', 'FLASH'): {'OPTCR': 0x7FFFAAED}
    for chip in ('10Cx', '10Rx', '10Tx', '12Cx', '12Rx', '12Vx', '12Zx')
} | {
    # RM0430 6.3.19, with AES
    ('STM32F423', 'RCC'): {'AHB2LPENR': 0xD0},
}
# constants which depend on the chip and the reference has them different:
# {(chip, peripheral): {field: constants}}
_VALUES_BY_MANUAL = {
    # RM0313 14.5.4
    (chip, name): {'CR.TSEL': {
        'TIM6_TRGO': 0, 'TIM3_TRGO': 1, 'TIM7_TRGO': 2, source: 3,
        'TIM2_TRGO': 4, 'TIM4_TRGO': 5, 'EXTI9': 6, 'SOFTWARE': 7}}
    for chip in ('STM32F373', 'STM32F378')
    for name, source in (('DAC1', 'TIM5_TRGO'), ('DAC2', 'TIM18_TRGO'))
} | {
    # RM0394 31.4.3, two inputs of tamper and one comparator
    (chip, name): {'CFGR.TRIGSEL': {
        'GPIO': 0, 'RTC_ALARMA': 1, 'RTC_ALARMB': 2, 'RTC_TAMP1': 3,
        'RTC_TAMP2': 4, 'COMP1_OUT': 6}}
    for chip in ('STM32L412', 'STM32L422')
    for name in ('LPTIM1', 'LPTIM2')
}
# Pins of these MCUs are for two of them: Cat.3 has 0x427 (RM0038 30.6.1), only the
# ones with suffix A or with more than 100 pins 0x436, they have own headers (xCA)
_DEV_ID_BY_MANUAL = {
    'STM32L151xC': 0x427,
    'STM32L152xC': 0x427,
    'STM32L162xC': 0x427,
}
# The same silicon with a newer SVD file: STM32F3x8 and STM32F0x1 are old, and the
# first one is shared by different MCUs. All pairs have the same DEV_ID.
_NEWER_SVD = {
    'STM32F071': 'STM32F0x2',
    'STM32F318': 'STM32F301',
    'STM32F328': 'STM32F303',
    'STM32F358': 'STM32F303',
    'STM32F378': 'STM32F373',
    'STM32F398': 'STM32F303',
}


@functools.cache
def _devices(series):
    """Dict {device: name of its SVD file} of a series (f0)"""
    path = _SVD_DIR / f'STM32{series.upper()}' / 'devices.json'
    if not path.exists():
        return {}
    return {
        device: next(iter(cores.values()))['svd']
        for device, cores in json.loads(path.read_text()).items()}


@functools.cache
def header_paths(series):
    """Dict {(line, suffix): path}, line is F303 and suffix xc"""
    result = {}
    directory = _SOURCES / f'cmsis-device-{series}' / 'Include'
    for path in sorted(directory.glob('*.h')):
        match = _HEADER_NAME.fullmatch(path.stem)
        if match:
            result[match[1].upper(), match[2]] = path
    return result


@functools.cache
def _pin_files(line):
    """List of (letter of pins, codes of FLASH, revision, path) of a line"""
    result = []
    for path in sorted(_PINS.glob(f'STM32{line}*.xml')):
        match = _PIN_DEVICE.match(path.stem)
        if match:
            codes = (match[3] or match[4]).split('-')
            result.append((match[2], codes, match[5], path))
    return result


def chip_name(line, suffix):
    """Name of our chip: STM32F407, or STM32F303xC when a line has more MCUs"""
    lines = [key for key in header_paths(line[:2].lower()) if key[0] == line]
    if len(lines) == 1:
        return f'STM32{line}'
    return f'STM32{line}' + ''.join(
        letter if letter == 'x' else letter.upper() for letter in suffix)


def chip_path(name, series):
    """File of our chip: stm32/f3/03xC.toml for STM32F303xC"""
    series = series.lower()
    return _reader.DATA_DIR / 'stm32' / series / (
        name.removeprefix(f'STM32{series.upper()}') + '.toml')


class Mcu:
    """Sources of one MCU, name is the one of our chip

    Attributes:
        series: f3
        header_name: stm32f303xc
        pin_directory: STM32_open_pin_data
    """
    pin_directory = _PINS

    def __init__(self, name, line, suffix):
        self.name = name
        self.line = line
        self.series = line[:2].lower()
        self._suffix = suffix
        self._path = header_paths(self.series)[line, suffix]
        self.header_name = self._path.stem

    @functools.cached_property
    def header(self):
        """Parsed CMSIS header"""
        return _header.Header(
            self._path.read_text(encoding='utf-8', errors='replace'))

    @functools.cached_property
    def with_i2s(self):
        """Names of SPI with I2S, None when the header doesn't say it

        One type in the header is shared by all SPI, and SVD has most of them the
        same, so only this macro says how they differ. It agrees with all described
        chips and with tables of addresses in manuals of F0, F3 and F4 (SPI1/I2S1).

        Similar macros of ports (IS_GPIO_AF_INSTANCE and IS_GPIO_LOCK_INSTANCE)
        aren't used, they disagree with DS9773 and with measured F072 and F303.
        """
        match = _WITH_I2S.search(
            self._path.read_text(encoding='utf-8', errors='replace'))
        return match and set(re.findall(r'== (SPI\d)\b', match[1]))

    @functools.cached_property
    def with_afr(self):
        """Names of ports which must have AFRL and AFRH

        At least one of their pins has a function with a number other than 0.
        """
        return {
            f'GPIO{pin[1]}' for pin, items in _pins.functions(self, {}).items()
            if any(items.values())}

    def own_features(self, name, features):
        """Features of an instance, changed by what is known only about it"""
        features = set(features)
        if name.startswith('SPI') and self.with_i2s is not None:
            features.discard('i2s')
            if name in self.with_i2s:
                features.add('i2s')
        if name in self.with_afr:
            features.add('afr')
        return features

    def _is_mine(self, pins, code, revision):
        """True if a device belongs to this header, not to another one"""
        suffixes = [
            suffix for line, suffix in header_paths(self.series)
            if line == self.line]
        if len(suffixes) == 1:
            return True
        if self._suffix[0] != 'x':
            return self._suffix[0].upper() == pins
        # xb, xc, xe: the smallest one which is big enough
        revision = revision if revision in ('A', 'X') else ''
        candidates = [
            suffix for suffix in suffixes
            if suffix[2:].upper() == revision
            and _FLASH_CODES.index(suffix[1].upper())
            >= _FLASH_CODES.index(code)]
        return bool(candidates) and self._suffix == min(
            candidates,
            key=lambda suffix: _FLASH_CODES.index(suffix[1].upper()))

    @functools.cached_property
    def devices(self):
        """Dict {device: SVD name}"""
        result = {}
        for device, svd_name in _devices(self.series).items():
            match = _DEVICE.fullmatch(device)
            if (match and match[1] == self.line
                    and self._is_mine(match[2], match[3], match[4])):
                result[device] = svd_name
        return result

    @property
    def device_names(self):
        """Devices without the code of pins: STM32F303xB, STM32L151xB-A

        Codes of pins are there only when headers differ by them (F412).
        """
        pins = self._suffix[0]
        found = sorted(
            {_DEVICE.fullmatch(device).groups()[2:] for device in self.devices},
            key=lambda item: _FLASH_CODES.index(item[0]))
        return [
            f"STM32{self.line}{pins if pins == 'x' else pins.upper()}{code}"
            + (f'-{version}' if version else '') for code, version in found]

    @functools.cached_property
    def svd_name(self):
        """Name of the SVD file, None when there isn't any"""
        names = set(self.devices.values())
        return names.pop() if len(names) == 1 else None

    @functools.cached_property
    def _svd(self):
        """Tuple (registers, interrupts) of SVD"""
        registers = collections.defaultdict(list)
        interrupts = collections.defaultdict(set)
        name = _NEWER_SVD.get(self.name, self.svd_name)
        if name is None:
            return registers, interrupts
        document = _svd.load(
            _SVD_DIR / f'STM32{self.series.upper()}' / f'{name}.svd')
        for base, irq, items in _compare.peripherals(document).values():
            for name, number in irq.items():
                interrupts[number].add(name.upper())
            for offset, places in items.items():
                registers[base + offset] += places
        return registers, interrupts

    @property
    def registers(self):
        """Registers in SVD: dict {address: list of (attributes, fields)}"""
        return self._svd[0]

    @property
    def svd_interrupts(self):
        """Interrupts in SVD: dict {number: set of names}"""
        return self._svd[1]

    @functools.cached_property
    def pin_trees(self):
        """Packages in STM32_open_pin_data, roots of their XML files"""
        return [
            ET.parse(path).getroot()
            for pins, codes, revision, path in _pin_files(self.line)
            if any(self._is_mine(pins, code, revision) for code in codes)]

    @functools.cached_property
    def versions(self):
        """Dict {instance: set of (name, version) of the peripheral}"""
        result = collections.defaultdict(set)
        for tree in self.pin_trees:
            for item in tree.iter(f'{_XMLNS}IP'):
                name = item.get('InstanceName')
                result[_PIN_NAMES.get(name, name)].add(
                    (item.get('Name'), item.get('Version')))
        return result

    @functools.cached_property
    def ports(self):
        """Letters of GPIO which have at least one pin in any package"""
        return {
            match[1] for tree in self.pin_trees
            for pin in tree.iter(f'{_XMLNS}Pin')
            for match in [_PORT.match(pin.get('Name'))] if match}

    @functools.cached_property
    def frequency(self):
        """The highest frequency of the core in MHz, None when it isn't known"""
        values = {
            item.text for tree in self.pin_trees
            for item in tree.iter(f'{_XMLNS}Frequency')}
        return int(values.pop()) if len(values) == 1 else None

    @functools.cached_property
    def dev_id(self):
        """DEV_ID of DBGMCU, None when it isn't known"""
        dies = {
            die.text for tree in self.pin_trees
            for die in tree.iter(f'{_XMLNS}Die')}
        if self.name in _DEV_ID_BY_MANUAL:
            return _DEV_ID_BY_MANUAL[self.name]
        return int(dies.pop()[3:], 16) if len(dies) == 1 else None


def find_mcu(name):
    """Mcu by the name of our chip"""
    line, series = name[5:9], name[5:7].lower()
    for header_line, suffix in header_paths(series):
        if header_line == line and chip_name(line, suffix) == name:
            return Mcu(name, line, suffix)
    raise KeyError(f"no header of {name}")


def _facts(registers):
    """Set of (offset,) of registers and (offset, lsb, width) of fields

    Registers are a dict {offset: list of (attributes, fields)}. Names are not
    there, they are often different in SVD.
    """
    result = set()
    for offset, items in registers.items():
        result.add((offset,))
        for _, fields in items:
            result.update(
                (offset, lsb, field['width']) for lsb, field in fields.items())
    return result


def _block_facts(block, features, _cache={}):
    """The same as _facts() of a block"""
    # blocks can't be hashed, but their names are unique
    key = block.name, frozenset(features)
    if key not in _cache:
        result = set()
        for register in block.select(features):
            for _, offset in register.places():
                result.add((offset,))
                result.update(
                    (offset, lsb, field.width) for field in register.fields
                    for _, lsb in field.expand())
        _cache[key] = frozenset(result)
    return _cache[key]


def _region(addresses, base, end):
    """Items of a dict {address: value} as {offset: value}"""
    return {
        address - base: value for address, value in addresses.items()
        if base <= address < end}


def _extent(peripheral):
    """Offset of the end of the last register of our peripheral"""
    facts = _block_facts(peripheral.block, peripheral.features)
    return max(item[0] for item in facts) + 4


def _ends(bases, extents):
    """Dict {base: end of its region}, up to the next one

    Extents {base: size} are of the ones which are known to be bigger than _SPAN: ETH of
    F42x is only 0x3000 before DMA2D.
    """
    order = sorted(bases)
    return {
        base: min(following, base + (
            0x4000 if following - base > 0x4000
            else max(_SPAN, extents.get(base, 0))))
        for base, following in zip(order, [*order[1:], 1 << 32])}


def _stem(type_name):
    """Prefix of macros of a type: SPI for SPI_TypeDef"""
    return re.sub(r'(Type|_?TypeDef)$', '', type_name).partition('_')[0]


def _header_facts(mcu, base, end, stem):
    """What the header says about a peripheral

    Set of (offset,) and (offset, lsb, width) as in _facts(). Register in an array
    (CCR of DMA channels) has its fields only at the first one. Macros which
    don't belong to a register have their name instead of the offset.
    """
    facts = set()
    names = {}
    for address, places in sorted(mcu.header.registers.items()):
        if not base <= address < end:
            continue
        facts.add((address - base,))
        for place in places:
            name = place.name.partition('[')[0].upper()
            for key in (
                    name, re.sub(r'\d+', 'X', name), re.sub(r'\d+$', '', name),
                    re.sub(r'\d+$', 'X', name)):
                # register APB1FZ has macros APB1_FZ_*
                names.setdefault(key.replace('_', ''), address - base)
    for macro, (lsb, mask) in mcu.header.macros.items():
        if not macro.startswith(f'{stem}_') or not mask >> lsb & 1:
            continue
        words = macro.upper().split('_')[1:]
        # macro with only the name of the register is its only field (RTC_BKP0R)
        for count in range(len(words), 0, -1):
            if ''.join(words[:count]) in names:
                offset = names[''.join(words[:count])]
                break
        else:
            offset = macro
        facts.update(
            (offset, part, width)
            for _, part, width in _header.parts('', lsb, mask))
    return facts


@dataclasses.dataclass
class Instance:
    """Peripheral of an imported MCU, stem is the prefix of its macros"""
    name: str
    base: int
    end: int
    stem: str
    header_names: list


class Sources:
    """What sources say about one peripheral"""

    def __init__(self, mcu, base, end, stem, header_names):
        self.svd = _facts(_region(mcu.registers, base, end))
        self.header = _header_facts(mcu, base, end, stem)
        # facts of SVD about all instances with the same type
        self.siblings = []
        names = set(header_names)
        # all DMA have only one version. Version of GPIO is for alternate
        # functions of pins, not for its registers
        names.update('DMA' for name in header_names if name.startswith('DMA'))
        self.versions = set().union(
            *(mcu.versions.get(name, ()) for name in names))


class Reference:
    """Chip which is already described, with sources of its MCU"""

    def __init__(self, chip, mcu):
        self.chip = chip
        self.mcu = mcu
        extents = {
            item.base: _extent(item) for item in chip.peripherals.values()}
        self._ends = _ends(extents, extents)

    @functools.cached_property
    def places(self):
        """Dict {instance of the header: (our peripheral, distance)}"""
        result = {}
        for name, (_, address) in self.mcu.header.instances.items():
            for peripheral in self.chip.peripherals.values():
                if peripheral.base <= address < self._ends[peripheral.base]:
                    result[name] = peripheral.name, address - peripheral.base
        return result

    @functools.cached_property
    def stems(self):
        """Dict {our peripheral: prefix of its macros}"""
        result = {}
        instances = sorted(
            self.places.items(), key=lambda item: item[1][1], reverse=True)
        for name, (peripheral, _) in instances:
            result[peripheral] = _stem(self.mcu.header.instances[name][0])
        return result

    def size(self, name):
        """Size of the region of our peripheral"""
        base = self.chip.peripherals[name].base
        return self._ends[base] - base

    @functools.cache
    def sources(self, name):
        """Sources of our peripheral"""
        base = self.chip.peripherals[name].base
        return Sources(self.mcu, base, self._ends[base], self.stems[name], [
            header_name
            for header_name, (peripheral, _) in self.places.items()
            if peripheral == name])

    @functools.cache
    def similarity(self, mcu):
        """How similar is the MCU, 1 is the same header"""
        ours = set(self.mcu.header.macros.items())
        others = set(mcu.header.macros.items())
        return len(ours & others) / len(ours | others)

    def is_same_header(self, name, mcu, peripheral):
        """True if the header of the MCU says the same about our peripheral

        Peripheral is the one of the MCU, with the same block and address. What headers
        have different must be exactly what our data have different (features).
        """
        if name not in self.stems:
            return False
        base = self.chip.peripherals[name].base
        header = self.sources(name).header ^ _header_facts(
            mcu, base, self._ends[base], self.stems[name])
        ours, theirs = (
            _block_facts(item.block, item.features)
            for item in (peripheral, self.chip.peripherals[name]))
        return header == ours ^ theirs


@dataclasses.dataclass
class Proposal:
    """Block for one peripheral

    Numbers of differences from SVD and from the header which features don't
    explain are None when the source can't be used. Size is the number of
    registers and fields of the block. Version says whether it is the same as
    the one of the reference, None when it isn't known. Changes is the number of
    features which the reference has in another way, missing ones which every
    variant of the block has are counted more times.
    """
    instance: Instance
    reference: Reference | None = None
    model: str = ''
    block: _reader.Block | None = None
    features: tuple = ()
    svd: int | None = None
    header: int | None = None
    size: int = 0
    version: bool | None = None
    changes: int = 0
    is_same_series: bool = False
    is_by_manual: bool = False
    # the reference has another block, and the header confirms less than a half of what
    # is different in this one
    is_unconfirmed: bool = False
    extra: tuple = ()
    irq: dict = dataclasses.field(default_factory=dict)
    reset_value: dict = dataclasses.field(default_factory=dict)

    @property
    def difference(self):
        """All differences together, for the choice of the best reference

        SVD files of one series are of different age, so they count less there.
        """
        svd = self.svd or 0
        return (
            (svd / 2 if self.is_same_series else svd)
            + min(self.header or 0, _MAX_HEADER) + 2 * self.changes
            + (self.model != self.instance.name)
            * (_OTHER_NAME if self.is_same_series else 1))

    @property
    def is_usable(self):
        """Block is similar enough

        One source is enough, the other one can be wrong or for another MCU. Only
        a header of the same series is always for the right one.
        """
        if self.block is None:
            return False
        if self.is_by_manual:
            return True
        if self.is_unconfirmed:
            return False
        known =[item for item in (self.svd, self.header) if item is not None]
        limit = max(_MAX_DIFFERENCE, _MAX_PART * self.size)
        header_limit = max(_MAX_DIFFERENCE, _MAX_HEADER_PART * self.size)
        return bool(known) and min(known) <= limit and (
            not self.is_same_series or (self.header or 0) <= header_limit)

    @property
    def is_sure(self):
        """No source is against it and at least two of them agree"""
        votes = [
            None if self.svd is None else not self.svd,
            None if self.header is None else not self.header,
            self.version]
        return False not in votes and votes.count(True) >= 2


def _names(mcu, references):
    """Dict {instance of the header: (our name, distance or None)}

    Distance is None for a part of a peripheral which no reference has.
    """
    result = {}
    unknown = []
    for name, (type_name, address) in mcu.header.instances.items():
        if name in _NOT_PERIPHERALS or (
                name.startswith('GPIO') and mcu.ports
                and name[4:] not in mcu.ports):
            continue
        for reference in references:
            if name in reference.places:
                our_name, distance = reference.places[name]
                if (reference.mcu.series != mcu.series
                        and (name in mcu.versions or name.endswith('_COMMON'))
                        and re.sub(r'\d', '', name)
                        == re.sub(r'\d', '', our_name)
                        and not any(
                            distance for other, distance
                            in reference.places.values()
                            if other == our_name)):
                    # DAC or DAC1 and ADC_COMMON or ADC1_COMMON depend on the
                    # series, COMP is more of them
                    our_name = name
                result[name] = our_name, distance
                break
        else:
            unknown.append((name, type_name, address))
    # FSMC_Bank1 and others, when FSMC alone doesn't have an instance
    banks = collections.defaultdict(list)
    for name, _, address in unknown:
        part = _PART.fullmatch(name)
        if part and part[1] not in mcu.header.instances:
            banks[part[1]].append(address)
    for name, type_name, address in unknown:
        part = _PART.fullmatch(name)
        near = [
            result[other] for other in result
            if 0 < address - mcu.header.instances[other][1] < _NEAR
            and _stem(mcu.header.instances[other][0]) == _stem(type_name)]
        if near:
            result[name] = near[0][0], None
        elif part and part[1] in mcu.header.instances:
            result[name] = part[1].upper(), None
        elif part and len(banks[part[1]]) > 1:
            result[name] = part[1].upper(), address - min(banks[part[1]])
        else:
            result[name] = name.upper(), 0
    return result


def _instances(mcu, references):
    """List of Instance: peripherals of the MCU with names as in our data"""
    found = {}
    for name, (our_name, distance) in _names(mcu, references).items():
        type_name, address = mcu.header.instances[name]
        names, places = found.setdefault(our_name, ([], []))
        names.append(name)
        if distance is not None:
            places.append((distance, address - distance, type_name))
    bases = {}
    for our_name, (names, places) in found.items():
        if places:
            base = min(places)[1]
            # two names of one instance: DAC and DAC1
            if base not in bases:
                bases[base] = our_name, _stem(min(places)[2]), names
                continue
            other, stem, others = bases[base]
            if our_name in mcu.versions and other not in mcu.versions:
                other = our_name
            bases[base] = other, stem, others + names
    ends = _ends(bases, {
        base: max((
            _extent(reference.chip.peripherals[name])
            for reference in references if name in reference.chip.peripherals),
            default=0)
        for base, (name, _, _) in bases.items()})
    return [
        Instance(name, base, ends[base], stem, names)
        for base, (name, stem, names) in sorted(bases.items())]


def _vote(has, theirs, known, delta):
    """Vote of one source about registers and fields (delta) of a feature

    1: at least a half of them is new in the MCU, -1: most of them disappeared,
    0: nothing. Only registers which the source knows count. Field with another
    width is still there.
    """
    if not theirs or not known:
        return 0
    offsets = {item[0] for item in theirs | known}
    delta = {item for item in delta if item[0] in offsets}
    if has:
        kept = {item[:2] for item in theirs}
        gone = [item for item in delta & known if item[:2] not in kept]
        return -1 if 2 * len(gone) > len(delta) else 0
    new = delta & (theirs - known)
    return 1 if new and 2 * len(new) >= len(delta) else 0


def _is_forgotten(delta, theirs):
    """Header has registers of a feature, but SVD in none of more instances

    BRR of all GPIO is missing in old SVD files. When only some instances don't
    have it, they differ (LCKR of F0).
    """
    registers = {item for item in delta if len(item) == 1}
    return (
        bool(registers) and registers <= theirs.header
        and len(theirs.siblings) > 1
        and not any(registers & facts for facts in theirs.siblings))


def _select_features(
        block, features, theirs, known, is_same_series, is_same_version):
    """Features of the reference changed by the sources"""
    result = set(features)
    for feature in block.features:
        delta = (
            _block_facts(block, result | {feature})
            - _block_facts(block, result - {feature}))
        votes = [
            _vote(feature in result, new, old, delta)
            for new, old in (
                (theirs.svd, known.svd), (theirs.header, known.header))]
        if theirs.header and 2 * len(delta & theirs.header) < len(delta):
            # header is exact for the MCU, SVD can be shared by more of them
            votes[0] = min(votes[0], 0)
        if is_same_series and (
                is_same_version or _is_forgotten(delta, theirs)):
            # SVD files of one series are of different age
            votes[0] = 0
        if theirs.svd and not is_same_series and not delta & theirs.svd:
            # header has it in the type, but maybe not for this instance
            votes[1] = min(votes[1], 0)
        if delta and delta <= theirs.svd and not is_same_series:
            # macros of another series can have only other names
            votes[1] = max(votes[1], 0)
        if sum(votes) > 0:
            result.add(feature)
        elif sum(votes) < 0:
            result.discard(feature)
    return tuple(item for item in block.features if item in result)


def _common_features(block):
    """Features which all variants have: tim_v1_advanced without break isn't it"""
    return set.intersection(*map(set, block.variants.values()))


@functools.cache
def _other_blocks():
    """Dict {name: its versions made for imported chips, no reference has them}

    rtc_v2_l1_cat1 belongs to rtc_v2_l1, not to rtc_v2.
    """
    data = _reader.Data()
    used = {
        peripheral.block.name for name in _described_names()
        for peripheral in data.chip(name).peripherals.values()}
    result = collections.defaultdict(list)
    for vendor, name in data.block_names():
        if vendor == 'stm32' and name not in used:
            owner = max(
                (item for item in used if name.startswith(f'{item}_')),
                key=len, default=None)
            result[owner].append(data.block(vendor, name))
    return result


def _score(mcu, instance, theirs, reference, name, block=None):
    """Proposal by one peripheral of a reference

    With another block than the reference has, the header must have all what is
    different in it. SVD doesn't, one file is shared by more MCUs of the series.
    """
    known = reference.sources(name)
    peripheral = reference.chip.peripherals[name]
    is_other = block is not None
    block = block or peripheral.block
    is_same_series = reference.mcu.series == mcu.series
    version = (
        bool(theirs.versions & known.versions)
        if theirs.versions and known.versions else None)
    features = _select_features(
        block, [item for item in peripheral.features if item in block.features],
        theirs, known, is_same_series, version)
    # what other features, or the other block, explain
    explained = (
        _block_facts(peripheral.block, peripheral.features)
        ^ _block_facts(block, features))
    # region of a peripheral is up to the next described one, so there can be also
    # another peripheral behind it (TIM20 behind TIM17 of F303xC)
    size = min(
        instance.end - instance.base, reference.size(name))
    svd, header = (
        len({
            item for item in (new ^ old) - explained
            # macros without a known register have a name instead of the offset
            if isinstance(item[0], str) or item[0] < size})
        if new and old else None
        for new, old in (
            (theirs.svd, known.svd), (theirs.header, known.header)))
    is_unconfirmed = False
    if is_other and header is not None:
        changed = theirs.header ^ known.header
        header = len(changed ^ explained)
        # F401 has only a half of what is new in PWR of F42x
        is_unconfirmed = 2 * len(explained - changed) > len(explained)
    return Proposal(
        instance, reference, name, block, features, svd, header,
        len(_block_facts(block, features)), version,
        changes=len(set(features) ^ set(peripheral.features)) + is_other
        + _MISSING_PART * len(
            _common_features(block) & set(peripheral.features)
            - set(features)),
        is_same_series=is_same_series, is_unconfirmed=is_unconfirmed)


def _extra(proposal, theirs):
    """Registers and fields of the block which the MCU probably doesn't have

    Header of the reference has them and the one of the MCU doesn't. Bits linked
    to a missing peripheral aren't there, the reader removes them.
    """
    known = proposal.reference.sources(proposal.model).header
    if not known or not theirs.header:
        return ()
    gone = known - theirs.header
    # field with another width is still there
    kept = {item[:2] for item in theirs.header}
    result = []
    for register in proposal.block.select(proposal.features):
        for name, offset in register.places():
            if (offset,) in gone:
                result.append(name)
                continue
            result += [
                f'{name}.{field_name}' for field in register.fields
                if not field.peripherals and not field.memories
                for field_name, lsb in field.expand()
                if (offset, lsb, field.width) in gone
                and (offset, lsb) not in kept]
    return tuple(result)


def _reset_values(mcu, proposal):
    """Reset values which differ from the block, as in the reference

    Values of SVD are not used, the ones which differ from the reference were
    mostly errors in described chips.
    """
    def _defaults(block, features):
        return {
            element.name: element.reset_value
            for register in block.select(features)
            for element in register.elements()}

    defaults = _defaults(proposal.block, proposal.features)
    peripherals = proposal.reference.chip.peripherals
    model = peripherals[proposal.model]
    block = model.block.name
    # another block than the one of the reference can have own values, only what the
    # reference itself has different is taken over
    known = defaults if block == proposal.block.name else _defaults(
        model.block, model.features)
    # the one with the same name is better than the most similar one, without it
    # the most common value: only GPIOA has pins of the debugger, not GPIOJ
    same = peripherals.get(proposal.instance.name)
    models = [same] if same and same.block.name == block else [
        item for item in peripherals.values() if item.block.name == block]
    values = collections.defaultdict(collections.Counter)
    for item in models:
        for register in item.registers:
            for element in register.elements():
                values[element.name][element.reset_value] += 1
    result = {}
    for name, counts in values.items():
        value = counts.most_common(1)[0][0]
        if (defaults.get(name, value) != value
                and known.get(name, defaults[name]) != value):
            result[name] = value
    result.update(_RESET_VALUES_BY_MANUAL.get(
        (mcu.name, proposal.instance.name), {}))
    if proposal.instance.name == 'DBGMCU' and mcu.dev_id is not None:
        for name in {'IDCODE', 'IDC'} & defaults.keys():
            result.pop(name, None)
            if defaults[name] != mcu.dev_id:
                result[name] = mcu.dev_id
    return result


def _irq_name(name):
    """Name of an interrupt as in our data: DMA1_CH1 for DMA1_Channel1"""
    name = name.upper().replace('_CHANNEL', '_CH').replace('_STREAM', '_STR')
    return name.replace('SPDIF_RX', 'SPDIF')


def _irq_owners(name):
    """Peripherals in the name of an interrupt

    USART3_4 is USART3 and USART4, USART3_6 all from USART3 to USART6.
    """
    result = []
    for part in name.split('_'):
        stem = result[-1].rstrip('0123456789') if result else ''
        number = result[-1][len(stem):] if result else ''
        if part.isdecimal() and number:
            result += [
                f'{stem}{item}'
                for item in range(int(number) + 1, int(part) + 1)]
        else:
            result.append(part)
    return result


def _assign_irq(mcu, proposals, references):
    """Give interrupts to proposals, return the ones without a peripheral"""
    owners = collections.defaultdict(set)
    for reference in references:
        for peripheral in reference.chip.all_peripherals.values():
            for irq in peripheral.irq:
                owners[irq, reference.chip.name].add(peripheral.name)
    unknown = []
    names = {
        name.upper(): proposal for proposal in proposals
        for name in proposal.instance.header_names}
    names.update({proposal.instance.name: proposal for proposal in proposals})
    for number, header_name in mcu.header.interrupts.items():
        header_name = header_name.upper()
        candidates = [
            header_name, _irq_name(header_name),
            *sorted(mcu.svd_interrupts.get(number, ()))]
        name, found = next((
            (name, owners[name, reference.chip.name])
            for reference in references for name in candidates
            if (name, reference.chip.name) in owners),
            (_irq_name(header_name), set()))
        if found & _CORE_PERIPHERALS:
            continue
        found = found & names.keys()
        for candidate in (name, header_name):
            found = found or set(_irq_owners(candidate)) & names.keys()
        # USBWakeUp, OTG_FS_WKUP
        found = found or set(sorted((
            peripheral for peripheral in names
            if name.startswith(peripheral.removeprefix('USB_'))), key=len)[-1:])
        for peripheral in found:
            names[peripheral].irq[name] = number
        if not found:
            unknown.append(header_name)
    return unknown


def _without_reference(mcu, instance):
    """Proposal of a peripheral which no reference has"""
    name, features = _BLOCKS_WITHOUT_REFERENCE[mcu.name, instance.name]
    block = _reader.Data().block('stm32', name)
    return Proposal(
        instance, block=block, features=features,
        size=len(_block_facts(block, features)), is_by_manual=True,
        reset_value=dict(_RESET_VALUES_BY_MANUAL.get(
            (mcu.name, instance.name), {})))


def propose(mcu, references):
    """Tuple (list of Proposal, interrupts without a peripheral)

    Proposal is without a block when no reference has a similar peripheral.
    """
    references = sorted(
        references, key=lambda item: item.similarity(mcu), reverse=True)
    result = []
    instances = _instances(mcu, references)
    sources = {
        instance.name: Sources(
            mcu, instance.base, instance.end, instance.stem,
            instance.header_names)
        for instance in instances}
    for instance in instances:
        theirs = sources[instance.name]
        if (mcu.name, instance.name) in _BLOCKS_WITHOUT_REFERENCE:
            result.append(_without_reference(mcu, instance))
            continue
        theirs.siblings = [
            sources[item.name].svd for item in instances
            if item.stem == instance.stem and sources[item.name].svd]
        candidates = [
            _score(mcu, instance, theirs, reference, name, block)
            for reference in references
            for name, stem in reference.stems.items()
            if stem == instance.stem or name == instance.name
            for block in (None, *(
                _other_blocks().get(
                    reference.chip.peripherals[name].block.name, ())
                if reference.mcu.series == mcu.series else ()))]
        by_manual = _BLOCKS_BY_MANUAL.get((mcu.name, instance.name))
        if by_manual:
            candidates = [
                item for item in candidates if item.block.name == by_manual]
        if not candidates:
            result.append(Proposal(instance))
            continue
        # another series only when the own one doesn't have such peripheral, its
        # header isn't trusted, so it hides differences
        candidates = [
            item for item in candidates
            if item.is_same_series and item.is_usable
            and (item.version is not False or not item.svd and not item.header)
            ] or candidates
        # min() returns the first one, so the most similar MCU wins
        best = min(candidates, key=lambda item: (
            item.difference, item.version is False))
        features = mcu.own_features(instance.name, best.features) | set(
            _FEATURES_BY_MANUAL.get((mcu.name, instance.name), ()))
        best.features = tuple(
            item for item in best.block.features if item in features)
        best.is_by_manual = bool(by_manual)
        best.extra = _extra(best, theirs)
        best.reset_value = _reset_values(mcu, best)
        result.append(best)
    return result, _assign_irq(mcu, result, references)


@functools.cache
def _described_names():
    """Names of chips which were not imported"""
    data = _reader.Data()
    return tuple(
        name for name in data.chip_names()
        if 'imported' not in data.chip_table(name))


@functools.cache
def load_references(without=None):
    """List of Reference: all described chips, imported ones are not used"""
    data = _reader.Data()
    return [
        Reference(data.chip(name), find_mcu(name))
        for name in _described_names() if name != without]


def _toml(value, is_hexadecimal=False):
    """Value in TOML, addresses are always hexadecimal"""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, int):
        return f'0x{value:08X}' if is_hexadecimal else str(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, dict):
        items = ', '.join(
            f'{key} = {_toml(item, is_hexadecimal or key in _ADDRESSES)}'
            for key, item in value.items())
        return f'{{ {items} }}'
    return f"[{', '.join(_toml(item, is_hexadecimal) for item in value)}]"


def _table_lines(name, table, notes=()):
    """Lines of the core, memories or of one peripheral, notes are its comments

    Tables of the core, memories, clocks, constants and requests have own
    headers.
    """
    inner = {
        key: value for key, value in table.items()
        if isinstance(value, dict) and (
            name in ('core', 'memory', 'clocks')
            or key in ('values', 'requests'))}
    lines = [
        f"{key} = {_toml(value, key in _HEXADECIMAL)}"
        for key, value in table.items() if key not in inner]
    result = ['', *(f'# {note}' for note in notes)]
    if lines:
        result += [f'[{name}]', *lines]
    for key, items in inner.items():
        if lines or key != next(iter(inner)):
            result.append('')
        result.append(f'[{name}.{key}]')
        result += [
            f"{_toml(item) if '.' in item else item} ="
            f" {_toml(value, item in _HEXADECIMAL)}"
            for item, value in items.items()]
    return result


def _table_text(comment, table, notes):
    """Chip table in TOML, notes are {peripheral: its comments}"""
    lines = [f'# {line}'.rstrip() for line in comment] + ['']
    lines += [
        f'{key} = {_toml(value)}' for key, value in table.items()
        if not isinstance(value, dict)]
    for name, item in table.items():
        if isinstance(item, dict):
            lines += _table_lines(name, item, notes.get(name, ()))
    return '\n'.join(lines) + '\n'


def _difference(base, table):
    """What must be in a table which includes the base to get this one

    It is the opposite of merging in the reader. Not everything can be removed
    there, so the result must be verified.
    """
    result = {}
    for key, value in table.items():
        old = base.get(key)
        # sizes of a memory are replaced as a whole, too
        if key not in base or key == 'size' or not isinstance(
                value, dict) or not isinstance(old, dict):
            if key not in base or old != value:
                result[key] = value
        elif key == 'requests':
            # channels of one request are replaced as a whole
            result[key] = {
                name: item for name, item in value.items()
                if old.get(name) != item}
            result[key].update(
                (name, False) for name in old if name not in value)
        else:
            result[key] = _difference(old, value)
        if result.get(key) == {}:
            del result[key]
    for key, old in base.items():
        if key in table:
            continue
        if isinstance(old, dict) and not key.isupper():
            result[key] = dict.fromkeys(old, False)
        else:
            result[key] = [] if isinstance(old, list) else False
    return result


def _core_table(mcu, reference):
    """Core as in the most similar MCU of the series, changed by the header"""
    core = _reader.Data().chip_table(reference.chip.name)['core']
    count = _FIXED_INTERRUPTS.get(
        core['block'], max(mcu.header.interrupts) + 1)
    features = [
        name for name in core.get('features', [])
        if mcu.header.value(f'__{name.upper()}_PRESENT') != 0]
    result = {'block': core['block']}
    if features:
        result['features'] = features
    result['priority_bits'] = mcu.header.value('__NVIC_PRIO_BITS')
    result['interrupts'] = count
    for name, table in core.items():
        if not isinstance(table, dict):
            continue
        if name == 'FPU':
            if 'fpu' not in features:
                continue
            table = {'irq': {
                irq.upper(): number
                for number, irq in mcu.header.interrupts.items()
                if irq.upper() == 'FPU'}}
        if name == 'SCNSCB':
            # number of registers for interrupts
            table = {'reset_value': {'ICTR': (count - 1) // 32}}
        result[name] = table
    return result


def _owner(name, peripherals):
    """Peripheral in a name of a request or of a trigger (TIM1_CH1)"""
    return next((
        item for item in sorted(peripherals, key=len, reverse=True)
        if name == item or name.startswith(f'{item}_')), None)


def _own_names(table, reference, names):
    """Items of a table without the ones of peripherals which don't exist"""
    return {
        key: value for key, value in table.items()
        if _owner(key, reference.chip.peripherals) in (None, *names)}


def _values(table, proposal, names):
    """Constants which depend on the chip, as in the reference of the same series"""
    if not proposal.is_same_series:
        return {}
    values = table[proposal.model].get('values', {})
    if isinstance(values, str):
        values = table[values]['values']
    known = {
        f'{register.name}.{field.name}'
        for register in proposal.block.select(proposal.features)
        for field in register.fields}
    result = {
        key: _own_names(items, proposal.reference, names)
        for key, items in values.items() if key in known}
    return {key: items for key, items in result.items() if items}


def _requests(table, proposal, names, remaps):
    """DMA requests, as in the reference of the same series

    Remaps are fields of SYSCFG, a request which needs another one is left out.
    """
    if not proposal.is_same_series:
        return {}
    result = {}
    for name, item in _own_names(
            table[proposal.model].get('requests', {}), proposal.reference,
            names).items():
        if isinstance(item, dict):
            item = {
                channel: value for channel, value in item.items()
                if not isinstance(value, str) or all(
                    part.partition('=')[0].strip() in remaps
                    for part in value.split(','))}
        if item != {}:
            result[name] = item
    return result


@functools.cache
def _groups(path):
    """Groups of MCUs with data by manuals, see the files in docs/import"""
    with open(path, 'rb') as toml_file:
        (groups,) = tomllib.load(toml_file).values()
    return groups


def _group(path, chip):
    """Group of the MCU, None when it isn't in the file"""
    groups = [
        group for group in _groups(path)
        if chip != group['base'] and any(
            fnmatch.fnmatchcase(chip, item) for item in group['chips'])]
    if len(groups) > 1:
        raise ValueError(f"{chip} is in more groups of {path}")
    return groups[0] if groups else None


def _request_group(chip):
    """Group of the MCU, None when it has the same requests as its reference"""
    return _group(_REQUESTS, chip)


def _merged(base, changes):
    """Tables {name: attributes} with changed attributes, false removes them"""
    result = {
        name: base.get(name, {}) | item if isinstance(item, dict) else item
        for name, item in {**base, **changes}.items()}
    return {
        name: {
            key: value for key, value in item.items() if value is not False}
        for name, item in result.items() if item is not False}


def _memory_table(memory, codes, names, where):
    """One memory with codes and peripherals of the MCU, None when it has none"""
    owners = memory.get('peripheral', [])
    owners = [owners] if isinstance(owners, str) else owners
    if owners and owners[0] not in names:
        return None
    memory = memory | {
        'dma': [name for name in memory['dma'] if name in names]}
    if len(owners) > 1:
        owners = [name for name in owners if name in names]
        memory['peripheral'] = owners if len(owners) > 1 else owners[0]
    if isinstance(memory['size'], dict):
        unknown = [code for code in codes if code not in memory['size']]
        if unknown or not codes:
            raise ValueError(f"{where}: no size for {' '.join(unknown)}")
        sizes = {code: memory['size'][code] for code in codes}
        is_same = len(set(sizes.values())) == 1
        memory['size'] = sizes[codes[0]] if is_same else sizes
    return memory


def _memories_by_manual(group, codes, names):
    """Tuple (memory, factory): tables of the chip

    Codes of FLASH size and names of peripherals are the ones of the MCU.
    """
    base = _reader.Data().chip_table(group['base'])
    memories = _merged(
        {name: item for name, item in base['memory'].items() if name.isupper()},
        {name: item for name, item in group.items() if name.isupper()})
    memories = {
        name: _memory_table(item, codes, names, f"{group['chips']}.{name}")
        for name, item in memories.items()}
    factory = _merged(base['factory'], group.get('factory', {}))
    for item in factory.values():
        if 'temperature' in item:
            item['ref'] = group['calibration']
    return {
        'ref': group['ref'],
        **{name: item for name, item in memories.items() if item}}, factory


def _requests_by_manual(group, dma, names):
    """DMA requests of one DMA, only of existing peripherals"""
    requests = _reader.Data().chip_table(group['base']).get(
        dma, {}).get('requests', {}) | group.get(dma, {})
    return {
        name: item for name, item in requests.items()
        if item is not False and _owner(name, names) is not None}


def _notes(chip, proposal):
    """Comments of one peripheral: where it is from and what is doubtful"""
    if proposal.reference is None:
        return ['by the manual, no described chip has it']
    source =f'{proposal.reference.chip.name}.{proposal.model}'
    differences = [
        f'{count} in {name}'
        for name, count in (('SVD', proposal.svd), ('header', proposal.header))
        if count]
    result = [f'as {source}' + (
        f", differences: {', '.join(differences)}" if differences else '')]
    if proposal.extra:
        result += textwrap.wrap(
            f"not in the header: {' '.join(proposal.extra)}", 82,
            subsequent_indent='    ', break_long_words=False,
            break_on_hyphens=False)
    group = _request_group(chip)
    if group and proposal.block.channels:
        result += textwrap.wrap(
            f"requests by {group['ref']}", 82, subsequent_indent='    ')
    return result


def _peripheral_table(chip, proposal, table, names, remaps, done):
    """Table of one peripheral, done are {name: constants} of previous ones"""
    result = {
        'block': proposal.block.name, 'base': proposal.instance.base,
        'features': list(proposal.features), 'irq': proposal.irq,
        'reset_value': proposal.reset_value}
    if proposal.reference is None:
        return {
            key: value for key, value in result.items() if value or value == 0}
    values = _values(table, proposal, names) | _VALUES_BY_MANUAL.get(
        (chip, proposal.instance.name), {})
    result['values'] = next(
        (name for name, item in done.items() if item == values), values)
    if values and result['values'] is values:
        done[proposal.instance.name] = values
    group = _request_group(chip)
    if group and proposal.block.channels:
        requests = _requests_by_manual(group, proposal.instance.name, names)
    else:
        requests = _requests(table, proposal, names, remaps)
    if requests:
        result['outputs'] = table[proposal.model].get('outputs')
        result['requests'] = requests
    return {key: value for key, value in result.items() if value or value == 0}


def chip_table(mcu, proposals, references):
    """Table of the chip, as the reader has it"""
    data = _reader.Data()
    usable = [item for item in proposals if item.is_usable]
    names = {item.instance.name for item in proposals}
    nearest = max(
        (item for item in references if item.mcu.series == mcu.series),
        key=lambda item: item.similarity(mcu))
    remaps = {
        field.name for item in usable if item.instance.name == 'SYSCFG'
        for register in item.block.select(item.features)
        for field in register.fields}
    codes = sorted(
        {_DEVICE.fullmatch(device)[3] for device in mcu.devices},
        key=_FLASH_CODES.index)
    result = {'devices': mcu.device_names, 'imported': True}
    if len(usable) < len(proposals):
        result['incomplete'] = True
    if mcu.svd_name and mcu.svd_name != mcu.name:
        result['svd'] = mcu.svd_name
    result['core'] = _core_table(mcu, nearest)
    group = _group(_MEMORIES, mcu.name)
    if group:
        result['memory'], result['factory'] = _memories_by_manual(
            group, codes, names)
    if mcu.frequency:
        # limits of buses and wait states are only in manuals
        result['clocks'] = {
            'ref': 'STM32_open_pin_data', 'max': {'SYSCLK': mcu.frequency}}
    done = {}
    for item in usable:
        result[item.instance.name] = _peripheral_table(
            mcu.name, item,
            item.reference and data.chip_table(item.reference.chip.name),
            names, remaps, done)
    # block and features are enough to say which functions of pins exist
    pins = _pins.chip_pins(mcu, {
        item.instance.name: item for item in usable})
    if pins:
        result['pins'] = pins
    return result


def _comment(mcu, proposals, unknown):
    """Lines of the comment at the beginning of a chip table"""
    missing = [item for item in proposals if not item.is_usable]
    comment = [
        "SPDX-License-Identifier: Apache-2.0 AND BSD-3-Clause AND MIT", "",
        f"Derived from {f'SVD file {mcu.svd_name}, ' if mcu.svd_name else ''}"
        f"CMSIS header {mcu.header_name} (Apache-2.0)",
        "and STM32_open_pin_data (BSD-3-Clause) of STMicroelectronics, changed:",
        "blocks are the ones of other chips, memories by manuals are from",
        "docs/import/memories.toml.", "",
        "Imported by tools/importer.py, nobody has reviewed or measured it. Who"
        " fixes",
        "something here must change imported to \"changed\", then it isn't"
        " written again."]
    if missing:
        comment += ["", "Not described, no block is similar enough:"]
        comment += [
            f"    {item.instance.name} at {_toml(item.instance.base, True)}" + (
                f": {item.block.name} differs in"
                + ' and'.join(
                    f' {count} of {name}' for name, count
                    in (('SVD', item.svd), ('header', item.header)) if count)
                if item.block else '')
            for item in missing]
    if unknown:
        comment += ["", f"Interrupts without a peripheral: {' '.join(unknown)}"]
    return comment


@dataclasses.dataclass
class Result:
    """One imported chip, before it is written

    Group are MCUs which can include each other: the same series and DEV_ID.
    Table is None when nothing should be written.
    """
    name: str
    path: pathlib.Path
    group: tuple
    report: list
    comment: list = dataclasses.field(default_factory=list)
    table: dict | None = None
    notes: dict = dataclasses.field(default_factory=dict)

    def text(self, base=None):
        """Text of the chip table, with a base only what differs from it"""
        if base is None:
            return _table_text(self.comment, self.table, self.notes)
        # what says who the chip is and who reviewed it is never taken over
        own = {
            'devices': self.table['devices'],
            'imported': _IMPORTED,
            'incomplete': self.table.get('incomplete', False),
            'svd': self.table.get('svd', self.name)}
        table = {'include': [base.name], **own, **_difference(
            {key: value for key, value in base.table.items()
             if key not in own},
            {key: value for key, value in self.table.items()
             if key not in own})}
        comment = [
            *self.comment, "",
            f"Only what differs from {base.name} is here, both have the same"
            " DEV_ID."]
        other = [
            f"    {name}: {note}" if not index else f"    {note}"
            for name, notes in self.notes.items()
            if name not in table and notes != base.notes.get(name)
            # only where it is from isn't interesting
            and (len(notes) > 1 or ', differences: ' in notes[0])
            for index, note in enumerate(notes)]
        if other:
            comment += ["", "Included, but with other notes:", *other]
        return _table_text(comment, table, self.notes)


def _content(text):
    """Number of lines of a table without comments and empty ones"""
    return sum(
        bool(line) and not line.startswith('#') for line in text.splitlines())


def _comparable(chip):
    """Chip where the order of DMA routes doesn't matter"""
    return dataclasses.replace(
        chip, routes=tuple(sorted(chip.routes, key=repr)))


def _write_group(results, bases, fixed):
    """Write chips of one group, return lines of the report

    Bases are chips of the group which somebody has changed, so they aren't
    written, but the others can include them. Fixed are names of chips which
    changed chips include, they must stay complete. Chip which the reader
    refuses isn't kept, it needs new blocks first.
    """
    report = []
    chips = {}
    for item in results:
        item.path.parent.mkdir(exist_ok=True)
        item.path.write_text(item.text())
    data = _reader.Data()
    for item in results:
        try:
            chips[item.name] = _comparable(data.chip(item.name))
        except _reader.DataError as error:
            item.path.unlink()
            report.append(f"{item.name}: error: not imported, {error}")
    bases = list(bases)
    # the smallest one is the first, so others only add something to it
    for item in sorted(
            (item for item in results if item.name in chips),
            key=lambda item: (len(item.table), item.name)):
        full = item.text()
        limit = _MAX_INCLUDED_PART * _content(full)
        texts = sorted(
            (item.text(base) for base in bases), key=_content)
        for text in texts if item.name not in fixed else ():
            if _content(text) > limit:
                continue
            item.path.write_text(text)
            try:
                if _comparable(_reader.Data().chip(item.name)) == chips[
                        item.name]:
                    break
            except _reader.DataError:
                pass
        else:
            item.path.write_text(full)
            bases.append(item)
    return report


def _write(results, pool):
    """Write all imported chips, return lines of the report"""
    data = _reader.Data()
    names = {item.name for item in results}
    # chips changed by hand, an included one could change them
    others = {
        name: data.chip_table(name) for name in data.chip_names()
        if name not in names}
    bases = collections.defaultdict(list)
    fixed = set()
    for name, table in others.items():
        includes = data.includes(name)
        fixed.update(includes)
        if table.get('imported') and not includes:
            mcu = find_mcu(name)
            bases[mcu.series, mcu.dev_id].append(Result(
                name, chip_path(name, mcu.series), (mcu.series, mcu.dev_id),
                [], table=table))
    groups = collections.defaultdict(list)
    for item in results:
        # without DEV_ID each one is alone
        groups[
            item.group if item.group[1] is not None else item.name
        ].append(item)
    reports = pool.map(
        _write_group, groups.values(),
        [bases.get(key, []) for key in groups], [fixed] * len(groups))
    report = [line for lines in reports for line in lines]
    data = _reader.Data()
    for name, table in others.items():
        try:
            is_same = data.chip_table(name) == table
        except _reader.DataError:
            is_same = False
        if not is_same:
            report.append(
                f"{name}: error: it includes an imported chip which is"
                " different now")
    return report


def _with_group(names):
    """Names and all other imported chips which can include them"""
    data = _reader.Data()
    groups = {(mcu.series, mcu.dev_id) for mcu in map(find_mcu, names)}
    others = []
    for name in data.chip_names():
        if (name not in names
                and data.chip_table(name).get('imported') is _IMPORTED):
            mcu = find_mcu(name)
            if mcu.dev_id is not None and (mcu.series, mcu.dev_id) in groups:
                others.append(name)
    return [*names, *others]


def _import(name, is_dry_run):
    """Import one chip, return its Result, nothing is written yet"""
    mcu = find_mcu(name)
    references = load_references()
    proposals, unknown = propose(mcu, references)
    missing = [item.instance.name for item in proposals if not item.is_usable]
    report = [
        f"{name}: {len(proposals) - len(missing)} of {len(proposals)}"
        f" peripherals, {sum(item.is_sure for item in proposals)} sure"
        + (f", missing {' '.join(missing)}" if missing else '')
        + (f", unknown interrupts {' '.join(unknown)}" if unknown else '')]
    result = Result(
        name, chip_path(name, mcu.series), (mcu.series, mcu.dev_id), report)
    if is_dry_run:
        report += [
            f"  {item.instance.name}: {_describe(item)}" for item in proposals
            if not item.is_sure]
    else:
        result.comment = _comment(mcu, proposals, unknown)
        result.table = chip_table(mcu, proposals, references)
        result.notes = {
            item.instance.name: _notes(mcu.name, item) for item in proposals
            if item.is_usable}
    return result


def _selected(patterns):
    """Names of chips which can be imported: STM32F4, F4 or STM32F405

    MCUs without SVD file (L4+) are left out, header alone isn't enough: it has
    one type for all instances of a peripheral.
    """
    data = _reader.Data()
    done = {
        name for name in data.chip_names()
        if data.chip_table(name).get('imported') is not _IMPORTED}
    names = [
        chip_name(*key)
        for series in sorted({
            path.name.removeprefix('cmsis-device-')
            for path in _SOURCES.glob('cmsis-device-*')})
        for key in header_paths(series)]
    prefixes = tuple(
        f"STM32{pattern.upper().removeprefix('STM32')}" for pattern in patterns)
    return [
        name for name in names
        if name.upper().startswith(prefixes) and name not in done
        and find_mcu(name).svd_name]


def _describe(proposal):
    """One proposal as a text"""
    if proposal.block is None:
        return "no block"
    if proposal.reference is None:
        return (
            f"{proposal.block.name} [{' '.join(proposal.features)}] by the"
            " manual")
    return (
        f"{proposal.block.name} [{' '.join(proposal.features)}] by"
        f" {proposal.reference.chip.name}.{proposal.model}, svd {proposal.svd},"
        f" header {proposal.header} of {proposal.size}, version"
        f" {proposal.version}")


def _changed_resets(block, features, registers):
    """Dict {register: reset value} of the ones which differ from the block"""
    defaults = {
        element.name: element.reset_value
        for register in block.select(features)
        for element in register.elements()}
    return {
        element.name: element.reset_value
        for register in registers for element in register.elements()
        if element.reset_value != defaults[element.name]}


def _check(name):
    """Tuple (counts, lines): differences of the import from our data"""
    data = _reader.Data()
    chip = data.chip(name)
    references = load_references(without=name)
    blocks = {
        peripheral.block.name for reference in references
        for peripheral in reference.chip.peripherals.values()}
    proposals, unknown = propose(find_mcu(name), references)
    proposals = {item.instance.name: item for item in proposals}
    count = collections.Counter()
    lines = []
    for key in sorted(chip.peripherals.keys() | proposals.keys()):
        ours, proposal = chip.peripherals.get(key), proposals.get(key)
        if ours is None or proposal is None:
            kind = 'missing' if proposal is None else 'extra'
            count[kind] += 1
            lines.append(f"  {key}: {kind}")
            continue
        if proposal.block is None or proposal.block.name != ours.block.name:
            kind = 'block' if ours.block.name in blocks else 'new'
        elif set(proposal.features) != set(ours.features):
            kind = 'features'
        else:
            kind = 'right'
        state = (
            'sure' if proposal.is_sure
            else 'unsure' if proposal.is_usable else 'refused')
        count[f'{kind} {state}'] += 1
        lines.append(
            f"  {key}: {kind} {state}: {_describe(proposal)}" + (
                '' if kind == 'right' else
                f", ours {ours.block.name} [{' '.join(ours.features)}]"))
        if kind == 'right':
            expected = _changed_resets(
                ours.block, ours.features, ours.registers)
            for register in sorted(
                    expected.keys() | proposal.reset_value.keys()):
                value = proposal.reset_value.get(register)
                if expected.get(register) != value:
                    count['reset'] += 1
                    lines.append(
                        f"  {key}.{register}: reset {value}, ours"
                        f" {expected.get(register)}")
        if ours.base != proposal.instance.base:
            count['base'] += 1
            lines.append(f"  {key}: base {proposal.instance.base:#x}")
        if ours.irq != proposal.irq:
            count['irq'] += 1
            lines.append(f"  {key}: irq {proposal.irq}, ours {ours.irq}")
    if unknown:
        lines.append(f"  interrupts without peripheral: {' '.join(unknown)}")
    total = ', '.join(f"{count[key]} {key}" for key in sorted(count))
    return count, [
        f"{name}: {len(chip.peripherals)} peripherals, {total}", *lines]


def main():
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.importer',
        description="Import MCUs by the ones which are already described")
    parser.add_argument(
        '--check', action='store_true',
        help="hide each described chip, import it and compare the result")
    parser.add_argument(
        '--dry-run', action='store_true', help="don't write any chip table")
    parser.add_argument(
        'chips', nargs='*', help="names or their beginnings: STM32F4, F405")
    args = parser.parse_args()
    if not args.check:
        if not args.chips:
            parser.error("which chips?")
        names = _selected(args.chips)
        if not args.dry_run:
            names = _with_group(names)
        with futures.ProcessPoolExecutor(6) as pool:
            results = list(pool.map(
                _import, names, [args.dry_run] * len(names), chunksize=4))
            print('\n'.join(
                line for result in results for line in result.report))
            errors = [] if args.dry_run else _write(results, pool)
        if errors:
            print('\n'.join(errors))
        return bool(errors)
    total = collections.Counter()
    with futures.ProcessPoolExecutor(6) as pool:
        for count, lines in pool.map(
                _check, args.chips or _described_names()):
            total += count
            print('\n'.join(lines))
    print("all:", ', '.join(f"{total[key]} {key}" for key in sorted(total)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
