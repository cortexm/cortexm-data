"""Conversion of CMSIS-Core headers (core_cm*.h) to SVD

CMSIS-Core headers (ARM CMSIS_6, Apache-2.0) are the machine readable
source of core peripherals (NVIC, SCB, SysTick, MPU, FPU, DWT, ...):

- peripheral types: `typedef struct { ... } SCB_Type;` with registers
  `__IOM uint32_t CCR;  /*!< Offset: 0x014 (R/W)  Configuration ... */`,
  access from qualifier (__IM read-only, __OM write-only, __IOM
  read-write), offset computed from sizes and checked against comment
- instances: `#define SCB ((SCB_Type *) SCB_BASE)`, base address
  evaluated from macros
- fields: `#define SCB_CCR_DIV_0_TRP_Pos 4U` and `..._Msk (1UL << ...)`

Header is preprocessed by simple preprocessor (#if, #ifdef, #ifndef,
#elif, #else, #endif, #define, #undef) with configuration of processor:
default is everything present (FPU, MPU, SAU regions, caches, PMU, security
extension with non-secure aliases), vendor SVD keeps only what its
processor has.

Register arrays are written as SVD dim arrays ('ISER[%s]'), unions as
their named struct members (MPU MAIR0, MAIR1) or as the widest member
(ITM PORT). Field which contains other fields of register (SCB CFSR
MMFSR) is left out (SVD fields must not overlap).

Usage:
    python3 -m tools.cmsis ../svd-cortexm/cmsis/core_cm4.h -o CM4.svd -v
"""

import argparse
import os
import re
import sys
import xml.etree.ElementTree as ET

from io_data import svd as _svd

# processor configuration: everything present
ALL_PRESENT = {
    '__FPU_PRESENT': 1,
    '__FPU_DP': 1,
    '__MPU_PRESENT': 1,
    '__DSP_PRESENT': 1,
    '__SAUREGION_PRESENT': 1,
    '__VTOR_PRESENT': 1,
    '__ICACHE_PRESENT': 1,
    '__DCACHE_PRESENT': 1,
    '__UCACHE_PRESENT': 1,
    '__DTCM_PRESENT': 1,
    '__PMU_PRESENT': 1,
    # Cortex-M55 and M85, more are not possible there
    '__PMU_NUM_EVENTCNT': 8,
    '__MTB_PRESENT': 1,
    '__ETM_PRESENT': 1,
    '__NVIC_PRIO_BITS': 8,
    '__Vendor_SysTickConfig': 0,
    # secure state: SAU and non-secure aliases (_NS)
    '__ARM_FEATURE_CMSE': 3,
    '__ARM_FEATURE_DSP': 1,
    'CMSIS_DISABLE_DEPRECATED': 1,
    # core_cm3.h asks also if it is defined
    '__CM3_REV': 0x0201,
}

# revision macros (__CM3_REV, ...) which are not defined: latest revision
_REVISION = 0xFFFF

ACCESS = {
    '__IM': 'read-only',
    '__OM': 'write-only',
    '__IOM': 'read-write',
}

_WIDTHS = {'uint8_t': 8, 'uint16_t': 16, 'uint32_t': 32, 'uint64_t': 64}

_DIRECTIVE = re.compile(r'^\s*#\s*(\w+)\s*(.*?)\s*$')
_COMMENT = re.compile(r'/\*.*?\*/', re.S)
_LINE_COMMENT = re.compile(r'//.*$')
_IDENTIFIER = re.compile(r'\b[A-Za-z_]\w*\b')
_NUMBER = re.compile(r'\b(0[xX][0-9A-Fa-f]+|\d+)[uUlL]*\b')
_DEFINED = re.compile(r'\bdefined\s*(?:\(\s*(\w+)\s*\)|(\w+))')
_MEMBER = re.compile(
    r'^\s*(__IM|__OM|__IOM)?\s*(?:const\s+)?(?:volatile\s+)?'
    r'(uint8_t|uint16_t|uint32_t|uint64_t)\s+(\w+)\s*'
    r'(?:\[\s*([^\]]+?)\s*\])?\s*;\s*(?:/\*!<\s*(.*?)\s*\*/)?\s*$')
_UNION = re.compile(r'^\s*(__IM|__OM|__IOM)?\s*union\s*(\{)?\s*$')
_STRUCT = re.compile(r'^\s*struct\s*(\{)?\s*$')
_CLOSE = re.compile(
    r'^\s*\}\s*(\w+)?\s*(?:\[\s*([^\]]+?)\s*\])?\s*;'
    r'\s*(?:/\*!<\s*(.*?)\s*\*/)?\s*$')
_OFFSET = re.compile(r'Offset:\s*(0x[0-9A-Fa-f]+)\s*\(([^)]*)\)\s*(.*)$')
_INSTANCE = re.compile(
    r'^\s*#\s*define\s+(\w+)\s+\(\(\s*(\w+)_Type\s*\*\s*\)\s*(\w+)\s*\)'
    r'\s*(?:/\*!<\s*(.*?)\s*\*/)?')
_TYPEDEF = re.compile(r'typedef\s+struct\s*\{')
_BRIEF = re.compile(r'\\brief\s+(.*?)\s*(?:\*/|\\|$)', re.S)


class CmsisError(Exception):
    """Error in CMSIS header"""


class Register:
    """Register of peripheral type"""

    def __init__(self, name, offset, width, count, access, description):
        self.name = name
        self.offset = offset
        self.width = width
        self.count = count
        self.access = access
        self.description = description
        # (name, lsb, width)
        self.fields = []
        # {field name: description}
        self.field_descriptions = {}

    def __repr__(self):
        return f"Register({self.name}, 0x{self.offset:X})"


class PeripheralType:
    """Peripheral type: typedef struct { ... } NAME_Type"""

    def __init__(self, name, description, registers, size):
        self.name = name
        self.description = description
        self.registers = registers
        self.size = size


def _strip_comments(text):
    return _LINE_COMMENT.sub('', _COMMENT.sub(' ', text)).strip()


class Preprocessor:
    """Simple C preprocessor: conditions and object-like macros

    Attributes:
        defines: dict of macro name: value (text)
        comments: dict of macro name: its doxygen comment (/*!< ... */)
        lines: active lines (directives removed, comments kept)
    """

    def __init__(self, defines=None):
        self.defines = {
            name: str(value) for name, value in (defines or {}).items()}
        self.comments = {}
        self.lines = []

    def value(self, expression, depth=0):
        """Integer value of expression"""
        expression = _strip_comments(expression)
        expression = _DEFINED.sub(
            lambda match: '1' if (match.group(1) or match.group(2))
            in self.defines else '0', expression)

        def identifier(match):
            name = match.group(0)
            if name in ('and', 'or', 'not'):
                return name
            if name in self.defines:
                if depth > 20:
                    raise CmsisError(f"recursive macro {name}")
                return f'({self.value(self.defines[name], depth + 1)})'
            if re.fullmatch(r'__\w+_REV', name):
                return str(_REVISION)
            return '0'

        expression = _NUMBER.sub(lambda match: match.group(1), expression)
        expression = expression.replace('&&', ' and ').replace('||', ' or ')
        expression = re.sub(r'!(?!=)', ' not ', expression)
        expression = re.sub(
            r'\b0[xX][0-9A-Fa-f]+\b|\b\d+\b',
            lambda match: str(_svd.parse_int(match.group(0))), expression)
        expression = _IDENTIFIER.sub(identifier, expression)
        try:
            return int(eval(expression, {'__builtins__': {}}, {}))
        except Exception as err:
            raise CmsisError(f"expression '{expression}': {err}") from err

    def process(self, text):
        """Preprocess text, return active lines"""
        text = re.sub(r'\\\n', ' ', text)
        # stack of (parent active, some branch taken, active)
        stack = []
        active = True
        in_comment = False
        for line in text.splitlines():
            directive = None if in_comment else _DIRECTIVE.match(line)
            if not in_comment and '/*' in line:
                in_comment = '*/' not in line[line.rfind('/*'):]
            elif in_comment and '*/' in line:
                in_comment = False
            if directive is None:
                if active:
                    self.lines.append(line)
                continue
            keyword, argument = directive.groups()
            if keyword in ('if', 'ifdef', 'ifndef'):
                if not active:
                    condition = False
                elif keyword == 'if':
                    condition = bool(self.value(argument))
                else:
                    name = _strip_comments(argument).split()[0]
                    condition = (name in self.defines) == (keyword == 'ifdef')
                stack.append((active, condition, active and condition))
                active = active and condition
            elif keyword == 'elif':
                parent, taken, _ = stack[-1]
                condition = parent and not taken and bool(self.value(argument))
                stack[-1] = (parent, taken or condition, condition)
                active = condition
            elif keyword == 'else':
                parent, taken, _ = stack[-1]
                stack[-1] = (parent, True, parent and not taken)
                active = parent and not taken
            elif keyword == 'endif':
                active = stack.pop()[0]
            elif not active:
                continue
            elif keyword == 'define':
                match = re.match(r'(\w+)(\(?)\s*(.*)$', argument)
                if match and not match.group(2):
                    self.defines[match.group(1)] = (
                        _strip_comments(match.group(3)) or '1')
                    comment = re.search(r'/\*!<\s*(.*?)\s*\*/', argument)
                    if comment:
                        self.comments[match.group(1)] = comment.group(1)
            elif keyword == 'undef':
                self.defines.pop(argument.split()[0], None)
            if keyword == 'define' and active:
                self.lines.append(line)
        if stack:
            raise CmsisError("unterminated #if")
        return self.lines


def _description(comment):
    """Register description from comment 'Offset: 0x000 (R/W)  Text'"""
    if not comment:
        return None, None
    match = _OFFSET.search(comment)
    if match is None:
        return None, ' '.join(comment.split())
    return int(match.group(1), 16), ' '.join(match.group(3).split()) or None


class _StructParser:
    """Parser of members of typedef struct"""

    def __init__(self, preprocessor, type_name):
        self.preprocessor = preprocessor
        self.type_name = type_name

    def count(self, text):
        if text is None:
            return 1
        return self.preprocessor.value(text)

    def members(self, lines, index, offset):
        """Parse members until closing brace

        Return:
            (registers, size, closing match, index after closing line)
        """
        registers = []
        start = offset
        while index < len(lines):
            line = lines[index]
            index += 1
            code = _strip_comments(line)
            if not code or code.startswith('#'):
                continue
            close = _CLOSE.match(line)
            if close:
                return registers, offset - start, close, index
            union = _UNION.match(line)
            if union:
                if not union.group(2):
                    index = self._expect_brace(lines, index)
                size, union_registers, close, index = self.union(
                    lines, index, offset, union.group(1))
                registers += union_registers
                offset += size
                continue
            member = _MEMBER.match(line)
            if member is None:
                raise CmsisError(
                    f"{self.type_name}: unsupported member: {code}")
            access, type_name, name, count, comment = member.groups()
            width = _WIDTHS[type_name]
            count = self.count(count)
            comment_offset, description = _description(comment)
            if comment_offset is not None and comment_offset != offset:
                raise CmsisError(
                    f"{self.type_name}.{name}: offset 0x{offset:X},"
                    f" comment says 0x{comment_offset:X}")
            if not name.upper().startswith('RESERVED'):
                registers.append(Register(
                    name, offset, width, count,
                    ACCESS.get(access, 'read-write'), description))
            offset += width // 8 * count
        raise CmsisError(f"{self.type_name}: missing closing brace")

    def _expect_brace(self, lines, index):
        while index < len(lines) and not _strip_comments(lines[index]):
            index += 1
        if index >= len(lines) or _strip_comments(lines[index]) != '{':
            raise CmsisError(f"{self.type_name}: expected '{{'")
        return index + 1

    def union(self, lines, index, offset, access):
        """Parse union: (size, registers, closing match, index)"""
        alternatives = []
        while index < len(lines):
            line = lines[index]
            code = _strip_comments(line)
            if not code or code.startswith('#'):
                index += 1
                continue
            struct = _STRUCT.match(line)
            if struct:
                index += 1
                if not struct.group(1):
                    index = self._expect_brace(lines, index)
                registers, size, _, index = self.members(lines, index, offset)
                alternatives.append(('struct', registers, size))
                continue
            close = _CLOSE.match(line)
            if close:
                index += 1
                break
            member = _MEMBER.match(line)
            if member is None:
                raise CmsisError(
                    f"{self.type_name}: unsupported union member: {code}")
            member_access, type_name, name, count, comment = member.groups()
            width = _WIDTHS[type_name]
            count = self.count(count)
            _, description = _description(comment)
            register = Register(
                name, offset, width, count,
                ACCESS.get(member_access or access, 'read-write'),
                description)
            alternatives.append(('member', [register], width // 8 * count))
            index += 1
        else:
            raise CmsisError(f"{self.type_name}: unterminated union")
        name, count, comment = close.groups()
        count = self.count(count)
        size = max(size for _, _, size in alternatives)
        structs = [item for item in alternatives if item[0] == 'struct']
        if structs and name is None:
            # named struct members (MAIR0, MAIR1) instead of array (MAIR)
            registers = structs[0][1]
        else:
            widest = max(
                (item for item in alternatives if item[0] == 'member'),
                key=lambda item: item[1][0].width)
            register = widest[1][0]
            comment_offset, description = _description(comment)
            if name:
                register.name = name
                register.count = count
                register.description = description or register.description
                if comment_offset is not None and comment_offset != offset:
                    raise CmsisError(
                        f"{self.type_name}.{name}: offset 0x{offset:X},"
                        f" comment says 0x{comment_offset:X}")
            registers = [register]
        return size * count, registers, close, index


def _brief(text, position):
    """\\brief of comment block just before position"""
    start = text.rfind('/**', 0, position)
    if start < 0 or text.find('*/', start) > position:
        return None
    match = _BRIEF.search(text, start, text.find('*/', start) + 2)
    if match is None:
        return None
    brief = ' '.join(match.group(1).split()).rstrip('.')
    return re.sub(r'^Structure type to access (the )?', '', brief) or None


def parse_types(preprocessor, lines):
    """Peripheral types of preprocessed lines: {name: PeripheralType}"""
    text = '\n'.join(lines)
    all_lines = text.splitlines()
    types = {}
    for match in _TYPEDEF.finditer(text):
        name = _typedef_name(text, match.end() - 1)
        if not name or not name.endswith('_Type'):
            continue
        type_name = name[:-len('_Type')]
        line_index = text.count('\n', 0, match.end())
        body_lines = all_lines[line_index + 1:]
        rest = all_lines[line_index][all_lines[line_index].index('{') + 1:]
        if _strip_comments(rest):
            body_lines.insert(0, rest)
        parser = _StructParser(preprocessor, type_name)
        registers, size, _, _ = parser.members(body_lines, 0, 0)
        types[type_name] = PeripheralType(
            type_name, _brief(text, match.start()), registers, size)
    return types


def _typedef_name(text, brace):
    """Name of typedef struct with opening brace at position"""
    code = _COMMENT.sub(lambda match: ' ' * len(match.group(0)), text)
    depth = 0
    for position in range(brace, len(code)):
        if code[position] == '{':
            depth += 1
        elif code[position] == '}':
            depth -= 1
            if depth == 0:
                match = re.match(r'\s*(\w+)\s*;', code[position + 1:])
                return match.group(1) if match else None
    return None


def _field_description(comment, field_name):
    """Description from 'SCB CPUID: PARTNO Position' (None if only name)"""
    if not comment:
        return None
    description = re.sub(r'^[^:]*:\s*', '', comment)
    description = re.sub(r'\s*\bPosition\b', '', description).strip()
    if not description or description.upper() == field_name.upper():
        return None
    return ' '.join(description.split())


def _add_fields(types, defines, preprocessor, report):
    """Fields from <TYPE>_<REG>_<FIELD>_Pos and _Msk definitions"""
    for type_name, peripheral_type in types.items():
        registers = sorted(
            peripheral_type.registers, key=lambda reg: -len(reg.name))
        prefix = type_name + '_'
        for name in defines:
            if not name.startswith(prefix) or not name.endswith('_Pos'):
                continue
            rest = name[len(prefix):-len('_Pos')]
            mask_name = name[:-len('_Pos')] + '_Msk'
            register = next(
                (reg for reg in registers if rest.startswith(reg.name + '_')),
                None)
            if register is None or mask_name not in defines:
                continue
            field_name = rest[len(register.name) + 1:]
            lsb = preprocessor.value(defines[name])
            mask = preprocessor.value(defines[mask_name])
            width = (mask >> lsb).bit_length()
            if mask != ((1 << width) - 1) << lsb or not width:
                report.append(
                    f"{type_name}.{register.name}.{field_name}: mask"
                    f" 0x{mask:X} is not contiguous from bit {lsb}")
                continue
            if lsb + width > register.width:
                report.append(
                    f"{type_name}.{register.name}.{field_name}: bits"
                    f" {lsb}+{width} outside register")
                continue
            register.fields.append((field_name, lsb, width))
            description = _field_description(
                preprocessor.comments.get(name), field_name)
            if description:
                register.field_descriptions[field_name] = description
    for peripheral_type in types.values():
        for register in peripheral_type.registers:
            register.fields = _without_groups(
                peripheral_type.name, register, report)


def _without_groups(type_name, register, report):
    """Fields without those which contain other fields, sorted by lsb"""
    fields = sorted(
        set(register.fields), key=lambda field: (field[1], field[0]))
    result = []
    for field in fields:
        name, lsb, width = field
        inner = [
            other for other in fields if other is not field
            and other[1] >= lsb and other[1] + other[2] <= lsb + width
            and (other[1], other[2]) != (lsb, width)]
        if inner:
            report.append(
                f"{type_name}.{register.name}.{name}: left out, contains"
                f" {', '.join(other[0] for other in inner)}")
            continue
        same = [
            other for other in result if (other[1], other[2]) == (lsb, width)]
        if same:
            report.append(
                f"{type_name}.{register.name}.{name}: left out, same bits"
                f" as {same[0][0]}")
            continue
        overlap = [
            other for other in result if lsb < other[1] + other[2]]
        if overlap:
            report.append(
                f"{type_name}.{register.name}.{name}: left out, overlaps"
                f" {overlap[-1][0]}")
            continue
        result.append(field)
    return result


def instances(lines):
    """Instances: list of (name, type name, base macro, comment)"""
    result = []
    for line in lines:
        match = _INSTANCE.match(line)
        if match:
            result.append(match.groups())
    return result


def _set(element, tag, value):
    child = ET.SubElement(element, tag)
    child.text = value
    return child


def _register_element(register):
    element = ET.Element('register')
    if register.count > 1:
        _set(element, 'dim', str(register.count))
        _set(element, 'dimIncrement', _svd.format_hex(register.width // 8))
        _set(element, 'name', f'{register.name}[%s]')
    else:
        _set(element, 'name', register.name)
    if register.description:
        _set(element, 'description', register.description)
    _set(element, 'addressOffset', _svd.format_hex(register.offset, 3))
    _set(element, 'size', str(register.width))
    _set(element, 'access', register.access)
    if register.fields:
        fields = ET.SubElement(element, 'fields')
        for name, lsb, width in register.fields:
            field = ET.SubElement(fields, 'field')
            _set(field, 'name', name)
            description = register.field_descriptions.get(name)
            if description:
                _set(field, 'description', description)
            _set(field, 'bitOffset', str(lsb))
            _set(field, 'bitWidth', str(width))
    return element


# <cpu><name> values of CMSIS-SVD schema (other cores: 'other')
CPU_NAMES = {
    'CM0', 'CM0PLUS', 'CM0+', 'CM1', 'SC000', 'CM23', 'CM3', 'CM33', 'CM35P',
    'CM55', 'SC300', 'CM4', 'CM7',
}


def _license(text, source):
    """XML comment with license header of CMSIS file (Apache-2.0 notice)"""
    match = re.match(r'\s*/\*(.*?)\*/', text, re.S)
    lines = [f" Generated by io-data from {source}"]
    if match and 'Copyright' in match.group(1):
        lines.append('')
        lines += [
            re.sub(r'^\s*\* ?', ' ', line).rstrip()
            for line in match.group(1).strip('\n').splitlines()]
    comment = '\n'.join(lines).rstrip().replace('--', '- -')
    return f'<!--\n{comment}\n-->'.encode()


def _cpu_flags(types, instance_types):
    """<cpu> flags of core: (tag, present) by peripherals in header"""
    scb = types.get('SCB')
    scb_registers = {
        register.name for register in (scb.registers if scb else [])}
    return (
        ('mpuPresent', 'MPU' in instance_types),
        ('fpuPresent', 'FPU' in instance_types),
        ('icachePresent', 'ICIALLU' in scb_registers),
        ('dcachePresent', 'DCIMVAC' in scb_registers),
        ('vtorPresent', 'VTOR' in scb_registers),
    )


def convert(
        text, core, defines=None, description=None, version='1.0',
        source=None, report=None):
    """Convert CMSIS-Core header to SVD

    Arguments:
        text: content of core header (core_cm4.h)
        core: core name: device name and <cpu> name ('CM4'), core unknown
            to SVD schema has <cpu> name 'other'
        defines: processor configuration (default ALL_PRESENT)
        description: description of device
        version: version of device (version of CMSIS pack)
        source: source for license comment ('core_cm4.h (ARM.CMSIS 6.4.0)')
        report: list for notes about left out definitions

    Return:
        svd.Document
    """
    if report is None:
        report = []
    config = ALL_PRESENT if defines is None else defines
    preprocessor = Preprocessor(config)
    lines = preprocessor.process(text)
    types = parse_types(preprocessor, lines)
    _add_fields(types, preprocessor.defines, preprocessor, report)
    peripheral_instances = instances(lines)
    instance_types = {item[1] for item in peripheral_instances}
    root = ET.Element('device', {'schemaVersion': '1.3'})
    _set(root, 'name', core)
    _set(root, 'version', version)
    _set(root, 'description', description or f'{core} core peripherals')
    cpu = ET.SubElement(root, 'cpu')
    _set(cpu, 'name', core if core in CPU_NAMES else 'other')
    _set(cpu, 'revision', 'r0p0')
    _set(cpu, 'endian', 'little')
    for tag, present in _cpu_flags(types, instance_types):
        _set(cpu, tag, 'true' if present else 'false')
    _set(cpu, 'nvicPrioBits', str(config.get('__NVIC_PRIO_BITS', 8)))
    _set(cpu, 'vendorSystickConfig', 'true' if config.get(
        '__Vendor_SysTickConfig') else 'false')
    _set(root, 'addressUnitBits', '8')
    _set(root, 'width', '32')
    _set(root, 'size', '32')
    _set(root, 'access', 'read-write')
    _set(root, 'resetValue', '0x00000000')
    _set(root, 'resetMask', '0xFFFFFFFF')
    peripherals = ET.SubElement(root, 'peripherals')
    first_of_type = {}
    for name, type_name, base, comment in peripheral_instances:
        peripheral_type = types.get(type_name)
        if peripheral_type is None:
            report.append(
                f"{name}: left out, type {type_name}_Type not defined")
            continue
        element = ET.SubElement(peripherals, 'peripheral')
        derived = first_of_type.get(type_name)
        if derived is not None:
            element.set('derivedFrom', derived)
        _set(element, 'name', name)
        type_description = peripheral_type.description or name
        if derived is None:
            first_of_type[type_name] = name
            _set(element, 'description', type_description)
            _set(element, 'groupName', type_name)
        elif comment and 'non-secure' in comment:
            _set(element, 'description',
                f'{type_description} (non-secure address space)')
        _set(element, 'baseAddress', _svd.format_hex(
            preprocessor.value(base), 8))
        if derived is not None:
            continue
        block = ET.SubElement(element, 'addressBlock')
        _set(block, 'offset', '0x0')
        _set(block, 'size', _svd.format_hex(peripheral_type.size))
        _set(block, 'usage', 'registers')
        registers = ET.SubElement(element, 'registers')
        for register in peripheral_type.registers:
            registers.append(_register_element(register))
    return _svd.Document(
        root, 'xs', _license(text, source or f'{core} header'))


def core_name(header):
    """Core name from header file name: core_cm0plus.h -> CM0PLUS"""
    name = os.path.splitext(os.path.basename(header))[0]
    return name.removeprefix('core_').upper()


def main():
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.cmsis',
        description="Convert CMSIS-Core header to SVD")
    parser.add_argument('header', help="core header (core_cm4.h)")
    parser.add_argument('-o', '--output', help="SVD file")
    parser.add_argument(
        '-c', '--core', help="core name (default: from file name, CM4)")
    parser.add_argument(
        '-v', '--verbose', action='store_true',
        help="print left out definitions")
    args = parser.parse_args()
    report = []
    try:
        with open(args.header, encoding='utf-8') as header_file:
            text = header_file.read()
        document = convert(
            text, args.core or core_name(args.header),
            source=os.path.basename(args.header), report=report)
        if args.output:
            _svd.save(document, args.output)
    except (_svd.SvdError, CmsisError, OSError) as err:
        sys.exit(f"error: {err}")
    if args.verbose:
        for note in report:
            print(f"  {note}")
    print(
        f"{document.name}: {len(document.peripherals())} peripherals,"
        f" {len(report)} left out definitions")


if __name__ == '__main__':
    main()
