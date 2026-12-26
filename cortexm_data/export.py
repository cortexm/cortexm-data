"""Export of a chip to SVD"""

import xml.etree.ElementTree as ET

from cortexm_data import svd as _svd

_SCHEMA = 'CMSIS-SVD.xsd'

# items of <cpu>: (tag, feature of the core)
_CPU_FLAGS = (
    ('mpuPresent', 'mpu'), ('fpuPresent', 'fpu'), ('fpuDP', 'fpu_dp'),
    ('icachePresent', 'icache'), ('dcachePresent', 'dcache'),
    ('itcmPresent', 'itcm'), ('dtcmPresent', 'dtcm'))


def _add(parent, tag, value=None):
    element = ET.SubElement(parent, tag)
    if value is not None:
        element.text = str(value)
    return element


def _add_field(parent, name, lsb, field):
    element = _add(parent, 'field')
    _add(element, 'name', name)
    if field.description:
        _add(element, 'description', field.description)
    _add(element, 'bitOffset', lsb)
    _add(element, 'bitWidth', field.width)
    _add(element, 'access', field.access)
    if field.write_action:
        _add(element, 'modifiedWriteValues', field.write_action)
    if field.read_action:
        _add(element, 'readAction', field.read_action)
    if field.values:
        values = _add(element, 'enumeratedValues')
        for value in field.values:
            item = _add(values, 'enumeratedValue')
            _add(item, 'name', value.name)
            if value.description:
                _add(item, 'description', value.description)
            _add(item, 'value', value.value)


def _add_register(parent, register, name, address_offset):
    element = _add(parent, 'register')
    _add(element, 'name', name)
    if register.description:
        _add(element, 'description', register.description)
    if register.alternative:
        _add(element, 'alternateRegister', register.alternative)
    _add(element, 'addressOffset', _svd.format_hex(address_offset))
    _add(element, 'size', register.size)
    _add(element, 'access', register.access)
    _add(
        element, 'resetValue',
        _svd.format_hex(register.reset_value, register.size // 4))
    if register.reset_mask != (1 << register.size) - 1:
        _add(
            element, 'resetMask',
            _svd.format_hex(register.reset_mask, register.size // 4))
    if register.read_action:
        _add(element, 'readAction', register.read_action)
    if register.fields:
        fields = _add(element, 'fields')
        for field in register.fields:
            for name, lsb in field.expand():
                _add_field(fields, name, lsb, field)


def _address_blocks(peripheral, bases):
    """List of tuples (offset, size) used by registers of the peripheral

    It is one block from the base address, divided only where another
    peripheral begins (MPU in the middle of SCB). Address blocks of peripherals
    can't overlap.
    """
    blocks = [[0, 0]]
    for offset, size in sorted(
            (offset, register.size // 8)
            for register in peripheral.registers
            for _, offset in register.places()):
        end = peripheral.base + blocks[-1][1]
        if any(end <= base <= peripheral.base + offset
               for base in bases if base != peripheral.base):
            blocks.append([offset, offset])
        blocks[-1][1] = max(blocks[-1][1], offset + size)
    return [(start, end - start) for start, end in blocks if end > start]


def _add_peripheral(parent, peripheral, same, bases):
    """same: name of previous peripheral with equal registers or None

    bases: addresses of all peripherals
    """
    element = _add(parent, 'peripheral')
    if same:
        element.set('derivedFrom', same)
    _add(element, 'name', peripheral.name)
    if not same and peripheral.block.description:
        _add(element, 'description', peripheral.block.description)
    _add(element, 'baseAddress', _svd.format_hex(peripheral.base, 8))
    if not same:
        for offset, size in _address_blocks(peripheral, bases):
            address_block = _add(element, 'addressBlock')
            _add(address_block, 'offset', _svd.format_hex(offset))
            _add(address_block, 'size', _svd.format_hex(size))
            _add(address_block, 'usage', 'registers')
    for name, number in peripheral.irq.items():
        interrupt = _add(element, 'interrupt')
        _add(interrupt, 'name', name)
        _add(interrupt, 'value', number)
    if not same:
        registers = _add(element, 'registers')
        for array in peripheral.registers:
            for register in array.elements():
                for name, offset in register.places():
                    _add_register(registers, register, name, offset)


def _add_cpu(parent, core):
    """Element <cpu>, order of its items is given by SVD schema"""
    element = _add(parent, 'cpu')
    _add(element, 'name', core.name.upper())
    _add(element, 'revision', core.revision)
    _add(element, 'endian', 'little')
    for tag, feature in _CPU_FLAGS:
        _add(element, tag, 'true' if feature in core.features else 'false')
    _add(element, 'nvicPrioBits', core.priority_bits)
    _add(element, 'vendorSystickConfig', 'false')
    _add(element, 'deviceNumInterrupts', core.interrupts)


def export(chip, core=True):
    """Convert chip to svd.Document, with core peripherals and <cpu>

    With core=False there are only peripherals of the vendor. The same when the
    core of the chip isn't described yet.
    """
    root = ET.Element('device', {
        'schemaVersion': '1.3',
        f'{{{_svd.XSI}}}noNamespaceSchemaLocation': _SCHEMA})
    _add(root, 'name', chip.name)
    _add(root, 'version', '1.0')
    _add(root, 'description', chip.description or chip.name)
    if core and chip.core:
        _add_cpu(root, chip.core)
    _add(root, 'addressUnitBits', 8)
    _add(root, 'width', 32)
    peripherals = _add(root, 'peripherals')
    selected = chip.all_peripherals if core else chip.peripherals
    bases = {peripheral.base for peripheral in selected.values()}
    exported = {}
    for peripheral in selected.values():
        same = exported.setdefault(
            (peripheral.block.name, peripheral.registers), peripheral.name)
        _add_peripheral(
            peripherals, peripheral,
            same if same != peripheral.name else None, bases)
    return _svd.Document(root)
