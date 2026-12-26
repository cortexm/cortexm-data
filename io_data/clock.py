"""Limits of clocks of a chip: core, buses and wait states of FLASH (TOML)

All frequencies in data are in MHz, here they are in Hz:

    [clocks.max]
    HCLK = { SCALE1 = 168, SCALE2 = 144 }       by the voltage of the core
    PCLK1 = 42                                  always the same

    [clocks.scales]                             how the voltage is selected
    SCALE1 = { settings = "PWR.CR.VOS=SCALE1" }

    [[clocks.flash]]                            item 0 is for value 0, ...
    vdd = 2700
    "ACR.LATENCY" = [30, 60, 90, 120, 150, 168]

Limits are only for a check of settings, how to make a frequency (PLL) isn't here.
"""

import dataclasses

from io_data.common import (
    COMMON, DataError, Setting, boolean, choice, integer, no_items, split,
    text)

# sources of clocks in the order from the core to buses
NAMES = ('SYSCLK', 'HCLK', 'PCLK', 'PCLK1', 'PCLK2', 'PCLK3', 'PCLK4')

_FLASH = 'FLASH'
_CLOCKS = COMMON | {'max', 'scales', 'flash'}
_SCALE = COMMON | {'description', 'settings', 'vdd'}
_WAIT_STATES = COMMON | {'scale', 'vdd', 'clock'}


@dataclasses.dataclass(frozen=True)
class Scale:
    """Voltage of the core, settings are all fields which select it

    VDD is the lowest supply voltage in mV, None when all are possible.
    """
    name: str
    description: str
    settings: tuple
    vdd: int | None = None


@dataclasses.dataclass(frozen=True)
class WaitStates:
    """Fields of FLASH by the frequency, for one scale and supply voltage

    Fields are tuples (setting with value 0, limits), limits are the highest
    frequencies in Hz for values 0, 1, ... Scale is None when it is valid for all
    of them, VDD is the lowest supply voltage in mV or None.
    """
    fields: tuple
    clock: str = 'HCLK'
    scale: str | None = None
    vdd: int | None = None


@dataclasses.dataclass(frozen=True)
class Clocks:
    """Limits of all clocks

    Frequencies are dicts {clock: {scale: Hz}}, there is only None instead of
    scales when the limit doesn't depend on them.
    """
    frequencies: dict = dataclasses.field(default_factory=dict)
    scales: dict = dataclasses.field(default_factory=dict)
    wait_states: tuple = ()
    unverified: bool = False

    def limit(self, clock, scale=None):
        """The highest frequency in Hz, without a scale the one of the best"""
        if clock not in self.frequencies:
            raise DataError(f"no limit of clock '{clock}'")
        if scale is not None and scale not in self.scales:
            raise DataError(f"unknown scale '{scale}'")
        limits = self.frequencies[clock]
        if scale is None:
            return max(limits.values())
        return limits.get(scale, limits.get(None))

    def flash_settings(self, frequency, scale=None, vdd=None):
        """Settings of FLASH which are needed for a frequency in Hz

        Frequency is the one of WaitStates.clock. Scale and VDD (mV) must be given
        only when wait states depend on them.
        """
        if scale is not None and scale not in self.scales:
            raise DataError(f"unknown scale '{scale}'")
        found = [
            item for item in self.wait_states if item.scale in (None, scale)]
        if not found:
            raise DataError("wait states depend on the scale")
        if any(item.vdd is not None for item in found):
            if vdd is None:
                raise DataError("wait states depend on VDD")
            found = [item for item in found if (item.vdd or 0) <= vdd]
            if not found:
                raise DataError(f"VDD {vdd} mV is too low")
        states = max(found, key=lambda item: item.vdd or 0)
        settings = []
        for setting, limits in states.fields:
            values = [
                value for value, limit in enumerate(limits)
                if frequency <= limit]
            if not values:
                raise DataError(f"{frequency} Hz is too much for FLASH")
            settings.append(dataclasses.replace(setting, value=values[0]))
        return tuple(settings)


def _frequency(value, where):
    """Hz from a number of MHz"""
    if type(value) not in (int, float) or value <= 0:
        raise DataError(f"{where}: frequency in MHz expected")
    return round(value * 1000000)


def _vdd(attributes, where):
    return integer(attributes, 'vdd', where) if 'vdd' in attributes else None


def _field(peripherals, path, where):
    """Tuple (setting with value 0, constants) by PERIPHERAL.REGISTER.FIELD"""
    names = path.split('.')
    if len(names) == 3 and names[0] in peripherals:
        peripheral = peripherals[names[0]]
        for register in peripheral.registers:
            for field in register.fields:
                if [register.name, field.name] == names[1:] and not (
                        register.positions or field.positions):
                    return Setting(
                        *names, peripheral.base + register.address_offset,
                        field.lsb, field.width, 0), {
                            value.name: value.value for value in field.values}
    raise DataError(f"{where}: unknown field '{path}'")


def _settings(peripherals, line, where):
    """Settings by text: PWR.CR.VOS=SCALE1, SYSCFG.PWRCR.ODEN=1

    Number is only for fields which have no constants.
    """
    result = []
    for part in line.split(','):
        path, _, constant = part.strip().partition('=')
        setting, values = _field(peripherals, path, where)
        if not values and constant.isdecimal():
            values = {constant: int(constant)}
        if constant not in values or values[constant] >> setting.width:
            raise DataError(f"{where}: unknown value '{part.strip()}'")
        result.append(dataclasses.replace(setting, value=values[constant]))
    return tuple(result)


def _scales(table, peripherals, where):
    _, items = split(table, (), where)
    result = {}
    for name, item in items.items():
        place = f"{where}.{name}"
        attributes, rest = split(item, _SCALE, place)
        no_items(rest, place)
        result[name] = Scale(
            name, text(attributes, 'description', place),
            _settings(peripherals, text(attributes, 'settings', place), place),
            _vdd(attributes, place))
    return result


def _limits(table, scales, where):
    _, items = split(table, (), where)
    result = {}
    for name, item in items.items():
        place = f"{where}.{name}"
        if name not in NAMES:
            raise DataError(f"{place}: unknown clock")
        if not isinstance(item, dict):
            result[name] = {None: _frequency(item, place)}
            continue
        if item.keys() != scales.keys():
            raise DataError(f"{place}: other scales than in 'scales'")
        result[name] = {
            scale: _frequency(value, place) for scale, value in item.items()}
    return result


def _wait_states(table, scales, peripherals, where):
    """Wait states for one scale and VDD, keys with a dot are fields"""
    if not isinstance(table, dict):
        raise DataError(f"{where}: table expected")
    attributes, rest = split(
        {key: value for key, value in table.items() if '.' not in key},
        _WAIT_STATES, where)
    no_items(rest, where)
    fields = []
    for path, values in table.items():
        if '.' not in path:
            continue
        setting, _ = _field(peripherals, f'{_FLASH}.{path}', where)
        if not isinstance(values, list) or not values:
            raise DataError(f"{where}: '{path}' must be a list of frequencies")
        limits = tuple(_frequency(value, where) for value in values)
        if list(limits) != sorted(set(limits)):
            raise DataError(f"{where}: '{path}' must be increasing")
        if (len(limits) - 1) >> setting.width:
            raise DataError(f"{where}: '{path}' has more items than values")
        fields.append((setting, limits))
    if not fields:
        raise DataError(f"{where}: no field of {_FLASH}")
    return WaitStates(
        fields=tuple(fields),
        clock=choice(attributes, 'clock', NAMES, where, 'HCLK'),
        scale=choice(attributes, 'scale', scales, where),
        vdd=_vdd(attributes, where))


def parse_clocks(table, peripherals, where):
    """Clocks from the table of a chip"""
    attributes, items = split(table, _CLOCKS, where)
    no_items(items, where)
    scales = _scales(
        attributes.get('scales', {}), peripherals, f"{where}.scales")
    flash = attributes.get('flash', [])
    if not isinstance(flash, list):
        raise DataError(f"{where}: 'flash' must be a list")
    states = tuple(
        _wait_states(item, scales, peripherals, f"{where}.flash")
        for item in flash)
    if len({(item.scale, item.vdd) for item in states}) != len(states):
        raise DataError(f"{where}.flash: the same scale and VDD twice")
    # either all of them are for one scale, or none
    used = {item.scale for item in states} - {None}
    if used and ({item.scale for item in states} != scales.keys()):
        raise DataError(f"{where}.flash: not for all scales")
    return Clocks(
        _limits(attributes.get('max', {}), scales, f"{where}.max"), scales,
        states, boolean(attributes, 'unverified', where))
