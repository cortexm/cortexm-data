"""Matrix of all STM32 MCUs and of what is already described in our data

Rows are lines of MCUs (STM32F407), packages are ignored and sizes of FLASH
are listed by their codes. They are taken from `devices.json` of the archive
svd-stm32, peripherals of each MCU from its SVD files and what is done from our
chip tables. The output is generated, so it is never edited by hand.

Priority is the number of GitHub repositories which mention the MCU, it is
stored in docs/usage.toml and downloaded only with `--update-usage` (by the
command `gh`).

Sizes of RAM are from pack descriptions of ST (.pdsc), which are not in the
archive, so they are stored in docs/ram.toml. `--update-ram` downloads the
descriptions and compares them with stm32-data-generated: sizes which are
different there are only marked as doubtful, nothing is taken from it.

Peripherals of MCUs without SVD file in the archive are from CMSIS headers of
ST, stored in docs/peripherals.toml, `--update-peripherals` downloads them.

Imported peripherals are compared with measured ones also by CMSIS headers, so
../_sources is needed in the same way as for tools/importer.py.

Usage:
    python3 -m tools.matrix ../svd-stm32/svd
    python3 -m tools.matrix ../svd-stm32/svd --update-usage
    python3 -m tools.matrix ../svd-stm32/svd --update-ram
        ../_sources/stm32-data-generated/data/chips
"""

import argparse
import collections
import concurrent.futures
import dataclasses
import datetime
import fnmatch
import glob
import json
import os
import re
import subprocess
import textwrap
import tomllib
import xml.etree.ElementTree as ET

from io_data import device as _device
from io_data import reader as _reader
from io_data import svd as _svd
from tools import importer as _importer

_OUTPUT = 'docs/STM32-matrix.md'
_PERIPHERALS = 'docs/peripherals.toml'
_RAM = 'docs/ram.toml'
_USAGE = 'docs/usage.toml'
_PACK_SERVER = 'https://developer.st.com/st-pack-server/api/v1/pack/'
# packs which are not in the archive
_MORE_PACKS = ['STMicroelectronics.stm32l4plusxx_dfp']
_SEARCH_IN = 'in:name,description,topics,readme'

_DEVICE = re.compile(r'(STM32(?:WBA\d.|W[BL]..|[A-Z]\d..))(.)(.)')

# code of FLASH size: KB
_FLASH = {
    '0': 0, '3': 8, '4': 16, '6': 32, '8': 64, 'B': 128, 'Z': 192, 'C': 256,
    'D': 384, 'E': 512, 'Y': 640, 'F': 768, 'G': 1024, 'H': 1536, 'I': 2048,
    'K': 3072, 'J': 4096}
_FLASH_EXCEPTIONS = {
    ('STM32WB10', 'C'): 320, ('STM32WB15', 'C'): 320, ('STM32WB1M', 'C'): 320}

# MCUs without SVD file in the archive: core
_NOT_ARCHIVED = {
    'STM32F768': 'M7', 'STM32H543': 'M33', 'STM32H553': 'M33',
    'STM32L4P5': 'M4', 'STM32L4Q5': 'M4', 'STM32L4R5': 'M4',
    'STM32L4R7': 'M4', 'STM32L4R9': 'M4', 'STM32L4S5': 'M4',
    'STM32L4S7': 'M4', 'STM32L4S9': 'M4', 'STM32U335': 'M33',
    'STM32U345': 'M33', 'STM32U356': 'M33', 'STM32U366': 'M33'}
# CMSIS header of a line, when it doesn't have its own one, and peripherals of
# the header which the line doesn't have (DS11532 Rev 9 table 2, DS15168 Rev 2
# and DS15167 Rev 2: DCMI and PSSI are only in headers, without any interrupt)
_SHARED_HEADERS = {'STM32F768': 'STM32F769'}
_NOT_IN_LINE = {
    'STM32F768': {'ETH'}, 'STM32H543': {'DCMI', 'PSSI'},
    'STM32H553': {'DCMI', 'PSSI'}}
_HEADER_SERVER = 'https://raw.githubusercontent.com/STMicroelectronics/'
# codes of FLASH size of the ones which are not in packs, by names of devices in
# STM32_open_pin_data of ST
_FLASH_NOT_IN_PACKS = {
    'STM32F768': 'I', 'STM32H543': 'EG', 'STM32H553': 'G', 'STM32U335': 'BC',
    'STM32U345': 'C', 'STM32U356': 'CE', 'STM32U366': 'E'}

# Packs don't have all memories, or have wrong ones. KB of all RAM without the
# backup one, for all sizes of FLASH or by their codes:
_RAM_BY_MANUAL = {
    # DocID022265 Rev 7 table 2
    'STM32F051': 8,
    # DS9895 Rev 8
    'STM32F301': 16,
    # DS9896 Rev 8, DS9911 Rev 9 table 2 and DocID026900 Rev 4, without CCM
    'STM32F302': {'6': 16, '8': 16, 'B': 32, 'C': 40, 'D': 64, 'E': 64},
    # DS11189 Rev 8 and DS11118 Rev 8: 160 + 32 + 128 + 64 (CCM)
    **dict.fromkeys(['STM32F469', 'STM32F479'], 384),
    # DS11853 Rev 10, DS12536 Rev 3 and DS11854 Rev 7: 256 + 16 (ITCM)
    **dict.fromkeys([
        'STM32F722', 'STM32F723', 'STM32F730', 'STM32F732', 'STM32F733'],
        272),
    # DS10916 Rev 5, DS12535 Rev 2 and DS10915 Rev 5: 320 + 16 (ITCM)
    **dict.fromkeys(
        ['STM32F745', 'STM32F746', 'STM32F750', 'STM32F756'], 336),
    # DS11532 Rev 9 and DS11243 Rev 8: 512 + 16 (ITCM)
    **dict.fromkeys([
        'STM32F765', 'STM32F767', 'STM32F768', 'STM32F769', 'STM32F777',
        'STM32F778', 'STM32F779'], 528),
    # DS15168 Rev 2 and DS15167 Rev 2: 128 + 80 + 96
    **dict.fromkeys(['STM32H543', 'STM32H553'], 304),
    # CMSIS headers and STM32_open_pin_data of ST: 16 + 64
    **dict.fromkeys(['STM32U335', 'STM32U345'], 80),
    # RM0487 Rev 3, chapter RAMCFG: 128 + 64
    **dict.fromkeys(['STM32U356', 'STM32U366'], 192),
    # DS12110 Rev 11: 384 + 32 + 16 + 64 + 128 (DTCM) + 64 (ITCM)
    'STM32H742': 688,
    # DS12110 Rev 11: 512 + 128 + 128 + 32 + 64 + 128 (DTCM) + 64 (ITCM)
    'STM32H743': 1056,
    # DS15208 Rev 1: 192 (ITCM) + 128 (DTCM) + 320 + 96
    **dict.fromkeys(['STM32H7P4', 'STM32H7P5'], 736),
    # DS14360 Rev 7 and DS14359 Rev 8: 456 + 32 + 64 (ITCM) + 64 (DTCM)
    **dict.fromkeys(
        ['STM32H7R3', 'STM32H7R7', 'STM32H7S3', 'STM32H7S7'], 616),
    # Older and newer version (-A, -X) with the same FLASH: DocID024295 Rev 6
    # and DocID025966 Rev 6
    'STM32L100': {'B': '10,16'},
    # DocID17659 Rev 12, DocID024330 Rev 5, DS8576 Rev 13, DocID027267 Rev 4
    **dict.fromkeys(
        ['STM32L151', 'STM32L152'],
        {'6': '10,16', '8': '10,32', 'B': '16,32', 'D': '48,80'}),
    # DS8669 Rev 11 and DocID027268 Rev 4
    'STM32L162': {'D': '48,80'},
    # DS12737 Rev 6 and DS12736 Rev 5
    **dict.fromkeys(['STM32L552', 'STM32L562'], 256),
    # RM0486 10.3.1: 624 + 1024 + 400 (FLEXRAM) + 4 * 448 + 256 (shared with
    # CACHEAXI) + 128 (shared with VENC) + 2 * 16 + 64 (ITCM) + 128 (DTCM)
    **dict.fromkeys(
        ['STM32N645', 'STM32N647', 'STM32N655', 'STM32N657'], 4448),
    # DS14217 Rev 5 and DS14216 Rev 5: 192 + 64 + 16
    **dict.fromkeys(['STM32U535', 'STM32U545'], 272),
    # DS13737 Rev 10 and DS13086 Rev 10: 192 + 64 + 512 + 16
    **dict.fromkeys(['STM32U575', 'STM32U585'], 784),
    # DS13633 Rev 3 and DS13543 Rev 3: 768 + 64 + 832 + 16 + 832
    **dict.fromkeys(
        ['STM32U595', 'STM32U599', 'STM32U5A5', 'STM32U5A9'], 2512),
    # DS14395 Rev 4 and DS14102 Rev 5: 768 + 64 + 832 + 16 + 832 + 512
    **dict.fromkeys(
        ['STM32U5F7', 'STM32U5F9', 'STM32U5G7', 'STM32U5G9'], 3024),
    # DS13259 Rev 7, DS13258 Rev 10 and DS14096 Rev 8: 12 + 32 + 4
    **dict.fromkeys(['STM32WB10', 'STM32WB15', 'STM32WB1M'], 48),
    # DS11929 Rev 18 table 2
    'STM32WB55': {'C': 128, 'E': 256, 'Y': 256, 'G': 256},
    # DS13252 Rev 8
    'STM32WB5M': 256,
    # DS14688 Rev 2: 16 + 48
    'STM32WBA50': 64,
    # RM0433 2.4 and RM0399 2.4: 864 + 128 (DTCM) + 64 (ITCM)
    **dict.fromkeys([
        'STM32H743', 'STM32H745', 'STM32H747', 'STM32H750', 'STM32H753',
        'STM32H755', 'STM32H757'], 1056),
    # RM0455 2.4: 1184 + 128 (DTCM) + 64 (ITCM)
    **dict.fromkeys(['STM32H7A3', 'STM32H7B0', 'STM32H7B3'], 1376),
    # RM0468 2.4: 128 + 192 (shared with ITCM) + 128 + 64 + 3 * 16
    **dict.fromkeys([
        'STM32H723', 'STM32H725', 'STM32H730', 'STM32H733', 'STM32H735'],
        560),
}
# Memories which are also a part of another one (pattern of device and name).
# SRAM2 of L47x and L48x is only at 0x10000000, others have it also behind
# SRAM1 (RM0351 2.4: L49x has 320 KB with it). CCM of G4 is also behind SRAM2
# (RM0440 2.4: 32, 112 or 128 KB with it), only G414 has it separated in the
# pack: 40 + 20 KB, the same as in its CMSIS header.
_RAM_ALIAS = re.compile(
    r'STM32G5\S+ CCM_SRAM1|STM32G4(?!14)\S+ CCMSRAM|STM32L4[^78]\S+ SRAM2')

# in some SVD files, but they belong to the core, or they are a memory
_NOT_PERIPHERALS = re.compile(r'NVIC|MPU|DCB|FDCAN\d*_RAM')
# column: names of peripherals, the first matching column is used. Tables have only
# columns which some MCU of the series has.
_KINDS = {
    'RCC': r'RCC',
    'PWR': r'PWRC?',
    'FLASH': r'FLASH(_CTRL)?',
    'GPIO': r'(LP)?GPIO[A-Z]|LPGPIO\d*',
    'EXTI': r'EXTI',
    'SYSCFG': r'(SYSCFG|SBS|AFIO|SYSTEM_CTRL).*',
    'DMA': r'(B|M|GP|LP|HP)?DMA\d*|DMAMUX\d*',
    'USART': r'(LP)?US?ART\d*',
    'SPI': r'SPI\d*',
    'I2C': r'(FMP)?I2C\d*',
    'TIM': r'TIM(ER)?\d*',
    'LPTIM': r'LPTIM\d*',
    'ADC': r'(C_)?(SD)?ADC.*',
    'DAC': r'DAC\d*',
    'RTC': r'RTC|TAMP|BKP',
    'WDG': r'[IW]WDG\d*',
    'CAN': r'(TT_)?(FD)?CAN(?!.*RAM).*',
    'USB': r'(USB|OTG).*',
    'ETH': r'ETH.*',
    'SDMMC': r'SDMMC\d*|SDIO',
    'CRC': r'CRC',
    'RNG': r'T?RNG',
    'DBGMCU': r'DBG(MCU)?',
    'COMP': r'COMP\d*',
    'OPAMP': r'OPAMP\d*',
    'VREFBUF': r'VREFBUF',
    'TSC': r'TSC',
    'CRS': r'CRS',
    'CEC': r'(HDMI_)?CEC',
    'I2SEXT': r'I2S\d*EXT',
    'SAI': r'SAI\d*',
    'SPDIFRX': r'SPDIF_?RX',
    'DFSDM': r'DFSDM\d*',
    'MDF': r'(MDF|ADF)\d*',
    'SWPMI': r'SWPMI\d*',
    'MDIOS': r'MDIOS',
    'I3C': r'(I2C\d*_)?I3C\d*',
    'UCPD': r'UCPD\d*',
    'FMC': r'FMC\d*|FSMC',
    'QUADSPI': r'QUADSPI',
    'OCTOSPI': r'OCTOSPI.*',
    'XSPI': r'XSPIM?\d*',
    'HSPI': r'HSPI\d*',
    'DLYB': r'DLYB.*|DELAY_BLOCK_.*',
    'HRTIM': r'HRTIM.*',
    'LCD': r'LCD',
    # LTCD is an error of SVD
    'LTDC': r'LTDC|LTCD',
    'DSI': r'DSI(HOST)?',
    'DMA2D': r'DMA2D',
    'GFX': r'GFX.*',
    'JPEG': r'JPEG',
    'VENC': r'VENC',
    'DCMI': r'DCMI(PP)?|CSI',
    'PSSI': r'PSSI',
    'CORDIC': r'CORDIC\d*',
    'FMAC': r'FMAC\d*',
    'HSP': r'HSP\d*',
    'CRYP': r'CRYP',
    'AES': r'S?AES\d*',
    'HASH': r'HASH',
    'PKA': r'PKA',
    'CCB': r'CCB',
    'OTFDEC': r'OTFDEC\d*',
    'MCE': r'MCE\d*',
    'HSEM': r'HSEM',
    'IPCC': r'IPCC',
    'CACHE': r'[ID]CACHE\d*|CACHEAXI|ART',
    'RAMCFG': r'RAMCFG',
    'RAMECC': r'RAMECC.*|ECC_DIAG.*',
    'AXI': r'AXI',
    'DTS': r'DTS',
    'GTZC': r'GTZC.*|TZSC|TZIC|RIFSC|RISAF\d*|IAC',
    'BSEC': r'BSEC',
    'HDP': r'HDP',
    'FIREWALL': r'FIREWALL',
    'RI': r'RI',
    'PLAY': r'PLAY\d*',
    'POSENC': r'POSENC\d*',
    'PTACONV': r'PTACONV',
}
# original can divide the others to more peripherals, or join them
_COUNTED = {
    'GPIO', 'DMA', 'USART', 'SPI', 'I2C', 'TIM', 'LPTIM', 'DAC', 'WDG', 'SAI',
    'DFSDM', 'I2SEXT'}
# the same header isn't enough for these ones: what differs is often only in the manual,
# or in reset values, and all TIM share one type in the header
_ONLY_BY_DEV_ID = {'RCC', 'PWR', 'FLASH', 'SYSCFG', 'ADC', 'TIM'}
_OTHER = 'other'

_NONE = '–'
_TODO = '·'
_PARTIAL = '◐'
_IMPORTED = '○'
_SAME = '☆'
_DONE = '✓'
_MEASURED = '★'
_UNKNOWN = '?'

_HEAD = """\
# Supported STM32 MCUs

Generated by `python3 -m tools.matrix ../svd-stm32/svd`, don't edit it.

| mark | meaning |
|---|---|
| `★` | described and measured on a real MCU |
| `✓` | described |
| `○` | imported automatically by `tools/importer.py`, nobody has reviewed it |
| `☆` | imported, but the same as measured on another MCU of the series, by DEV_ID or by CMSIS headers |
| `◐` | only some peripherals of this kind are described, or (`state`) only some peripherals or some sizes of FLASH |
| `·` | TODO |
| `–` | the MCU doesn't have it (by SVD files or CMSIS headers of ST) |
| `?` | not known |

- One row is a line of MCUs with all packages and sizes of FLASH. Some
  peripherals can be missing in smaller ones.
- Sizes of some lines are different MCUs. Marks are for the biggest one which is
  described by hand: codes B and C of STM32F303, code E of STM32L152, code C of
  STM32F030 (all its sizes are described). When there is none, for the biggest
  imported one.
- `☆` means the same block, address and reset values of all peripherals of the
  column, and one of: the MCU has the same DEV_ID and features, or its CMSIS
  header has the same registers and bits as the header of the measured one,
  except for what features explain. Headers say nothing about access and reset
  values, so {only_by_dev_id}
  need the same DEV_ID. Interrupts, DMA requests and names of triggers are not
  compared.
- Each table has only columns of peripherals which some MCU of the series has.
  One column can be for more similar ones: `AES` also SAES, `FMC` also FSMC,
  `DCMI` also DCMIPP and CSI, `MDF` also ADF, `CACHE` ICACHE, DCACHE, CACHEAXI
  and ART, `GTZC` everything of TrustZone. `other` are kinds of the remaining
  peripherals (mostly parts of a radio), described / all.
- `RAM` is the sum of all RAM in KB without the backup one. When it depends on
  the size of FLASH, it is listed by its codes. `10,16` are two versions of the
  same MCU, the second one is the newer one (`-A` or `-X` of L1). It is from
  pack descriptions of ST, or from manuals and datasheets where the packs are
  wrong. `*` is a doubtful size: another source has another one.
- `usage` is the number of GitHub repositories found by the name of the MCU
  ({date}), `rank` is its order. It is only a rough priority: it prefers MCUs
  on cheap boards and old ones, products are not there.
- Codes of FLASH size in KB: {flash}.
"""


@dataclasses.dataclass
class Line:
    """Line of MCUs: one row of the matrix"""
    name: str
    series: str
    cores: set = dataclasses.field(default_factory=set)
    flash: set = dataclasses.field(default_factory=set)
    svd: set = dataclasses.field(default_factory=set)


def split_device(name):
    """Tuple (line, code of FLASH size) of a device name"""
    match = _DEVICE.match(name)
    if not match:
        raise ValueError(f"unknown name of a device '{name}'")
    return match[1], match[3]


def kind_of(name):
    """Column of a peripheral"""
    name = re.sub(r'^SEC_|_S$|_NS$', '', name.upper())
    for kind, pattern in _KINDS.items():
        if re.fullmatch(pattern, name):
            return kind
    return _OTHER


def _series(name):
    if name.startswith('STM32WBA'):
        return 'STM32WBA'
    if name.startswith('STM32WB0'):
        return 'STM32WB0'
    if re.match(r'STM32L4[P-S]', name):
        return 'STM32L4+'
    return name[:7]


def read_lines(svd_dir):
    """Dict {name: Line} of all MCUs"""
    lines = {
        name: Line(name, _series(name), {core})
        for name, core in _NOT_ARCHIVED.items()}
    for path in glob.glob(os.path.join(svd_dir, '*', 'devices.json')):
        with open(path, encoding='utf-8') as json_file:
            devices = json.load(json_file)
        for device, cores in devices.items():
            name, flash = split_device(device)
            line = lines.setdefault(name, Line(name, _series(name)))
            line.flash.add(flash)
            for core, attributes in cores.items():
                line.cores.add(core.removeprefix('Cortex-'))
                line.svd.add(attributes['svd'])
    return lines


def read_peripherals(svd_dir):
    """Dict {SVD name: set of peripheral names}, secure aliases are joined"""
    result = {}
    paths = glob.glob(os.path.join(svd_dir, '**', '*.svd'), recursive=True)
    for path in paths:
        root = _svd.load(path).root
        result[os.path.splitext(os.path.basename(path))[0]] = {
            re.sub(r'^SEC_|_S$|_NS$', '', _svd.text(item, 'name').upper())
            for item in root.findall('peripherals/peripheral')}
    return result


def _measured(data, name):
    """Names of measured peripherals, `measured` is only in the chip table"""
    return {
        key for key, item in data.chip_table(name).items()
        if isinstance(item, dict) and 'measured' in item}


def _dev_id(chip):
    """DEV_ID by the reset value of DBGMCU, None when it isn't known"""
    dbgmcu = chip.peripherals.get('DBGMCU')
    for register in dbgmcu.registers if dbgmcu else ():
        if register.name in ('IDCODE', 'IDC'):
            return register.reset_value & 0xFFF or None
    return None


def _is_same(ours, measured):
    """The same block, address and reset values of registers which both have"""
    resets, others = (
        {element.name: (element.reset_value, element.reset_mask)
            for register in peripheral.registers
            for element in register.elements()}
        for peripheral in (ours, measured))
    return (
        ours.block.name == measured.block.name and ours.base == measured.base
        and all(
            resets[name] == others[name]
            for name in resets.keys() & others.keys()))


def _is_same_header(chip, reference, name, _cache={}):
    """CMSIS headers of both chips say the same about the peripheral"""
    if reference.name not in _cache:
        _cache[reference.name] = _importer.Reference(
            reference, _importer.find_mcu(reference.name))
    if chip.name not in _cache:
        _cache[chip.name] = _importer.find_mcu(chip.name)
    return _cache[reference.name].is_same_header(
        name, _cache[chip.name], chip.peripherals[name])


def same_as_measured(chip, references, is_same_header=_is_same_header):
    """Names of peripherals which are the same as measured ones

    The same block in our data isn't enough, tools/importer.py has chosen it by
    similarity. It must be the same silicon, or headers must agree.

    references: tuples (chip, names of its measured peripherals), only the ones
        of the same series are used
    """
    dev_id = _dev_id(chip)
    result = set()
    for reference, measured in references:
        if _series(reference.name) != _series(chip.name):
            continue
        is_same_mcu = dev_id is not None and _dev_id(reference) == dev_id
        for name in measured & chip.peripherals.keys():
            ours, theirs = chip.peripherals[name], reference.peripherals[name]
            if _is_same(ours, theirs) and (
                    is_same_mcu and set(ours.features) == set(theirs.features)
                    or kind_of(name) not in _ONLY_BY_DEV_ID
                    and is_same_header(chip, reference, name)):
                result.add(name)
    return result


def _by_kind(names):
    kinds = collections.defaultdict(set)
    for name in names:
        if not _NOT_PERIPHERALS.fullmatch(name):
            kinds[kind_of(name)].add(name)
    return kinds


def _base(name):
    return name.rstrip('0123456789')


def cells(original, chip=None, measured=(), same=()):
    """Dict {column: mark} of one MCU

    original: names of peripherals in its SVD files
    chip: our chip table, when it exists
    measured: names of its measured peripherals
    same: names of the ones measured on another MCU with the same DEV_ID, only
        for an imported chip
    """
    def mark(names):
        if names <= set(measured):
            return _MEASURED
        if chip.imported and names <= set(measured) | set(same):
            return _SAME
        return _IMPORTED if chip.imported else _DONE

    extra = [
        pattern for note in (chip.original if chip else ())
        for pattern in note.get('extra', [])]
    original = _by_kind(
        name for name in original
        if not any(fnmatch.fnmatchcase(name, item) for item in extra))
    ours = _by_kind(chip.peripherals if chip else ())
    result = {}
    for kind in _KINDS:
        if not ours[kind]:
            finished = chip and not chip.incomplete
            result[kind] = (
                _TODO if original[kind] and not finished else _NONE)
        elif (chip.incomplete and kind in _COUNTED
                and len(ours[kind]) < len(original[kind])):
            result[kind] = _PARTIAL
        else:
            result[kind] = mark(ours[kind])
    if not ours[_OTHER] and (
            not original[_OTHER] or chip and not chip.incomplete):
        result[_OTHER] = _NONE
    elif chip and not chip.incomplete:
        result[_OTHER] = mark(ours[_OTHER])
    else:
        bases = {_base(name) for name in original[_OTHER]}
        described = bases & {_base(name) for name in ours[_OTHER]}
        result[_OTHER] = f"{len(described)}/{len(bases)}"
    return result


def state_of(line, chips):
    """Mark of one line, by its SVD files and our chips

    One SVD file can be for more lines (STM32F0x2), so a chip belongs to the
    line which starts its name. The rest of the name is either the one of the
    SVD file (cores of a dual core MCU), or it is only for some sizes of FLASH
    (STM32F303xC, STM32L152xE) and then the line is done only when chips have
    all of them (STM32F030x6, x8 and xC). Sizes are in their devices.
    """
    chips = [chip for chip in chips if _is_of_line(chip, line)]
    if not chips:
        return _TODO
    chips = [chip for chip in chips if not chip.incomplete]
    if _is_covered(line, [chip for chip in chips if not chip.imported]):
        return _DONE
    return _IMPORTED if _is_covered(line, chips) else _PARTIAL


def _is_covered(line, chips):
    """True if the chips are all MCUs of the line"""
    done = {
        chip.svd for chip in chips if chip.name in (chip.svd, line.name)}
    for svd in line.svd - done:
        codes = _device.flash_codes(
            device for chip in chips if chip.svd == svd
            for device in chip.devices if _device.line(device) == line.name)
        if line.flash and line.flash <= codes:
            done.add(svd)
    return done == line.svd


def _is_of_line(chip, line):
    return chip.svd in line.svd and chip.name.startswith(line.name)


def ram_cell(line, ram):
    """Text with sizes of RAM of one line, ram is the content of ram.toml"""
    manual = _RAM_BY_MANUAL.get(line.name, {})
    if isinstance(manual, int):
        return str(manual)
    doubtful = ram['doubtful'].get(line.name, [])
    sizes = {
        code: f"{size}{'*' if code in doubtful else ''}"
        for code, size in ram['ram'].get(line.name, {}).items()}
    sizes |= {code: str(size) for code, size in manual.items()}
    for code in line.flash:
        sizes.setdefault(code, _UNKNOWN)
    if len(set(sizes.values())) <= 1:
        return next(iter(sizes.values()), _UNKNOWN)
    codes = collections.defaultdict(list)
    for code in sorted(sizes, key=_FLASH.__getitem__):
        codes[sizes[code]].append(code)
    return ' '.join(f"{'/'.join(item)}={size}" for size, item in codes.items())


def _row(line, peripherals, data, chips, references, usage, rank, ram):
    described = {
        name: chip for name, chip in chips.items() if _is_of_line(chip, line)}
    state = state_of(line, described.values())
    if not line.svd:
        # the ones without SVD are in `peripherals` by the name of the line
        marks = (
            cells(peripherals[line.name]) if line.name in peripherals
            else dict.fromkeys([*_KINDS, _OTHER], _UNKNOWN))
    else:
        # cores of a dual core MCU have the same peripherals of the vendor, of
        # sizes of FLASH it is the biggest one
        name = min(
            described, default=None,
            key=lambda item: (
                described[item].imported, -len(described[item].peripherals),
                item))
        chip = described.get(name)
        marks = cells(
            set().union(*(peripherals[svd] for svd in line.svd)), chip,
            _measured(data, name) if chip else (),
            same_as_measured(chip, references)
            if chip and chip.imported else ())
    flash = ' '.join(
        f'{code}={_FLASH_EXCEPTIONS[line.name, code]}'
        if (line.name, code) in _FLASH_EXCEPTIONS else code
        for code in sorted(line.flash, key=_FLASH.__getitem__))
    return [
        line.name, '+'.join(sorted(line.cores)), flash or _UNKNOWN,
        ram_cell(line, ram), state, *marks.values(),
        str(usage.get(line.name, _UNKNOWN)), str(rank.get(line.name, _UNKNOWN))]


def _table(header, rows):
    yield f"| {' | '.join(header)} |"
    yield '|---' * len(header) + '|'
    for row in rows:
        yield f"| {' | '.join(row)} |"


def ranks(usage):
    """Dict {name: rank}, the same usage has the same rank"""
    ordered = sorted(usage.values(), reverse=True)
    return {name: ordered.index(count) + 1 for name, count in usage.items()}


def matrix(lines, peripherals, data, usage, date, ram, top=30):
    """Text of the whole document"""
    rank = ranks(usage)
    for name, line in lines.items():
        if not line.svd:
            line.flash.update(
                ram['ram'].get(name, {}), _FLASH_NOT_IN_PACKS.get(name, ''))
    chips = {name: data.chip(name) for name in data.chip_names()}
    references = [
        (chip, _measured(data, name)) for name, chip in chips.items()
        if not chip.imported]
    rows = {
        name: _row(
            line, peripherals, data, chips, references, usage, rank, ram)
        for name, line in sorted(lines.items())}
    states = collections.Counter(row[4] for row in rows.values())
    flash = ', '.join(f'`{code}` {size}' for code, size in _FLASH.items())
    result = [
        _HEAD.format(
            date=date, flash=flash,
            only_by_dev_id=', '.join(sorted(_ONLY_BY_DEV_ID))),
        f"{len(rows)} lines of MCUs: {states[_DONE]} done,"
        f" {states[_IMPORTED]} imported, {states[_PARTIAL]} in progress,"
        f" {states[_TODO]} TODO.", '',
        "## Priority", '',
        f"The {top} most used ones which are not done:", '']
    waiting = sorted(
        (name for name, row in rows.items() if row[4] != _DONE),
        key=lambda name: (-usage.get(name, -1), name))
    result += _table(
        ['rank', 'MCU', 'core', 'state', 'usage'],
        ([rows[name][-1], name, rows[name][1], rows[name][4],
            rows[name][-2]] for name in waiting[:top]))
    header = [
        'MCU', 'core', 'FLASH size', 'RAM', 'state', *_KINDS, _OTHER, 'usage',
        'rank']
    for series in sorted({line.series for line in lines.values()}):
        # without columns of peripherals which nobody in the series has
        columns = [
            column for column in zip(header, *(
                row for name, row in rows.items()
                if lines[name].series == series))
            if set(column[1:]) != {_NONE}]
        titles, *table = zip(*columns)
        result += ['', f"## {series}", '']
        result += _table(titles, table)
    return '\n'.join(result) + '\n'


def download_usage(names, chunk=40):
    """Dict {name: number of GitHub repositories which mention it}"""
    names = sorted(names)
    usage = {}
    for start in range(0, len(names), chunk):
        query = ' '.join(
            f'{name}: search(query: "{name.lower()} {_SEARCH_IN}",'
            ' type: REPOSITORY) { repositoryCount }'
            for name in names[start:start + chunk])
        output = subprocess.run(
            ['gh', 'api', 'graphql', '-f', f'query={{ {query} }}'],
            check=True, capture_output=True, text=True).stdout
        usage |= {
            name: item['repositoryCount']
            for name, item in json.loads(output)['data'].items()}
    return usage


def _save_usage(path, usage):
    lines = [
        "# Number of GitHub repositories found by the name of the MCU,",
        "# generated by: python3 -m tools.matrix SVD_DIR --update-usage",
        f"date = {datetime.date.today()}", '', '[repositories]']
    lines += [f'{name} = {count}' for name, count in sorted(usage.items())]
    with open(path, 'w', encoding='utf-8') as toml_file:
        toml_file.write('\n'.join(lines) + '\n')


def total_size(regions):
    """Size of all regions (address, size) in KB, overlaps only once"""
    total = end = 0
    for start, size in sorted(regions):
        total += max(0, start + size - max(start, end))
        end = max(end, start + size)
    return round(total / 1024)


def pack_ram(pdsc):
    """Dict {device: KB of RAM} from a pack description

    Memories are inherited from family through subfamily and device to variant.
    Secure aliases are left out.
    """
    regions = {}

    def walk(element, memories, device):
        memories = memories + element.findall('memory')
        if element.tag == 'device':
            device = element.get('Dname').upper()
        if device:
            regions.setdefault(device, set()).update(
                (int(memory.get('start'), 0), int(memory.get('size'), 0))
                for memory in memories
                if 'w' in memory.get('access')
                and 's' not in memory.get('access')
                and not _RAM_ALIAS.fullmatch(
                    f"{device} {memory.get('name')}"))
        for child in element:
            if child.tag in ('subFamily', 'device', 'variant'):
                walk(child, memories, device)

    for family in pdsc.iter('family'):
        walk(family, [], None)
    return {name: total_size(item) for name, item in regions.items() if item}


def stm32_data_ram(chips_dir):
    """Dict {device: KB of RAM} from stm32-data-generated, for comparison"""
    result = {}
    for path in glob.glob(os.path.join(chips_dir, '*.json')):
        with open(path, encoding='utf-8') as json_file:
            chip = json.load(json_file)
        memories = {
            item['name']: (item['address'], item['size'])
            for memory in chip['memory'] for item in memory
            if item['kind'] == 'ram'
            and not re.search(r'BKPSRAM|_BANK_', item['name'])}
        result[chip['name']] = total_size(
            item for name, item in memories.items()
            # the same memory at another address
            if not name.endswith('_ICODE')
            or not {name.removesuffix('_ICODE'),
                name.replace('_ICODE', '_DCODE')} & memories.keys())
    return result


def _by_line(devices, names):
    """Dict {line: {code of FLASH size: set of KB of RAM}}"""
    result = collections.defaultdict(lambda: collections.defaultdict(set))
    for device, size in devices.items():
        if _DEVICE.match(device):
            name, flash = split_device(device)
            if name in names:
                result[name][flash].add(size)
    return result


def compare_ram(devices, others, names):
    """Content of ram.toml: sizes of RAM and which of them are doubtful"""
    other = _by_line(others, names)
    ram = {}
    doubtful = {}
    for name, sizes in sorted(_by_line(devices, names).items()):
        codes = sorted(sizes, key=_FLASH.__getitem__)
        ram[name] = {code: max(sizes[code]) for code in codes}
        wrong = [
            code for code in codes
            if len(sizes[code]) > 1
            or other[name][code] and other[name][code] != sizes[code]]
        if wrong:
            doubtful[name] = wrong
    return {'ram': ram, 'doubtful': doubtful}


def _download_pdsc(pack):
    return ET.fromstring(subprocess.run(
        ['curl', '-fsSL', '--max-time', '60', f'{_PACK_SERVER}{pack}.pdsc'],
        check=True, capture_output=True).stdout)


def _save_ram(path, svd_dir, chips_dir, names):
    with open(
            os.path.join(svd_dir, '..', 'sources.json'),
            encoding='utf-8') as json_file:
        packs = [item['pack'] for item in json.load(json_file).values()]
    packs = sorted(packs + _MORE_PACKS)
    with concurrent.futures.ThreadPoolExecutor(4) as executor:
        descriptions = list(executor.map(_download_pdsc, packs))
    devices = {}
    for pdsc in descriptions:
        devices |= pack_ram(pdsc)
    others = stm32_data_ram(chips_dir)
    if not others:
        raise ValueError(f"no chips in {chips_dir}")
    ram = compare_ram(devices, others, names)
    lines = [
        "# KB of RAM by code of FLASH size, from pack descriptions of ST,",
        "# doubtful are the ones which stm32-data has different. Generated by:",
        "# python3 -m tools.matrix SVD_DIR --update-ram STM32_DATA_CHIPS_DIR",
        f"date = {datetime.date.today()}", '', '[packs]']
    lines += [
        f"\"{pack}\" = \"{pdsc.find('releases/release').get('version')}\""
        for pack, pdsc in zip(packs, descriptions)]
    lines += ['', '[ram]']
    lines += [
        f"{name} = {{ {', '.join(f'{k} = {v}' for k, v in item.items())} }}"
        for name, item in ram['ram'].items()]
    lines += ['', '[doubtful]']
    lines += [
        f'{name} = {json.dumps(codes)}'
        for name, codes in ram['doubtful'].items()]
    with open(path, 'w', encoding='utf-8') as toml_file:
        toml_file.write('\n'.join(lines) + '\n')


def header_peripherals(text):
    """Set of names of peripherals in the text of a CMSIS header

    Parts of peripherals (channels, banks) which the header has as separate
    ones are joined, code in ROM (`RSSLIB_PFUNC`) is left out.
    """
    names = set()
    for name in re.findall(
            r'^\s*#define\s+(\w+)\s+\(+\s*\w+TypeDef\s*\*\s*\)', text, re.M):
        name = re.sub(r'_N?S$', '', name.upper())
        name = re.sub(
            r'_(CHANNEL|STREAM|REQUESTGEN|CSELR|FILTER|BLOCK|LAYER|BANK'
            r'|DIGEST|SRAM|BKPRAM|REGION).*', '', name)
        name = re.sub(r'^(COMP|OPAMP)\d+_COMMON$', r'\1', name)
        if not name.endswith('_PFUNC'):
            names.add(name)
    return names


def _download_header(name):
    header = _SHARED_HEADERS.get(name, name).lower()
    return subprocess.run(
        ['curl', '-fsSL', '--max-time', '60',
            f'{_HEADER_SERVER}cmsis-device-{header[5:7]}/HEAD/Include/'
            f'{header}xx.h'],
        check=True, capture_output=True).stdout.decode(errors='replace')


def _save_peripherals(path):
    names = sorted(_NOT_ARCHIVED)
    with concurrent.futures.ThreadPoolExecutor(4) as executor:
        texts = list(executor.map(_download_header, names))
    lines = [
        "# Peripherals of MCUs without SVD file in the archive, from CMSIS",
        "# headers of ST. Generated by:",
        "# python3 -m tools.matrix SVD_DIR --update-peripherals",
        f"date = {datetime.date.today()}", '', '[peripherals]']
    for name, text in zip(names, texts):
        found = header_peripherals(text) - _NOT_IN_LINE.get(name, set())
        if not found:
            raise ValueError(f"{name}: no peripherals in the header")
        lines += [
            f'{name} = [',
            *textwrap.wrap(
                ', '.join(f'"{item}"' for item in sorted(found)), 79,
                initial_indent='    ', subsequent_indent='    '),
            ']']
    with open(path, 'w', encoding='utf-8') as toml_file:
        toml_file.write('\n'.join(lines) + '\n')


def main():
    """Entry point"""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument('svd_dir', help="directory svd of svd-stm32")
    parser.add_argument('-o', '--output', default=_OUTPUT)
    parser.add_argument('--usage', default=_USAGE)
    parser.add_argument('--ram', default=_RAM)
    parser.add_argument('--update-usage', action='store_true')
    parser.add_argument(
        '--update-ram', metavar='CHIPS_DIR',
        help="directory data/chips of stm32-data-generated")
    parser.add_argument('--peripherals', default=_PERIPHERALS)
    parser.add_argument('--update-peripherals', action='store_true')
    args = parser.parse_args()
    lines = read_lines(args.svd_dir)
    if not any(line.svd for line in lines.values()):
        parser.error(f"no devices.json in {args.svd_dir}")
    if args.update_usage:
        _save_usage(args.usage, download_usage(lines))
    if args.update_ram:
        _save_ram(args.ram, args.svd_dir, args.update_ram, lines)
    if args.update_peripherals:
        _save_peripherals(args.peripherals)
    with open(args.usage, 'rb') as toml_file:
        usage = tomllib.load(toml_file)
    with open(args.ram, 'rb') as toml_file:
        ram = tomllib.load(toml_file)
    with open(args.peripherals, 'rb') as toml_file:
        peripherals = tomllib.load(toml_file)['peripherals']
    text = matrix(
        lines, peripherals | read_peripherals(args.svd_dir), _reader.Data(),
        usage['repositories'], usage['date'], ram)
    with open(args.output, 'w', encoding='utf-8') as output:
        output.write(text)


if __name__ == '__main__':
    main()
