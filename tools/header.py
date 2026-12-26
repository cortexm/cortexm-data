"""Comparison of our data with CMSIS device headers of ST (stm32h743xx.h)

Headers are in repositories cmsis-device-* of ST (Apache-2.0), in ../_sources.
They are another source than SVD files: written by hand and used by HAL, so each
of them has other errors.

    python3 -m tools.header \\
        ../_sources/cmsis-device-h7/Include/stm32h743xx.h STM32H743
    python3 -m tools.header ... STM32H743 --peripheral 'SPI.*' --kind name

Header of a core (core_cm7.h of ARM) is compared with the core of the chip:

    python3 -m tools.header ../svd-cortexm/cmsis/core_cm7.h STM32H743

or with a core alone, with all its optional parts:

    python3 -m tools.header ../svd-cortexm/cmsis/core_cm3.h cm3

Compared are base addresses, addresses and access of registers, bits of fields,
constants and interrupts. Headers don't have reset values.

Registers are matched by their absolute address, because headers divide
peripherals in another way (DMA1_Stream0). Fields are macros which are only
connected with registers by names (DMA_SxCR_EN_Pos), and one macro is used for
all instances. So a field is missing only when no instance has it, and headers
don't say which instance it is. Macros which don't belong to any register are
listed as `unused`, they are not compared.

Kinds of differences, from the view of the header as in tools/compare.py:
    missing     we have it, the header doesn't
    extra       only the header has it
    bits        the same name of a field, other bits
    access      other access of a register
    value       constant with another value, or a value which we don't have
    name        other name of the same thing
    mask        error in the header: _Msk doesn't start at _Pos
    unused      field macros without a register

Intended differences are described by notes `original` with `header` (list of
patterns of header names, without .h) at the block, and at the chip for
interrupts and unused macros. They are only counted, the rest is printed:

    [[original]]
    header = ["stm32h743xx"]
    missing = ["DIEPCTL8", "CR.TAU"]
    extra = ["CR.CRE"]
    mask = ["OCOLR.GREEN_2"]
    bits = { "PMR1.MR25" = { lsb = 24 } }
    name = { "MACQTXFCR" = "MACTFCR", "IMR*.MR*" = "IM*" }
    access = ["STIM*"]

All of them are patterns of our REGISTER or REGISTER.FIELD, only `extra` and
`mask` have names of the header behind our register. In `name` each `*` of the
new name is the text of the next `*` or `?` in the last part of the pattern (IM5
for IMR1.MR5). It can be also a list, when the header has more names. Names are
in upper case, item of an array in the header has its index at the end
(DIEPTXF8). At a chip or a core the peripheral is before the register, for
`extra` also the one from the header, when we don't have it (TPIU.*). Interrupts
are `irq.NAME`. Constant which only the header has is `extra`, too, as
REGISTER.FIELD.CONSTANT. There is no note for a constant with another value.
"""

import argparse
import collections
import dataclasses
import fnmatch
import os
import re
import sys

from io_data import reader as _reader
from tools import cmsis as _cmsis

KINDS = (
    'missing', 'extra', 'bits', 'access', 'value', 'name', 'mask', 'unused')

_COMMENT = re.compile(r'/\*.*?\*/', re.S)
_STRUCT = re.compile(r'typedef\s+struct\s*\{([^{}]*)\}\s*(\w+)\s*;')
_MEMBER = re.compile(
    r'(?:(__IO|__I|__O|__IOM|__IM|__OM)\s+)?(?:const\s+)?(\w+)\s+(\w+)\s*'
    r'(?:\[([^\]]+)\])?')
# register with different sizes of access: PORT of ITM, the last one is used
_UNION = re.compile(
    r'(?:\b__\w+\s+)?\bunion\s*\{[^{}]*?([^{};]+)\s\w+\s*;\s*\}\s*(\w+)')
# two views of the same registers: MAIR[2] and MAIR0, MAIR1 of MPU, only the
# struct is used
_UNION_STRUCT = re.compile(
    r'\bunion\s*\{[^{}]*\bstruct\s*\{([^{}]*)\}\s*;\s*\}\s*;')
_INSTANCE = re.compile(r'\(\(\s*(\w+)\s*\*\s*\)\s*(.+)\)$', re.S)
_IRQ = re.compile(r'\b(\w+)_IRQn\s*=\s*(-?\d+)')
_SIZES = {'uint8_t': 1, 'uint16_t': 2, 'uint32_t': 4}
_ACCESS = {
    '__I': 'read-only', '__IM': 'read-only', '__O': 'write-only',
    '__OM': 'write-only'}

# Parts of peripherals without own instance in headers, HAL computes their
# address: (type of parent, regular expression of its name, type or name of one
# register, macro of offset or offset, count, step)
_PARTS = (
    ('USB_OTG_GlobalTypeDef', '.*', 'HPRT', 'USB_OTG_HOST_PORT_BASE', 1, 0),
    ('USB_OTG_GlobalTypeDef', '.*', 'PCGCCTL', 'USB_OTG_PCGCCTL_BASE', 1, 0),
    ('USB_OTG_GlobalTypeDef', '.*', 'USB_OTG_DeviceTypeDef',
     'USB_OTG_DEVICE_BASE', 1, 0),
    ('USB_OTG_GlobalTypeDef', '.*', 'USB_OTG_INEndpointTypeDef',
     'USB_OTG_IN_ENDPOINT_BASE', 9, 0x20),
    ('USB_OTG_GlobalTypeDef', '.*', 'USB_OTG_OUTEndpointTypeDef',
     'USB_OTG_OUT_ENDPOINT_BASE', 9, 0x20),
    ('USB_OTG_GlobalTypeDef', '.*', 'USB_OTG_HostTypeDef',
     'USB_OTG_HOST_BASE', 1, 0),
    ('USB_OTG_GlobalTypeDef', '.*', 'USB_OTG_HostChannelTypeDef',
     'USB_OTG_HOST_CHANNEL_BASE', 16, 0x20),
    ('FDCAN_GlobalTypeDef', 'FDCAN1', 'TTCAN_TypeDef', '0x100', 1, 0),
)

# prefix of macros which is not made from the name of type
_PREFIXES = {'FDCAN_ClockCalibrationUnit_TypeDef': 'FDCANCCU'}

# names of registers in macros which are not the same as in their type
_NAMES = {
    'HNPTXSTS': 'GNPTXSTS', 'IDMACTRL': 'IDMA', 'MACSSIR': 'MACMACSSIR'}


@dataclasses.dataclass(frozen=True)
class Place:
    """Register of an instance in the header"""
    instance: str
    type_name: str
    name: str
    access: str


@dataclasses.dataclass(frozen=True)
class Difference:
    """One difference, peripheral is the name in our data or ''

    Items are used to find notes: dict {name: list of full names}, each of them
    must have a note at least at one place, PERIPHERAL.REGISTER.FIELD. Header
    has names or bits (lsb, width) of the same thing there.
    """
    kind: str
    peripheral: str
    where: str
    text: str
    items: dict = dataclasses.field(default_factory=dict)
    header: frozenset | tuple = ()
    ours: tuple = ()


def _mask(lsb, width):
    return ((1 << width) - 1) << lsb


def parts(name, lsb, mask):
    """Fields of a mask, higher parts have numbers of their bits in the name

    OC1M with mask 0x1007 is OC1M and OC1M_3, as in our data.
    """
    fields = []
    number = 0
    mask >>= lsb
    position = 0
    while mask >> position:
        if not mask >> position & 1:
            position += 1
            continue
        width = 1
        while mask >> position + width & 1:
            width += 1
        suffix = ''
        if fields:
            high = number + width - 1
            suffix = f'_{high}' if width == 1 else f'_{high}_{number}'
        fields.append((name + suffix, lsb + position, width))
        number += width
        position += width
    return fields


class Header:
    """Peripherals, registers and macros of one header

    Attributes:
        instances: dict {name: (type name, address)}
        registers: dict {address: list of Place}
        macros: dict {prefix of field macros: (lsb, mask)}, SPI_CFG1_DSIZE
        interrupts: dict {number: name}
    """

    def __init__(self, text, defines=None):
        self._preprocessor = _cmsis.Preprocessor(defines)
        self._preprocessor.process(text)
        code = _COMMENT.sub(' ', '\n'.join(self._preprocessor.lines))
        code = _UNION_STRUCT.sub(r'\1', code)
        code = _UNION.sub(r'\1 \2', code)
        self._defines = self._preprocessor.defines
        self._types = {
            match[2]: self._members(match[1])
            for match in _STRUCT.finditer(code)}
        self.interrupts = {
            int(number): name for name, number in _IRQ.findall(code)
            if int(number) >= 0}
        self.instances = {}
        self.registers = {}
        for name, value in self._defines.items():
            match = _INSTANCE.match(value)
            if match and match[1] in self._types:
                address = self._preprocessor.value(match[2])
                self.instances[name] = match[1], address
                self._add(name, match[1], address)
                self._add_parts(name, match[1], address)
        self.macros = {}
        for name, value in self._defines.items():
            field = name.removesuffix('_Pos')
            if field != name and f'{field}_Msk' in self._defines:
                try:
                    self.macros[field] = (
                        self._preprocessor.value(value),
                        self._preprocessor.value(
                            self._defines[f'{field}_Msk']))
                except _cmsis.CmsisError:
                    # Macro is not a valid expression (core_cm55.h has
                    # ERRBNK_IEBR0_VALID_Msk as "1UL << )"), so nobody can use
                    # it. The field is then reported as missing.
                    continue

    def _members(self, body):
        """List of tuples (access, type, name, count)"""
        members = []
        for item in body.split(';'):
            if not item.strip():
                continue
            match = _MEMBER.fullmatch(item.strip())
            if not match:
                raise _cmsis.CmsisError(f"unsupported member: {item.strip()}")
            members.append((
                _ACCESS.get(match[1], 'read-write'), match[2], match[3],
                self._preprocessor.value(match[4]) if match[4] else None))
        return members

    def value(self, name):
        """Value of a macro, None when it isn't defined"""
        if name not in self._defines:
            return None
        return self._preprocessor.value(name)

    def members(self, type_name):
        """Set of names of registers of a type, empty for unknown one"""
        return {name for _, _, name, _ in self._types.get(type_name, ())}

    def _add(self, instance, type_name, address):
        """Add registers of a type, return address behind them"""
        for access, member_type, name, count in self._types[type_name]:
            for index in range(1 if count is None else count):
                if member_type in self._types:
                    address = self._add(instance, member_type, address)
                    continue
                if not name.upper().startswith('RESERVED'):
                    self.registers.setdefault(address, []).append(Place(
                        instance, type_name,
                        name if count is None else f'{name}[{index}]', access))
                address += _SIZES[member_type]
        return address

    def _add_parts(self, name, type_name, address):
        for parent, pattern, part, offset, count, step in _PARTS:
            if parent != type_name or not re.fullmatch(pattern, name):
                continue
            offset = self._preprocessor.value(offset)
            for index in range(count):
                place = address + offset + step * index
                if part in self._types:
                    self._add(name, part, place)
                else:
                    self.registers.setdefault(place, []).append(
                        Place(name, type_name, part, 'read-write'))

    def constants(self, prefix):
        """Constants of a field: dict {name: value in the register}

        Both forms: ..._DIV2_Pos with _Msk, and ..._DIV2 with a number. Names
        which are only numbers are single bits of the field.
        """
        result = {}
        for name in self._defines:
            if (not name.startswith(f'{prefix}_')
                    or name.endswith(('_Pos', '_Msk'))):
                continue
            constant = name[len(prefix) + 1:]
            if constant.isdecimal():
                continue
            try:
                result[constant] = self._preprocessor.value(name)
            except _cmsis.CmsisError:
                continue
        return result


def _prefixes(header, place, register, element, others_names):
    """Possible prefixes of field macros of a register

    TIM1_AF1 or TIM_AF1, SxCR, CFGRx, xIMR, without numbers (LTR for LTR1), or
    with them (DR0 for one of formats of DR). Prefix which is the name of another
    register can't be used: CFGR for CFGR2.
    """
    words = re.sub(
        r'Type(Def)?$', '', place.type_name).strip('_').split('_')
    types = {'_'.join(words[:count]) for count in range(1, len(words) + 1)}
    types.add(re.sub(r'\d+$', '', place.instance))
    types.add(place.instance)
    if place.type_name in _PREFIXES:
        types = {_PREFIXES[place.type_name]}
    member = place.name.partition('[')[0]
    names = {
        member, element, register, f'x{member}', member.replace('x', ''),
        _NAMES.get(member, member), re.sub(r'\d+', 'x', element),
        re.sub(r'\d+$', 'x', element), re.sub(r'\d+', 'x', member)}
    others = {re.sub(r'\d+|x', '', name) for name in names}
    others |= {re.sub(r'\d(?=R?$)', '', name) for name in names}
    others |= {name.partition('_')[0] for name in names}
    others |= {f'{member}{number}' for number in range(10)}
    names |= others - others_names
    if element != member.replace('x', '') and any(
            element == other.replace('x', '') and 'x' in other
            for other in header.members(place.type_name)):
        # CPT1xR of HRTIM timer C is CPT1CR, macros have it for CPT1xCR
        names.discard(element)
    # TEST_CR belongs to TEST_TypeDef, not to CR of TEST_Stream_TypeDef
    return {
        f'{kind}_{name}' for kind in types for name in names
        if f'{kind}_TypeDef' == place.type_name
        or name not in header.members(f'{kind}_TypeDef')}


class _Group:
    """Our registers which share field macros"""

    def __init__(self):
        self.labels = []
        # {(lsb, width): set of names}
        self.fields = collections.defaultdict(set)
        # {(lsb, width): {name: value}}
        self.values = collections.defaultdict(dict)
        # {name of field: list of its places}
        self._places = collections.defaultdict(list)

    def add(self, peripheral, register, element):
        label = f'{peripheral.name}.{element.name}'
        if label not in self.labels:
            self.labels.append(label)
        for field in register.fields:
            for name, lsb in field.expand():
                self.fields[lsb, field.width].add(name)
                self._places[name].append(f'{label}.{name}')
                self.values[lsb, field.width].update(
                    (value.name, value.value) for value in field.values)

    def items(self, names):
        """Places of our fields, or of unknown ones in all registers"""
        return {
            name: self._places.get(name)
            or [f'{label}.{name}' for label in self.labels]
            for name in sorted(names)}


def _groups(chip, header):
    """Dict {tuple of prefixes: _Group}, only prefixes which have macros"""
    known = collections.defaultdict(set)
    for name in header.macros:
        words = name.split('_')
        for count in range(1, len(words)):
            known['_'.join(words[:count])].add(name)
    groups = collections.defaultdict(_Group)
    for peripheral in chip.peripherals.values():
        names = {
            element.name for register in peripheral.registers
            for element in register.elements()}
        for register in peripheral.registers:
            for element in register.elements():
                address = peripheral.base + element.address_offset
                prefixes = set()
                for place in header.registers.get(address, ()):
                    prefixes |= known.keys() & _prefixes(
                        header, place, register.name, element.name,
                        header.members(place.type_name) | names)
                if prefixes:
                    groups[tuple(sorted(prefixes))].add(
                        peripheral, register, element)
    return groups


def _header_fields(header, prefixes, owners):
    """Fields of a group: dict {(lsb, width): set of names}, and wrong masks

    Left out are constants (HPRE_DIV2 in bits of HPRE), and masks of more
    fields together (TR for TR0 to TR21).
    """
    macros = {}
    wrong = []
    for prefix in prefixes:
        for name in owners[prefix]:
            lsb, mask = header.macros[name]
            field = name[len(prefix) + 1:]
            if not mask or not mask >> lsb & 1 or mask & _mask(0, lsb):
                wrong.append((name, prefix, lsb, mask))
            else:
                macros[prefix, field.upper()] = lsb, mask
    fields = collections.defaultdict(set)
    for (prefix, name), (lsb, mask) in macros.items():
        inner = 0
        is_constant = False
        array = re.compile(rf"{re.sub(r'X$', '', name)}\d+")
        for (other_prefix, other), (_, other_mask) in macros.items():
            if other == name or other_prefix != prefix:
                continue
            if name.startswith(f'{other}_') and not mask & ~other_mask:
                is_constant = True
            if not other_mask & ~mask and array.fullmatch(other):
                inner |= other_mask
        if is_constant or inner == mask:
            continue
        for part, part_lsb, width in parts(name, lsb, mask):
            fields[part_lsb, width].add(part)
    return fields, wrong


def _compare_values(header, prefixes, names, key, ours):
    """Constants with another value, and values which we don't have

    List of (text, names), names are FIELD.CONSTANT for a note, only for values
    which we don't have.
    """
    result = []
    lsb, width = key
    for prefix in prefixes:
        for field in names:
            for name, value in header.constants(f'{prefix}_{field}').items():
                if value & ~_mask(lsb, width):
                    continue
                value >>= lsb
                if name.upper() in ours:
                    if ours[name.upper()] != value:
                        result.append((
                            f"{field}.{name} {value},"
                            f" ours {ours[name.upper()]}", ()))
                elif ours and value not in ours.values():
                    result.append((
                        f"{field}.{name} {value}, not in ours",
                        (f"{field}.{name.upper()}",)))
    return result


def _label(labels):
    """Registers of a group, shortened"""
    if len(labels) > 3:
        return f'{labels[0]} .. {labels[-1]} ({len(labels)})'
    return ', '.join(labels)


def _compare_fields(chip, header):
    groups = _groups(chip, header)
    prefixes = sorted(
        {prefix for group in groups for prefix in group}, key=len)
    # each macro belongs to the longest prefix, RTC_BKP0R is a whole register
    owners = {prefix: [] for prefix in prefixes}
    registers = {
        f"{place.type_name.partition('_')[0]}_{place.name}"
        for places in header.registers.values() for place in places}
    for name in header.macros:
        found = [
            prefix for prefix in prefixes if name.startswith(f'{prefix}_')]
        if found:
            owners[found[-1]].append(name)
        elif name not in registers:
            yield Difference(
                'unused', '', name, f"{header.macros[name]}",
                {name: [name.upper()]})
    for group_prefixes, group in groups.items():
        peripheral = group.labels[0].partition('.')[0]
        where = _label(group.labels)
        fields, wrong = _header_fields(header, group_prefixes, owners)
        for name, prefix, lsb, mask in wrong:
            yield Difference(
                'mask', peripheral, where, f"{name}: {mask:#x} at bit {lsb}",
                group.items({name[len(prefix) + 1:].upper()}))
        ours = dict(group.fields)
        if not fields:
            continue
        for key in sorted(fields.keys() & ours.keys()):
            names = fields[key]
            if not names & ours[key]:
                yield Difference(
                    'name', peripheral, where,
                    f"{key}: {' '.join(sorted(names))},"
                    f" ours {' '.join(sorted(ours[key]))}",
                    group.items(ours[key]), frozenset(names))
            for text, constants in _compare_values(
                    header, group_prefixes, names, key, group.values[key]):
                yield Difference(
                    'value', peripheral, where, text, group.items(constants))
        extra = {
            key: names for key, names in fields.items() if key not in ours}
        # some of our instances can have another width: DSIZE of SPI4, CNT of TIM3
        found = {
            name for key in fields.keys() & ours.keys() for name in ours[key]}
        missing = {
            key: names for key, names in ours.items()
            if key not in fields and not names <= found}
        for key, names in sorted(extra.items()):
            same = [other for other in missing if missing[other] & names]
            inner = [
                other for other in ours
                if not _mask(*other) & ~_mask(*key)]
            if same:
                yield Difference(
                    'bits', peripheral, where,
                    f"{' '.join(sorted(names))} {key}, ours {same[0]}",
                    group.items(missing[same[0]] & names), key, same[0])
                for other in same:
                    missing.pop(other)
            else:
                text = f"{' '.join(sorted(names))} {key}"
                if inner:
                    inner_names = sorted(
                        name for other in inner for name in ours[other])
                    text += f", ours {' '.join(inner_names[:4])}"
                yield Difference(
                    'extra', peripheral, where, text, group.items(names))
        for key, names in sorted(missing.items()):
            yield Difference(
                'missing', peripheral, where,
                f"{' '.join(sorted(names))} {key}", group.items(names))


def _is_similar(place, register, element):
    """Name of member is a part of our name: CR of DMA1_Stream0 is S0CR"""
    member = re.sub(r'\[\d+\]|\d+|x', '', place.name).upper()
    names = {
        re.sub(r'\d+', '', element.upper()),
        re.sub(r'\d+|x', '', register).upper()}
    return any(member in name or name in member for name in names)


def _member_name(name):
    """Name used in notes: DIEPTXF8 for DIEPTXF[8]"""
    return re.sub(r'[\[\]]', '', name).upper()


def _compare_registers(chip, header):
    ours = set()
    for peripheral in chip.peripherals.values():
        if not any(
                address == peripheral.base
                for _, address in header.instances.values()):
            yield Difference(
                'missing', peripheral.name, peripheral.name,
                f"no instance at {peripheral.base:#x}",
                {peripheral.name: [peripheral.name]})
        for register in peripheral.registers:
            # headers don't have other addresses of the same register
            ours.update(
                peripheral.base + offset for _, offset in register.aliases)
            unknown = []
            for element in register.elements():
                name, offset = element.name, element.address_offset
                ours.add(peripheral.base + offset)
                places = header.registers.get(peripheral.base + offset)
                where = f'{peripheral.name}.{name}'
                if not places:
                    unknown.append(name)
                    continue
                if not any(
                        _is_similar(place, register.name, name)
                        for place in places):
                    yield Difference(
                        'name', peripheral.name, where,
                        f"register {places[0].type_name}.{places[0].name}",
                        # one name is enough for the whole array: BTCR
                        {name: [where]}, frozenset({
                            _member_name(places[0].name),
                            places[0].name.partition('[')[0].upper()}))
                access = {place.access for place in places}
                if access != {'read-write'} and register.access not in access:
                    yield Difference(
                        'access', peripheral.name, where,
                        f"{' '.join(sorted(access))}, ours {register.access}",
                        {name: [where]})
            if unknown:
                yield Difference(
                    'missing', peripheral.name,
                    f'{peripheral.name}.{_label(unknown)}',
                    f"no register at {register.address_offset:#x}",
                    {name: [f'{peripheral.name}.{name}'] for name in unknown})
    # registers which at least one of our instances has: TIM6 doesn't have all
    # registers of TIM_TypeDef
    known = {
        (place.type_name, place.name) for address in ours
        for place in header.registers.get(address, ())}
    for address in sorted(header.registers.keys() - ours):
        place = header.registers[address][0]
        if (place.type_name, place.name) in known:
            continue
        bases = [
            peripheral for peripheral in chip.peripherals.values()
            if 0 <= address - peripheral.base < 0x100000]
        nearest = max(bases, key=lambda item: item.base, default=None)
        nearest = nearest.name if nearest else ''
        name = _member_name(place.name)
        yield Difference(
            'extra', nearest, f'{place.instance}.{place.name}',
            f"{place.type_name} at {address:#x}",
            # name of the instance is for peripherals which we don't have (TPIU)
            {name: [f'{nearest}.{name}', f'{place.instance}.{name}']})


def _compare_interrupts(chip, header):
    # header of a core doesn't have interrupts of the vendor
    if not header.interrupts:
        return
    ours = {
        number: name for peripheral in chip.all_peripherals.values()
        for name, number in peripheral.irq.items()}
    for number in sorted(ours.keys() | header.interrupts.keys()):
        name, our_name = header.interrupts.get(number), ours.get(number)
        where = f'irq {number}'
        if our_name is None:
            yield Difference(
                'extra', '', where, name,
                {name: [f'irq.{name.upper()}']})
        elif name is None:
            yield Difference(
                'missing', '', where, our_name,
                {our_name: [f'irq.{our_name}']})
        elif name.upper() != our_name:
            yield Difference(
                'name', '', where, f"{name}, ours {our_name}",
                {our_name: [f'irq.{our_name}']}, frozenset({name.upper()}))


def compare(chip, header):
    """List of all differences

    What an incomplete chip doesn't have at all is left out.
    """
    differences = [
        *_compare_registers(chip, header), *_compare_fields(chip, header),
        *_compare_interrupts(chip, header)]
    if not chip.incomplete:
        return differences
    bases = {peripheral.base for peripheral in chip.peripherals.values()}
    known = {
        name for name, (_, address) in header.instances.items()
        if address in bases}
    return [
        item for item in differences
        if item.kind != 'unused' and not (
            item.kind == 'extra' and (
                item.where.startswith('irq ') or ' at 0x' in item.text
                and item.where.partition('.')[0] not in known))]


def rename(pattern, new_name, name):
    """Name in the original by a rule of a note, None when it doesn't match

    Each * of the new name is the text of the next wildcard in the last part of
    the pattern.
    """
    head, dot, last = pattern.rpartition('.')
    name_head, name_dot, name = name.rpartition('.')
    if dot != name_dot or not fnmatch.fnmatchcase(name_head, head):
        return None
    expression = ''.join(
        {'*': '(.*)', '?': '(.)'}.get(part)
        or (part if part.startswith('[') else re.escape(part))
        for part in re.findall(r'\[[^\]]+\]|.', last))
    match = re.fullmatch(expression, name)
    if not match:
        return None
    texts = iter(match.groups())
    return re.sub(r'\*', lambda _: next(texts, '*'), new_name)


def _covers(note, difference, name):
    """True if the note describes the difference of one of its items"""
    kind = difference.kind
    if kind == 'name':
        for pattern, names in note.get('name', {}).items():
            names = [names] if isinstance(names, str) else names
            if any(
                    rename(pattern, new_name, name) in difference.header
                    for new_name in names):
                return True
        return False
    if kind == 'bits':
        lsb, width = difference.ours
        return any(
            fnmatch.fnmatchcase(name, pattern) and difference.header == (
                bits.get('lsb', lsb), bits.get('width', width))
            for pattern, bits in note.get('bits', {}).items())
    if kind == 'value':
        # constant which only the header has
        kind = 'extra'
    return any(
        fnmatch.fnmatchcase(name, pattern) for pattern in note.get(kind, ()))


def is_intended(chip, header_name, difference):
    """True if the difference is described in data"""
    def has_note(place):
        peripheral_name, _, name = place.partition('.')
        peripheral = chip.peripherals.get(peripheral_name)
        notes = [(note, place) for note in chip.original]
        if peripheral and name:
            notes += [(note, name) for note in peripheral.block.original]
        return any(
            _covers(note, difference, item_name) for note, item_name in notes
            if any(
                fnmatch.fnmatchcase(header_name, pattern)
                for pattern in note.get('header', ())))

    return bool(difference.items) and all(
        any(has_note(place) for place in places)
        for places in difference.items.values())


def main():
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.header',
        description="Compare our data with a CMSIS device header")
    parser.add_argument('header', help="file .h")
    parser.add_argument('chip', help="chip, or a core for a header of ARM")
    parser.add_argument(
        '--peripheral', default='.*', help="regular expression of our names")
    parser.add_argument(
        '--kind', action='append', choices=KINDS,
        help="only this kind of differences, can be repeated")
    parser.add_argument(
        '--all', action='store_true', help="print also intended differences")
    args = parser.parse_args()
    header_name = os.path.splitext(os.path.basename(args.header))[0]
    is_core = header_name.startswith('core_')
    with open(args.header, encoding='utf-8', errors='replace') as file:
        header = Header(file.read(), _cmsis.ALL_PRESENT if is_core else None)
    data = _reader.Data()
    if is_core and args.chip in data.core_names():
        chip = data.core(args.chip)
    else:
        chip = data.chip(args.chip)
        if is_core:
            chip = chip.core
            if chip is None:
                sys.exit(f"{args.chip}: core is not described yet")
    differences = [
        item for item in compare(chip, header)
        if re.fullmatch(args.peripheral, item.peripheral)
        and item.kind in (args.kind or KINDS)]
    unknown = [
        item for item in differences
        if not is_intended(chip, header_name, item)]
    print(
        f"{chip.name}: {len(differences) - len(unknown)} intended differences,"
        f" {len(unknown)} unknown")
    printed = differences if args.all else unknown
    for kind in KINDS:
        items = [item for item in printed if item.kind == kind]
        if items:
            print(f"{kind}: {len(items)}")
        for item in items:
            print(f"  {item.where}: {item.text}")
    return 1 if unknown else 0


if __name__ == '__main__':
    sys.exit(main())
