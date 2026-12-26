"""Reading and validation of our data (TOML)

Keys in upper case are names (peripherals, registers, fields, constants),
keys in lower case are attributes of the format. Unknown attribute is an
error, so a typo can't be lost.
"""

import dataclasses
import pathlib
import re
import tomllib

from io_data import clock as _clock
from io_data import device as _device
from io_data import dma as _dma
from io_data import memory as _memory
from io_data import pin as _pin
from io_data.common import ARRAY_NAME as _ARRAY_NAME
from io_data.common import COMMON as _COMMON
from io_data.common import DataError
from io_data.common import choice as _choice
from io_data.common import integer as _integer
from io_data.common import name_list as _name_list
from io_data.common import no_items as _no_items
from io_data.common import split as _split

DATA_DIR = pathlib.Path(__file__).resolve().parent / 'data'

ACCESS = ('read-write', 'read-only', 'write-only')
READ_ACTIONS = ('modify', 'modifyExternal')
# fields which are changed by writing 1 or 0, the other value does nothing
WRITE_ACTIONS = ('oneToClear', 'zeroToClear', 'oneToSet', 'oneToToggle')
# what fields of a register do with the peripherals to which they are linked,
# freeze stops them when the core is halted by a debugger
ROLES = ('enable', 'reset', 'freeze')

_INCLUDE_LEVELS = 3

_BLOCK = _COMMON | {
    'description', 'features', 'variants', 'channels', 'request'}
_REGISTER = _COMMON | {
    'description', 'address_offset', 'size', 'access', 'reset_value',
    'reset_mask', 'read_action', 'write_action', 'feature', 'aliases',
    'alternative', 'role', 'count', 'step', 'first', 'skip'}
_FIELD = _COMMON | {
    'description', 'bits', 'access', 'read_action', 'write_action', 'feature',
    'values', 'peripheral', 'memory'}
_BITS = {'lsb', 'width', 'count', 'step', 'first', 'skip'}
_VALUE = _COMMON | {'description', 'value', 'feature'}
_CHIP = _COMMON | {
    'description', 'include', 'incomplete', 'imported', 'core', 'svd', 'memory',
    'factory', 'clocks', 'devices', 'pins'}
_PERIPHERAL = _COMMON | {
    'block', 'base', 'features', 'reset_value', 'irq', 'measured', 'values',
    'requests', 'outputs'}
_CORE = _COMMON | {'description', 'features'}
# what a chip says about its core
_CHIP_CORE = {'block', 'features', 'priority_bits', 'interrupts'}
# directory of cores and of blocks used by them
_CORE_VENDOR = 'arm'

# what a note about a header can have, see tools/header.py
_HEADER_NOTE = {
    'name': dict, 'bits': dict, 'missing': list, 'extra': list, 'mask': list,
    'access': list, 'unused': list}


@dataclasses.dataclass(frozen=True)
class Value:
    """Constant of a field"""
    name: str
    value: int
    description: str = ''
    feature: tuple = ()


@dataclasses.dataclass(frozen=True)
class Field:
    """Field, or array of fields when positions are set

    Positions are tuples (number, lsb) of all fields in the array, lsb of the
    array is the one of the first of them.

    Field linked to peripherals or memories (clock enable, reset) exists only in
    chips which have at least one of them.

    Write action is final, default of the register is already used.
    """
    name: str
    lsb: int
    width: int
    description: str
    access: str
    positions: tuple = ()
    read_action: str | None = None
    write_action: str | None = None
    feature: tuple = ()
    values: tuple = ()
    peripherals: tuple = ()
    memories: tuple = ()
    original: tuple = dataclasses.field(default=(), compare=False)

    def expand(self):
        """List of tuples (name, lsb) of all fields in the array"""
        if not self.positions:
            return [(self.name, self.lsb)]
        return [
            (numbered(self.name, number), lsb)
            for number, lsb in self.positions]


@dataclasses.dataclass(frozen=True)
class Register:
    """Register of a block, or array of registers when positions are set

    Positions are tuples (number, address offset) of all registers in the
    array, address offset of the array is the one of the first of them.

    Aliases are tuples (name, address offset): other addresses of the same
    register. Alternative is the name of another register at the same address
    (only one of them is valid, it depends on the mode or on the revision).
    Bits which are not in reset_mask have no defined reset value. Reset values
    are set only when registers in the array have different ones, reset value
    is then the one of the first of them.
    """
    name: str
    address_offset: int
    size: int
    access: str
    reset_value: int
    description: str
    read_action: str | None = None
    feature: tuple = ()
    fields: tuple = ()
    reset_mask: int = 0xFFFFFFFF
    aliases: tuple = ()
    alternative: str | None = None
    role: str | None = None
    unverified: bool = False
    positions: tuple = ()
    reset_values: tuple = ()
    original: tuple = dataclasses.field(default=(), compare=False)

    def elements(self):
        """Tuple of all registers in the array, each as a single register"""
        if not self.positions:
            return (self,)
        return tuple(
            dataclasses.replace(
                self, name=numbered(self.name, number), address_offset=offset,
                alternative=(
                    self.alternative and numbered(self.alternative, number)),
                reset_value=(
                    self.reset_values[index] if self.reset_values
                    else self.reset_value),
                positions=(), reset_values=(),
                original=tuple(
                    {**note, 'reset_value': note['reset_value'][index]}
                    if isinstance(note.get('reset_value'), list) else note
                    for note in self.original))
            for index, (number, offset) in enumerate(self.positions))

    def places(self):
        """List of tuples (name, address offset), with array and aliases"""
        return [
            *((item.name, item.address_offset) for item in self.elements()),
            *self.aliases]


def numbered(name, number):
    """Name of one item in an array: SxCR -> S1CR, MODE -> MODE1"""
    if 'x' in name:
        return name.replace('x', str(number))
    return f'{name}{number}'


def _active(items, features):
    """Items which exist with the given features, they can need more of them"""
    return tuple(
        item for item in items
        if all(feature in features for feature in item.feature))


def _is_linked(field, peripherals, memories):
    """Something what the field controls exists, None: all of them do"""
    if not field.peripherals and not field.memories:
        return True
    return any(
        names and (existing is None or not existing.isdisjoint(names))
        for names, existing in (
            (field.peripherals, peripherals), (field.memories, memories)))


@dataclasses.dataclass(frozen=True)
class Block:
    """Peripheral shared by chips

    Only DMA and its multiplexers have channels and request: name of the array
    of registers with one channel each, and REGISTER.FIELD with the number of
    request, when it can be selected.
    """
    name: str
    description: str
    features: tuple
    variants: dict
    registers: tuple
    original: tuple = ()
    channels: str | None = None
    request: str | None = None

    def select(self, features, peripherals=None, memories=None):
        """Registers which exist with the given features

        Fields linked to peripherals and memories which are not in the given
        names are left out, None keeps all of them.
        """
        return tuple(
            dataclasses.replace(register, fields=tuple(
                dataclasses.replace(
                    field, values=_active(field.values, features))
                for field in _active(register.fields, features)
                if _is_linked(field, peripherals, memories)))
            for register in _active(self.registers, features))

    def variant(self, features):
        """Name of variant with exactly the given features"""
        for name, variant_features in self.variants.items():
            if set(variant_features) == set(features):
                return name
        raise DataError(
            f"{self.name}: no variant with features {sorted(features)}")


@dataclasses.dataclass(frozen=True)
class Peripheral:
    """Instance of a block in a chip, registers have final reset values"""
    name: str
    block: Block
    base: int
    features: tuple
    irq: dict
    registers: tuple
    original: tuple = ()


def _variants(peripherals):
    """Dict {block name: variant name}, one variant for all instances"""
    features = {}
    blocks = {}
    for peripheral in peripherals.values():
        blocks[peripheral.block.name] = peripheral.block
        features.setdefault(
            peripheral.block.name, set()).update(peripheral.features)
    return {
        name: block.variant(features[name])
        for name, block in blocks.items()}


@dataclasses.dataclass(frozen=True)
class Core:
    """Core of a chip, with everything what the chip selects or changes

    Peripherals are only the ones of the core. Interrupts is the number of
    interrupts of NVIC, priority_bits the number of implemented bits of their
    priority.
    """
    name: str
    description: str
    features: tuple
    priority_bits: int
    interrupts: int
    peripherals: dict
    original: tuple = ()
    # it has the same attributes as Chip, so tools can compare it alone
    incomplete = False

    @property
    def all_peripherals(self):
        """The same as peripherals"""
        return self.peripherals

    @property
    def revision(self):
        """Revision by CPUID: r1p1"""
        cpuid = next(
            register.reset_value
            for register in self.peripherals['SCB'].registers
            if register.name == 'CPUID')
        return f'r{cpuid >> 20 & 0xF}p{cpuid & 0xF}'

    def variants(self):
        """Dict {block name: variant name}, one variant for all instances"""
        return _variants(self.peripherals)


@dataclasses.dataclass(frozen=True)
class Chip:
    """Chip with all included tables merged

    Peripherals are only the ones of the vendor, core has its own. Core is None
    when it isn't described yet.

    Incomplete chip doesn't have all its peripherals described yet, so fields
    linked to unknown peripherals are kept.

    Imported chip was made by tools/importer.py and nobody has reviewed it.

    Name of the vendor SVD file (svd) is another one when one file describes
    more chips: STM32F303 is for STM32F303x8, STM32F303xC and STM32F303xE.

    Memory tables are dicts {code of FLASH size: {name: Memory}}, method
    memories selects one of them. Factory are values programmed by the vendor,
    routes are all DMA requests. Clocks are limits of frequencies, None when they
    aren't described.

    Devices are names of all MCUs which are this chip (STM32F303xB), see
    Data.find_chips(). They are also the default description.

    Pins are a dict {'PA9': {'USART1_TX': 7}} of all pins which at least one package
    has. Number is the alternate function, None when the function doesn't have any
    (analog ones).
    """
    name: str
    description: str
    peripherals: dict
    original: tuple = ()
    incomplete: bool = False
    core: Core | None = None
    svd: str = ''
    memory_tables: dict = dataclasses.field(default_factory=dict)
    factory: dict = dataclasses.field(default_factory=dict)
    routes: tuple = ()
    imported: bool = False
    clocks: _clock.Clocks | None = None
    devices: tuple = ()
    pins: dict = dataclasses.field(default_factory=dict)

    @property
    def dev_id(self):
        """DEV_ID which the MCU has in DBGMCU, None when it isn't there

        It says only the silicon, more chips have the same one.
        """
        for peripheral in self.peripherals.values():
            for register in peripheral.registers:
                for field in register.fields:
                    if field.name == 'DEV_ID':
                        return register.reset_value >> field.lsb & (
                            (1 << field.width) - 1)
        return None

    @property
    def all_peripherals(self):
        """Dict of peripherals of the vendor and of the core"""
        return {
            **self.peripherals, **(self.core.peripherals if self.core else {})}

    @property
    def flash_codes(self):
        """Codes of FLASH size in names of devices, on which memories depend"""
        return tuple(code for code in self.memory_tables if code is not None)

    def memories(self, code=None):
        """Dict {name: Memory} of the chip with the given code of FLASH size

        Code can be left out only when the chip has only one of them.
        """
        if code is None and len(self.memory_tables) == 1:
            return dict(next(iter(self.memory_tables.values())))
        if code not in self.memory_tables:
            raise DataError(
                f"{self.name}: size of FLASH must be one of"
                f" {', '.join(self.flash_codes) or 'none, no memories'}")
        return dict(self.memory_tables[code])

    def dma_routes(self, request):
        """All channels of DMA which can serve a request (USART1_TX)"""
        return [route for route in self.routes if route.request == request]

    def dma_requests(self, dma, channel):
        """All requests which can be served by one channel of DMA"""
        return [
            route for route in self.routes
            if (route.dma, route.channel) == (dma, channel)]

    def function_pins(self, function):
        """All pins which can have a function: {'PA9': 7, 'PB6': 7}"""
        return {
            pin: functions[function] for pin, functions in self.pins.items()
            if function in functions}

    def linked(self, name, role='enable'):
        """Bits which enable, reset or freeze a peripheral or a memory

        Result is a dict {address: mask}. Role is one of ROLES.
        """
        result = {}
        for peripheral in self.peripherals.values():
            for register in peripheral.registers:
                if register.role != role:
                    continue
                address = peripheral.base + register.address_offset
                for field in register.fields:
                    if name in field.peripherals + field.memories:
                        mask = ((1 << field.width) - 1) << field.lsb
                        result[address] = result.get(address, 0) | mask
        return result

    def unknown_peripherals(self):
        """Names of peripherals to which only fields are linked"""
        return sorted({
            name for peripheral in self.peripherals.values()
            for register in peripheral.registers
            for field in register.fields for name in field.peripherals
        } - self.peripherals.keys())

    def variants(self):
        """Dict {block name: variant name}, one variant for all instances

        Only blocks of the vendor, core has its own.
        """
        return _variants(self.peripherals)


def _feature(attributes, features, where):
    """Names of features which are needed all together"""
    names = attributes.get('feature', [])
    if isinstance(names, str):
        names = [names]
    if not isinstance(names, list):
        raise DataError(f"{where}: 'feature' must be a name or a list")
    for name in names:
        if name not in features:
            raise DataError(f"{where}: unknown feature '{name}'")
    return tuple(names)


def _original(attributes, where, shared=False):
    """Notes about differences from the original

    Headers have the same names for all instances, so notes about them are
    allowed only at a block or a chip (shared).
    """
    notes = attributes.get('original', [])
    for note in notes:
        if (not isinstance(note, dict)
                or not note.keys() & {'svd', 'header', 'ref', 'measured'}):
            raise DataError(
                f"{where}: original needs 'svd', 'header', 'ref' or"
                " 'measured'")
        for key in ('svd', 'header'):
            if not isinstance(note.get(key, []), list):
                raise DataError(f"{where}: original '{key}' must be a list")
        if 'header' not in note:
            continue
        if not shared:
            raise DataError(
                f"{where}: original 'header' can be only at a block or a chip")
        unknown = note.keys() - _HEADER_NOTE.keys() - {'header'}
        if unknown:
            raise DataError(
                f"{where}: original 'header' has unknown"
                f" {', '.join(sorted(unknown))}")
        for key, kind in _HEADER_NOTE.items():
            if not isinstance(note.get(key, kind()), kind):
                raise DataError(
                    f"{where}: original '{key}' of header must be a"
                    f" {'table' if kind is dict else 'list'}")
    return tuple(notes)


def _values(table, width, features, where):
    _, items = _split(table, (), where)
    values = []
    for name, item in items.items():
        if isinstance(item, int):
            item = {'value': item}
        attributes, rest = _split(item, _VALUE, f"{where}.{name}")
        _no_items(rest, f"{where}.{name}")
        value = _integer(attributes, 'value', f"{where}.{name}")
        if value >> width:
            raise DataError(f"{where}.{name}: value doesn't fit into field")
        values.append(Value(
            name, value, attributes.get('description', ''),
            _feature(attributes, features, f"{where}.{name}")))
    return tuple(values)


def _positions(name, attributes, key, step, where):
    """Array of fields or registers, tuples (number, position)

    Position is attributes[key], which is lsb or address offset. Number of the
    first item is `first`, it can be also a letter (numbers in the result are
    then letters: xCR1 is ACR1 and BCR1). Distance is `step` (its default is
    the argument) and numbers in `skip` don't exist, their place is reserved.
    Irregular array has a list of positions instead of `count`, `step` and
    `skip`. Result is empty when it isn't an array.
    """
    listed = isinstance(attributes.get(key), list)
    if listed:
        if attributes.keys() & {'count', 'step', 'skip'}:
            raise DataError(
                f"{where}: 'count', 'step' and 'skip' can't be used with list"
                f" of '{key}'")
    elif 'count' not in attributes:
        if attributes.keys() & {'step', 'first', 'skip'}:
            raise DataError(
                f"{where}: 'step', 'first' and 'skip' need 'count'")
        if 'x' in name:
            raise DataError(f"{where}: 'x' in name of a single item")
        return ()
    letter = attributes.get('first')
    if isinstance(letter, str):
        if not re.fullmatch('[A-Z]', letter):
            raise DataError(f"{where}: 'first' must be a number or a letter")
        if 'skip' in attributes:
            raise DataError(f"{where}: 'skip' can't be used with letters")
        positions = _positions(
            name, {**attributes, 'first': 0}, key, step, where)
        if ord(letter) + len(positions) - 1 > ord('Z'):
            raise DataError(f"{where}: too many letters")
        return tuple(
            (chr(ord(letter) + index), place) for index, place in positions)
    first = _integer(attributes, 'first', where, 0)
    if listed:
        places = attributes[key]
        if not places or any(
                type(place) is not int or place < 0 for place in places):
            raise DataError(f"{where}: '{key}' must be a list of numbers")
        return tuple(enumerate(places, first))
    count = _integer(attributes, 'count', where)
    if not count:
        raise DataError(f"{where}: count is 0")
    start = _integer(attributes, key, where)
    step = _integer(attributes, 'step', where, step)
    skip = attributes.get('skip', [])
    # the first and the last one always exist, or the array is shorter
    if (not isinstance(skip, list) or len(set(skip)) != len(skip)
            or any(
                type(number) is not int
                or not first < number < first + count - 1
                for number in skip)):
        raise DataError(f"{where}: wrong number in 'skip'")
    return tuple(
        (first + index, start + index * step) for index in range(count)
        if first + index not in skip)


def _write_action(attributes, access, default, where):
    """Write action of a field, default is the one of its register"""
    action = _choice(attributes, 'write_action', WRITE_ACTIONS, where)
    if access == 'read-only':
        if action:
            raise DataError(f"{where}: 'write_action' at a read-only field")
        return None
    return action or default


def _field(name, table, register_access, register_action, features, where):
    attributes, items = _split(table, _FIELD, where)
    _no_items(items, where)
    bits, items = _split(attributes.get('bits', {}), _BITS, f"{where}.bits")
    _no_items(items, where)
    width = _integer(bits, 'width', where, 1)
    if not width:
        raise DataError(f"{where}: width is 0")
    positions = _positions(name, bits, 'lsb', width, where)
    access = _choice(attributes, 'access', ACCESS, where, register_access)
    return Field(
        name=name,
        lsb=positions[0][1] if positions else _integer(bits, 'lsb', where),
        width=width,
        description=attributes.get('description', ''),
        access=access,
        positions=positions,
        read_action=_choice(attributes, 'read_action', READ_ACTIONS, where),
        write_action=_write_action(
            attributes, access, register_action, where),
        feature=_feature(attributes, features, where),
        values=_values(
            attributes.get('values', {}), width, features, where),
        peripherals=_name_list(attributes, 'peripheral', where),
        memories=_name_list(attributes, 'memory', where),
        original=_original(attributes, where))


def _register(name, table, features, where):
    attributes, items = _split(table, _REGISTER, where, _ARRAY_NAME)
    access = _choice(attributes, 'access', ACCESS, where, 'read-write')
    size = _integer(attributes, 'size', where, 32)
    if size not in (8, 16, 32):
        raise DataError(f"{where}: wrong size {size}")
    reset_values = attributes.get('reset_value', 0)
    if not isinstance(reset_values, list):
        reset_values = [_integer(attributes, 'reset_value', where, 0)]
    elif not reset_values or any(
            type(value) is not int or value < 0 for value in reset_values):
        raise DataError(f"{where}: 'reset_value' must be a list of numbers")
    if any(value >> size for value in reset_values):
        raise DataError(f"{where}: reset value doesn't fit into register")
    reset_mask = _integer(attributes, 'reset_mask', where, (1 << size) - 1)
    if reset_mask >> size:
        raise DataError(f"{where}: reset mask doesn't fit into register")
    _, aliases = _split(attributes.get('aliases', {}), (), where)
    positions = _positions(
        name, attributes, 'address_offset', size // 8, where)
    if positions and 'aliases' in attributes:
        raise DataError(f"{where}: array with 'aliases'")
    listed = isinstance(attributes.get('reset_value'), list)
    if listed and len(reset_values) != len(positions):
        raise DataError(
            f"{where}: number of reset values is not the number of registers")
    original = _original(attributes, where)
    if any(
            isinstance(note.get('reset_value'), list)
            and len(note['reset_value']) != len(positions)
            for note in original):
        raise DataError(
            f"{where}: number of reset values in original is not the number"
            " of registers")
    write_action = _choice(attributes, 'write_action', WRITE_ACTIONS, where)
    if write_action and access == 'read-only':
        raise DataError(f"{where}: 'write_action' at a read-only register")
    fields = tuple(
        _field(key, item, access, write_action, features, f"{where}.{key}")
        for key, item in items.items())
    if write_action and all(
            field.write_action != write_action for field in fields):
        raise DataError(f"{where}: no field uses 'write_action' of register")
    return Register(
        name=name,
        address_offset=(
            positions[0][1] if positions
            else _integer(attributes, 'address_offset', where)),
        size=size,
        access=access,
        reset_value=reset_values[0],
        reset_values=tuple(reset_values) if listed else (),
        description=attributes.get('description', ''),
        read_action=_choice(attributes, 'read_action', READ_ACTIONS, where),
        feature=_feature(attributes, features, where),
        fields=fields,
        reset_mask=reset_mask,
        aliases=tuple(
            (key, _integer(aliases, key, where)) for key in aliases),
        alternative=attributes.get('alternative'),
        role=_choice(attributes, 'role', ROLES, where),
        unverified=bool(attributes.get('unverified', False)),
        positions=positions,
        original=original)


def _check_register(register, where):
    """Overlapping fields, fields out of register, collision of names"""
    used = 0
    names = set()
    for field in register.fields:
        for name, lsb in field.expand():
            mask = ((1 << field.width) - 1) << lsb
            if mask >> register.size:
                raise DataError(f"{where}.{name}: field is out of register")
            if mask & used:
                raise DataError(f"{where}.{name}: field overlaps another one")
            if name in names:
                raise DataError(f"{where}.{name}: duplicate field")
            used |= mask
            names.add(name)
    constants = set()
    for field in register.fields:
        numbers = set()
        for value in field.values:
            # constants are shared by the whole array, without its number
            constant = f"{field.name.replace('x', '')}_{value.name}"
            if constant in names or constant in constants:
                raise DataError(f"{where}: constant {constant} collides")
            if value.value in numbers:
                raise DataError(
                    f"{where}: {constant} has the same value as another one")
            constants.add(constant)
            numbers.add(value.value)


def _check_registers(registers, where):
    """Registers which exist together must not overlap"""
    by_name = {register.name: register for register in registers}
    places = []
    names = set()
    for register in registers:
        name = f"{where}.{register.name}"
        _check_register(register, name)
        for key, _ in register.places():
            if key in names:
                raise DataError(f"{name}: duplicate register {key}")
            names.add(key)
        if register.alternative is None:
            places += [
                (offset, register.size // 8, key)
                for key, offset in register.places()]
            continue
        # it is at the place of another register, which is checked
        other = by_name.get(register.alternative)
        if (other is None or other.alternative is not None
                or register.aliases
                or other.address_offset != register.address_offset
                or other.positions != register.positions
                or other.size != register.size):
            raise DataError(
                f"{name}: {register.alternative} is not a register at the"
                " same address")
    end, last = 0, None
    for offset, size, key in sorted(places):
        if offset % size:
            raise DataError(f"{where}.{key}: address is not aligned")
        if offset < end:
            raise DataError(f"{where}.{key}: register overlaps {last}")
        end, last = offset + size, key


def _check_dma(block):
    """Names of the array with channels and of the field with request"""
    arrays = {
        register.name for register in block.registers if register.positions}
    if block.channels is not None and block.channels not in arrays:
        raise DataError(
            f"{block.name}: '{block.channels}' is not an array of channels")
    if block.request is None:
        return
    if block.channels is None or block.request not in {
            f'{register.name}.{field.name}' for register in block.registers
            for field in register.fields
            if bool(register.positions) != bool(field.positions)}:
        raise DataError(
            f"{block.name}: '{block.request}' is not a field of each channel")


def parse_block(name, table):
    """Block from parsed TOML"""
    attributes, items = _split(table, _BLOCK, name, _ARRAY_NAME)
    features = tuple(attributes.get('features', ()))
    variants = attributes.get('variants', {})
    for variant, variant_features in variants.items():
        unknown = set(variant_features) - set(features)
        if unknown:
            raise DataError(
                f"{name}: variant {variant} has unknown feature"
                f" {', '.join(sorted(unknown))}")
    if len({frozenset(item) for item in variants.values()}) != len(variants):
        raise DataError(f"{name}: two variants have the same features")
    block = Block(
        name=name,
        description=attributes.get('description', ''),
        features=features,
        variants=variants,
        registers=tuple(
            _register(key, item, features, f"{name}.{key}")
            for key, item in items.items()),
        original=_original(attributes, name, shared=True),
        channels=attributes.get('channels'),
        request=attributes.get('request'))
    _check_dma(block)
    if not variants:
        raise DataError(f"{name}: block has no variants")
    for variant, variant_features in variants.items():
        _check_registers(
            block.select(variant_features), f"{name} ({variant})")
    return block


def _merge(base, table):
    """Merge tables by keys, lists and values are replaced

    Sizes of a memory and channels of one DMA request are replaced as a whole,
    another chip has other ones.
    """
    result = dict(base)
    for key, value in table.items():
        if (not isinstance(value, dict) or key == 'size'
                or not isinstance(result.get(key), dict)):
            result[key] = value
        elif key == 'requests':
            result[key] = {**result[key], **value}
        else:
            result[key] = _merge(result[key], value)
    return result


def _without_removed(table):
    """Table without items which were included and are set to false

    Core of a chip is left as it is, it removes items of the core table.
    """
    return {
        key: (
            _without_removed(value)
            if isinstance(value, dict) and key != 'core' else value)
        for key, value in table.items()
        if value is not False or not _ARRAY_NAME.fullmatch(key)}


def _override(register, reset_values, where):
    """Register with reset values of a chip, used ones are removed

    Name of an array changes all its registers, name of one register in the
    array (ID_MMFR0) only that one.
    """
    names = [element.name for element in register.elements()]
    values = [element.reset_value for element in register.elements()]
    for name in {register.name, *names} & reset_values.keys():
        value = _integer(reset_values, name, where)
        if value >> register.size:
            raise DataError(
                f"{where}: reset value of {name} doesn't fit into register")
    if register.name in reset_values:
        values = [reset_values.pop(register.name)] * len(values)
    values = [
        reset_values.pop(name, value) for name, value in zip(names, values)]
    return dataclasses.replace(
        register, reset_value=values[0],
        reset_values=tuple(values) if len(set(values)) > 1 else ())


def _chip_values(attributes, block, where):
    """Constants which only the chip knows, dict {REGISTER.FIELD: table}

    Numbers of DMA requests which are the same for all channels are constants
    of their field, too.
    """
    values = attributes.get('values', {})
    if not isinstance(values, dict):
        raise DataError(f"{where}: 'values' must be a table")
    values = dict(values)
    if (block.request and attributes.get('requests')
            and _dma.is_common(attributes)):
        if block.request in values:
            raise DataError(
                f"{where}: constants of {block.request} are already in"
                " 'requests'")
        values[block.request] = attributes['requests']
    return values


def _with_values(register, values, where):
    """Register with constants of the chip, used ones are removed"""
    fields = []
    for field in register.fields:
        key = f'{register.name}.{field.name}'
        if key in values:
            if field.values:
                raise DataError(
                    f"{where}: {key} has constants already in the block")
            field = dataclasses.replace(field, values=_values(
                values.pop(key), field.width, (), f"{where}.{key}"))
        fields.append(field)
    if tuple(fields) == register.fields:
        return register
    register = dataclasses.replace(register, fields=tuple(fields))
    _check_register(register, f"{where}.{register.name}")
    return register


def _peripheral(name, table, block, existing, where):
    """existing: names of peripherals and of memories in the chip

    None instead of any of them when they are not known yet.
    """
    attributes, items = _split(table, _PERIPHERAL, where)
    _no_items(items, where)
    features = tuple(attributes.get('features', ()))
    unknown = set(features) - set(block.features)
    if unknown:
        raise DataError(
            f"{where}: {block.name} has no feature"
            f" {', '.join(sorted(unknown))}")
    _, reset_values = _split(
        attributes.get('reset_value', {}), (), where, _ARRAY_NAME)
    values = _chip_values(attributes, block, where)
    registers = [
        _with_values(
            _override(register, reset_values, where), values, where)
        for register in block.select(features, *existing)]
    if reset_values:
        raise DataError(
            f"{where}: reset value of unknown register"
            f" {', '.join(reset_values)}")
    if values:
        raise DataError(
            f"{where}: constants of unknown field {', '.join(values)}")
    _, irq = _split(attributes.get('irq', {}), (), where)
    return Peripheral(
        name=name, block=block, base=_integer(attributes, 'base', where),
        features=features,
        irq={key: _integer(irq, key, where) for key in irq},
        registers=tuple(registers), original=_original(attributes, where))


def _core_features(attributes, known, where):
    features = attributes.get('features', [])
    if not isinstance(features, list):
        raise DataError(f"{where}: 'features' must be a list")
    unknown = set(features) - set(known)
    if unknown:
        raise DataError(
            f"{where}: core has no feature {', '.join(sorted(unknown))}")
    return tuple(features)


def _check_places(peripherals, where):
    """Peripherals at the same address, interrupts with two numbers"""
    bases = {}
    interrupts = {}
    for key, peripheral in peripherals.items():
        if peripheral.base in bases:
            raise DataError(
                f"{where}.{key}: same address as {bases[peripheral.base]}")
        bases[peripheral.base] = key
        for irq, number in peripheral.irq.items():
            if interrupts.setdefault(irq, number) != number:
                raise DataError(f"{where}.{key}: {irq} has two numbers")


class Data:
    """Data directory, names are paths of files without slashes

    Chip STM32F303xC is in stm32/f3/03xC.toml, only names of directories are
    converted to upper case. Block adc_l1 is in stm32/blocks/adc/l1.toml, with
    '_' instead of slashes. Cores are in arm/cores, their blocks in arm/blocks.
    Tables of pins are in stm32/pins, they are shared by chips.

    Shared chip tables (only for include) have names of files starting with '_',
    without directories.
    """

    def __init__(self, path=DATA_DIR):
        self._path = pathlib.Path(path)
        self._paths = {}
        self._blocks = {}
        self._pins = {}

    def _load(self, path):
        try:
            with open(path, 'rb') as toml_file:
                return tomllib.load(toml_file)
        except tomllib.TOMLDecodeError as err:
            raise DataError(f"{path}: {err}") from err

    def _files(self, kind):
        """Dict {(vendor, name): path} of 'blocks', 'cores', 'pins' or 'chips'"""
        if kind not in self._paths:
            files = self._paths[kind] = {}
            for path in sorted(self._path.glob('*/**/*.toml')):
                vendor, *parts = path.relative_to(
                    self._path).with_suffix('').parts
                if parts[0] in ('blocks', 'cores', 'pins'):
                    found, *parts = parts
                    name = '_'.join(parts)
                else:
                    found = 'chips'
                    name = parts.pop()
                    if not name.startswith('_'):
                        name = ''.join((vendor, *parts)).upper() + name
                if found != kind:
                    continue
                if (vendor, name) in files:
                    raise DataError(
                        f"{name}: in {files[vendor, name]} and {path}")
                files[vendor, name] = path
        return self._paths[kind]

    def _names(self, kind):
        return sorted(self._files(kind))

    def block_names(self):
        """List of tuples (vendor, block name)"""
        return self._names('blocks')

    def chip_names(self):
        """List of chip names"""
        return [
            name for _, name in self._names('chips')
            if not name.startswith('_')]

    def find_chips(self, device):
        """Chips which can be a device: dict {name: codes of FLASH size}

        Device is a name of ST, full or not: STM32F303VCT6, STM32F303VC,
        STM32F303xC or STM32F303, x is any letter. Name of a chip can be there,
        too. Codes are for Chip.memories(), which needs them only when the chip
        has flash_codes.
        """
        tables = {
            name: self.chip_table(name).get('devices', [])
            for name in self.chip_names()
            if name.startswith(_device.line(device))}
        result = _device.find(device, tables)
        if not result and device in tables:
            return _device.find(_device.line(device), {
                device: tables[device]})
        return result

    def block(self, vendor, name):
        """Block by vendor and name"""
        key = vendor, name
        if key not in self._blocks:
            self._blocks[key] = parse_block(
                name, self._table(vendor, 'blocks', name))
        return self._blocks[key]

    def pin_table_names(self):
        """List of tuples (vendor, name of a table of pins)"""
        return self._names('pins')

    def pin_table(self, vendor, name):
        """Shared table of pins: dict {pin: {function: number or None}}"""
        key = vendor, name
        if key not in self._pins:
            self._pins[key] = _pin.parse_table(
                self._table(vendor, 'pins', name), name)
        return self._pins[key]

    def is_pin_table_imported(self, vendor, name):
        """True if a table of pins was made by a tool and nobody has reviewed it"""
        return 'imported' in self._table(vendor, 'pins', name)

    def _table(self, vendor, kind, name, parents=()):
        """Table of a block or chip with all included tables merged"""
        if name in parents:
            raise DataError(f"{name}: include cycle")
        if len(parents) >= _INCLUDE_LEVELS:
            raise DataError(f"{name}: too many levels of include")
        path = self._files(kind).get((vendor, name))
        if path is None:
            raise DataError(f"{name}: not found in {kind} of {vendor}")
        table = self._load(path)
        result = {}
        for include in table.pop('include', []):
            included = self._table(vendor, kind, include, parents + (name,))
            if kind == 'blocks':
                # each block has its own, they are used by different chips
                included.pop('variants', None)
            elif kind == 'chips':
                # a device is only one chip
                for key in ('devices', 'description'):
                    included.pop(key, None)
            result = _merge(result, included)
        return _without_removed(_merge(result, table))

    def core_names(self):
        """List of core names"""
        return [name for _, name in self._names('cores')]

    def _peripherals(self, vendor, items, existing, where):
        """Dict {name: Peripheral} from their tables

        Constants can be the ones of another peripheral, given by its name.
        """
        peripherals = {}
        for key, table in items.items():
            if not isinstance(table, dict) or 'block' not in table:
                raise DataError(f"{where}.{key}: block is missing")
            if isinstance(table.get('values'), str):
                other = items.get(table['values'])
                if (not isinstance(other, dict)
                        or not isinstance(other.get('values'), dict)):
                    raise DataError(
                        f"{where}.{key}: {table['values']} has no 'values'")
                table = {**table, 'values': other['values']}
            peripherals[key] = _peripheral(
                key, table, self.block(vendor, table['block']), existing,
                f"{where}.{key}")
        return peripherals

    def _core(self, table, where):
        """Core of a chip, its table is merged over the one of the core

        Peripheral of the core with a `feature` exists only when the chip has
        this feature.
        """
        attributes, changes = _split(table, _CHIP_CORE, where)
        name = attributes.get('block')
        if name not in self.core_names():
            raise DataError(f"{where}: unknown core '{name}'")
        core, items = _split(
            self._table(_CORE_VENDOR, 'cores', name), _CORE, name)
        known = core.get('features', [])
        features = _core_features(attributes, known, where)
        unknown = changes.keys() - items.keys()
        if unknown:
            raise DataError(
                f"{where}: {name} doesn't have {', '.join(sorted(unknown))}")
        selected = {}
        for key, item in _without_removed(_merge(items, changes)).items():
            needed = _feature(item, known, f"{name}.{key}")
            if all(feature in features for feature in needed):
                selected[key] = {
                    attribute: value for attribute, value in item.items()
                    if attribute != 'feature'}
        interrupts = _integer(attributes, 'interrupts', where)
        peripherals = self._peripherals(
            _CORE_VENDOR, selected, (None, None), where)
        core = Core(
            name=name, description=core.get('description', ''),
            features=features,
            priority_bits=_integer(attributes, 'priority_bits', where),
            interrupts=interrupts, peripherals=peripherals,
            original=_original(core, name, shared=True))
        if not 1 <= core.priority_bits <= 8:
            raise DataError(f"{where}: wrong 'priority_bits'")
        core.variants()
        return core

    def core(self, name):
        """Core with all its features, without any chip

        It is only for checks and comparison. Priorities have all 8 bits, and
        the core doesn't have any interrupts, a chip selects them.
        """
        if name not in self.core_names():
            raise DataError(f"{name}: unknown core")
        table = self._table(_CORE_VENDOR, 'cores', name)
        return self._core({
            'block': name, 'features': table.get('features', []),
            'priority_bits': 8, 'interrupts': 0}, name)

    def _vendor(self, name):
        """Vendor of a chip"""
        vendors = [
            vendor for vendor, chip_name in self._names('chips')
            if chip_name == name]
        if not vendors or name.startswith('_'):
            raise DataError(f"{name}: unknown chip")
        if len(vendors) > 1:
            raise DataError(f"{name}: chip is in more vendors")
        return vendors[0]

    def includes(self, name):
        """Names of tables which the chip includes directly"""
        path = self._files('chips')[self._vendor(name), name]
        return self._load(path).get('include', [])

    def chip_table(self, name):
        """Content of the chip table with all included ones merged"""
        return self._table(self._vendor(name), 'chips', name)

    def chip(self, name, pins=True):
        """Chip with all included tables merged

        Pins can be left out, for the tool which makes their tables.
        """
        vendor = self._vendor(name)
        attributes, items = _split(self.chip_table(name), _CHIP, name)
        incomplete = attributes.get('incomplete', False)
        if not isinstance(incomplete, bool):
            raise DataError(f"{name}: 'incomplete' must be true or false")
        # false isn't allowed, it would say nothing about who reviewed it
        imported = attributes.get('imported')
        if imported not in (None, 'changed') and imported is not True:
            raise DataError(f"{name}: 'imported' must be true or \"changed\"")
        existing = (
            None if incomplete else frozenset(items),
            frozenset(attributes['memory']) if 'memory' in attributes
            else None)
        svd = attributes.get('svd', name)
        if not isinstance(svd, str) or not svd:
            raise DataError(f"{name}: 'svd' must be a name of a file")
        core = None
        if 'core' in attributes:
            core = self._core(attributes['core'], f"{name}.core")
        peripherals = self._peripherals(vendor, items, existing, name)
        devices = _device.parse_devices(attributes, name)
        chip = Chip(
            name, attributes.get('description', ', '.join(devices)),
            peripherals,
            _original(attributes, name, shared=True), incomplete, core, svd,
            _memory.parse_memories(
                attributes['memory'], peripherals, incomplete,
                f"{name}.memory") if 'memory' in attributes else {},
            _memory.parse_factory(
                attributes.get('factory', {}), f"{name}.factory"),
            tuple(
                route for key, table in items.items()
                if table.keys() & {'requests', 'outputs'}
                for route in _dma.parse_routes(
                    key, table, peripherals, incomplete, f"{name}.{key}")),
            imported is not None,
            _clock.parse_clocks(
                attributes['clocks'], peripherals, f"{name}.clocks")
            if 'clocks' in attributes else None,
            devices,
            _pin.parse_pins(
                attributes['pins'],
                lambda table: self.pin_table(vendor, table), peripherals,
                incomplete, f"{name}.pins")
            if pins and 'pins' in attributes else {})
        codes = _device.flash_codes(devices)
        if codes and chip.flash_codes and codes != set(chip.flash_codes):
            raise DataError(
                f"{name}: other codes of FLASH size in 'devices' than in"
                " 'memory'")
        if core:
            both = chip.peripherals.keys() & core.peripherals.keys()
            if both:
                raise DataError(
                    f"{name}: {', '.join(sorted(both))} is also in the core")
            for key, peripheral in chip.all_peripherals.items():
                for irq, number in peripheral.irq.items():
                    if number >= core.interrupts:
                        raise DataError(
                            f"{name}.{key}: {irq} is out of interrupts of the"
                            " core")
        _check_places(chip.all_peripherals, name)
        # every used combination of features must have a variant
        chip.variants()
        return chip
