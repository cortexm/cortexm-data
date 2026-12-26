"""Import of STM32 MCUs which nobody has described by hand

One MCU is one CMSIS device header of ST. Each of its peripherals gets a block
which is already described and used by another chip (reference). Three sources
say which one, always as a difference between the MCU and the reference, so known
errors of the sources, which both of them have, don't matter:

    SVD         registers and bits of fields of the instance, one file can be
                shared by more MCUs
    header      registers and bits of macros of its type, shared by all
                instances
    versions    name and version of the peripheral in STM32_open_pin_data

Optional parts of the block (features) are the ones of the reference, changed
when registers and bits of such a part appeared or disappeared in the sources.
What none of the sources says (features which only instances differ in, meaning
of constants) is as in the most similar MCU.

Peripheral which differs too much from all blocks isn't imported. It is listed in
the comment of the chip, which is then `incomplete`, and needs a new block made by
hand (tools/draft.py).

Usage:
    python3 -m tools.importer STM32F4           import all MCUs of a series
    python3 -m tools.importer STM32F405         or only some of them
    python3 -m tools.importer --dry-run F4      only print what would be done
    python3 -m tools.importer --check           hide each described chip, import
                                                it and compare with our data
    python3 -m tools.importer --check STM32F407 only one of them

Only chips with `imported = true` are written again. The ones made by hand and the
ones with `imported = "changed"` (somebody has fixed them) never.

Sources are looked for next to this repository: ../svd-stm32/svd and ../_sources.
"""

import argparse
import collections
import dataclasses
import functools
import json
import pathlib
import re
import sys
import textwrap
import xml.etree.ElementTree as ET
from concurrent import futures

from io_data import reader as _reader
from io_data import svd as _svd
from tools import compare as _compare
from tools import header as _header

_ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
_SVD_DIR = _ROOT / 'svd-stm32' / 'svd'
_SOURCES = _ROOT / '_sources'
_PINS = _SOURCES / 'STM32_open_pin_data' / 'mcu'

# stm32f303xc.h, stm32l152xba.h, stm32f410cx.h
_HEADER_NAME = re.compile(r'stm32([a-z]\d[0-9a-z]\d)([0-9a-z]{2,3})')
# STM32F303CB, STM32L151CB-A
_DEVICE = re.compile(r'STM32(\w{4})(\w)(\w)(?:-([AX]))?')
# STM32F303C(B-C)Tx, STM32L151C(6-8-B)TxA
_PIN_DEVICE = re.compile(r'STM32(\w{4})(\w)(?:\(([^)]+)\)|(\w))\w*?x([A-Z]?)')
# codes of FLASH size, ordered by the size
_FLASH_CODES = '3468BZCDEYFGHI'
# a part of a peripheral with an own instance in the header
_PART = re.compile(
    r'(\w+?)_(Channel|Stream|Bank|Block|RequestGen|Filter|Layer|Monitor|Tim[A-F]'
    r'|Common$|D[12]$)\w*', re.I)
# instances in headers which are not peripherals: option bytes in FLASH
_NOT_PERIPHERALS = {'OB'}
# peripherals of the core with an interrupt of the vendor
_CORE_PERIPHERALS = {'FPU'}
_XMLNS = '{http://dummy.com}'
# names of peripherals in STM32_open_pin_data which differ from headers
_PIN_NAMES = {'HDMI_CEC': 'CEC', 'SPDIFRX1': 'SPDIFRX', 'HRTIM': 'HRTIM1'}
_PORT = re.compile(r'P([A-K])\d')
# registers of one peripheral are searched up to this distance
_SPAN = 0x400
# parts of one peripheral (COMP1, COMP2) are nearer than this
_NEAR = 0x40
# differences of headers are limited, names of macros are often changed
_MAX_HEADER = 40
# how many differences a block can have to be used, and which part of its size
_MAX_DIFFERENCE = 4
_MAX_PART = 0.1
# header of another MCU in the same series must be similar, too
_MAX_HEADER_PART = 0.25
# how many changes is a missing feature which all variants of the block have
_MISSING_PART = 4
# how many differences is another instance of the same series (TIM16 for TIM17)
_OTHER_NAME = 4
# number of interrupts of NVIC which can't be selected by the vendor
_FIXED_INTERRUPTS = {'cm0': 32, 'cm0plus': 32}
# how our data say that the chip was imported, the second one was changed by hand
_IMPORTED = True
# what sources have wrong: {(chip, peripheral): block}
_BLOCKS_BY_MANUAL = {
    # 5 backup registers in the header, 20 in RM0038 20.3.13 and DocID024330 3.5
    ('STM32L152xBA', 'RTC'): 'rtc_v2_l1_bkp20',
    # 20 of them in headers, five in DS9895 3.16, DS9896 3.16 and RM0365 27.3
    ('STM32F301', 'RTC'): 'rtc_v2_f3_bkp5',
    ('STM32F302x8', 'RTC'): 'rtc_v2_f3_bkp5',
    ('STM32F318', 'RTC'): 'rtc_v2_f3_bkp5',
    # one channel (RM0365 16.9, RM0366 13.9), headers have also DHR12RD, DHR12LD and
    # DHR8RD with only a half of their bits
    **{(chip, 'DAC1'): 'dac_v1_1ch' for chip in (
        'STM32F301', 'STM32F302x8', 'STM32F302xC', 'STM32F302xE', 'STM32F318')},
    # the same as F373, without PVD
    ('STM32F378', 'EXTI'): 'exti_f4',
    # two groups of lines (RM0366 11.3), the SVD file has only the first one
    ('STM32F301', 'EXTI'): 'exti_f3',
    ('STM32F318', 'EXTI'): 'exti_f3',
    # CR2 is missing in old SVD files, RM0091 21.4.2 has it
    ('STM32F051', 'TIM6'): 'tim_v1_basic',
    ('STM32F058', 'TIM6'): 'tim_v1_basic',
}
# features which the SVD file doesn't have: {(chip, peripheral): features}
_FEATURES_BY_MANUAL = {
    # RM0038 18.5.2 has SMCR of both timers in all L1
    **{(chip, name): {'etr'}
       for chip in ('STM32L100xB', 'STM32L100xBA')
       for name in ('TIM10', 'TIM11')},
    # the same header and DEV_ID as STM32F410Rx
    ('STM32F410Tx', 'TIM11'): {'ti1_rmp'},
}
# The same silicon with a newer SVD file: STM32F3x8 and STM32F0x1 are old, and the
# first one is shared by different MCUs. All pairs have the same DEV_ID.
_NEWER_SVD = {
    'STM32F071': 'STM32F0x2',
    'STM32F318': 'STM32F301',
    'STM32F328': 'STM32F303',
    'STM32F358': 'STM32F303',
    'STM32F378': 'STM32F373',
    'STM32F398': 'STM32F303',
}


@functools.cache
def _devices(series):
    """Dict {device: name of its SVD file} of a series (f0)"""
    path = _SVD_DIR / f'STM32{series.upper()}' / 'devices.json'
    if not path.exists():
        return {}
    return {
        device: next(iter(cores.values()))['svd']
        for device, cores in json.loads(path.read_text()).items()}


@functools.cache
def header_paths(series):
    """Dict {(line, suffix): path}, line is F303 and suffix xc"""
    result = {}
    directory = _SOURCES / f'cmsis-device-{series}' / 'Include'
    for path in sorted(directory.glob('*.h')):
        match = _HEADER_NAME.fullmatch(path.stem)
        if match:
            result[match[1].upper(), match[2]] = path
    return result


@functools.cache
def _pin_files(line):
    """List of (letter of pins, codes of FLASH, revision, path) of a line"""
    result = []
    for path in sorted(_PINS.glob(f'STM32{line}*.xml')):
        match = _PIN_DEVICE.match(path.stem)
        if match:
            codes = (match[3] or match[4]).split('-')
            result.append((match[2], codes, match[5], path))
    return result


def chip_name(line, suffix):
    """Name of our chip: STM32F407, or STM32F303xC when a line has more MCUs"""
    lines = [key for key in header_paths(line[:2].lower()) if key[0] == line]
    if len(lines) == 1:
        return f'STM32{line}'
    return f'STM32{line}' + ''.join(
        letter if letter == 'x' else letter.upper() for letter in suffix)


def chip_path(name, series):
    """File of our chip: stm32/f3/03xC.toml for STM32F303xC"""
    series = series.lower()
    return _reader.DATA_DIR / 'stm32' / series / (
        name.removeprefix(f'STM32{series.upper()}') + '.toml')


class Mcu:
    """Sources of one MCU, name is the one of our chip

    Attributes:
        series: f3
        header_name: stm32f303xc
    """

    def __init__(self, name, line, suffix):
        self.name = name
        self.line = line
        self.series = line[:2].lower()
        self._suffix = suffix
        self._path = header_paths(self.series)[line, suffix]
        self.header_name = self._path.stem

    @functools.cached_property
    def header(self):
        """Parsed CMSIS header"""
        return _header.Header(
            self._path.read_text(encoding='utf-8', errors='replace'))

    def _is_mine(self, pins, code, revision):
        """True if a device belongs to this header, not to another one"""
        suffixes = [
            suffix for line, suffix in header_paths(self.series)
            if line == self.line]
        if len(suffixes) == 1:
            return True
        if self._suffix[0] != 'x':
            return self._suffix[0].upper() == pins
        # xb, xc, xe: the smallest one which is big enough
        revision = revision if revision in ('A', 'X') else ''
        candidates = [
            suffix for suffix in suffixes
            if suffix[2:].upper() == revision
            and _FLASH_CODES.index(suffix[1].upper())
            >= _FLASH_CODES.index(code)]
        return bool(candidates) and self._suffix == min(
            candidates,
            key=lambda suffix: _FLASH_CODES.index(suffix[1].upper()))

    @functools.cached_property
    def devices(self):
        """Dict {device: SVD name}"""
        result = {}
        for device, svd_name in _devices(self.series).items():
            match = _DEVICE.fullmatch(device)
            if (match and match[1] == self.line
                    and self._is_mine(match[2], match[3], match[4])):
                result[device] = svd_name
        return result

    @functools.cached_property
    def svd_name(self):
        """Name of the SVD file, None when there isn't any"""
        names = set(self.devices.values())
        return names.pop() if len(names) == 1 else None

    @functools.cached_property
    def _svd(self):
        """Tuple (registers, interrupts) of SVD"""
        registers = collections.defaultdict(list)
        interrupts = collections.defaultdict(set)
        name = _NEWER_SVD.get(self.name, self.svd_name)
        if name is None:
            return registers, interrupts
        document = _svd.load(
            _SVD_DIR / f'STM32{self.series.upper()}' / f'{name}.svd')
        for base, irq, items in _compare.peripherals(document).values():
            for name, number in irq.items():
                interrupts[number].add(name.upper())
            for offset, places in items.items():
                registers[base + offset] += places
        return registers, interrupts

    @property
    def registers(self):
        """Registers in SVD: dict {address: list of (attributes, fields)}"""
        return self._svd[0]

    @property
    def svd_interrupts(self):
        """Interrupts in SVD: dict {number: set of names}"""
        return self._svd[1]

    @functools.cached_property
    def _pin_trees(self):
        return [
            ET.parse(path).getroot()
            for pins, codes, revision, path in _pin_files(self.line)
            if any(self._is_mine(pins, code, revision) for code in codes)]

    @functools.cached_property
    def versions(self):
        """Dict {instance: set of (name, version) of the peripheral}"""
        result = collections.defaultdict(set)
        for tree in self._pin_trees:
            for item in tree.iter(f'{_XMLNS}IP'):
                name = item.get('InstanceName')
                result[_PIN_NAMES.get(name, name)].add(
                    (item.get('Name'), item.get('Version')))
        return result

    @functools.cached_property
    def ports(self):
        """Letters of GPIO which have at least one pin in any package"""
        return {
            match[1] for tree in self._pin_trees
            for pin in tree.iter(f'{_XMLNS}Pin')
            for match in [_PORT.match(pin.get('Name'))] if match}

    @functools.cached_property
    def dev_id(self):
        """DEV_ID of DBGMCU, None when it isn't known"""
        dies = {
            die.text for tree in self._pin_trees
            for die in tree.iter(f'{_XMLNS}Die')}
        return int(dies.pop()[3:], 16) if len(dies) == 1 else None


def find_mcu(name):
    """Mcu by the name of our chip"""
    line, series = name[5:9], name[5:7].lower()
    for header_line, suffix in header_paths(series):
        if header_line == line and chip_name(line, suffix) == name:
            return Mcu(name, line, suffix)
    raise KeyError(f"no header of {name}")


def _facts(registers):
    """Set of (offset,) of registers and (offset, lsb, width) of fields

    Registers are a dict {offset: list of (attributes, fields)}. Names are not
    there, they are often different in SVD.
    """
    result = set()
    for offset, items in registers.items():
        result.add((offset,))
        for _, fields in items:
            result.update(
                (offset, lsb, field['width']) for lsb, field in fields.items())
    return result


def _block_facts(block, features, _cache={}):
    """The same as _facts() of a block"""
    # blocks can't be hashed, but their names are unique
    key = block.name, frozenset(features)
    if key not in _cache:
        result = set()
        for register in block.select(features):
            for _, offset in register.places():
                result.add((offset,))
                result.update(
                    (offset, lsb, field.width) for field in register.fields
                    for _, lsb in field.expand())
        _cache[key] = frozenset(result)
    return _cache[key]


def _region(addresses, base, end):
    """Items of a dict {address: value} as {offset: value}"""
    return {
        address - base: value for address, value in addresses.items()
        if base <= address < end}


def _ends(bases):
    """Dict {base: end of its region}, up to the next one"""
    order = sorted(bases)
    return {
        base: min(following, base + (
            0x4000 if following - base > 0x4000 else _SPAN))
        for base, following in zip(order, [*order[1:], 1 << 32])}


def _stem(type_name):
    """Prefix of macros of a type: SPI for SPI_TypeDef"""
    return re.sub(r'(Type|_?TypeDef)$', '', type_name).partition('_')[0]


def _header_facts(mcu, base, end, stem):
    """What the header says about a peripheral

    Set of (offset,) and (offset, lsb, width) as in _facts(). Register in an array
    (CCR of DMA channels) has its fields only at the first one. Macros which
    don't belong to a register have their name instead of the offset.
    """
    facts = set()
    names = {}
    for address, places in sorted(mcu.header.registers.items()):
        if not base <= address < end:
            continue
        facts.add((address - base,))
        for place in places:
            name = place.name.partition('[')[0].upper()
            for key in (
                    name, re.sub(r'\d+', 'X', name), re.sub(r'\d+$', '', name),
                    re.sub(r'\d+$', 'X', name)):
                # register APB1FZ has macros APB1_FZ_*
                names.setdefault(key.replace('_', ''), address - base)
    for macro, (lsb, mask) in mcu.header.macros.items():
        if not macro.startswith(f'{stem}_') or not mask >> lsb & 1:
            continue
        words = macro.upper().split('_')[1:]
        # macro with only the name of the register is its only field (RTC_BKP0R)
        for count in range(len(words), 0, -1):
            if ''.join(words[:count]) in names:
                offset = names[''.join(words[:count])]
                break
        else:
            offset = macro
        facts.update(
            (offset, part, width)
            for _, part, width in _header.parts('', lsb, mask))
    return facts


@dataclasses.dataclass
class Instance:
    """Peripheral of an imported MCU, stem is the prefix of its macros"""
    name: str
    base: int
    end: int
    stem: str
    header_names: list


class Sources:
    """What sources say about one peripheral"""

    def __init__(self, mcu, base, end, stem, header_names):
        self.svd = _facts(_region(mcu.registers, base, end))
        self.header = _header_facts(mcu, base, end, stem)
        # facts of SVD about all instances with the same type
        self.siblings = []
        names = set(header_names)
        # all DMA have only one version. Version of GPIO is for alternate
        # functions of pins, not for its registers
        names.update('DMA' for name in header_names if name.startswith('DMA'))
        self.versions = set().union(
            *(mcu.versions.get(name, ()) for name in names))


class Reference:
    """Chip which is already described, with sources of its MCU"""

    def __init__(self, chip, mcu):
        self.chip = chip
        self.mcu = mcu
        self._ends = _ends(
            {item.base for item in chip.peripherals.values()})

    @functools.cached_property
    def places(self):
        """Dict {instance of the header: (our peripheral, distance)}"""
        result = {}
        for name, (_, address) in self.mcu.header.instances.items():
            for peripheral in self.chip.peripherals.values():
                if peripheral.base <= address < self._ends[peripheral.base]:
                    result[name] = peripheral.name, address - peripheral.base
        return result

    @functools.cached_property
    def stems(self):
        """Dict {our peripheral: prefix of its macros}"""
        result = {}
        instances = sorted(
            self.places.items(), key=lambda item: item[1][1], reverse=True)
        for name, (peripheral, _) in instances:
            result[peripheral] = _stem(self.mcu.header.instances[name][0])
        return result

    def size(self, name):
        """Size of the region of our peripheral"""
        base = self.chip.peripherals[name].base
        return self._ends[base] - base

    @functools.cache
    def sources(self, name):
        """Sources of our peripheral"""
        base = self.chip.peripherals[name].base
        return Sources(self.mcu, base, self._ends[base], self.stems[name], [
            header_name
            for header_name, (peripheral, _) in self.places.items()
            if peripheral == name])

    @functools.cache
    def similarity(self, mcu):
        """How similar is the MCU, 1 is the same header"""
        ours = set(self.mcu.header.macros.items())
        others = set(mcu.header.macros.items())
        return len(ours & others) / len(ours | others)


@dataclasses.dataclass
class Proposal:
    """Block for one peripheral

    Numbers of differences from SVD and from the header which features don't
    explain are None when the source can't be used. Size is the number of
    registers and fields of the block. Version says whether it is the same as
    the one of the reference, None when it isn't known. Changes is the number of
    features which the reference has in another way, missing ones which every
    variant of the block has are counted more times.
    """
    instance: Instance
    reference: Reference | None = None
    model: str = ''
    block: _reader.Block | None = None
    features: tuple = ()
    svd: int | None = None
    header: int | None = None
    size: int = 0
    version: bool | None = None
    changes: int = 0
    is_same_series: bool = False
    is_by_manual: bool = False
    extra: tuple = ()
    irq: dict = dataclasses.field(default_factory=dict)
    reset_value: dict = dataclasses.field(default_factory=dict)

    @property
    def difference(self):
        """All differences together, for the choice of the best reference

        SVD files of one series are of different age, so they count less there.
        """
        svd = self.svd or 0
        return (
            (svd / 2 if self.is_same_series else svd)
            + min(self.header or 0, _MAX_HEADER) + 2 * self.changes
            + (self.model != self.instance.name)
            * (_OTHER_NAME if self.is_same_series else 1))

    @property
    def is_usable(self):
        """Block is similar enough

        One source is enough, the other one can be wrong or for another MCU. Only
        a header of the same series is always for the right one.
        """
        if self.block is None:
            return False
        if self.is_by_manual:
            return True
        known = [item for item in (self.svd, self.header) if item is not None]
        limit = max(_MAX_DIFFERENCE, _MAX_PART * self.size)
        header_limit = max(_MAX_DIFFERENCE, _MAX_HEADER_PART * self.size)
        return bool(known) and min(known) <= limit and (
            not self.is_same_series or (self.header or 0) <= header_limit)

    @property
    def is_sure(self):
        """No source is against it and at least two of them agree"""
        votes = [
            None if self.svd is None else not self.svd,
            None if self.header is None else not self.header,
            self.version]
        return False not in votes and votes.count(True) >= 2


def _names(mcu, references):
    """Dict {instance of the header: (our name, distance or None)}

    Distance is None for a part of a peripheral which no reference has.
    """
    result = {}
    unknown = []
    for name, (type_name, address) in mcu.header.instances.items():
        if name in _NOT_PERIPHERALS or (
                name.startswith('GPIO') and mcu.ports
                and name[4:] not in mcu.ports):
            continue
        for reference in references:
            if name in reference.places:
                our_name, distance = reference.places[name]
                if (reference.mcu.series != mcu.series
                        and name in mcu.versions
                        and name.rstrip('0123456789')
                        == our_name.rstrip('0123456789')
                        and not any(
                            distance for other, distance
                            in reference.places.values()
                            if other == our_name)):
                    # DAC or DAC1 depends on the series, COMP is more of them
                    our_name = name
                result[name] = our_name, distance
                break
        else:
            unknown.append((name, type_name, address))
    # FSMC_Bank1 and others, when FSMC alone doesn't have an instance
    banks = collections.defaultdict(list)
    for name, _, address in unknown:
        part = _PART.fullmatch(name)
        if part and part[1] not in mcu.header.instances:
            banks[part[1]].append(address)
    for name, type_name, address in unknown:
        part = _PART.fullmatch(name)
        near = [
            result[other] for other in result
            if 0 < address - mcu.header.instances[other][1] < _NEAR
            and _stem(mcu.header.instances[other][0]) == _stem(type_name)]
        if near:
            result[name] = near[0][0], None
        elif part and part[1] in mcu.header.instances:
            result[name] = part[1].upper(), None
        elif part and len(banks[part[1]]) > 1:
            result[name] = part[1].upper(), address - min(banks[part[1]])
        else:
            result[name] = name.upper(), 0
    return result


def _instances(mcu, references):
    """List of Instance: peripherals of the MCU with names as in our data"""
    found = {}
    for name, (our_name, distance) in _names(mcu, references).items():
        type_name, address = mcu.header.instances[name]
        names, places = found.setdefault(our_name, ([], []))
        names.append(name)
        if distance is not None:
            places.append((distance, address - distance, type_name))
    bases = {}
    for our_name, (names, places) in found.items():
        if places:
            base = min(places)[1]
            # two names of one instance: DAC and DAC1
            if base not in bases:
                bases[base] = our_name, _stem(min(places)[2]), names
            else:
                bases[base][2].extend(names)
    ends = _ends(bases)
    return [
        Instance(name, base, ends[base], stem, names)
        for base, (name, stem, names) in sorted(bases.items())]


def _vote(has, theirs, known, delta):
    """Vote of one source about registers and fields (delta) of a feature

    1: at least a half of them is new in the MCU, -1: most of them disappeared,
    0: nothing. Only registers which the source knows count. Field with another
    width is still there.
    """
    if not theirs or not known:
        return 0
    offsets = {item[0] for item in theirs | known}
    delta = {item for item in delta if item[0] in offsets}
    if has:
        kept = {item[:2] for item in theirs}
        gone = [item for item in delta & known if item[:2] not in kept]
        return -1 if 2 * len(gone) > len(delta) else 0
    new = delta & (theirs - known)
    return 1 if new and 2 * len(new) >= len(delta) else 0


def _is_forgotten(delta, theirs):
    """Header has registers of a feature, but SVD in none of more instances

    BRR of all GPIO is missing in old SVD files. When only some instances don't
    have it, they differ (LCKR of F0).
    """
    registers = {item for item in delta if len(item) == 1}
    return (
        bool(registers) and registers <= theirs.header
        and len(theirs.siblings) > 1
        and not any(registers & facts for facts in theirs.siblings))


def _select_features(
        block, features, theirs, known, is_same_series, is_same_version):
    """Features of the reference changed by the sources"""
    result = set(features)
    for feature in block.features:
        delta = (
            _block_facts(block, result | {feature})
            - _block_facts(block, result - {feature}))
        votes = [
            _vote(feature in result, new, old, delta)
            for new, old in (
                (theirs.svd, known.svd), (theirs.header, known.header))]
        if theirs.header and 2 * len(delta & theirs.header) < len(delta):
            # header is exact for the MCU, SVD can be shared by more of them
            votes[0] = min(votes[0], 0)
        if is_same_series and (
                is_same_version or _is_forgotten(delta, theirs)):
            # SVD files of one series are of different age
            votes[0] = 0
        if theirs.svd and not is_same_series and not delta & theirs.svd:
            # header has it in the type, but maybe not for this instance
            votes[1] = min(votes[1], 0)
        if delta and delta <= theirs.svd and not is_same_series:
            # macros of another series can have only other names
            votes[1] = max(votes[1], 0)
        if sum(votes) > 0:
            result.add(feature)
        elif sum(votes) < 0:
            result.discard(feature)
    return tuple(item for item in block.features if item in result)


def _common_features(block):
    """Features which all variants have: tim_v1_advanced without break isn't it"""
    return set.intersection(*map(set, block.variants.values()))


@functools.cache
def _other_blocks():
    """Dict {name: its versions made for imported chips, no reference has them}

    rtc_v2_l1_cat1 belongs to rtc_v2_l1, not to rtc_v2.
    """
    data = _reader.Data()
    used = {
        peripheral.block.name for name in _described_names()
        for peripheral in data.chip(name).peripherals.values()}
    result = collections.defaultdict(list)
    for vendor, name in data.block_names():
        if vendor == 'stm32' and name not in used:
            owner = max(
                (item for item in used if name.startswith(f'{item}_')),
                key=len, default=None)
            result[owner].append(data.block(vendor, name))
    return result


def _score(mcu, instance, theirs, reference, name, block=None):
    """Proposal by one peripheral of a reference

    With another block than the reference has, the header must have all what is
    different in it. SVD doesn't, one file is shared by more MCUs of the series.
    """
    known = reference.sources(name)
    peripheral = reference.chip.peripherals[name]
    is_other = block is not None
    block = block or peripheral.block
    is_same_series = reference.mcu.series == mcu.series
    version = (
        bool(theirs.versions & known.versions)
        if theirs.versions and known.versions else None)
    features = _select_features(
        block, [item for item in peripheral.features if item in block.features],
        theirs, known, is_same_series, version)
    # what other features, or the other block, explain
    explained = (
        _block_facts(peripheral.block, peripheral.features)
        ^ _block_facts(block, features))
    # region of a peripheral is up to the next described one, so there can be also
    # another peripheral behind it (TIM20 behind TIM17 of F303xC)
    size = min(
        instance.end - instance.base, reference.size(name))
    svd, header = (
        len({
            item for item in (new ^ old) - explained
            # macros without a known register have a name instead of the offset
            if isinstance(item[0], str) or item[0] < size})
        if new and old else None
        for new, old in (
            (theirs.svd, known.svd), (theirs.header, known.header)))
    if is_other and header is not None:
        header = len(theirs.header ^ known.header ^ explained)
    return Proposal(
        instance, reference, name, block, features, svd, header,
        len(_block_facts(block, features)), version,
        changes=len(set(features) ^ set(peripheral.features)) + is_other
        + _MISSING_PART * len(
            _common_features(block) & set(peripheral.features)
            - set(features)),
        is_same_series=is_same_series)


def _extra(proposal, theirs):
    """Registers and fields of the block which the MCU probably doesn't have

    Header of the reference has them and the one of the MCU doesn't. Bits linked
    to a missing peripheral aren't there, the reader removes them.
    """
    known = proposal.reference.sources(proposal.model).header
    if not known or not theirs.header:
        return ()
    gone = known - theirs.header
    # field with another width is still there
    kept = {item[:2] for item in theirs.header}
    result = []
    for register in proposal.block.select(proposal.features):
        for name, offset in register.places():
            if (offset,) in gone:
                result.append(name)
                continue
            result += [
                f'{name}.{field_name}' for field in register.fields
                if not field.peripherals and not field.memories
                for field_name, lsb in field.expand()
                if (offset, lsb, field.width) in gone
                and (offset, lsb) not in kept]
    return tuple(result)


def _reset_values(mcu, proposal):
    """Reset values which differ from the block, as in the reference

    Values of SVD are not used, the ones which differ from the reference were
    mostly errors in described chips.
    """
    defaults = {
        element.name: element.reset_value
        for register in proposal.block.select(proposal.features)
        for element in register.elements()}
    peripheral = proposal.reference.chip.peripherals[proposal.model]
    result = {
        element.name: element.reset_value
        for register in peripheral.registers
        for element in register.elements()
        if defaults.get(element.name, element.reset_value)
        != element.reset_value}
    if proposal.instance.name == 'DBGMCU' and mcu.dev_id is not None:
        for name in {'IDCODE', 'IDC'} & defaults.keys():
            result.pop(name, None)
            if defaults[name] != mcu.dev_id:
                result[name] = mcu.dev_id
    return result


def _irq_name(name):
    """Name of an interrupt as in our data: DMA1_CH1 for DMA1_Channel1"""
    return name.upper().replace('_CHANNEL', '_CH').replace('_STREAM', '_STR')


def _irq_owners(name):
    """Peripherals in the name of an interrupt

    USART3_4 is USART3 and USART4, USART3_6 all from USART3 to USART6.
    """
    result = []
    for part in name.split('_'):
        stem = result[-1].rstrip('0123456789') if result else ''
        number = result[-1][len(stem):] if result else ''
        if part.isdecimal() and number:
            result += [
                f'{stem}{item}'
                for item in range(int(number) + 1, int(part) + 1)]
        else:
            result.append(part)
    return result


def _assign_irq(mcu, proposals, references):
    """Give interrupts to proposals, return the ones without a peripheral"""
    owners = collections.defaultdict(set)
    for reference in references:
        for peripheral in reference.chip.all_peripherals.values():
            for irq in peripheral.irq:
                owners[irq, reference.chip.name].add(peripheral.name)
    unknown = []
    names = {
        name.upper(): proposal for proposal in proposals
        for name in proposal.instance.header_names}
    names.update({proposal.instance.name: proposal for proposal in proposals})
    for number, header_name in mcu.header.interrupts.items():
        header_name = header_name.upper()
        candidates = [
            header_name, _irq_name(header_name),
            *sorted(mcu.svd_interrupts.get(number, ()))]
        name, found = next((
            (name, owners[name, reference.chip.name])
            for reference in references for name in candidates
            if (name, reference.chip.name) in owners),
            (_irq_name(header_name), set()))
        if found & _CORE_PERIPHERALS:
            continue
        found = found & names.keys()
        for candidate in (name, header_name):
            found = found or set(_irq_owners(candidate)) & names.keys()
        # USBWakeUp, OTG_FS_WKUP
        found = found or set(sorted((
            peripheral for peripheral in names
            if name.startswith(peripheral.removeprefix('USB_'))), key=len)[-1:])
        for peripheral in found:
            names[peripheral].irq[name] = number
        if not found:
            unknown.append(header_name)
    return unknown


def propose(mcu, references):
    """Tuple (list of Proposal, interrupts without a peripheral)

    Proposal is without a block when no reference has a similar peripheral.
    """
    references = sorted(
        references, key=lambda item: item.similarity(mcu), reverse=True)
    result = []
    instances = _instances(mcu, references)
    sources = {
        instance.name: Sources(
            mcu, instance.base, instance.end, instance.stem,
            instance.header_names)
        for instance in instances}
    for instance in instances:
        theirs = sources[instance.name]
        theirs.siblings = [
            sources[item.name].svd for item in instances
            if item.stem == instance.stem and sources[item.name].svd]
        candidates = [
            _score(mcu, instance, theirs, reference, name, block)
            for reference in references
            for name, stem in reference.stems.items()
            if stem == instance.stem or name == instance.name
            for block in (None, *(
                _other_blocks().get(
                    reference.chip.peripherals[name].block.name, ())
                if reference.mcu.series == mcu.series else ()))]
        by_manual = _BLOCKS_BY_MANUAL.get((mcu.name, instance.name))
        if by_manual:
            candidates = [
                item for item in candidates if item.block.name == by_manual]
        if not candidates:
            result.append(Proposal(instance))
            continue
        # another series only when the own one doesn't have such peripheral, its
        # header isn't trusted, so it hides differences
        candidates = [
            item for item in candidates
            if item.is_same_series and item.is_usable
            and (item.version is not False or not item.svd and not item.header)
            ] or candidates
        # min() returns the first one, so the most similar MCU wins
        best = min(candidates, key=lambda item: (
            item.difference, item.version is False))
        added = _FEATURES_BY_MANUAL.get((mcu.name, instance.name), ())
        best.features = tuple(
            item for item in best.block.features
            if item in best.features or item in added)
        best.is_by_manual = bool(by_manual)
        best.extra = _extra(best, theirs)
        best.reset_value = _reset_values(mcu, best)
        result.append(best)
    return result, _assign_irq(mcu, result, references)


@functools.cache
def _described_names():
    """Names of chips which were not imported"""
    data = _reader.Data()
    return tuple(
        name for name in data.chip_names()
        if 'imported' not in data.chip_table(name))


@functools.cache
def load_references(without=None):
    """List of Reference: all described chips, imported ones are not used"""
    data = _reader.Data()
    return [
        Reference(data.chip(name), find_mcu(name))
        for name in _described_names() if name != without]


def _toml(value, is_hexadecimal=False):
    """Value in TOML"""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, int):
        return f'0x{value:08X}' if is_hexadecimal else str(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, dict):
        items = ', '.join(
            f'{key} = {_toml(item, is_hexadecimal)}'
            for key, item in value.items())
        return f'{{ {items} }}'
    return f"[{', '.join(_toml(item, is_hexadecimal) for item in value)}]"


def _core_lines(mcu, reference):
    """Core as in the most similar MCU of the series, changed by the header"""
    core = _reader.Data().chip_table(reference.chip.name)['core']
    count = _FIXED_INTERRUPTS.get(
        core['block'], max(mcu.header.interrupts) + 1)
    features = [
        name for name in core.get('features', [])
        if mcu.header.value(f'__{name.upper()}_PRESENT') != 0]
    yield '[core]'
    yield f"block = {_toml(core['block'])}"
    if features:
        yield f'features = {_toml(features)}'
    yield f"priority_bits = {mcu.header.value('__NVIC_PRIO_BITS')}"
    yield f'interrupts = {count}'
    for name, table in core.items():
        if not isinstance(table, dict):
            continue
        if name == 'FPU':
            if 'fpu' not in features:
                continue
            table = {'irq': {
                irq.upper(): number
                for number, irq in mcu.header.interrupts.items()
                if irq.upper() == 'FPU'}}
        if name == 'SCNSCB':
            # number of registers for interrupts
            table = {'reset_value': {'ICTR': (count - 1) // 32}}
        yield ''
        yield f'[core.{name}]'
        for key, value in table.items():
            yield f"{key} = {_toml(value, key == 'reset_value')}"


def _owner(name, peripherals):
    """Peripheral in a name of a request or of a trigger (TIM1_CH1)"""
    return next((
        item for item in sorted(peripherals, key=len, reverse=True)
        if name == item or name.startswith(f'{item}_')), None)


def _own_names(table, reference, names):
    """Items of a table without the ones of peripherals which don't exist"""
    return {
        key: value for key, value in table.items()
        if _owner(key, reference.chip.peripherals) in (None, *names)}


def _values(table, proposal, names):
    """Constants which depend on the chip, as in the reference of the same series"""
    if not proposal.is_same_series:
        return {}
    values = table[proposal.model].get('values', {})
    if isinstance(values, str):
        values = table[values]['values']
    known = {
        f'{register.name}.{field.name}'
        for register in proposal.block.select(proposal.features)
        for field in register.fields}
    result = {
        key: _own_names(items, proposal.reference, names)
        for key, items in values.items() if key in known}
    return {key: items for key, items in result.items() if items}


def _requests(table, proposal, names, remaps):
    """DMA requests, as in the reference of the same series

    Remaps are fields of SYSCFG, a request which needs another one is left out.
    """
    if not proposal.is_same_series:
        return {}
    result = {}
    for name, item in _own_names(
            table[proposal.model].get('requests', {}), proposal.reference,
            names).items():
        if isinstance(item, dict):
            item = {
                channel: value for channel, value in item.items()
                if not isinstance(value, str) or all(
                    part.partition('=')[0].strip() in remaps
                    for part in value.split(','))}
        if item != {}:
            result[name] = item
    return result


def _peripheral_lines(proposal, table, names, remaps, done):
    """Lines of one peripheral, done are {name: constants} of previous ones"""
    source = f'{proposal.reference.chip.name}.{proposal.model}'
    differences = [
        f'{count} in {name}'
        for name, count in (('SVD', proposal.svd), ('header', proposal.header))
        if count]
    yield f'# as {source}' + (
        f", differences: {', '.join(differences)}" if differences else '')
    if proposal.extra:
        yield from textwrap.wrap(
            f"not in the header: {' '.join(proposal.extra)}", 88,
            initial_indent='# ', subsequent_indent='#     ',
            break_long_words=False, break_on_hyphens=False)
    yield f'[{proposal.instance.name}]'
    yield f'block = {_toml(proposal.block.name)}'
    yield f'base = {_toml(proposal.instance.base, True)}'
    if proposal.features:
        yield f'features = {_toml(proposal.features)}'
    if proposal.irq:
        yield f'irq = {_toml(proposal.irq)}'
    if proposal.reset_value:
        yield f'reset_value = {_toml(proposal.reset_value, True)}'
    values = _values(table, proposal, names)
    same = next((name for name, item in done.items() if item == values), None)
    if values and same:
        yield f'values = {_toml(same)}'
    outputs = table[proposal.model].get('outputs')
    requests = _requests(table, proposal, names, remaps)
    if outputs and requests:
        yield f'outputs = {_toml(outputs)}'
    if values and not same:
        done[proposal.instance.name] = values
        yield ''
        yield f'[{proposal.instance.name}.values]'
        for key, items in values.items():
            yield f'{_toml(key)} = {_toml(items)}'
    if requests:
        yield ''
        yield f'[{proposal.instance.name}.requests]'
        for name, item in requests.items():
            yield f'{name} = {_toml(item)}'


def chip_text(mcu, proposals, unknown, references):
    """Chip table in TOML"""
    data = _reader.Data()
    usable = [item for item in proposals if item.is_usable]
    missing = [item for item in proposals if not item.is_usable]
    names = {item.instance.name for item in proposals}
    nearest = max(
        (item for item in references if item.mcu.series == mcu.series),
        key=lambda item: item.similarity(mcu))
    remaps = {
        field.name for item in usable if item.instance.name == 'SYSCFG'
        for register in item.block.select(item.features)
        for field in register.fields}
    codes = sorted(
        {_DEVICE.fullmatch(device)[3] for device in mcu.devices},
        key=_FLASH_CODES.index)
    comment = [
        "SPDX-License-Identifier: Apache-2.0 AND BSD-3-Clause AND MIT", "",
        f"Derived from {f'SVD file {mcu.svd_name}, ' if mcu.svd_name else ''}"
        f"CMSIS header {mcu.header_name} (Apache-2.0)",
        "and STM32_open_pin_data (BSD-3-Clause) of STMicroelectronics, changed:",
        "blocks are the ones of other chips.", "",
        "Imported by tools/importer.py, nobody has reviewed or measured it. Who"
        " fixes",
        "something here must change imported to \"changed\", then it isn't"
        " written again."]
    if missing:
        comment += ["", "Not described, no block is similar enough:"]
        comment += [
            f"    {item.instance.name} at {_toml(item.instance.base, True)}" + (
                f": {item.block.name} differs in"
                + ' and'.join(
                    f' {count} of {name}' for name, count
                    in (('SVD', item.svd), ('header', item.header)) if count)
                if item.block else '')
            for item in missing]
    if unknown:
        comment += ["", f"Interrupts without a peripheral: {' '.join(unknown)}"]
    lines = [f'# {line}'.rstrip() for line in comment]
    description = ', '.join(f'STM32{mcu.line}x{code}' for code in codes)
    lines += [
        '', f'description = {_toml(description or mcu.name)}',
        'imported = true']
    if missing:
        lines.append('incomplete = true')
    if mcu.svd_name and mcu.svd_name != mcu.name:
        lines.append(f'svd = {_toml(mcu.svd_name)}')
    lines += ['', *_core_lines(mcu, nearest)]
    done = {}
    for item in usable:
        lines += ['', *_peripheral_lines(
            item, data.chip_table(item.reference.chip.name), names, remaps,
            done)]
    return '\n'.join(lines) + '\n'


def _import(name, is_dry_run):
    """Import one chip, return lines of the report

    Chip which the reader refuses isn't kept, it needs new blocks first.
    """
    mcu = find_mcu(name)
    references = load_references()
    proposals, unknown = propose(mcu, references)
    missing = [item.instance.name for item in proposals if not item.is_usable]
    report = [
        f"{name}: {len(proposals) - len(missing)} of {len(proposals)}"
        f" peripherals, {sum(item.is_sure for item in proposals)} sure"
        + (f", missing {' '.join(missing)}" if missing else '')
        + (f", unknown interrupts {' '.join(unknown)}" if unknown else '')]
    if is_dry_run:
        return report + [
            f"  {item.instance.name}: {_describe(item)}" for item in proposals
            if not item.is_sure]
    path = chip_path(name, mcu.series)
    path.parent.mkdir(exist_ok=True)
    path.write_text(chip_text(mcu, proposals, unknown, references))
    try:
        _reader.Data().chip(name)
    except _reader.DataError as error:
        path.unlink()
        report.append(f"  error: not imported, {error}")
    return report


def _selected(patterns):
    """Names of chips which can be imported: STM32F4, F4 or STM32F405

    MCUs without SVD file (L4+) are left out, header alone isn't enough: it has
    one type for all instances of a peripheral.
    """
    data = _reader.Data()
    done = {
        name for name in data.chip_names()
        if data.chip_table(name).get('imported') is not _IMPORTED}
    names = [
        chip_name(*key)
        for series in sorted({
            path.name.removeprefix('cmsis-device-')
            for path in _SOURCES.glob('cmsis-device-*')})
        for key in header_paths(series)]
    prefixes = tuple(
        f"STM32{pattern.upper().removeprefix('STM32')}" for pattern in patterns)
    return [
        name for name in names
        if name.upper().startswith(prefixes) and name not in done
        and find_mcu(name).svd_name]


def _describe(proposal):
    """One proposal as a text"""
    if proposal.block is None:
        return "no block"
    return (
        f"{proposal.block.name} [{' '.join(proposal.features)}] by"
        f" {proposal.reference.chip.name}.{proposal.model}, svd {proposal.svd},"
        f" header {proposal.header} of {proposal.size}, version"
        f" {proposal.version}")


def _changed_resets(block, features, registers):
    """Dict {register: reset value} of the ones which differ from the block"""
    defaults = {
        element.name: element.reset_value
        for register in block.select(features)
        for element in register.elements()}
    return {
        element.name: element.reset_value
        for register in registers for element in register.elements()
        if element.reset_value != defaults[element.name]}


def _check(name):
    """Tuple (counts, lines): differences of the import from our data"""
    data = _reader.Data()
    chip = data.chip(name)
    references = load_references(without=name)
    blocks = {
        peripheral.block.name for reference in references
        for peripheral in reference.chip.peripherals.values()}
    proposals, unknown = propose(find_mcu(name), references)
    proposals = {item.instance.name: item for item in proposals}
    count = collections.Counter()
    lines = []
    for key in sorted(chip.peripherals.keys() | proposals.keys()):
        ours, proposal = chip.peripherals.get(key), proposals.get(key)
        if ours is None or proposal is None:
            kind = 'missing' if proposal is None else 'extra'
            count[kind] += 1
            lines.append(f"  {key}: {kind}")
            continue
        if proposal.block is None or proposal.block.name != ours.block.name:
            kind = 'block' if ours.block.name in blocks else 'new'
        elif set(proposal.features) != set(ours.features):
            kind = 'features'
        else:
            kind = 'right'
        state = (
            'sure' if proposal.is_sure
            else 'unsure' if proposal.is_usable else 'refused')
        count[f'{kind} {state}'] += 1
        lines.append(
            f"  {key}: {kind} {state}: {_describe(proposal)}" + (
                '' if kind == 'right' else
                f", ours {ours.block.name} [{' '.join(ours.features)}]"))
        if kind == 'right':
            expected = _changed_resets(
                ours.block, ours.features, ours.registers)
            for register in sorted(
                    expected.keys() | proposal.reset_value.keys()):
                value = proposal.reset_value.get(register)
                if expected.get(register) != value:
                    count['reset'] += 1
                    lines.append(
                        f"  {key}.{register}: reset {value}, ours"
                        f" {expected.get(register)}")
        if ours.base != proposal.instance.base:
            count['base'] += 1
            lines.append(f"  {key}: base {proposal.instance.base:#x}")
        if ours.irq != proposal.irq:
            count['irq'] += 1
            lines.append(f"  {key}: irq {proposal.irq}, ours {ours.irq}")
    if unknown:
        lines.append(f"  interrupts without peripheral: {' '.join(unknown)}")
    total = ', '.join(f"{count[key]} {key}" for key in sorted(count))
    return count, [
        f"{name}: {len(chip.peripherals)} peripherals, {total}", *lines]


def main():
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.importer',
        description="Import MCUs by the ones which are already described")
    parser.add_argument(
        '--check', action='store_true',
        help="hide each described chip, import it and compare the result")
    parser.add_argument(
        '--dry-run', action='store_true', help="don't write any chip table")
    parser.add_argument(
        'chips', nargs='*', help="names or their beginnings: STM32F4, F405")
    args = parser.parse_args()
    if not args.check:
        if not args.chips:
            parser.error("which chips?")
        names = _selected(args.chips)
        with futures.ProcessPoolExecutor(6) as pool:
            reports = list(pool.map(
                _import, names, [args.dry_run] * len(names), chunksize=4))
        print('\n'.join(line for lines in reports for line in lines))
        return any('  error: ' in line for lines in reports for line in lines)
    total = collections.Counter()
    with futures.ProcessPoolExecutor(6) as pool:
        for count, lines in pool.map(
                _check, args.chips or _described_names()):
            total += count
            print('\n'.join(lines))
    print("all:", ', '.join(f"{total[key]} {key}" for key in sorted(total)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
