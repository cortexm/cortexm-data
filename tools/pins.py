"""Tables of pins and their functions from STM32_open_pin_data

CubeMX has one table of alternate functions for each silicon and a list of signals
of pins for each package. We have one table of pins for each silicon, in
io_data/data/stm32/pins, and chips say what they don't have. Names of signals are
changed to the ones of our peripherals and of manuals.

Usage:
    python3 -m tools.pins                   write tables of all described chips
    python3 -m tools.pins --chip STM32F407  print [pins] of a chip, for chips
                                            described by hand
    python3 -m tools.pins --datasheet ../_doc/stm32/DS8626_F407.pdf STM32F407
                                            compare a chip with its datasheet

Only tables with `imported = true` are written again. New series needs its chips
first, then tables, and then the import of chips once more, to refer to them.

Datasheets are read by `pdftotext -bbox` (poppler), functions belong to the nearest
pin and column.
"""

import argparse
import collections
import fnmatch
import functools
import html
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

from io_data import pin as _pin
from io_data import reader as _reader

_XMLNS = '{http://dummy.com}'
_DIRECTORY = _reader.DATA_DIR / 'stm32' / 'pins'
_LICENSE = """\
# SPDX-License-Identifier: BSD-3-Clause AND MIT
#
# Derived from GPIO-{version}_Modes.xml and packages in STM32_open_pin_data of
# STMicroelectronics (BSD-3-Clause), changed: names are the ones of our peripherals,
# analog functions don't have any number.
#
# {compared}
#
# Written by tools/pins.py. Who fixes something here must remove imported, then it
# isn't written again.

imported = true

"""
# datasheets with which tables were compared by --datasheet, all differences are
# explained in this file or they are only other names
_COMPARED = {
    'f031': 'DocID025743 and DS9773', 'f051': 'DocID022265 and DS9773',
    'f052': 'DS9826', 'f091': 'DS9773 (only F030xC)',
    'f302': 'DS9895 and DS9896', 'f303': 'DS9118 and DS9911',
    'f303e': 'DocID026900', 'f417': 'DS8626', 'f469': 'DS11118 and DS11189',
    'h747': 'DS12110', 'l152x8': 'DocID17659 and DocID024295',
    'l15xxa': 'DocID024330 and DocID025966', 'l162xd': 'DS8576 and DS8669',
    'l162xe': 'DS10002, DocID027267 and DocID027268', 'l47x': 'DS10198'}

_VERSION = re.compile(r'STM32(\w+?)_gpio_v\d+_\d+')
_PIN_NAME = re.compile(r'P[A-K]\d+(?=OSC|\W|$)')
_NUMBER = re.compile(r'GPIO_AF(\d+)')
# the pin itself, and other names of functions which are at the same pin, too
_SKIPPED = re.compile(
    r'GPIO|\w*EXTI\d+|(LP)?US?ART\d+_DE|FS?MC_(DA\d+|ALE|CLE)|TIM\d+_IC\d')

# names of CubeMX without 'SYS_' and 'DEBUG_', the ones of peripherals are by rules
_NAMES = {
    'JTMS-SWDIO': ('JTMS', 'SWDIO'),
    'JTCK-SWCLK': ('JTCK', 'SWCLK'),
    'JTDO-SWO': ('JTDO', 'TRACESWO'),
    'JTDO-TRACESWO': ('JTDO', 'TRACESWO'),
    'JTRST': ('NJTRST',),
    'TRACECK': ('TRACECLK',),
    'V_REF_OUT': ('VREF_OUT',),
    'PVD_IN': ('PWR_PVD_IN',),
    # one pin, RTC selects what is there
    'RTC_OUT_ALARM': ('RTC_OUT',),
    'RTC_OUT_CALIB': ('RTC_OUT',),
    # full names as in manuals, some signals are in both interfaces
    **{f'ETH_{name}': (f'ETH_MII_{name}',) for name in (
        'COL', 'CRS', 'RX_CLK', 'RX_DV', 'RX_ER', 'RXD2', 'RXD3', 'TX_CLK',
        'TXD2', 'TXD3')},
    **{f'ETH_{name}': (f'ETH_MII_{name}', f'ETH_RMII_{name}') for name in (
        'RXD0', 'RXD1', 'TX_EN', 'TXD0', 'TXD1')},
    'ETH_REF_CLK': ('ETH_RMII_REF_CLK',),
    'ETH_CRS_DV': ('ETH_RMII_CRS_DV',)}
# names in manuals which only some silicons have
_NAMES_BY_MANUAL = {
    # both comparators are one input (DS12110 table 10), names of states of the core
    # and domains are by RM0433 table 47
    'h747': {
        **{f'TIM{timer}_{name}_COMP{number}': f'TIM{timer}_{name}_COMP12'
           for timer in (1, 8) for name in ('BKIN', 'BKIN2')
           for number in (1, 2)},
        'PWR_CSTOP': 'PWR_CDSLEEP', 'PWR_NDSTOP2': 'PWR_D2PWREN'},
    # only one bank of NAND (RM0351 16.7, RM0390 11.7)
    'l47x': {'FMC_NCE3': 'FMC_NCE', 'FMC_INT3': 'FMC_INT'},
    'f446': {'FMC_NCE3': 'FMC_NCE', 'FMC_INT3': 'FMC_INT'}}

# functions without any number, although CubeMX has 0 or 14 (L1) for some of them
_ANALOG = re.compile(
    r'(SD)?ADC\d*_\w+|COMP\d_IN[PM]\w*|DAC\d?_OUT\d|OPAMP\d_V\w+'
    r'|RCC_(OSC\w+|CK_IN|LSCO)|PWR_(WKUP\d?|PVD_IN)|RTC_(TAMP\d|TS|AF\d)'
    r'|VREF_OUT|\w+_VBUS')
# functions which have a number only in some silicons, or only at some pins
_SOMETIMES_ANALOG = re.compile(r'USB_D[PM]|SWPMI1_IO|RTC_OUT')
_ANALOG_IN_SERIES = {
    # touch sensing is only by analog switches of RI
    'l1': re.compile(r'TS_G\d+_IO\d|RTC_(REFIN|OUT)'),
    # AF0 of PB15 is SPI_MOSI
    'f0': re.compile(r'RTC_(REFIN|OUT)')}

# pins without EVENTOUT, by the table of pins or by the series
_WITHOUT_EVENTOUT = {
    # DS8626 table 9
    'f417': ('PC13', 'PC14', 'PC15', 'PI8'),
    # DS10002, DS8576 and DS8669 tables of alternate functions
    'l1': ('PH0', 'PH1', 'PH2')}

# numbers which CubeMX doesn't have
_FUNCTIONS_BY_MANUAL = {
    # ports without AFRL and AFRH have only AF0: DS9773 table 16, DocID022265
    # table 13
    'f031': {
        ('PF6', 'I2C1_SCL'): 0, ('PF7', 'I2C1_SDA'): 0, ('PA13', 'SWDIO'): 0},
    'f051': {
        ('PF6', 'I2C2_SCL'): 0, ('PF7', 'I2C2_SDA'): 0, ('PA13', 'SWDIO'): 0,
        ('PC5', 'TSC_G3_IO1'): 0},
    # GPIO_AF5_I2C1 in the HAL driver
    'f042': {('PB13', 'I2C1_SCL'): 5, ('PB14', 'I2C1_SDA'): 5},
    # DS12110 table 10, D2PWREN is there with another name in CubeMX
    'h747': {
        ('PB4', 'NJTRST'): 0, ('PC2', 'PWR_CDSLEEP'): 0,
        ('PC3', 'PWR_CSLEEP'): 0, ('PA4', 'PWR_D1PWREN'): 0,
        ('PA5', 'PWR_D2PWREN'): 0},
    # DS10002 table 9
    'l162xe': {('PF6', 'TIM5_ETR'): 2}}


def _version(mcu):
    """Version of GPIO in CubeMX, the last one when packages differ

    Packages of one MCU can have two of them (L151xC), but with the same numbers.
    """
    return max(
        item.get('Version') for tree in mcu.pin_trees
        for item in tree.iter(f'{_XMLNS}IP') if item.get('Name') == 'GPIO')


def table_name(mcu):
    """Name of the table of pins which the MCU uses"""
    return _VERSION.fullmatch(_version(mcu))[1].lower()


@functools.cache
def _numbers(directory, version):
    """Dict {(pin, signal of CubeMX): number}"""
    result = {}
    root = ET.parse(directory / 'IP' / f'GPIO-{version}_Modes.xml').getroot()
    for pin in root.iter(f'{_XMLNS}GPIO_Pin'):
        name = _PIN_NAME.match(pin.get('Name'))
        for signal in pin.iter(f'{_XMLNS}PinSignal'):
            for item in signal.iter(f'{_XMLNS}SpecificParameter'):
                if item.get('Name') != 'GPIO_AF' or not name:
                    continue
                for value in item.iter(f'{_XMLNS}PossibleValue'):
                    result[name[0], signal.get('Name')] = int(
                        _NUMBER.match(value.text)[1])
    return result


def _names(signal, table, peripherals):
    """Our names of a signal of CubeMX, most of them have only one"""
    name = re.sub(r'^(SYS|DEBUG)_', '', signal)
    if name in _NAMES:
        return _NAMES[name]
    name = re.sub(r'^(WKUP\d*)$', r'PWR_\1', name)
    name = re.sub(r'^RCC_MCO_(\d)$', r'RCC_MCO\1', name)
    name = name.replace('_ext_', 'EXT_').upper()
    # SPDIFRX_IN1 to IN4 in RM0390 and RM0433, inputs from 0 in CubeMX
    match = re.fullmatch(r'SPDIFRX1?_IN(\d)', name)
    if match:
        name = f'SPDIFRX_IN{int(match[1]) + 1}'
    for theirs, ours in (
            ('DSIHOST', 'DSI'), ('USB_OTG_HS', 'USB1_OTG_HS'),
            ('USB_OTG_HS', 'OTG_HS'), ('USB_OTG_FS', 'USB2_OTG_FS'),
            ('USB_OTG_FS', 'OTG_FS'), ('ADC', 'ADC1'), ('DAC', 'DAC1'),
            ('DAC1', 'DAC'), ('HRTIM', 'HRTIM1')):
        if (name.startswith(f'{theirs}_') and theirs not in peripherals
                and ours in peripherals):
            name = ours + name.removeprefix(theirs)
            break
    return (_NAMES_BY_MANUAL.get(table, {}).get(name, name),)


def _number(function, number, series):
    """Number of the function, None when it doesn't have any"""
    analog = _ANALOG_IN_SERIES.get(series)
    if _ANALOG.fullmatch(function) or analog and analog.fullmatch(function):
        return None
    return number


def functions(mcu, peripherals):
    """Dict {pin: {function: number or None}} of all packages of one MCU

    Peripherals are the ones of our chip. Pin with one function at more numbers is
    an error, no MCU has it.
    """
    table = table_name(mcu)
    result = {}
    for tree in mcu.pin_trees:
        version = next(
            item.get('Version') for item in tree.iter(f'{_XMLNS}IP')
            if item.get('Name') == 'GPIO')
        numbers = _numbers(mcu.pin_directory, version)
        for item in tree.iter(f'{_XMLNS}Pin'):
            match = _PIN_NAME.match(item.get('Name'))
            if not match:
                continue
            pin = result.setdefault(match[0], {})
            # it isn't in lists of packages
            signals = {'EVENTOUT'} if (match[0], 'EVENTOUT') in numbers else set()
            signals.update(
                signal.get('Name') for signal in item.iter(f'{_XMLNS}Signal'))
            for signal in sorted(signals):
                if _SKIPPED.fullmatch(signal):
                    continue
                for name in _names(signal, table, peripherals):
                    number = _number(
                        name, numbers.get((match[0], signal)), mcu.series)
                    if pin.setdefault(name, number) != number:
                        # RTC_OUT has it only at some pins
                        if None not in (pin[name], number):
                            raise ValueError(
                                f"{mcu.name}: {match[0]} has {name} twice")
                        pin[name] = max(
                            pin[name], number, key=lambda item: item is None)
    if not any('EVENTOUT' in pin for pin in result.values()):
        # CubeMX doesn't have it in some series, it is AF15 in all their manuals
        # (RM0038, RM0090, RM0368, RM0383, RM0386, RM0390, RM0433)
        without = _WITHOUT_EVENTOUT.get(table, _WITHOUT_EVENTOUT.get(mcu.series, ()))
        for name, pin in result.items():
            if name not in without:
                pin['EVENTOUT'] = 15
    for (name, function), number in _FUNCTIONS_BY_MANUAL.get(
            table, {}).items():
        if name in result:
            result[name][function] = number
    for name, pin in result.items():
        for function in pin:
            channel = f"{function.removesuffix('_ETR')}_CH1"
            if (pin[function] is None and function.endswith('_ETR')
                    and channel in pin):
                # TIM2_CH1_ETR in datasheets of L1
                pin[function] = pin[channel]
        if name == 'PC13' and 'RTC_OUT' in pin:
            # RTC takes this pin without GPIO
            pin['RTC_OUT'] = None
    return result


def problems(table):
    """Functions which should have a number, but no source has it"""
    return [
        f'{pin}.{function}' for pin, items in table.items()
        for function, number in items.items()
        if number is None and not _ANALOG.fullmatch(function)
        and not _SOMETIMES_ANALOG.fullmatch(function)
        and not any(
            pattern.fullmatch(function)
            for pattern in _ANALOG_IN_SERIES.values())]


def merged(tables):
    """One table of more MCUs with the same silicon"""
    result = {}
    for table in tables:
        for pin, items in table.items():
            for function, number in items.items():
                if result.setdefault(pin, {}).setdefault(
                        function, number) != number:
                    raise ValueError(f"{pin} has {function} at two numbers")
            result.setdefault(pin, {})
    return result


def _ports(pins):
    """Patterns of missing pins: PD0, PD1 and PD3 are PD[013]"""
    ports = collections.defaultdict(lambda: ([], []))
    for pin in sorted(pins, key=_pin_key):
        number = pin[2:]
        ports[pin[:2]][len(number) - 1].append(number[-1])
    result = []
    for port, (ones, tens) in ports.items():
        for start, digits in ((port, ones), (f'{port}1', tens)):
            if len(digits) == 1:
                result.append(start + digits[0])
            elif digits:
                is_range = len(digits) > 2 and int(digits[-1]) - int(
                    digits[0]) == len(digits) - 1
                result.append(
                    f'{start}[{digits[0]}-{digits[-1]}]' if is_range
                    else f"{start}[{''.join(digits)}]")
    return result


def missing(table, ours, peripherals):
    """Patterns of what the table has and the MCU doesn't have

    Functions of peripherals which the MCU doesn't have are missing without them.
    Whole port, whole peripheral, function at all pins, or only at one of them.
    """
    absent = {pin for pin in table if pin not in ours}
    result = []
    for port in sorted({pin[:2] for pin in absent}):
        if f'GPIO{port[1]}' not in peripherals:
            continue
        pins = {pin for pin in table if pin[:2] == port}
        result += [f'{port}*'] if pins <= absent else _ports(pins & absent)
    has, left = set(), collections.defaultdict(list)
    for pin, items in table.items():
        for function in items:
            if pin in absent or _pin.owner(function, peripherals) is None:
                continue
            if function in ours[pin]:
                has.add(function)
            else:
                left[function].append(pin)
    used = {function.split('_')[0] for function in has}
    for function, pins in sorted(left.items()):
        group = function.split('_')[0]
        if function in has:
            result += [f'{pin}.{function}' for pin in sorted(pins, key=_pin_key)]
        elif group in used or '_' not in function:
            result.append(function)
        elif f'{group}_*' not in result:
            result.append(f'{group}_*')
    return result


def chip_pins(mcu, peripherals):
    """Table [pins] of a chip, None when its silicon doesn't have a table yet

    Peripherals are a dict {name: Peripheral}. Functions which the shared table
    doesn't have are an error, it must be written again (or changed by hand).
    """
    name = table_name(mcu)
    data = _reader.Data()
    if ('stm32', name) not in data.pin_table_names():
        return None
    table = data.pin_table('stm32', name)
    ours = functions(mcu, peripherals)
    for pin, items in ours.items():
        for function, number in items.items():
            if _pin.owner(function, peripherals) is None:
                continue
            if table.get(pin, {}).get(function, number) != number or (
                    function not in table.get(pin, {})):
                raise ValueError(
                    f"{mcu.name}: {pin}.{function} isn't in the table {name}")
    result = {'table': name}
    patterns = missing(table, ours, peripherals)
    if patterns:
        result['missing'] = patterns
    return result


def _pin_key(pin):
    return pin[:2], int(pin[2:])


def table_text(version, table, compared=None):
    """Table of pins in TOML, functions are sorted by their numbers

    Compared are datasheets with which the table was compared.
    """
    lines = []
    port = 'PA'
    for pin in sorted(table, key=_pin_key):
        if pin[:2] != port:
            lines.append('')
            port = pin[:2]
        items = ', '.join(
            f"{function} = {'true' if number is None else number}"
            for function, number in sorted(
                table[pin].items(),
                key=lambda item: (item[1] is None, item[1] or 0, item[0])))
        lines.append(f"{pin} = {{ {items} }}" if items else f'{pin} = {{}}')
    return _LICENSE.format(
        version=version,
        compared=f"Numbers were compared with {compared}." if compared
        else "It wasn't compared with any datasheet.") + '\n'.join(lines) + '\n'


def _write_tables():
    """Write all tables which nobody has changed, return lines of the report"""
    # the importer needs this module, too
    from tools import importer
    data = _reader.Data()
    groups = collections.defaultdict(list)
    for name in data.chip_names():
        mcu = importer.find_mcu(name)
        groups[table_name(mcu)].append(
            (mcu, data.chip(name, pins=False).peripherals))
    report = []
    known = {name for _, name in data.pin_table_names()}
    _DIRECTORY.mkdir(exist_ok=True)
    for name, chips in sorted(groups.items()):
        table = merged(functions(*chip) for chip in chips)
        # what no chip has is an unknown name, or a chip doesn't have what it should
        report += [
            f"{name}: {pin}.{function} has no peripheral"
            for pin, items in table.items() for function in items
            if all(
                _pin.owner(function, peripherals) is None
                for _, peripherals in chips)]
        report += [
            f"{name}: {item} has no number" for item in problems(table)]
        path = _DIRECTORY / f'{name}.toml'
        if name in known and not data.is_pin_table_imported('stm32', name):
            if data.pin_table('stm32', name) != table:
                report.append(f"{name}: reviewed, not written, it is different")
            continue
        path.write_text(table_text(
            _version(chips[0][0]), table, _COMPARED.get(name)))
        report.append(
            f"{name}: {len(table)} pins, {sum(map(len, table.values()))}"
            " functions")
    return report


# datasheets

_WORD = re.compile(
    r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">'
    r'(.*?)</word>')
_COLUMN = re.compile(r'AF(?:IO)?(\d+)')
_ROW = re.compile(r'(P[A-K]\d{1,2})(?:$|[-/(].*)')
# other names in datasheets: ours, theirs
_DATASHEET_NAMES = (
    (r'^USB[12]_OTG_', 'OTG_'), (r'^HRTIM1_', 'HRTIM_'), (r'^LTDC_', 'LCD_'),
    (r'^RCC_', ''), (r'^PWR_', ''), (r'^PWR_CD?', 'C1D'), (r'^PWR_C', 'C1'),
    (r'^SDMMC1_', 'SDMMC_'), (r'^SWPMI1_', 'SWPMI_'), (r'^DFSDM1_', 'DFSDM_'),
    (r'^SPDIFRX_', 'SPDIFRX1_'), (r'^SPDIFRX_IN', 'SPDIF_RX'),
    (r'^TRACECLK$', 'TRACECK'), (r'^LCD_SEG', 'SEG'), (r'^LCD_COM', 'COM'),
    (r'^(TIM\d+)_ETR$', r'\1_CH1_ETR'), (r'^I2S(\d)EXT_SD$', r'I2S\1EXT'),
    (r'^USART', 'UART'), (r'^TIMX_', 'TIMX'), (r'^FSMC_NL$', 'NADV'),
    (r'^FSMC_', ''))


def _columns(words):
    """Columns AF0 to AF15 of a page: (list of (x, number), y)"""
    rows = collections.defaultdict(list)
    for word in words:
        match = _COLUMN.fullmatch(word[4])
        if match:
            rows[round(word[1] / 6)].append((word, int(match[1])))
    if not rows:
        return [], 0
    top = max(rows.values(), key=len)[0][0][1]
    # some numbers can be a bit lower than others, title of the table has AF0, too
    near = sorted(
        (item for row in rows.values() for item in row
         if abs(item[0][1] - top) < 24),
        key=lambda item: -abs(item[0][1] - top))
    return sorted(
        {number: (word[0] + word[2]) / 2 for word, number in near}.items(),
        key=lambda item: item[1]), top


def _page(words, cells):
    """Add functions of one page to dict {(pin, number): list of words}"""
    columns, top = _columns(words)
    if len(columns) < 2:
        return
    pins = [
        ((word[1] + word[3]) / 2, (word[0] + word[2]) / 2, match[1])
        for word in words for match in [_ROW.fullmatch(word[4])]
        if match and word[0] < columns[0][1] and word[1] > top]
    if len(pins) < 2:
        return
    # the column with names of pins, others can be in notes
    middle = 12 * collections.Counter(
        round(x / 12) for _, x, _ in pins).most_common(1)[0][0]
    pins = sorted((y, name) for y, x, name in pins if abs(x - middle) < 18)
    if not pins:
        return
    gap = min(
        second[1] - first[1] for first, second in zip(columns, columns[1:]))
    last = pins[-1][0] + (
        0.75 * (pins[-1][0] - pins[-2][0]) if len(pins) > 1 else 9)
    for _, name in pins:
        for number, _ in columns:
            cells.setdefault((name, number), [])
    for left, upper, right, lower, text in words:
        x, y = (left + right) / 2, (upper + lower) / 2
        if (not max(pins[0][0] - 14, top + 4) < y <= last
                or x < columns[0][1] - 0.6 * gap or _ROW.fullmatch(text)):
            continue
        number, center = min(columns, key=lambda item: abs(item[1] - x))
        if abs(center - x) <= 0.75 * gap:
            name = min(pins, key=lambda item: abs(item[0] - y))[1]
            cells[name, number].append((round(upper), left, text))


def datasheet(path):
    """Alternate functions in a datasheet: dict {(pin, number): text}"""
    text = subprocess.run(
        ['pdftotext', '-bbox', path, '-'], check=True,
        capture_output=True).stdout.decode(errors='replace')
    cells = {}
    for page in text.split('<page ')[1:]:
        _page([
            (*map(float, word[:4]), html.unescape(word[4]))
            for word in _WORD.findall(page)], cells)
    return {
        key: ''.join(item[2] for item in sorted(words))
        for key, words in cells.items()}


def _plain(text):
    return re.sub(r'[^A-Z0-9]', '', re.sub(r'\(\d\)', '', text.upper()))


def _is_in(function, text):
    """True if a cell of a datasheet has the function, maybe by another name"""
    names = [function] + [
        re.sub(pattern, other, function) for pattern, other in _DATASHEET_NAMES]
    peripheral, _, signal = function.partition('_')
    return any(_plain(name) in text for name in names) or (
        # USART2_CK/I2S2_CK, or SPI1_MISO/MOSI
        bool(signal) and _plain(peripheral) in text and _plain(signal) in text)


def compare_datasheet(pins, cells):
    """Lines with differences, cells are from datasheet()"""
    result = []
    numbers = collections.defaultdict(list)
    for pin, items in pins.items():
        for function, number in items.items():
            if number is None:
                continue
            numbers[pin, number].append(function)
            text = cells.get((pin, number))
            if text is None:
                result.append(f"{pin}.{function} = {number}: not in the table")
            elif not _is_in(function, _plain(text)):
                result.append(
                    f"{pin}.{function} = {number}: '{text}' in the datasheet")
    for (pin, number), text in sorted(cells.items()):
        if _plain(text) and pin in pins and (pin, number) not in numbers:
            result.append(f"{pin} = {number}: only '{text}' in the datasheet")
    missing_pins = {pin for pin, _ in cells} - pins.keys()
    if missing_pins:
        result.append(
            "pins only in the datasheet:"
            f" {' '.join(sorted(missing_pins, key=_pin_key))}")
    return result


def main():
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.pins',
        description="Tables of pins from STM32_open_pin_data")
    parser.add_argument('--datasheet', help="compare with this PDF file")
    parser.add_argument(
        '--chip', action='store_true', help="print [pins] of chips")
    parser.add_argument(
        '--ignore', action='append', default=[],
        help="pattern of lines which aren't printed: '*EVENTOUT*'")
    parser.add_argument('chips', nargs='*')
    args = parser.parse_args()
    if not args.chips:
        if args.datasheet or args.chip:
            parser.error("which chips?")
        print('\n'.join(_write_tables()))
        return 0
    data = _reader.Data()
    if args.datasheet:
        cells = datasheet(args.datasheet)
        for name in args.chips:
            lines = [
                line for line in compare_datasheet(data.chip(name).pins, cells)
                if not any(
                    fnmatch.fnmatchcase(line, item) for item in args.ignore)]
            print('\n  '.join(
                [f"{name}: {len(cells)} cells, {len(lines)} differences",
                 *lines]))
        return 0
    from tools import importer
    for name in args.chips:
        table = chip_pins(
            importer.find_mcu(name), data.chip(name, pins=False).peripherals)
        print(f'# {name}\n[pins]')
        for key, value in (table or {}).items():
            print(f'{key} = {json.dumps(value)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
