import contextlib
import dataclasses
import io
import pathlib
import tempfile
import unittest
from unittest import mock

from io_data import cli as _cli
from io_data import export as _export
from io_data import reader as _reader
from io_data import svd as _svd
from tools import cmsis as _cmsis
from tools import header as _header

BLOCKS = {
    # registers around the ones of MPU
    'arm/blocks/scb': '''
[variants]
all = []
[CPUID]
address_offset = 0x00
access = "read-only"
reset_value = 0x410FC270
[CCR]
address_offset = 0x04
[STIR]
address_offset = 0x20
''',
    'arm/blocks/mpu': '''
[variants]
all = []
[TYPE]
address_offset = 0x00
[CTRL]
address_offset = 0x04
''',
    'arm/blocks/fpu': '''
[variants]
all = []
[FPCCR]
address_offset = 0x00
''',
    'vendor/blocks/test': '''
[variants]
all = []
[CR]
address_offset = 0x00
''',
}

CORE = '''
description = "Test core"
features = ["mpu", "fpu", "icache"]

[SCB]
block = "scb"
base = 0xE000ED00

[MPU]
block = "mpu"
base = 0xE000ED10
feature = "mpu"

[FPU]
block = "fpu"
base = 0xE000EF30
feature = "fpu"
'''

CHIP = '''
[core]
block = "cm7"
features = ["mpu", "icache"]
priority_bits = 4
interrupts = 10

[TIM1]
block = "test"
base = 0x40000000
irq = { TIM1 = 9 }
'''


class TestCore(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = pathlib.Path(directory.name)
        for name, text in BLOCKS.items():
            self._write(name, text)
        self._write('arm/cores/cm7', CORE)

    def _write(self, name, text):
        path = self.path / f'{name}.toml'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def _chip(self, text=CHIP):
        self._write('vendor/chips/CHIP1', text)
        return _reader.Data(self.path).chip('CHIP1')

    def _error(self, message, text):
        with self.assertRaisesRegex(_reader.DataError, message):
            self._chip(text)

    def test_core(self):
        chip = self._chip()
        core = chip.core
        self.assertEqual(
            (core.name, core.revision, core.features, core.priority_bits,
                core.interrupts),
            ('cm7', 'r0p0', ('mpu', 'icache'), 4, 10))
        # FPU needs a feature which the chip doesn't have
        self.assertEqual(list(core.peripherals), ['SCB', 'MPU'])
        self.assertEqual(list(chip.peripherals), ['TIM1'])
        self.assertEqual(list(chip.all_peripherals), ['TIM1', 'SCB', 'MPU'])
        self.assertEqual(chip.variants(), {'test': 'all'})
        self.assertEqual(core.variants(), {'scb': 'all', 'mpu': 'all'})

    def test_core_alone(self):
        self._chip()
        data = _reader.Data(self.path)
        core = data.core('cm7')
        self.assertEqual(core.features, ('mpu', 'fpu', 'icache'))
        self.assertEqual(list(core.peripherals), ['SCB', 'MPU', 'FPU'])
        with self.assertRaisesRegex(_reader.DataError, "unknown core"):
            data.core('cm9')

    def test_chip_without_core(self):
        chip = self._chip(CHIP[CHIP.index('[TIM1]'):])
        self.assertIsNone(chip.core)
        self.assertEqual(list(chip.all_peripherals), ['TIM1'])
        self.assertIsNone(_export.export(chip).root.find('cpu'))

    def test_changes_of_chip(self):
        core = self._chip(CHIP.replace('["mpu", "icache"]', '["mpu", "fpu"]') + (
            '[core.SCB]\nreset_value = { CPUID = 0x411FC271 }\n'
            '[core.FPU]\nirq = { FPU = 8 }\nbase = 0xE000EF40\n')).core
        self.assertEqual(core.revision, 'r1p1')
        fpu = core.peripherals['FPU']
        self.assertEqual((fpu.base, fpu.irq), (0xE000EF40, {'FPU': 8}))

    def test_remove_peripheral(self):
        chip = self._chip(CHIP.replace(
            'interrupts = 10', 'interrupts = 10\nMPU = false'))
        self.assertEqual(list(chip.core.peripherals), ['SCB'])

    def test_included(self):
        """Core is taken over from the included table, as anything else"""
        self._write('vendor/chips/_base', CHIP)
        chip = self._chip(
            'include = ["_base"]\n[core]\nfeatures = ["fpu"]\n')
        self.assertEqual(chip.core.interrupts, 10)
        self.assertEqual(list(chip.core.peripherals), ['SCB', 'FPU'])

    def test_errors(self):
        for message, old, new in (
                ("unknown core 'cm9'", '"cm7"', '"cm9"'),
                ('no feature dsp','"icache"', '"dsp"'),
                ('priority_bits', 'priority_bits = 4', 'priority_bits = 9'),
                ('out of interrupts', 'TIM1 = 9', 'TIM1 = 10'),
                ("doesn't have NVIC", 'interrupts = 10',
                    'interrupts = 10\nNVIC = false'),
                ('same address', '0x40000000', '0xE000ED00'),
                ('also in the core', '[TIM1]', '[SCB]')):
            with self.subTest(message=message):
                self.assertIn(old, CHIP)
                self._error(message, CHIP.replace(old, new))

    def test_export(self):
        document = _svd.loads(_svd.dumps(_export.export(self._chip())))
        cpu = document.root.find('cpu')
        self.assertEqual(
            {item.tag: item.text for item in cpu}, {
                'name': 'CM7', 'revision': 'r0p0', 'endian': 'little',
                'mpuPresent': 'true', 'fpuPresent': 'false',
                'fpuDP': 'false', 'icachePresent': 'true',
                'dcachePresent': 'false', 'itcmPresent': 'false',
                'dtcmPresent': 'false', 'nvicPrioBits': '4',
                'vendorSystickConfig': 'false', 'deviceNumInterrupts': '10'})
        tags = [item.tag for item in document.root]
        self.assertEqual(tags.index('cpu') + 1, tags.index('addressUnitBits'))
        self.assertEqual(
            [_svd.text(item, 'name') for item in document.peripherals()],
            ['TIM1', 'SCB', 'MPU'])

    def test_export_without_core(self):
        document = _export.export(self._chip(), core=False)
        self.assertIsNone(document.root.find('cpu'))
        self.assertEqual(
            [_svd.text(item, 'name') for item in document.peripherals()],
            ['TIM1'])

    def test_export_address_blocks(self):
        """Registers around another peripheral are in more address blocks"""
        blocks = {
            _svd.text(item, 'name'): [
                (_svd.text(block, 'offset'), _svd.text(block, 'size'))
                for block in item.findall('addressBlock')]
            for item in _export.export(self._chip()).peripherals()}
        self.assertEqual(blocks, {
            'TIM1': [('0x0', '0x4')],
            'SCB': [('0x0', '0x8'), ('0x20', '0x4')],
            'MPU': [('0x0', '0x8')]})

    def test_print(self):
        self._chip()
        data = _reader.Data(self.path)
        output = io.StringIO()
        with mock.patch.object(_reader, 'Data', return_value=data):
            with contextlib.redirect_stdout(output):
                _cli.main(['chip', 'CHIP1'])
        text = output.getvalue()
        self.assertIn('core cm7 r0p0 [mpu icache], 10 interrupts', text)
        self.assertIn('e000ed10 MPU', text)

    def test_name_in_any_case(self):
        """Names of some chips have lower case letters"""
        for name in ('STM32F303xC', 'stm32f303xc', 'STM32F303XC'):
            with self.subTest(name):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    _cli.main(['chip', name])
                self.assertTrue(
                    output.getvalue().startswith('STM32F303xC: '))
        with self.assertRaisesRegex(SystemExit, 'unknown chip'):
            _cli.main(['chip', 'STM32F303'])


class TestCoreHeader(unittest.TestCase):
    """Header of a core has other names of types and access than ST"""

    HEADER = '''
typedef struct
{
  __OM  union
  {
    __OM  uint8_t    u8;    /*!< Stimulus Port 8-bit */
    __OM  uint32_t   u32;   /*!< Stimulus Port 32-bit */
  }  PORT [2U];             /*!< Stimulus Port Registers */
        uint32_t RESERVED0[2U];
  __IOM uint32_t TCR;       /*!< Trace Control Register */
} ITM_Type;
#define ITM_TCR_ITMENA_Pos  0U
#define ITM_TCR_ITMENA_Msk  (1UL /*<< ITM_TCR_ITMENA_Pos*/)
#if defined (__FPU_PRESENT) && (__FPU_PRESENT == 1U)
  #define TPI_BASE  (0xE0040000UL)
  #define TPI       ((ITM_Type *) TPI_BASE)
#endif
#define ITM_BASE    (0xE0000000UL)
#define ITM         ((ITM_Type *) ITM_BASE)
'''

    def _compare(self, note=''):
        block = _reader.parse_block('itm', {
            'variants': {'all': []},
            'STIMx': {'address_offset': 0, 'count': 2},
            'TCR': {
                'address_offset': 0x10, 'ITMENA': {'bits': {'lsb': 0}}}})
        core = _reader.Core(
            'cm7', '', (), 4, 10, {'ITM': _reader.Peripheral(
                'ITM', block, 0xE0000000, (), {}, block.select(()))},
            (note,) if note else ())
        header = _header.Header(self.HEADER, _cmsis.ALL_PRESENT)
        return [
            (item.kind, item.where)
            for item in _header.compare(core, header)
            if not _header.is_intended(core, 'core_cm7', item)]

    def test_differences(self):
        """Interrupts are not compared, the header doesn't have them"""
        self.assertEqual(self._compare(), [
            ('name', 'ITM.STIM0'), ('access', 'ITM.STIM0'),
            ('name', 'ITM.STIM1'), ('access', 'ITM.STIM1')])

    def test_notes(self):
        self.assertEqual(self._compare({
            'header': ['core_*'], 'access': ['ITM.STIM?'],
            'name': {'ITM.STIM?': 'PORT'}}), [])


class TestData(unittest.TestCase):
    def test_cm7(self):
        core = _reader.Data().chip('STM32H743').core
        self.assertEqual((core.name, core.revision), ('cm7', 'r1p1'))
        self.assertEqual(core.peripherals['FPU'].irq, {'FPU': 81})
        self.assertIn('cm7', _reader.Data().core_names())

    def test_all_cores(self):
        """Each core can be read and exported, CPUID says which one it is"""
        data = _reader.Data()
        chip = data.chip('STM32F407')
        parts = {
            'cm0': 0xC20, 'cm0plus': 0xC60, 'cm3': 0xC23, 'cm4': 0xC24,
            'cm7': 0xC27, 'cm33': 0xD21, 'cm55': 0xD22}
        self.assertEqual(set(data.core_names()), set(parts))
        for name, part in parts.items():
            with self.subTest(core=name):
                core = data.core(name)
                cpuid, = (
                    register.reset_value
                    for register in core.peripherals['SCB'].registers
                    if register.name == 'CPUID')
                self.assertEqual(cpuid >> 4 & 0xFFF, part)
                document = _export.export(
                    dataclasses.replace(chip, core=core))
                names = {
                    item.findtext('name')
                    for item in document.root.iter('peripheral')}
                self.assertLessEqual(set(core.peripherals), names)


if __name__ == '__main__':
    unittest.main()
