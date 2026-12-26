"""Memories of a chip and values programmed by the vendor (TOML)"""

import dataclasses
import re

from io_data.common import (
    COMMON, DataError, boolean, integer, name_list, no_items, split, text)

_MEMORY = COMMON | {
    'description', 'base', 'size', 'access', 'dma', 'aliases', 'banks',
    'sectors', 'program', 'erased', 'backup', 'peripheral', 'spread'}
_BANKS = {'count', 'step'}
_SECTORS = {'count', 'size'}
_FACTORY = COMMON | {
    'description', 'address', 'size', 'temperature', 'vdda'}

_ACCESS = re.compile(r'(?=.)r?w?x?')
_SIZE = re.compile(r'([1-9][0-9]*)([KM])')
_UNITS = {'K': 1024, 'M': 1024 ** 2}
# code of FLASH size in the name of a device
_CODE = re.compile(r'[0-9A-Z]')


@dataclasses.dataclass(frozen=True)
class Memory:
    """Memory of a chip with one size of FLASH, sizes are in bytes

    Regions are tuples (address, size) of continuous parts. There are more of
    them only when banks aren't next to each other.

    Access is a text with some of the letters r, w and x. FLASH is without w,
    it is written by its peripheral. DMA are names of peripherals which can
    access the memory.

    Aliases are other addresses of the same memory.

    Sectors are tuples (address, size) of parts which can be erased, program
    are the possible numbers of bytes which are written at once and erased is
    the value of an erased byte.

    Backup memory keeps its content without the main power supply. Memory of
    peripherals (packets of USB) isn't for common use. With spread 2 there are
    only 2 bytes in each 4 bytes of addresses, size is without the holes.
    """
    name: str
    description: str
    base: int
    size: int
    access: str
    dma: tuple = ()
    aliases: tuple = ()
    regions: tuple = ()
    sectors: tuple = ()
    program: tuple = ()
    erased: int = 0xFF
    backup: bool = False
    peripherals: tuple = ()
    spread: int = 1
    unverified: bool = False

    @property
    def is_ram(self):
        """RAM for common use, without the backup one"""
        return (
            'w' in self.access and not self.backup and not self.peripherals)


@dataclasses.dataclass(frozen=True)
class FactoryValue:
    """Value programmed by the vendor: unique ID, calibration

    Parts are tuples (address, size), size is in bytes. There are more of them
    only when the value isn't continuous. Temperature (in degrees of Celsius)
    and VDDA (in mV) are conditions of a calibration.
    """
    name: str
    description: str
    parts: tuple
    temperature: int | None = None
    vdda: int | None = None
    unverified: bool = False

    @property
    def address(self):
        """Address of the first part"""
        return self.parts[0][0]

    @property
    def size(self):
        """Size of all parts in bytes"""
        return sum(size for _, size in self.parts)


def _bytes(value, where):
    """Size in bytes: 528, "64K" or "1M" """
    if isinstance(value, str):
        match = _SIZE.fullmatch(value)
        if match:
            return int(match[1]) * _UNITS[match[2]]
    elif type(value) is int and value > 0:
        return value
    raise DataError(f"{where}: wrong size '{value}'")


def _addresses(attributes, key, where):
    values = attributes.get(key, [])
    if not isinstance(values, list) or any(
            type(value) is not int or value < 0 for value in values):
        raise DataError(f"{where}: '{key}' must be a list of addresses")
    return tuple(values)


def _banks(attributes, size, where):
    """List of tuples (address, size) of banks"""
    base = integer(attributes, 'base', where)
    if 'banks' not in attributes:
        return [(base, size)]
    banks, items = split(attributes['banks'], _BANKS, f"{where}.banks")
    no_items(items, f"{where}.banks")
    count = integer(banks, 'count', f"{where}.banks")
    if count < 2 or size % count:
        raise DataError(f"{where}: size can't be divided to {count} banks")
    size //= count
    step = _bytes(banks.get('step', size), f"{where}.banks")
    if step < size:
        raise DataError(f"{where}: banks overlap")
    return [(base + index * step, size) for index in range(count)]


def _regions(banks, spread):
    """Banks which are next to each other are one region"""
    regions = []
    for base, size in banks:
        size *= spread
        if regions and sum(regions[-1]) == base:
            regions[-1] = regions[-1][0], regions[-1][1] + size
        else:
            regions.append((base, size))
    return tuple(regions)


def _sectors(attributes, banks, where):
    """Sectors of all banks, a smaller bank has only the first ones"""
    layout = attributes.get('sectors', [])
    if not isinstance(layout, list):
        raise DataError(f"{where}: 'sectors' must be a list")
    sizes = []
    for part in layout:
        part, items = split(part, _SECTORS, f"{where}.sectors")
        no_items(items, f"{where}.sectors")
        sizes += [_bytes(part.get('size'), f"{where}.sectors")] * integer(
            part, 'count', f"{where}.sectors")
    if not sizes:
        return ()
    result = []
    for base, size in banks:
        address = base
        for sector in sizes:
            if address == base + size:
                break
            result.append((address, sector))
            address += sector
        if address != base + size:
            raise DataError(f"{where}: sectors don't agree with the size")
    return tuple(result)


def _program(attributes, where):
    sizes = attributes.get('program', [])
    if not isinstance(sizes, list) or any(
            type(size) is not int or size < 1 for size in sizes):
        raise DataError(f"{where}: 'program' must be a list of sizes")
    return tuple(sizes)


def _memory(name, attributes, size, where):
    access = text(attributes, 'access', where)
    if not _ACCESS.fullmatch(access):
        raise DataError(f"{where}: wrong access '{access}'")
    erased = integer(attributes, 'erased', where, 0xFF)
    if erased > 0xFF:
        raise DataError(f"{where}: 'erased' must be a value of one byte")
    spread = integer(attributes, 'spread', where, 1)
    if spread not in (1, 2):
        raise DataError(f"{where}: wrong 'spread'")
    if 'dma' not in attributes:
        raise DataError(f"{where}: 'dma' is missing")
    banks = _banks(attributes, size, where)
    return Memory(
        name=name,
        description=text(attributes, 'description', where),
        base=banks[0][0],
        size=size,
        access=access,
        dma=name_list(attributes, 'dma', where),
        aliases=_addresses(attributes, 'aliases', where),
        regions=_regions(banks, spread),
        sectors=_sectors(attributes, banks, where),
        program=_program(attributes, where),
        erased=erased,
        backup=boolean(attributes, 'backup', where),
        peripherals=name_list(attributes, 'peripheral', where),
        spread=spread,
        unverified=boolean(attributes, 'unverified', where))


def _codes(items, where):
    """Codes of FLASH size, each size which depends on them has all of them"""
    codes = None
    for name, attributes in items.items():
        size = attributes.get('size')
        if not isinstance(size, dict):
            continue
        for code in size:
            if not _CODE.fullmatch(code):
                raise DataError(
                    f"{where}.{name}: '{code}' is not a code of size")
        if codes is not None and codes != size.keys():
            raise DataError(
                f"{where}.{name}: other codes of size than in the other"
                " memories")
        codes = size.keys()
    return tuple(codes or ())


def _check(memories, peripherals, where):
    """Memories and peripherals must not overlap"""
    places = sorted(
        (start, start + size, memory.name)
        for memory in memories.values()
        for start, size in (
            *memory.regions,
            *((alias, memory.size * memory.spread)
              for alias in memory.aliases)))
    for (_, end, first), (start, _, second) in zip(places, places[1:]):
        if start < end:
            raise DataError(f"{where}.{second}: memory overlaps {first}")
    for start, end, name in places:
        for peripheral in peripherals.values():
            if start <= peripheral.base < end:
                raise DataError(
                    f"{where}.{name}: memory overlaps {peripheral.name}")


def parse_memories(table, peripherals, incomplete, where):
    """Dict {code of FLASH size: {name: Memory}}

    There is only None instead of the codes when no size depends on them.
    """
    _, items = split(table, COMMON, where)
    parsed = {}
    for name, item in items.items():
        parsed[name], rest = split(item, _MEMORY, f"{where}.{name}")
        no_items(rest, f"{where}.{name}")
    codes = _codes(parsed, where)
    result = {}
    for code in codes or (None,):
        memories = {}
        for name, item in parsed.items():
            size = item.get('size')
            if isinstance(size, dict):
                size = size[code]
            memories[name] = _memory(
                name, item, _bytes(size, f"{where}.{name}"),
                f"{where}.{name}")
        for name, memory in memories.items():
            unknown = {
                *memory.dma, *memory.peripherals} - peripherals.keys()
            if unknown and not incomplete:
                raise DataError(
                    f"{where}.{name}: unknown peripheral"
                    f" {', '.join(sorted(unknown))}")
        _check(memories, peripherals, where)
        result[code] = memories
    return result


def parse_factory(table, where):
    """Dict {name: FactoryValue}

    Address is a list when the value isn't continuous, all its parts have the
    same size.
    """
    _, items = split(table, COMMON, where)
    result = {}
    for name, item in items.items():
        place = f"{where}.{name}"
        attributes, rest = split(item, _FACTORY, place)
        no_items(rest, place)
        size = _bytes(attributes.get('size'), place)
        if isinstance(attributes.get('address'), list):
            addresses = _addresses(attributes, 'address', place)
        else:
            addresses = (integer(attributes, 'address', place),)
        if not addresses or size % len(addresses):
            raise DataError(f"{place}: size can't be divided to the parts")
        size //= len(addresses)
        result[name] = FactoryValue(
            name=name,
            description=text(attributes, 'description', place),
            parts=tuple((address, size) for address in addresses),
            temperature=(
                integer(attributes, 'temperature', place)
                if 'temperature' in attributes else None),
            vdda=(
                integer(attributes, 'vdda', place)
                if 'vdda' in attributes else None),
            unverified=boolean(attributes, 'unverified', place))
    return result
