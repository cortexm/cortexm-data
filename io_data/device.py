"""Names of devices: which chip is STM32F303VCT6

Each chip lists its devices in the way as ST writes them, x is any letter:

    devices = ["STM32F303xB", "STM32F303xC"]

    STM32F303   line
    x           code of pins, a letter when chips of one line differ by it
    C           code of FLASH size, memories can depend on it
    -A          version of the device, STM32L151CBT6A is STM32L151CB-A

What follows in a full name (package, temperature, packing) says nothing about
the chip.
"""

import re

from io_data.common import DataError

# line, pins, FLASH and version
_PATTERN = re.compile(r'(STM32[A-Z0-9]{4})([A-Zx])([0-9A-Zx])(?:-([A-Z]))?')
_DEVICE = re.compile(
    r'(STM32[A-Z0-9]{4})'
    r'(?:([A-Zx])(?:([0-9A-Zx])(?:-([A-Z])|[A-Zx][0-9x]([0-9A-Z]*))?)?)?')
_LINE_LENGTH = len('STM32F303')
_ANY = 'x'


def parse_devices(attributes, where):
    """Tuple of devices of a chip"""
    devices = attributes.get('devices', [])
    if not isinstance(devices, list):
        raise DataError(f"{where}: 'devices' must be a list")
    for device in devices:
        if not isinstance(device, str) or not _PATTERN.fullmatch(device):
            raise DataError(f"{where}: wrong name of device '{device}'")
    if len(set(devices)) != len(devices):
        raise DataError(f"{where}: the same device twice")
    return tuple(devices)


def flash_codes(devices):
    """Set of codes of FLASH size, without devices where it can be any"""
    return {_PATTERN.fullmatch(device)[3] for device in devices} - {_ANY}


def line(name):
    """Beginning of the name, common for all chips which can be the device"""
    return name[:_LINE_LENGTH]


def _is_same(first, second):
    """Codes agree, a missing one can be any"""
    return (
        first is None or second is None or _ANY in (first, second)
        or first == second)


def find(name, chips):
    """Dict {chip: codes of FLASH size} of chips which can be the device

    Chips are a dict {name: its devices}. Name can be a full one, or only the
    beginning: there are more chips when it isn't enough.
    """
    match = _DEVICE.fullmatch(name)
    if not match:
        return {}
    name_line, pins, flash, version, rest = match.groups()
    patterns = [
        (chip, _PATTERN.fullmatch(device).groups())
        for chip, devices in chips.items() for device in devices]
    if rest and any(
            item[0] == name_line and item[3] == rest[0]
            for _, item in patterns):
        # other letters there (TR) are only packing
        version = rest[0]
    result = {}
    for chip, (chip_line, chip_pins, chip_flash, chip_version) in patterns:
        if (chip_line == name_line and _is_same(chip_pins, pins)
                and _is_same(chip_flash, flash)
                # without the code of FLASH nothing says there is no version
                and (flash is None or chip_version == version)):
            result.setdefault(chip, []).append(chip_flash)
    return {
        chip: tuple(dict.fromkeys(codes)) for chip, codes in result.items()}
