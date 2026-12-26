"""Pins of a chip and functions which can be at them (TOML)

One table of pins is shared by all chips with the same silicon, it is in the
directory `pins` of the vendor:

    PA9 = { TIM1_CH2 = 1, USART1_TX = 7, OTG_FS_VBUS = true }

Number is the alternate function (AFRL and AFRH of GPIO). True is a function without
any number: an analog one, or one which its peripheral turns on by itself.

Chip refers to the table and says what it doesn't have:

    [pins]
    table = "f303"
    missing = ["PF1[0-5]", "COMP3_*", "PA10.TIM2_CH4"]

Patterns are pins, functions, or a function of one pin. Functions of a peripheral
which the chip doesn't have don't exist automatically, the same as its bits in RCC.
"""

import fnmatch
import re

from io_data.common import COMMON, DataError, split, text

PIN = re.compile(r'P([A-Z])(\d|1[0-5])')

_TABLE = COMMON | {'description', 'imported'}
_PINS = COMMON | {'table', 'missing'}
_NUMBERS = 16

# functions which don't belong to any peripheral of the vendor
_SYSTEM = re.compile(
    r'SWDIO|SWCLK|JTMS|JTCK|JTDI|JTDO|NJTRST|TRACE(SWO|CLK|D[0-3])|TRG(IN|OUT|IO)'
    r'|EVENTOUT|IR_OUT')
# functions with another name than their peripheral, more of them can have it
_OWNERS = (
    (re.compile(r'I2S(\d)_\w+'), (r'SPI\1',)),
    (re.compile(r'I2S_CKIN'), ('RCC',)),
    (re.compile(r'COMP\d_\w+'), ('COMP', 'COMP12')),
    (re.compile(r'OPAMP\d_\w+'), ('OPAMP',)),
    # routing interface of L1, touch sensing uses it, too
    (re.compile(r'TIMX_IC\d|TS_G\d+_IO\d'), ('RI',)),
    # reference voltage of L1, turned on in COMP
    (re.compile(r'VREF_OUT'), ('COMP',)))
# optional part of a peripheral which these functions need
_I2S = 'i2s'


def owner(function, peripherals):
    """Name of the peripheral of a function, None when the chip doesn't have it

    It is empty for functions of the core (SWDIO) and other ones without any
    peripheral. Peripherals are a dict {name: Peripheral}.
    """
    if _SYSTEM.fullmatch(function):
        return ''
    # the longest name: OTG_FS_DM is not of OTG, CEC has only one pin
    parts = function.split('_')
    for count in range(len(parts), 0, -1):
        name = '_'.join(parts[:count])
        if name in peripherals:
            return name
    for pattern, names in _OWNERS:
        match = pattern.fullmatch(function)
        if not match:
            continue
        for name in map(match.expand, names):
            if name not in peripherals:
                continue
            peripheral = peripherals[name]
            if (function.startswith('I2S') and name.startswith('SPI')
                    and _I2S in peripheral.block.features
                    and _I2S not in peripheral.features):
                continue
            return name
    return None


def parse_table(table, where):
    """Dict {pin: {function: number or None}} from the shared table"""
    _, items = split(table, _TABLE, where)
    result = {}
    for pin, functions in items.items():
        place = f"{where}.{pin}"
        if not PIN.fullmatch(pin):
            raise DataError(f"{place}: wrong name of a pin")
        _, functions = split(functions, (), place)
        for function, number in functions.items():
            if number is not True and (
                    type(number) is not int or not 0 <= number < _NUMBERS):
                raise DataError(
                    f"{place}.{function}: number of alternate function or true"
                    " expected")
        result[pin] = {
            function: None if number is True else number
            for function, number in functions.items()}
    return result


def _without_missing(table, patterns, where):
    """Table without pins and functions which the chip doesn't have"""
    if not isinstance(patterns, list) or not all(
            isinstance(pattern, str) for pattern in patterns):
        raise DataError(f"{where}: 'missing' must be a list of patterns")
    unused = set(patterns)

    def is_missing(*names):
        found = {
            pattern for pattern in patterns for name in names
            if fnmatch.fnmatchcase(name, pattern)}
        unused.difference_update(found)
        return bool(found)

    result = {}
    for pin, functions in table.items():
        # all of them are tried, so each pattern which has a meaning is used
        left = {
            function: number for function, number in functions.items()
            if not is_missing(function, f'{pin}.{function}')}
        if not is_missing(pin):
            result[pin] = left
    if unused:
        raise DataError(
            f"{where}: {', '.join(sorted(unused))} in 'missing' is not in the"
            " table")
    return result


def _check_number(pin, function, number, port, where):
    """Pin with a number other than 0 must have a register which selects it"""
    register = 'AFRL' if int(pin[2:]) < 8 else 'AFRH'
    if number and all(item.name != register for item in port.registers):
        raise DataError(
            f"{where}: {pin} has {function} at {number}, but {port.name} has no"
            f" {register}")


def parse_pins(attributes, load, peripherals, incomplete, where):
    """Pins of a chip: dict {pin: {function: number or None}}

    Load returns the shared table by its name. Incomplete chip has also functions
    of peripherals which aren't described yet.
    """
    attributes, items = split(attributes, _PINS, where)
    if items:
        raise DataError(f"{where}: unexpected {', '.join(items)}")
    table = _without_missing(
        load(text(attributes, 'table', where)), attributes.get('missing', []),
        where)
    result = {}
    for pin, functions in table.items():
        port = peripherals.get(f'GPIO{pin[1]}')
        if port is None:
            continue
        result[pin] = {
            function: number for function, number in functions.items()
            if incomplete or owner(function, peripherals) is not None}
        for function, number in result[pin].items():
            _check_number(pin, function, number, port, where)
    return result
