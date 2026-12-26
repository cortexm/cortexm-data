import tomllib
import types
import unittest

from io_data import reader as _reader
from tools import measure as _measure

BLOCK = '''
[variants]
basic = []

[CR]
address_offset = 0x00
reset_value = 0x05
reset_mask = 0xFFFFFF00
ON = { bits = { lsb = 8 } }
RDY = { bits = { lsb = 9 }, access = "read-only" }

[OLD]
address_offset = 0x04
alternative = "NEW"

[NEW]
address_offset = 0x04

[X]
address_offset = 0x08
unverified = true
'''


class _Memory:
    """Value of each register is its address"""
    def _get(self, address):
        return address

    get_mem8 = get_mem16 = get_mem32 = _get


class TestRead(unittest.TestCase):
    def test_register_array(self):
        registers = _reader.parse_block('test', tomllib.loads(
            '[variants]\nbasic = []\n'
            '[SxCR]\naddress_offset = 0x10\ncount = 2\nstep = 8\n'
            '[CLR]\naddress_offset = 0x30\naccess = "write-only"\n'
        )).select(())
        peripheral = types.SimpleNamespace(base=0x1000, registers=registers)
        self.assertEqual(
            [(register.name, value) for register, value in _measure.read(
                _Memory(), peripheral)],
            [('S0CR', 0x1010), ('S1CR', 0x1018)])


class TestCompare(unittest.TestCase):
    def _errors(self, *values):
        registers = _reader.parse_block(
            'test', tomllib.loads(BLOCK)).select(())
        return [
            register.name for register, _, _, error in _measure.compare(
                list(zip(registers, values))) if error]

    def test_equal(self):
        self.assertEqual(self._errors(0x05, 0, 0, 0), [])

    def test_undefined_bits(self):
        """Bits out of mask and read-only bits aren't errors"""
        self.assertEqual(self._errors(0x2FF, 0, 0, 0), [])

    def test_difference(self):
        self.assertEqual(self._errors(0x105, 0, 0, 0), ['CR'])

    def test_other_value_of_revision(self):
        """Value noted for one revision is not an error only there"""
        register = _reader.parse_block('test', tomllib.loads(BLOCK.replace(
            'reset_mask = 0xFFFFFF00\n', 'reset_mask = 0xFFFFFF00\n'
            'original = [{ measured = "REV_Y", reset_value = 0x100 }]\n'
        ))).select(())[0]
        for value, mcu, error in (
                (0x105, 'REV_Y', False), (0x005, 'REV_Y', False),
                (0x1005, 'REV_Y', True), (0x105, 'REV_V', True),
                (0x105, None, True)):
            result, = _measure.compare([(register, value)], mcu)
            self.assertEqual(result[3], error)

    def test_alternative_and_unverified(self):
        self.assertEqual(self._errors(0x05, 7, 7, 7), [])


class TestCheckCore(unittest.TestCase):
    def test_core(self):
        """Another revision is fine, another core isn't"""
        core = _reader.Data().core('cm4')
        self.assertIsNone(_measure.check_core(core, 0x410FC241))
        self.assertIsNone(_measure.check_core(core, 0x410FC240))
        self.assertIn('cm4', _measure.check_core(core, 0x411FC271))
