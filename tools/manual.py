"""Registers in text of a reference manual, and their comparison with our data

Text is extracted from PDF by `pdftotext -layout RM0433.pdf RM0433.txt`.
Manuals are copyrighted, they are never in this repository.

Usage:
    python3 -m tools.manual ../_doc/stm32/RM0433_H743.txt PWR
    python3 -m tools.manual ../_doc/stm32/RM0433_H743.txt PWR --chip STM32H743

The first form lists registers, their fields and values of fields. With --chip
peripherals which have all registers of the given prefix are compared: names,
bits, address offsets, reset values and write actions. PDF text is not
reliable, so each difference must be looked up in the manual.

Types of access (rc_w1, rs, ...) are below the bits in the table of register,
each belongs to the nearest number of bit. The manual has sometimes only rw
there, although its text says that writing 1 clears the bit, so our write
action which isn't in the table is not reported.
"""

import argparse
import re

from io_data import reader as _reader

# number with two digits at the end can be followed by only one space
_SECTION = re.compile(r'^\s*(\d+\.\d+\.\d+)(?:\s{2,}\S|(?<=\.\d\d) [A-Z])')
_BITS = re.compile(
    r'^\s*Bits? (\d+)(?::(\d+))?\s+([A-Z][A-Za-z0-9_]*)'
    r'(?:\s?\[[\d:]+\])?\s*:?\s*(.*)$')
# descriptions of fields, also of reserved ones, are behind the table
_BITS_LINE = re.compile(r'^\s*Bits? \d')
# Bits 27, 21, 11, 5 TCIF[3:0]: single bits, numbered from the highest one
_BIT_LIST = re.compile(
    r'^\s*Bits? (\d+(?::\d+)?(?:, ?\d+(?::\d+)?)+)\s+([A-Za-z][A-Za-z0-9_]*)'
    r'\s?\[(\d+):(\d+)\]\s*:?\s*(.*)$')
_VALUE = re.compile(r'^\s*(0x[0-9A-F]+|[01]{1,8})\s?:\s*(.*)$')
_RESET = re.compile(r'Reset value:?\s*(0x[0-9A-Fa-fXx ]+)', re.IGNORECASE)
# each register of an array has its own one: 0x0000 30DB, 0x0000 30D2
_MORE_RESETS = re.compile(
    r'Reset value:?\s*0x[0-9A-F ]+,.*0x', re.IGNORECASE)
_OFFSET = re.compile(
    r'Address offset(?: for \w+)?:?\s*(0x[0-9A-Fa-f]+)', re.IGNORECASE)
# array of registers: 0x010 + 0x18 * x, (x = 0 to 7), or with (y-1)
_ARRAY = re.compile(
    r'Address offset:?\s*(0x[0-9A-F]+)\s*\+\s*(0x[0-9A-F]+)\s*\*\s*'
    r'\(?([xy])\s*(-\s*1\s*\))?[\s,(]*(?:where\s+)?\3\s*=\s*(\d+) to (\d+)',
    re.IGNORECASE)
# name of register can be on the next line
_HEAD_LINES = 3
# types of access in table of register, None: without write action. RM0433 has
# also rc1 (EXTI) and rw1 (RCC), RM0090 has rc_ and w1 in two lines.
_ACCESS = {
    'r': None, 'w': None, 'rw': None, 'rh': None, 'rwh': None, 'rwo': None,
    'rc_r': None, 'rs_r': None, 'rc_w': None, 'rt_w': None, 'rt_w1': None,
    'rc_': None, 'w1': 'oneToClear', 'rc1': 'oneToClear',
    'rc_w1': 'oneToClear', 'rc_w0': 'zeroToClear', 'rs': 'oneToSet',
    'rw1': 'oneToSet', 't': 'oneToToggle'}
# our description of a field which needs write action
_WRITING = re.compile(r'\bwriting [01]\b', re.IGNORECASE)


def _bit_columns(line):
    """Dict {position in line: number of bit}, empty for other lines"""
    words = line.split()
    if len(words) < 8 or not all(word.isdecimal() for word in words):
        return {}
    bits = [int(word) for word in words]
    if bits[0] > 31 or any(
            high <= low for high, low in zip(bits, bits[1:])):
        return {}
    return {
        (match.start() + match.end()) / 2: bit
        for match, bit in zip(re.finditer(r'\S+', line), bits)}


def _bit_access(line, columns):
    """Types of access from one line of table: list of tuples (bit, type)"""
    words = list(re.finditer(r'\S+', line))
    if not columns or not words or any(
            match[0] not in _ACCESS and match[0] != 'Res.'
            for match in words):
        return []
    result = []
    for match in words:
        if match[0] in _ACCESS:
            center = (match.start() + match.end()) / 2
            nearest = min(columns, key=lambda column: abs(column - center))
            result.append((columns[nearest], match[0]))
    return result


def _positions(line):
    """Array of registers as in our data: tuples (number, address offset)"""
    match = _ARRAY.search(line)
    if not match:
        return ()
    base, step = int(match[1], 16), int(match[2], 16)
    if match[4]:
        base -= step
    return tuple(
        (number, base + step * number)
        for number in range(int(match[5]), int(match[6]) + 1))


def _bit_list(match):
    """Fields from the list of bits

    Bits 27, 21, 11, 5 TCIF[3:0] is an array TCIF3 to TCIF0. When some of them
    are adjacent, it is one field in more parts: 24, 14:12 OC2M[3:0] is OC2M
    (the lowest part) and OC2M_3.
    """
    bits = []
    for item in match[1].split(','):
        high, _, low = item.strip().partition(':')
        bits += range(int(high), int(low or high) - 1, -1)
    number = int(match[3])
    if number - int(match[4]) + 1 != len(bits):
        return []
    # lists [the highest number, the lowest number, lsb]
    parts = []
    for lsb in bits:
        if parts and parts[-1][2] == lsb + 1:
            parts[-1][1:] = [number, lsb]
        else:
            parts.append([number, number, lsb])
        number -= 1
    is_array = len(parts) == len(bits)
    fields = []
    for index, (high, low, lsb) in enumerate(parts):
        name = match[2].upper()
        if is_array:
            name += f'{low}'
        elif index < len(parts) - 1:
            name += f'_{high}' if high == low else f'_{high}_{low}'
        fields.append({
            'lsb': lsb, 'width': high - low + 1, 'name': name,
            'title': match[5].strip(), 'values': []})
    return fields


def _is_heading(lines, number):
    """Heading without own section is followed by the address offset"""
    for line in lines[number + 1:number + _HEAD_LINES + 1]:
        if line.strip():
            return bool(_OFFSET.match(line.strip()))
    return False


def read(lines, prefix):
    """List of registers: dict with name, section, offset, reset, fields

    Heading is the name as it is in the manual (CxISR), prefix is the real one
    (prefix in the argument is a regular expression). Array of registers has
    also positions, the same as in our data. Field is dict with lsb, width,
    name, title and values, in registers with x in their names also plain_name
    without x. Access is dict {bit: type}. When is_reference is set, the manual
    describes fields at another register.
    More registers can be in one section (ETH), then only their headings divide
    them.
    """
    lines = list(lines)
    # instances can be behind: (TIMx_CR1)(x = 2 to 5)
    head = re.compile(
        rf'\((?P<prefix>{prefix})_(?P<name>[A-Za-z0-9_]+)(?:,\s*x\s*=[^)]*)?\)'
        r'\s*(?:\(x\s*=[^)]*\))?\s*(?P<rest>.*)$')
    registers = []
    register = section = None
    # position of bits in the table of register, None behind the table
    columns = None
    for number, line in enumerate(lines):
        match = _SECTION.match(line)
        if match and '. . .' not in line:
            section, start, register = match[1], number, None
        is_start = (
            section and register is None and number - start < _HEAD_LINES)
        match = head.search(line)
        if is_start or section and match and _is_heading(lines, number):
            if match and not match['rest']:
                # number is also y in manuals: OFRy
                name = match['name'].replace('y', 'x').upper()
                register = {
                    'name': name, 'prefix': match['prefix'],
                    'heading': match['name'], 'section': section,
                    'offset': None, 'positions': (), 'reset': None,
                    'more_resets': False, 'fields': [], 'access': {},
                    'is_reference': False}
                registers.append(register)
                columns = {}
            continue
        if register is None:
            continue
        if _BITS_LINE.match(line):
            columns = None
        if columns is not None:
            columns = _bit_columns(line) or columns
            register['access'].update(_bit_access(line, columns))
        match = _OFFSET.search(line)
        if match and register['offset'] is None:
            register['offset'] = int(match[1], 16)
            register['positions'] = _positions(line)
        match = _RESET.search(line)
        if match and register['reset'] is None:
            register['reset'] = match[1].replace(' ', '')
            register['more_resets'] = bool(_MORE_RESETS.search(line))
        match = _BIT_LIST.match(line)
        if match:
            register['fields'] += _bit_list(match)
            continue
        match = _BITS.match(line)
        if match:
            if match[3] == 'Reserved':
                continue
            if match[3] in ('Refer', 'These'):
                # Bits 31:0 Refer to HRTIM_SETx1R bits description
                register['is_reference'] = True
                continue
            high = int(match[1])
            lsb = int(match[2] or high)
            field = {
                'lsb': lsb, 'width': high - lsb + 1, 'name': match[3].upper(),
                'title': match[4].strip(), 'values': []}
            if 'x' in register['heading']:
                # number of the register: CNTx in CNTxR, or of array: TRx
                field['plain_name'] = match[3].replace('x', '').upper()
            last = register['fields'][-1] if register['fields'] else None
            if (last and last['name'] == field['name'] and not last['values']
                    and last['lsb'] == high + 1):
                # halves of one field: ARR[31:16] and ARR[15:0]
                field['width'] += last['width']
                register['fields'].pop()
            register['fields'].append(field)
            continue
        match = _VALUE.match(line)
        if match and register['fields']:
            register['fields'][-1]['values'].append(
                (match[1], match[2].strip()))
    # headings in the table of contents don't have anything
    return [
        register for register in registers
        if register['offset'] is not None or register['fields']]


def _print(register):
    offset = register['offset']
    print(
        f"{register['section']} {register['name']}"
        f" {'?' if offset is None else hex(offset)} = {register['reset']}")
    for field in register['fields']:
        values = '; '.join(
            f'{value}={text[:44]}' for value, text in field['values'][:16])
        print(
            f"   {field['name']} {field['lsb']}:{field['width']}"
            f" {field['title'][:70]} | {values}")


def _reset(text):
    """Reset value and mask of its defined bits, digit X is not defined

    Upper half of registers described as 16 bit ones is 0.
    """
    digits = text[2:].upper().zfill(8)
    mask = ''.join('0' if digit == 'X' else 'F' for digit in digits)
    return int(digits.replace('X', '0'), 16), int(mask, 16)


def _mask(lsb, width):
    return ((1 << width) - 1) << lsb


def _remove_arrays(manual, fields):
    """Remove arrays which are the same: TRx in bits 21:0 and TR0 to TR21

    Manual has also SOF[15:0] for SOF0 to SOF15.
    """
    for (lsb, width), name in list(manual.items()):
        if not name.endswith('X') and width == 1:
            continue
        pattern = re.compile(rf"{name.removesuffix('X')}\d+")
        keys = [
            key for key, our_name in fields.items()
            if pattern.fullmatch(our_name)
            and not _mask(*key) & ~_mask(lsb, width)]
        if not name.endswith('X') and len(keys) < 2:
            continue
        # fields don't overlap
        if sum(_mask(*key) for key in keys) == _mask(lsb, width):
            del manual[lsb, width]
            for key in keys:
                del fields[key]


def _compare_write_actions(register, ours):
    """Fields without the write action which is in the manual

    Write-only fields are never read back, so they don't need it. Wrong type
    in the manual is in a note `original` with `ref`.
    """
    result = []
    for field in ours.fields:
        if field.access == 'write-only' or any(
                'ref' in note and 'write_action' in note
                for note in field.original):
            continue
        for name, lsb in field.expand():
            types = {
                register['access'].get(bit)
                for bit in range(lsb, lsb + field.width)}
            actions = {_ACCESS.get(item) for item in types} - {None}
            if actions and actions != {field.write_action}:
                result.append(
                    f"{name}: {' '.join(sorted(types - {None}))}, ours"
                    f" {field.write_action or field.access}")
    return result


def described_write_actions(registers):
    """Our fields whose description says it, but don't have write action"""
    result = []
    for register in registers:
        fields = [
            field for field in register.fields
            if field.access == 'read-write']
        if (_WRITING.search(register.description) and fields
                and not any(field.write_action for field in fields)):
            result.append(register.name)
        result += [
            f'{register.name}.{field.name}' for field in fields
            if _WRITING.search(field.description) and not field.write_action]
    return result


def compare(register, ours):
    """List of texts, differences of our register from the manual"""
    result = []
    offsets = {ours.address_offset, *(offset for _, offset in ours.aliases)}
    if (ours.positions and isinstance(ours.positions[0][0], str)
            and not register['positions']):
        # TIMxCR of timers A to E, offset can be relative to the first one
        places = [place for _, place in ours.positions]
        if len(places) > 1:
            places.append(places[0] % (places[1] - places[0]))
        if register['offset'] not in places:
            result.append(f"address offset {register['offset']}")
    elif register['positions'] != ours.positions:
        result.append(
            f"array {register['positions']}, ours {ours.positions}")
    elif not ours.positions and register['offset'] not in offsets:
        result.append(f"address offset {register['offset']}")
    if register['reset'] is None:
        if ours.reset_mask:
            result.append("reset value not found")
    else:
        reset, mask = _reset(register['reset'])
        if (reset ^ ours.reset_value) & mask & ours.reset_mask:
            result.append(
                f"reset value {register['reset']}, ours"
                f" {ours.reset_value:#x}")
        if ~mask & ours.reset_mask:
            result.append(
                f"reset value {register['reset']}, ours has mask"
                f" {ours.reset_mask:#x}")
    manual = {
        (field['lsb'], field['width']): field['name']
        for field in register['fields']}
    fields = {
        (lsb, field.width): name for field in ours.fields
        for name, lsb in field.expand()}
    if register['is_reference'] and not manual:
        fields = {}
    _remove_arrays(manual, fields)
    for field in register['fields']:
        key = field['lsb'], field['width']
        if (key in manual and key in fields
                and field.get('plain_name') == fields[key]):
            del manual[key], fields[key]
    result += [
        f"bits {key}: {manual.get(key)}, ours {fields.get(key)}"
        for key in sorted(manual.keys() | fields.keys())
        if manual.get(key) != fields.get(key)]
    return result + _compare_write_actions(register, ours)


def _find(register, ours):
    """Our registers which can be the one from the manual

    Manual has the same name for alternatives, we have CCMR1_INPUT and
    CCMR1_OUTPUT.
    """
    name = register['name']
    return [
        key for key, our in ours.items()
        if key == name or key.startswith(f'{name}_')
        and our.address_offset == register['offset']]


def _not_found(registers, found):
    """Our registers which the manual doesn't have, by the names found there

    Array is found by its own name, or by names of all its elements.
    """
    result = []
    for register in registers:
        name = register.name.upper()
        if name in found:
            continue
        elements = [
            item.name for item in register.elements()
        ] if register.positions else []
        missing = [item for item in elements if item not in found]
        result += missing if len(missing) < len(elements) else (
            [name] if missing or not elements else [])
    return result


def main():
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.manual',
        description="List registers in text of a reference manual")
    parser.add_argument('text', help="output of pdftotext -layout")
    parser.add_argument('prefix', help="regular expression, prefix of names")
    parser.add_argument('--chip', help="compare with this chip")
    parser.add_argument(
        '--peripheral', help="name in our data, default is the prefix")
    parser.add_argument(
        '--section', default='',
        help="only registers in this section, e.g. 39.4 of TIM2 to TIM5")
    args = parser.parse_args()
    with open(args.text, encoding='utf-8', errors='replace') as text_file:
        registers = read(text_file, args.prefix)
    if args.section:
        registers = [
            register for register in registers
            if register['section'].startswith(f'{args.section}.')]
    if not args.chip:
        for register in registers:
            _print(register)
        return
    peripheral = _reader.Data().chip(args.chip).all_peripherals[
        args.peripheral or args.prefix]
    # number of array is in lower case in our data: SxCR. Manual describes it as
    # one register, or one by one: ACR1, BCR1
    ours = {}
    for array in peripheral.registers:
        ours[array.name.upper()] = array
        if array.positions:
            ours.update(
                (register.name, register) for register in array.elements())
    found = set()
    for register in registers:
        results = [
            (compare(register, ours[name]), name)
            for name in _find(register, ours)]
        if not results:
            print(
                f"{register['section']} {register['name']}: not in our data")
            continue
        # the most similar one of alternatives
        result, name = min(results, key=lambda item: len(item[0]))
        found.add(name)
        for text in result:
            print(f"{register['section']} {name}: {text}")
    for name in _not_found(peripheral.registers, found):
        print(f"{name}: not found in the manual")
    for name in described_write_actions(peripheral.registers):
        print(f"{name}: described as changed by writing, no write_action")
    print(f"{len(found)} registers compared")


if __name__ == '__main__':
    main()
