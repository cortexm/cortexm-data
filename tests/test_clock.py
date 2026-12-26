"""Tests of limits of clocks"""

import contextlib
import io
import pathlib
import tempfile
import unittest

from io_data import cli as _cli
from io_data import reader as _reader

PWR = '''
[variants]
default = []

[CR]
address_offset = 0x04
VOS = { bits = { lsb = 14, width = 2 }, values = { LOW = 1, HIGH = 3 } }
BOOST = { bits = { lsb = 3 } }
'''

FLASH = '''
[variants]
default = []

[ACR]
address_offset = 0x00
LATENCY = { bits = { lsb = 0, width = 2 } }
DELAY = { bits = { lsb = 4 } }
'''

CHIP = '''
[PWR]
block = "pwr"
base = 0x1000
[FLASH]
block = "flash"
base = 0x2000
'''

CLOCKS = '''
[clocks.max]
SYSCLK = { FAST = 100, SLOW = 4.2 }
PCLK1 = 50
[clocks.scales]
FAST = { settings = "PWR.CR.VOS=HIGH, PWR.CR.BOOST=1", vdd = 1710 }
SLOW = { settings = "PWR.CR.VOS=LOW" }
'''

STATES = '''
[[clocks.flash]]
scale = "FAST"
vdd = 2700
"ACR.LATENCY" = [30, 60, 100]
"ACR.DELAY" = [40, 100]
[[clocks.flash]]
scale = "FAST"
vdd = 1800
"ACR.LATENCY" = [20, 40, 60, 80]
[[clocks.flash]]
scale = "SLOW"
"ACR.LATENCY" = [2.1, 4.2]
'''


class TestClocks(unittest.TestCase):
    """Chip from temporary files"""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        # chip/1.toml is CHIP1
        self.path = pathlib.Path(directory.name) / 'chip'
        (self.path / 'blocks').mkdir(parents=True)
        (self.path / 'blocks/pwr.toml').write_text(PWR)
        (self.path / 'blocks/flash.toml').write_text(FLASH)

    def _clocks(self, text):
        (self.path / '1.toml').write_text(text + CHIP)
        return _reader.Data(self.path.parent).chip('CHIP1').clocks

    def test_none(self):
        """Chip without clocks"""
        self.assertIsNone(self._clocks(''))

    def test_limits(self):
        """Frequencies are in Hz, some of them depend on the scale"""
        clocks = self._clocks(CLOCKS)
        for arguments, expected in (
                (('SYSCLK',), 100000000), (('SYSCLK', 'SLOW'), 4200000),
                (('PCLK1',), 50000000), (('PCLK1', 'SLOW'), 50000000)):
            with self.subTest(arguments):
                self.assertEqual(clocks.limit(*arguments), expected)
        for arguments in (('HCLK',), ('SYSCLK', 'OTHER'), ('PCLK1', 'OTHER')):
            with self.subTest(arguments):
                with self.assertRaises(_reader.DataError):
                    clocks.limit(*arguments)

    def test_scales(self):
        """Fields which select the voltage"""
        scale = self._clocks(CLOCKS).scales['FAST']
        self.assertEqual(scale.vdd, 1710)
        self.assertEqual([
            (item.field, item.address, item.lsb, item.width, item.value)
            for item in scale.settings], [
                ('VOS', 0x1004, 14, 2, 3), ('BOOST', 0x1004, 3, 1, 1)])

    def test_flash(self):
        """The lowest values of fields which are enough for the frequency"""
        clocks = self._clocks(CLOCKS + STATES)
        for arguments, expected in (
                ((30000000, 'FAST', 3300), [0, 0]),
                ((30000001, 'FAST', 2700), [1, 0]),
                ((100000000, 'FAST', 3300), [2, 1]),
                ((80000000, 'FAST', 2699), [3]),
                ((2100000, 'SLOW'), [0]), ((4200000, 'SLOW', 3300), [1])):
            with self.subTest(arguments):
                self.assertEqual(
                    [item.value for item in clocks.flash_settings(*arguments)],
                    expected)
        for arguments, message in (
                ((1000000,), 'depend on the scale'),
                ((1000000, 'FAST'), 'depend on VDD'),
                ((1000000, 'FAST', 1799), 'too low'),
                ((80000001, 'FAST', 1800), 'too much'),
                ((1000000, 'OTHER'), 'unknown scale')):
            with self.subTest(arguments):
                with self.assertRaisesRegex(_reader.DataError, message):
                    clocks.flash_settings(*arguments)

    def test_errors(self):
        """Wrong tables"""
        flash = '[[clocks.flash]]\n'
        scale = '[clocks.scales]\nA = '
        for text, message in (
                ('[clocks.max]\nCLK = 5\n', 'unknown clock'),
                ('[clocks.max]\nHCLK = 0\n', 'in MHz'),
                ('[clocks.max]\nHCLK = "5"\n', 'in MHz'),
                ('[clocks.max]\nHCLK = { A = 5 }\n', 'other scales'),
                ('[clocks]\nother = 5\n', "'other'"),
                (scale + '{ settings = "PWR.CR.VOS=NO" }\n', 'unknown value'),
                (scale + '{ settings = "PWR.CR.VOS=1" }\n', 'unknown value'),
                (scale + '{ settings = "PWR.CR.BOOST=2" }\n', 'unknown value'),
                (scale + '{ settings = "PWR.CR.NO=1" }\n', 'unknown field'),
                (scale + '{ settings = "NO.CR.VOS=1" }\n', 'unknown field'),
                (flash, 'no field of FLASH'),
                (flash + '"ACR.NO" = [1]\n', 'unknown field'),
                (flash + '"ACR.LATENCY" = 5\n', 'must be a list'),
                (flash + '"ACR.LATENCY" = [5, 5]\n', 'increasing'),
                (flash + '"ACR.DELAY" = [1, 2, 3]\n', 'more items'),
                (flash + 'scale = "A"\n"ACR.DELAY" = [1]\n', 'unknown scale'),
                (flash + 'clock = "A"\n"ACR.DELAY" = [1]\n', 'unknown clock'),
                (2 * (flash + '"ACR.DELAY" = [1]\n'), 'twice'),
                (CLOCKS + flash + 'scale = "FAST"\n"ACR.DELAY" = [1]\n',
                    'not for all scales')):
            with self.subTest(text):
                with self.assertRaisesRegex(_reader.DataError, message):
                    self._clocks(text)


class TestData(unittest.TestCase):
    """Clocks in the repository"""

    @classmethod
    def setUpClass(cls):
        data = _reader.Data()
        cls.chips = {name: data.chip(name) for name in data.chip_names()}

    def test_complete(self):
        """Each chip has the limit of core, described ones also of buses"""
        for name, chip in self.chips.items():
            with self.subTest(name):
                self.assertGreaterEqual(chip.clocks.limit('SYSCLK'), 32000000)
                if chip.imported:
                    continue
                clocks = chip.clocks
                fields = {
                    field.name for register in chip.peripherals['RCC'].registers
                    for field in register.fields}
                # each bus with an own divider has its limit
                expected = {'SYSCLK', 'HCLK'} | {
                    f"PCLK{name.removeprefix('PPRE')}" for name in fields
                    if name.startswith('PPRE')}
                if 'D1PPRE' in fields:
                    expected |= {'PCLK1', 'PCLK2', 'PCLK3', 'PCLK4'}
                self.assertEqual(clocks.frequencies.keys(), expected)
                for scale in clocks.scales or (None,):
                    states = [
                        item for item in clocks.wait_states
                        if item.scale in (None, scale)]
                    self.assertTrue(states)
                    # with the highest supply voltage it can run at full speed
                    clocks.flash_settings(
                        clocks.limit(states[0].clock, scale), scale, 3300)

    def test_known(self):
        """Some of them, checked by hand in the manuals"""
        for name, arguments, expected in (
                ('STM32F072', (48000000,), [1]),
                ('STM32F303xC', (72000000,), [2]),
                ('STM32F407', (168000000, 'SCALE1', 3300), [5]),
                ('STM32F407', (144000000, 'SCALE2', 2100), [6]),
                ('STM32L152xE', (32000000, 'RANGE1'), [1]),
                ('STM32L476', (80000000, 'RANGE1'), [4]),
                ('STM32L476', (26000000, 'RANGE2'), [3]),
                ('STM32H743', (240000000, 'SCALE0'), [4, 2]),
                ('STM32H743', (200000000, 'SCALE1'), [2, 2]),
                ('STM32H743', (100000000, 'SCALE3'), [2, 1])):
            with self.subTest(name, arguments=arguments):
                self.assertEqual([
                    item.value for item
                    in self.chips[name].clocks.flash_settings(*arguments)],
                    expected)

    def test_print(self):
        """Command prints limits"""
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            _cli.main(['chip', 'STM32L152xE'])
        lines = output.getvalue().splitlines()
        self.assertIn('  SYSCLK   RANGE1=32 RANGE2=16 RANGE3=4.2', lines)
        self.assertIn('  PCLK1    32', lines)


if __name__ == '__main__':
    unittest.main()
