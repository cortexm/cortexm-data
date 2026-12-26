"""Draft of a block from a vendor SVD file and text of a reference manual

SVD and the manual are two sources with different errors. What is the same in
both of them is taken, otherwise the manual wins, but only when its register
was read completely: each bit with a type of access belongs to a field. PDF
text is not reliable, so without that the SVD is used. The difference is noted
in `original` and listed in comments, only these places need a look.

Usage:
    python3 -m tools.draft ../svd-stm32/svd STM32H743 CEC \\
        --manual ../_doc/stm32/RM0433_H743.txt
    python3 -m tools.draft ../svd-stm32/svd STM32H743 --check \\
        --manual ../_doc/stm32/RM0433_H743.txt

The first form prints TOML. The second one makes drafts of all peripherals
which are already in our data and compares them, so it says how reliable the
drafts are. Constants are not in the draft, SVD doesn't have usable names.
"""

import argparse
import collections
import dataclasses
import glob
import os
import re
import sys

from cortexm_data import reader as _reader
from cortexm_data import svd as _svd
from tools import manual as _manual

_ACCESS = {
    'r': 'read-only', 'rc_r': 'read-only', 'rs_r': 'read-only',
    'rh': 'read-only', 'w': 'write-only'}
# 40   General-purpose timers (TIM12/TIM13/TIM14)
_TITLE = re.compile(r'^\s*(\d{1,2})\s{2,}[A-Z][^.]*\(([^()]+)\)\s*$')
# part of fields which must be the same, to use a chapter of the manual
_MIN_SCORE = 0.4


@dataclasses.dataclass
class Field:
    """Field from one source, or merged one"""
    name: str
    lsb: int
    width: int
    access: str | None = None
    write_action: str | None = None
    description: str = ''
    notes: dict = dataclasses.field(default_factory=dict)

    @property
    def mask(self):
        """Bits of the field"""
        return ((1 << self.width) - 1) << self.lsb


@dataclasses.dataclass
class Register:
    """Register from one source, or merged one"""
    name: str
    offset: int
    fields: list
    reset: int | None = 0
    size: int = 32
    description: str = ''
    # all bits of the table in the manual are in fields
    complete: bool = True
    # name in the manual with a place of number: CxISR
    array: str | None = None
    notes: dict = dataclasses.field(default_factory=dict)


def _number(element, tag, default='0'):
    return _svd.parse_int(_svd.text(element, tag, default))


def _description(element):
    return ' '.join((_svd.text(element, 'description') or '').split())


def from_svd(document, name):
    """Tuple (base address, interrupts, registers) of peripheral in SVD"""
    elements = {
        _svd.text(element, 'name').upper(): element
        for element in document.peripherals()}
    element = source = elements[name]
    while source.find('registers') is None and source.get('derivedFrom'):
        source = elements[source.get('derivedFrom').upper()]
    prefixes = re.compile(rf"(?:{name}|{name.rstrip('0123456789')}x?)_")
    registers = []
    for item in source.findall('registers/register'):
        access = _svd.text(item, 'access', 'read-write')
        registers.append(Register(
            name=prefixes.sub('', _svd.text(item, 'name').upper(), count=1),
            offset=_number(item, 'addressOffset'),
            size=_number(item, 'size', '32'),
            reset=_number(item, 'resetValue'),
            description=_description(item),
            fields=[
                Field(
                    name=_svd.text(field, 'name').upper(),
                    lsb=_number(field, 'bitOffset'),
                    width=_number(field, 'bitWidth', '1'),
                    access=_svd.text(field, 'access', access),
                    description=_description(field))
                for field in item.findall('fields/field')]))
    irq = {
        _svd.text(item, 'name'): _number(item, 'value')
        for item in element.findall('interrupt')}
    return _number(element, 'baseAddress'), irq, registers


def _manual_fields(register):
    """Fields of a register read by tools.manual, with access of their bits"""
    fields = []
    for item in register['fields']:
        types = [
            register['access'].get(bit)
            for bit in range(item['lsb'], item['lsb'] + item['width'])]
        known = {kind for kind in types if kind}
        access = write_action = None
        if known:
            accesses = {_ACCESS.get(kind, 'read-write') for kind in known}
            access = accesses.pop() if len(accesses) == 1 else 'read-write'
            actions = {_manual._ACCESS[kind] for kind in known}
            write_action = actions.pop() if len(actions) == 1 else None
        if item['width'] > 0:
            fields.append(Field(
                item['name'], item['lsb'], item['width'], access,
                write_action))
    return fields


def _is_complete(fields, table):
    """True if fields agree with the table of register, bits with a type

    Table can have only one type below a wide field.
    """
    used = 0
    for field in fields:
        if used & field.mask or not table & field.mask:
            return False
        used |= field.mask
    return bool(fields) and not table & ~used


def _divide(field, vendor):
    """Fields of an array which is only one field in the manual

    SOF[15:0] is SOF0 to SOF15, SMPx[2:0] in bits 29:0 is SMP0 to SMP9 and MRx
    in bit 25 is MR25. The manual doesn't say more, so width of one item and
    its number are from SVD, which must have there only numbered fields.
    """
    is_array = field.name[-1] in 'XN' and len(field.name) > 1
    parts = []
    for part in vendor.fields:
        if part.mask & field.mask:
            match = re.fullmatch(r'(.*?)(\d+)', part.name)
            if not match or part.mask & ~field.mask:
                return [field]
            parts.append((part, match[1], int(match[2])))
    if (not parts or len(parts) < 2 and not is_array
            or len({part.width for part, _, _ in parts}) != 1):
        return [field]
    width = parts[0][0].width
    if field.width % width:
        return [field]
    # number of the item in the lowest bits, SVD can have some of them wrong
    first, count = collections.Counter(
        number - (part.lsb - field.lsb) // width
        for part, _, number in parts).most_common(1)[0]
    is_covered = sum(part.mask for part, _, _ in parts) == field.mask
    if first < 0 or count * 2 <= len(parts) or not (is_array or is_covered):
        return [field]
    name = field.name
    if is_array:
        name = name[:-1]
        if parts[0][1] != name and parts[0][1].startswith(name):
            # WKUPn: WKUPF1
            name = parts[0][1]
    return [
        dataclasses.replace(
            field, name=f'{name}{first + index}',
            lsb=field.lsb + index * width, width=width)
        for index in range(field.width // width)]


def read_titles(lines):
    """Dict {chapter: names of peripherals in its title}"""
    result = {}
    for line in lines:
        match = _TITLE.match(line)
        if match:
            words = re.findall(r'[A-Z][A-Z0-9]+|\bto\b', match[2])
            names = set(words) - {'to'}
            for first, word, last in zip(words, words[1:], words[2:]):
                if word == 'to':
                    # TIM2 to TIM5
                    base = first.rstrip('0123456789')
                    names |= {
                        f'{base}{number}' for number in range(
                            int(first[len(base):] or 0),
                            int(last[len(base):] or 0) + 1)}
            result.setdefault(match[1], set()).update(names)
    return result


def from_manual(registers):
    """Dict {(chapter, prefix): [Register]} from result of tools.manual"""
    result = collections.defaultdict(list)
    for item in registers:
        if item['offset'] is None:
            continue
        fields = _manual_fields(item)
        table = sum(1 << bit for bit in item['access'])
        reset, mask = (
            _manual._reset(item['reset'])
            if item['reset'] and not item['more_resets'] else (None, 0))
        places = item['positions'] or ((None, item['offset']),)
        heading = item['heading'].replace('y', 'x')
        chapter = item['section'].rpartition('.')[0]
        for number, offset in places:
            name = item['name']
            if number is not None and 'x' in heading:
                name = heading.replace('x', str(number)).upper()
            result[chapter, item['prefix']].append(Register(
                name=name, offset=offset,
                fields=[dataclasses.replace(field) for field in fields],
                reset=reset if mask == 0xFFFFFFFF else None,
                complete=_is_complete(fields, table),
                array=heading if number is not None else None))
    return result


def _pairs(vendor, manual):
    """Pairs of registers from both sources, None when it is only in one"""
    rest = collections.defaultdict(list)
    for register in manual:
        rest[register.offset].append(register)
    result = []
    for register in vendor:
        # alternatives have the same address, sometimes also the same name
        found = max(
            rest[register.offset], default=None, key=lambda item: (
                len(_keys(item) & _keys(register)),
                item.name == register.name))
        if found:
            rest[register.offset].remove(found)
        result.append((register, found))
    offsets = {register.offset for register in vendor}
    return result + [
        (None, register) for offset, items in rest.items()
        for register in items if offset not in offsets]


def _keys(register):
    return {(field.lsb, field.width, field.name) for field in register.fields}


def _score(vendor, registers, only_common=False):
    """Part of fields which are the same in both sources"""
    same = total = 0
    for first, second in _pairs(vendor, registers):
        if only_common and not (first and second):
            continue
        if first and second:
            fields = [
                part for field in second.fields
                for part in _divide(field, first)]
            second = dataclasses.replace(second, fields=fields)
            same += len(_keys(first) & _keys(second))
        total += max(
            len(item.fields) or 1 for item in (first, second) if item)
    return same / total if total else 0


def find_chapter(vendor, chapters, name, titles):
    """Tuple (score, key, registers) of the most similar chapter

    When some chapters have this peripheral in the title, only they are used:
    TIM12 is in SVD as a copy of TIM2. Other sections of the same chapter are
    added, when they have registers which are missing (FMC, ETH). Score is only
    of registers which are in both sources, one of them can have more.
    """
    base = name.rstrip('0123456789')
    keys = list(chapters)
    for wanted in (name, base):
        named = [
            key for key in chapters
            if wanted in titles.get(key[0].partition('.')[0], ())]
        if named:
            keys = named
            break
    scores = {key: _score(vendor, chapters[key]) for key in keys}
    best = max(scores, key=scores.get, default=None)
    if best is None:
        return 0, None, []
    registers = list(chapters[best])
    known = {register.offset for register in vendor}
    for key in keys:
        if key == best or key[0].partition('.')[0] != best[0].partition(
                '.')[0] or key[1] != best[1]:
            continue
        added = [
            register for register in chapters[key]
            if register.offset in known]
        used = {register.offset for register in registers}
        # the same offsets are another peripheral
        if added and not any(register.offset in used for register in added):
            registers += added
    return _score(vendor, registers, only_common=True), best, registers


def _merge_fields(vendor, manual, report):
    """Fields of one register, manual was read completely"""
    result = []
    rest = {field.lsb: field for field in vendor.fields}
    fields = [
        part for field in manual.fields for part in _divide(field, vendor)]
    for field in fields:
        old = rest.pop(field.lsb, None)
        notes = {}
        if old is None:
            notes['missing'] = True
        else:
            for key in ('name', 'width', 'access'):
                ours, theirs = getattr(field, key), getattr(old, key)
                if ours is not None and ours != theirs:
                    notes[key] = theirs
        if notes:
            report.append(f'{manual.name}.{field.name}: SVD {notes}')
        result.append(dataclasses.replace(
            field, access=field.access or (old and old.access),
            description=old.description if old else '', notes=notes))
    extra = [field.name for field in rest.values()]
    if extra:
        report.append(f"{manual.name}: only in SVD {' '.join(extra)}")
    return result, extra


def merge(vendor, manual):
    """Tuple (registers, report), registers are Register from both sources"""
    result = []
    report = []
    for old, new in _pairs(vendor, manual):
        if new is None:
            if manual:
                report.append(f'{old.name}: not found in the manual')
            result.append(old)
            continue
        if old is None:
            report.append(f'{new.name}: not in SVD')
            new.notes['missing'] = True
            result.append(new)
            continue
        register = dataclasses.replace(old, array=new.array)
        if new.complete:
            register.fields, extra = _merge_fields(old, new, report)
            if extra:
                register.notes = {'extra': [
                    f'{new.name}.{name}' for name in extra]}
            if new.name != old.name:
                register.name = new.name
                register.notes = {**register.notes, 'name': old.name}
                report.append(f'{new.name}: SVD {old.name}')
        else:
            report.append(f'{old.name}: not read completely, SVD is used')
            # types of access are right also without the fields
            actions = {field.lsb: field for field in new.fields}
            for field in register.fields:
                other = actions.get(field.lsb)
                if other and other.width == field.width:
                    field.write_action = other.write_action
        if new.reset is not None and new.reset != old.reset:
            register.reset = new.reset
            register.notes = {**register.notes, 'reset_value': old.reset}
            report.append(
                f'{register.name}: reset {new.reset:#x}, SVD {old.reset:#x}')
        result.append(register)
    return result, report


def _templates(name):
    """Tuples (name with x instead of number, number)"""
    return [
        (f'{name[:match.start()]}x{name[match.end():]}', int(match[0]))
        for match in re.finditer(r'\d+', name)]


def _is_regular(numbers, places):
    steps = {second - first for first, second in zip(places, places[1:])}
    return (
        len(steps) == 1 and min(steps) > 0
        and numbers == list(range(numbers[0], numbers[0] + len(numbers))))


def _group(items, place, key):
    """List of (template, numbers, items), arrays have more than one item

    Items of an array have the same key and regular places.
    """
    groups = collections.defaultdict(list)
    for item in items:
        for template, number in _templates(item.name):
            groups[template].append((number, item))
    used = set()
    arrays = {}
    for template, members in sorted(
            groups.items(), key=lambda group: -len(group[1])):
        members = sorted(
            (member for member in members if id(member[1]) not in used),
            key=lambda member: member[0])
        if len(members) < 2:
            continue
        numbers = [number for number, _ in members]
        if (not _is_regular(numbers, [place(item) for _, item in members])
                or len({key(item, number) for number, item in members}) > 1):
            continue
        used.update(id(item) for _, item in members)
        arrays[id(members[0][1])] = (
            template, numbers, [item for _, item in members])
    result = []
    for item in items:
        if id(item) in arrays:
            result.append(arrays[id(item)])
        elif id(item) not in used:
            result.append((item.name, None, [item]))
    return result


def _field_key(field, _):
    return field.width, field.access, field.write_action


def _register_key(register, _):
    return frozenset(
        (field.lsb, field.width, field.access, field.write_action, field.name)
        for field in register.fields)


def _without_number(register):
    """Register whose fields have its number in names: TEIF2 in C2ISR

    The number is removed, only when all fields have it.
    """
    for _, number in _templates(register.name):
        names = [
            re.sub(rf'(?<!\d){number}(?!\d)', '', field.name)
            for field in register.fields]
        if names and len(set(names)) == len(names) and all(
                name and name != field.name
                for name, field in zip(names, register.fields)):
            return dataclasses.replace(register, fields=[
                dataclasses.replace(field, name=name)
                for name, field in zip(names, register.fields)])
    return register


def _value(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return f"[{', '.join(_value(item) for item in value)}]"
    return '"{}"'.format(value.replace('\\', '\\\\').replace('"', "'"))


def _notes(items, chip):
    """Text of `original`, empty when items of an array have different ones"""
    notes = [
        {key: value for key, value in item.notes.items()} for item in items]
    if len(items) > 1:
        for note in notes:
            note.pop('name', None)
    if not notes[0] or any(note != notes[0] for note in notes):
        return ''
    text = ', '.join(
        f'{key} = {value:#x}' if key == 'reset_value'
        else f'{key} = {_value(value)}' for key, value in notes[0].items())
    return f'original = [{{ svd = ["{chip}"], {text} }}]'


def _field_lines(fields, register_access, chip):
    for name, numbers, items in _group(
            fields, lambda field: field.lsb, _field_key):
        first = items[0]
        bits = [f'lsb = {first.lsb}']
        if first.width > 1:
            bits.append(f'width = {first.width}')
        if numbers:
            step = items[1].lsb - first.lsb
            bits.append(f'count = {len(items)}')
            if step != first.width:
                bits.append(f'step = {step}')
            if numbers[0]:
                bits.append(f'first = {numbers[0]}')
            # number at the end is the default
            name = name.removesuffix('x')
        parts = [f"bits = {{ {', '.join(bits)} }}"]
        if first.access and first.access != register_access:
            parts.append(f'access = "{first.access}"')
        if first.write_action:
            parts.append(f'write_action = "{first.write_action}"')
        if first.description:
            parts.append(f'description = {_value(first.description)}')
        notes = _notes(items, chip)
        if notes:
            parts.append(notes)
        yield f"{name} = {{ {', '.join(parts)} }}"


def to_toml(registers, chip):
    """Lines of TOML, registers and fields are joined to arrays"""
    registers = sorted(
        map(_without_number, registers), key=lambda register: register.offset)
    names = {}
    for name, numbers, items in _group(
            registers, lambda register: register.offset, _register_key):
        first = items[0]
        other = names.setdefault(first.offset, name)
        accesses = {field.access for field in first.fields}
        access = accesses.pop() if len(accesses) == 1 else 'read-write'
        yield ''
        yield f'[{name}]'
        if first.description:
            yield f'description = {_value(first.description)}'
        yield f'address_offset = {first.offset:#04x}'
        if other != name:
            yield f'alternative = "{other}"'
        if numbers:
            yield f'count = {len(items)}'
            if numbers[0]:
                yield f'first = {numbers[0]}'
            step = items[1].offset - first.offset
            if step != first.size // 8:
                yield f'step = {step:#x}'
        if first.size != 32:
            yield f'size = {first.size}'
        if access and access != 'read-write':
            yield f'access = "{access}"'
        resets = [item.reset or 0 for item in items]
        if len(set(resets)) > 1:
            yield f"reset_value = [{', '.join(f'{i:#x}' for i in resets)}]"
        elif resets[0]:
            yield f'reset_value = {resets[0]:#010x}'
        notes = _notes(items, chip)
        if notes:
            yield notes
        yield from _field_lines(first.fields, access or 'read-write', chip)


def _load(svd_dir, chip):
    paths = glob.glob(
        os.path.join(svd_dir, '**', f'{chip}.svd'), recursive=True)
    if len(paths) != 1:
        sys.exit(f'{chip}: {len(paths)} SVD files found')
    return _svd.load(paths[0])


def _facts(registers):
    """Dict {(offset, lsb): (name, width, access)} and {offset: reset}"""
    fields = {}
    for register in registers:
        for field in register.fields:
            fields.setdefault((register.offset, field.lsb), set()).add(
                (field.name, field.width, field.access))
    return fields, {
        register.offset: register.reset for register in registers}


def _our_registers(peripheral):
    result = []
    for array in peripheral.registers:
        for register in array.elements():
            for _, offset in register.places():
                result.append(Register(
                    name=register.name, offset=offset,
                    reset=register.reset_value if register.reset_mask
                    == (1 << register.size) - 1 else None,
                    fields=[
                        Field(name, lsb, field.width, field.access)
                        for field in register.fields
                        for name, lsb in field.expand()]))
    return result


def _errors(registers, ours):
    """Counter of differences from our data"""
    fields, resets = _facts(registers)
    our_fields, our_resets = _facts(ours)
    result = collections.Counter(fields=len(our_fields))
    for key in fields.keys() | our_fields.keys():
        first, second = fields.get(key), our_fields.get(key)
        if first is None:
            result['missing'] += 1
        elif second is None:
            result['extra'] += 1
        elif not first & second:
            for index, name in enumerate(('name', 'width', 'access')):
                result[name] += not (
                    {item[index] for item in first}
                    & {item[index] for item in second})
    result['registers'] = len(our_resets)
    result['reset'] = sum(
        value is not None and resets.get(offset, value) != value
        for offset, value in our_resets.items())
    return result


def _check(document, chip, chapters, titles):
    """Print differences of drafts from our reviewed data"""
    columns = (
        'fields', 'missing', 'extra', 'name', 'width', 'access', 'registers',
        'reset')
    totals = {'SVD': collections.Counter(), 'draft': collections.Counter()}
    addresses = {
        _number(element, 'baseAddress'): _svd.text(element, 'name').upper()
        for element in document.peripherals()}
    print(f"{'':<24}{'':<7}{' '.join(f'{name:>9}' for name in columns)}")
    seen = set()
    for name, peripheral in chip.peripherals.items():
        if peripheral.block.name in seen or peripheral.base not in addresses:
            continue
        seen.add(peripheral.block.name)
        _, _, vendor = from_svd(document, addresses[peripheral.base])
        score, key, registers = find_chapter(vendor, chapters, name, titles)
        if score >= _MIN_SCORE:
            registers, _ = merge(vendor, registers)
        else:
            registers = vendor
        ours = _our_registers(peripheral)
        for source, items in (('SVD', vendor), ('draft', registers)):
            errors = _errors(items, ours)
            totals[source].update(errors)
            print(
                f"{name if source == 'SVD' else f'  {score:.2f} {key}':<24}"
                f"{source:<7}"
                f"{' '.join(f'{errors[item]:>9}' for item in columns)}")
    for source, errors in totals.items():
        print(
            f"{'total':<24}{source:<7}"
            f"{' '.join(f'{errors[item]:>9}' for item in columns)}")


def main():
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.draft',
        description="Draft of a block from SVD and a reference manual")
    parser.add_argument('svd_dir', help="directory with SVD files")
    parser.add_argument('chip')
    parser.add_argument('peripheral', nargs='?', help="name in SVD")
    parser.add_argument('--manual', help="output of pdftotext -layout")
    parser.add_argument(
        '--check', action='store_true', help="compare drafts with our data")
    args = parser.parse_args()
    if bool(args.peripheral) == args.check:
        parser.error("either a peripheral or --check is needed")
    chapters, titles = {}, {}
    if args.manual:
        with open(args.manual, encoding='utf-8', errors='replace') as text:
            lines = list(text)
        chapters = from_manual(_manual.read(lines, '[A-Z][A-Za-z0-9]*'))
        titles = read_titles(lines)
    document = _load(args.svd_dir, args.chip)
    if args.check:
        _check(document, _reader.Data().chip(args.chip), chapters, titles)
        return
    base, irq, registers = from_svd(document, args.peripheral)
    score, key, found = find_chapter(
        registers, chapters, args.peripheral, titles)
    report = []
    if score >= _MIN_SCORE:
        registers, report = merge(registers, found)
        print(f"# manual {key[0]} {key[1]}, {score:.0%} of fields are the same")
    elif args.manual:
        print(f"# not found in the manual, the best is {key}: {score:.0%}")
    print(f'# base = {base:#x}, irq = {irq}')
    for line in report:
        print(f'# {line}')
    for line in to_toml(registers, args.chip):
        print(line)


if __name__ == '__main__':
    main()
