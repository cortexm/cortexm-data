"""Compare SVD exported from our data with the original from vendor

Registers are matched by address offset and fields by their lowest bit, so
a different name is one difference. Differences described by `original` in
data are intended and only counted, the rest is printed. Only peripherals
which are in our data are compared, missing ones are listed by name.

Not compared: descriptions, and constants (ST names them B_0x0, B_0x1, ...).
Write action is compared only when the original has it, ST never does.

Usage:
    python3 -m tools.compare ../svd-stm32/svd [CHIP ...]
"""

import argparse
import collections
import fnmatch
import glob
import os
import sys

from io_data import export as _export
from io_data import reader as _reader
from io_data import svd as _svd
from tools import header as _header

# attribute: values, None: item doesn't exist
Difference = collections.namedtuple(
    'Difference', 'peripheral register field attribute ours vendor')


def _number(element, tag, default='0'):
    return _svd.parse_int(_svd.text(element, tag, default))


def _name(element):
    """Name in upper case, as all names in our data"""
    return _svd.text(element, 'name').upper()


def _fields(register, access):
    write_action = _svd.text(register, 'modifiedWriteValues')
    return {
        _number(field, 'bitOffset'): {
            'name': _name(field),
            'width': _number(field, 'bitWidth', '1'),
            'access': _svd.text(field, 'access', access),
            'write_action': _svd.text(
                field, 'modifiedWriteValues', write_action)}
        for field in register.findall('fields/field')}


def _registers(peripheral):
    """Dict {offset: [(attributes, fields)]}"""
    result = collections.defaultdict(list)
    for register in peripheral.findall('registers/register'):
        access = _svd.text(register, 'access', 'read-write')
        result[_number(register, 'addressOffset')].append(({
            'name': _name(register),
            'size': _number(register, 'size', '32'),
            'access': access,
            'reset_value': _number(register, 'resetValue'),
        }, _fields(register, access)))
    return result


def peripherals(document):
    """Dict {name: (base, irq, registers)}, derivedFrom is resolved"""
    elements = {
        _svd.text(element, 'name'): element
        for element in document.peripherals()}
    result = {}
    for name, element in elements.items():
        source = element
        while (source.find('registers') is None
                and source.get('derivedFrom') in elements):
            source = elements[source.get('derivedFrom')]
        irq = {
            _svd.text(item, 'name'): _number(item, 'value')
            for item in element.findall('interrupt')}
        result[name.upper()] = (
            _number(element, 'baseAddress'), irq, _registers(source))
    return result


def _compare_attributes(ours, vendor, *where):
    for attribute, value in ours.items():
        if attribute == 'write_action' and vendor[attribute] is None:
            continue
        if value != vendor[attribute]:
            yield Difference(*where, attribute, value, vendor[attribute])


def _compare_items(ours, vendor, peripheral, register):
    """Compare fields of one register"""
    for key in sorted(ours.keys() | vendor.keys()):
        if key not in vendor:
            yield Difference(
                peripheral, register, ours[key]['name'], 'missing', key, None)
        elif key not in ours:
            yield Difference(
                peripheral, register, vendor[key]['name'], 'extra', None, key)
        else:
            yield from _compare_attributes(
                ours[key], vendor[key],
                peripheral, register, ours[key]['name'])


def _compare_registers(ours, vendor, peripheral):
    for offset in sorted(ours.keys() | vendor.keys()):
        our_items = list(ours.get(offset, ()))
        vendor_items = list(vendor.get(offset, ()))
        # the same name first, more registers can be at one address
        our_items.sort(key=lambda item: item[0]['name'])
        for our_attributes, our_fields in our_items:
            name = our_attributes['name']
            if not vendor_items:
                yield Difference(
                    peripheral, name, None, 'missing', offset, None)
                continue
            match = next(
                (item for item in vendor_items if item[0]['name'] == name),
                next(
                    # with prefix, and also suffix of one of alternatives
                    (item for item in vendor_items
                        if f'_{name}' in item[0]['name']),
                    # other name: the one with most of the same fields
                    max(vendor_items, key=lambda item: sum(
                        key in item[1]
                        and item[1][key]['name'] == field['name']
                        for key, field in our_fields.items()))))
            vendor_items.remove(match)
            yield from _compare_attributes(
                our_attributes, match[0], peripheral, name, None)
            yield from _compare_items(
                our_fields, match[1], peripheral, name)
        for attributes, _ in vendor_items:
            yield Difference(
                peripheral, attributes['name'], None, 'extra', None, offset)


def renamed(chip, svd_name):
    """Dict {our name: vendor name} of peripherals with another name

    Vendor name is a list when one peripheral is divided to more of them.
    """
    return {
        name: note['name']
        for name, peripheral in chip.peripherals.items()
        for note in peripheral.original
        # table has names of registers and fields
        if not isinstance(note.get('name', {}), dict)
        and _is_for(note, svd_name)}


def moved(chip, svd_name):
    """Dict {our name: {register: (vendor address offset, vendor name)}}

    These registers have wrong addresses in the original. Note is at the block
    (table of registers), or at the register, when also its name differs.
    """
    result = {}
    for name, peripheral in chip.peripherals.items():
        places = {}
        for note in peripheral.block.original:
            if 'address_offset' in note and _is_for(note, svd_name):
                places.update({
                    register: (offset, register)
                    for register, offset in note['address_offset'].items()})
        for register in peripheral.registers:
            for our_name, _ in register.places():
                for note, number in _item_notes(register, our_name):
                    if 'address_offset' in note and _is_for(note, svd_name):
                        vendor_name = note.get('name', our_name)
                        if number is not None:
                            vendor_name = _reader.numbered(vendor_name, number)
                        places[our_name] = note['address_offset'], vendor_name
        if places:
            result[name] = places
    return result


def _move(ours, vendor, offsets, peripheral):
    """Move vendor registers to our addresses, yield the differences"""
    places = {
        attributes['name']: offset
        for offset, items in ours.items() for attributes, _ in items}
    found = []
    # places can overlap, so all are removed before they are added again
    for name, (offset, vendor_name) in offsets.items():
        for item in list(vendor.get(offset, ())):
            # it can be with prefix, and other registers can be there, too
            if (name in places
                    and f'_{item[0]["name"]}'.endswith(f'_{vendor_name}')):
                vendor[offset].remove(item)
                found.append((name, offset, item))
    for name, offset, item in found:
        vendor[places[name]].append(item)
        yield Difference(
            peripheral, name, None, 'address_offset', places[name], offset)


def _join(parts):
    """One peripheral from its parts, base address is the one of the first"""
    base = parts[0][0]
    irq = {}
    registers = collections.defaultdict(list)
    for part_base, part_irq, part_registers in parts:
        irq.update(part_irq)
        for offset, items in part_registers.items():
            registers[part_base - base + offset] += items
    return base, irq, registers


def _split(vendor, bases):
    """Divide vendor peripheral to more of ours, each is up to the next one

    Dict bases has {our name: base address}. All interrupts are at the first
    one.
    """
    _, irq, registers = vendor
    first = vendor[0]
    result = {name: (base, {}, {}) for name, base in bases.items()}
    order = sorted(bases, key=bases.get)
    result[order[0]] = first, irq, {}
    for offset, items in registers.items():
        name = max(
            (name for name in order if bases[name] <= first + offset),
            key=bases.get, default=order[0])
        base = result[name][0]
        result[name][2][first + offset - base] = items
    return result


def compare(ours, vendor, names=None, offsets=None):
    """List of Difference between two SVD documents

    Dict names has vendor names of peripherals, when they differ from ours,
    and offsets has wrong addresses of vendor registers, the same as results
    of renamed() and moved().
    """
    ours, vendor = peripherals(ours), peripherals(vendor)
    result = []
    divided = collections.defaultdict(dict)
    for name, vendor_name in (names or {}).items():
        if isinstance(vendor_name, str) and name in ours:
            divided[vendor_name][name] = ours[name][0]
    # more our peripherals are one in the original, one of ours can have its name
    for vendor_name, bases in divided.items():
        if len(bases) > 1 and vendor_name in vendor:
            vendor.update(_split(vendor.pop(vendor_name), bases))
    for name, vendor_name in (names or {}).items():
        parts = [vendor_name] if isinstance(vendor_name, str) else vendor_name
        if len(parts) == 1 and len(divided[parts[0]]) > 1:
            if name in vendor and name != vendor_name:
                result.append(
                    Difference(name, None, None, 'name', name, vendor_name))
        elif all(part in vendor for part in parts):
            vendor[name] = _join([vendor.pop(part) for part in parts])
            result.append(
                Difference(name, None, None, 'name', name, vendor_name))
    blocks = {name.rstrip('0123456789')[:4] for name in ours}
    for name, (base, irq, registers) in ours.items():
        if name not in vendor:
            result.append(Difference(name, None, None, 'missing', base, None))
            continue
        vendor_base, vendor_irq, vendor_registers = vendor[name]
        result.extend(_compare_attributes(
            {'base': base, 'irq': irq},
            {'base': vendor_base, 'irq': vendor_irq}, name, None, None))
        if offsets and name in offsets:
            # more peripherals can have the same registers (derivedFrom)
            vendor_registers = collections.defaultdict(list, {
                offset: list(items)
                for offset, items in vendor_registers.items()})
            result.extend(
                _move(registers, vendor_registers, offsets[name], name))
        result.extend(_compare_registers(registers, vendor_registers, name))
    for name in vendor.keys() - ours.keys():
        # the same kind of peripheral which we don't have
        if name.rstrip('0123456789')[:4] in blocks:
            result.append(Difference(
                name, None, None, 'extra', None, vendor[name][0]))
    return result


def _item_notes(item, name, register_number=None):
    """Notes of register or field, with number of the given name in array

    Original can have the number of the register also in names of its fields:
    TEIF in C2ISR is TEIF2, the note is then `name = "TEIFx"`.
    """
    if not item.positions:
        for note in item.original:
            numbered = 'x' in str(note.get('name', ''))
            yield note, register_number if numbered else None
        return
    first = item.positions[0][0]
    for index, (number, _) in enumerate(item.positions):
        if _reader.numbered(item.name, number) == name:
            for note in item.original:
                if isinstance(note.get('reset_value'), list):
                    note = {**note, 'reset_value': note['reset_value'][index]}
                if 'step' in note:
                    note = {**note, 'address_offset': (
                        note['address_offset'] + index * note['step'])}
                # original can be numbered from another number
                if 'first' in note:
                    yield note, number + note['first'] - first
                else:
                    yield note, number


def _notes(chip, difference):
    """Notes `original` which can describe the difference, number in array"""
    for note in chip.original:
        yield note, None
    peripheral = chip.peripherals.get(difference.peripheral)
    if peripheral is None:
        return
    for note in (*peripheral.original, *peripheral.block.original):
        yield note, None
    for register in peripheral.registers:
        if difference.register not in (name for name, _ in register.places()):
            continue
        # vendor has access of fields mostly inherited from the register
        if (difference.field is None
                or difference.attribute in ('access', 'extra')):
            yield from _item_notes(register, difference.register)
        number = next((
            number for number, _ in register.positions
            if _reader.numbered(register.name, number) == difference.register
        ), None)
        for field in register.fields:
            if difference.field in (name for name, _ in field.expand()):
                yield from _item_notes(field, difference.field, number)


def _is_for(note, svd_name):
    return any(
        fnmatch.fnmatchcase(svd_name, pattern)
        for pattern in note.get('svd', ()))


def _matches(name, pattern):
    """REGISTER or REGISTER.FIELD, wildcards don't match the dot"""
    names, patterns = name.split('.'), pattern.split('.')
    return len(names) == len(patterns) and all(
        map(fnmatch.fnmatchcase, names, patterns))


def _covers_rule(rules, difference):
    """Rules for more registers and fields: table {pattern: vendor value}"""
    name = '.'.join(filter(None, (difference.register, difference.field)))
    for pattern, value in rules.items():
        if difference.attribute == 'name':
            names = [value] if isinstance(value, str) else value
            if difference.vendor in (
                    _header.rename(pattern, new_name, name)
                    for new_name in names):
                return True
        elif value == difference.vendor and (
                _matches(name, pattern)
                # access of a register is inherited by its fields
                or difference.attribute == 'access'
                and _matches(difference.register or '', pattern)):
            return True
    return False


def _covers(note, number, svd_name, difference):
    if not _is_for(note, svd_name):
        return False
    attribute = difference.attribute
    if (attribute == 'name' and 'prefix' in note
            and difference.register and not difference.field):
        # all registers of the peripheral have a prefix in the original
        if difference.vendor == note['prefix'] + difference.ours:
            return True
    if attribute not in note:
        return False
    if attribute == 'missing':
        if isinstance(note['missing'], list):
            name = '.'.join(filter(None, (
                difference.register, difference.field)))
            return any(_matches(name, pattern) for pattern in note['missing'])
        return note['missing'] is True
    if attribute == 'extra':
        # field is REGISTER.FIELD
        name = '.'.join(filter(None, (
            difference.register, difference.field))) or difference.peripheral
        return any(
            fnmatch.fnmatchcase(name, pattern) for pattern in note['extra'])
    # table of interrupts is a value
    if attribute != 'irq' and isinstance(note[attribute], dict):
        return _covers_rule(note[attribute], difference)
    if attribute == 'name' and number is not None:
        # original can have only one item instead of the array
        return difference.vendor in (
            note['name'], _reader.numbered(note['name'], number))
    return note[attribute] == difference.vendor


def is_intended(chip, svd_name, difference):
    """True if the difference is described in data"""
    return any(
        _covers(note, number, svd_name, difference)
        for note, number in _notes(chip, difference))


def _format(value):
    return f'{value:#x}' if isinstance(value, int) else str(value)


def main():
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.compare',
        description="Compare our data with SVD files from vendor")
    parser.add_argument('svd_dir', help="directory with SVD files")
    parser.add_argument(
        'chips', nargs='*', help="default: all chips which are not imported")
    args = parser.parse_args()
    data = _reader.Data()
    failed = False
    for name in args.chips or [
            name for name in data.chip_names()
            if not data.chip(name).imported]:
        chip = data.chip(name)
        paths = glob.glob(
            os.path.join(args.svd_dir, '**', f'{chip.svd}.svd'),
            recursive=True)
        if len(paths) != 1:
            sys.exit(f"{name}: {len(paths)} SVD files found")
        differences = compare(
            # SVD files of ST don't have peripherals of the core
            _export.export(chip, core=False), _svd.load(paths[0]),
            renamed(chip, chip.svd), moved(chip, chip.svd))
        unknown = [
            item for item in differences
            if not is_intended(chip, chip.svd, item)]
        print(
            f"{name}: {len(chip.peripherals)} peripherals,"
            f" {len(differences) - len(unknown)} intended differences,"
            f" {len(unknown)} unknown")
        for item in unknown:
            where = '.'.join(filter(None, item[:3]))
            print(
                f"  {where} {item.attribute}: ours {_format(item.ours)},"
                f" vendor {_format(item.vendor)}")
        failed = failed or bool(unknown)
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
