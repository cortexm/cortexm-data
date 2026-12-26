import dataclasses
import pathlib
import tempfile
import tomllib
import unittest

from io_data import export as _export
from io_data import reader as _reader
from io_data import svd as _svd
from tools import compare as _compare

BLOCK = '''
features = ["extra"]

[variants]
basic = []
full = ["extra"]

[CR]
address_offset = 0x00
reset_value = 0x10

[CR.MODE]
bits = { lsb = 0, width = 2, count = 4 }
values = { INPUT = 0, OUTPUT = 1 }
original = [{ svd = ["CHIP*"], name = "MODER" }]

[EXT]
address_offset = 0x04
feature = "extra"

[EXT.EN]
bits = { lsb = 3 }
'''

BASE = '''
[P1]
block = "test_v1"
base = 0x1000
features = ["extra"]
irq = { P1 = 5 }

[P2]
block = "test_v1"
base = 0x2000
'''

CHIP = '''
include = ["_base"]

[P1]
features = []
reset_value = { CR = 0x20 }

[P3]
block = "test_v1"
base = 0x3000
'''


def _block(text):
    return _reader.parse_block('test_v1', tomllib.loads(text))


class TestBlock(unittest.TestCase):
    def _error(self, message, text):
        with self.assertRaisesRegex(_reader.DataError, message):
            _block(text)

    def test_features(self):
        block = _block(BLOCK)
        self.assertEqual([r.name for r in block.select([])], ['CR'])
        self.assertEqual(
            [r.name for r in block.select(['extra'])], ['CR', 'EXT'])
        self.assertEqual(block.variant(['extra']), 'full')

    def test_more_features(self):
        block = _block(
            'features = ["a", "b"]\n'
            '[variants]\nboth = ["a", "b"]\none = ["a"]\n'
            '[CR]\naddress_offset = 0\n'
            'X = { bits = { lsb = 0 }, feature = "a" }\n'
            'Y = { bits = { lsb = 1 }, feature = ["a", "b"] }\n')
        for features, names in ((['a'], ['X']), (['a', 'b'], ['X', 'Y'])):
            register = block.select(features)[0]
            self.assertEqual([item.name for item in register.fields], names)
        self._error(
            "'c'", BLOCK + '[CR.X]\nbits = { lsb = 9 }\n'
            'feature = ["extra", "c"]\n')

    def test_field_array(self):
        field = _block(BLOCK).registers[0].fields[0]
        self.assertEqual(
            field.expand(),
            [('MODE0', 0), ('MODE1', 2), ('MODE2', 4), ('MODE3', 6)])

    def test_field_array_with_gap(self):
        text = BLOCK + '[CR.X]\nbits = { lsb = 8, count = 4, first = 3%s }\n'
        block = _reader.parse_block(
            'test_v1', tomllib.loads(text % ', skip = [5]'))
        field = block.select(())[0].fields[-1]
        self.assertEqual(field.expand(), [('X3', 8), ('X4', 9), ('X6', 11)])
        # the first, the last, out of array, twice
        for skip in ('3', '6', '9', '4, 4'):
            self._error("'skip'", text % f', skip = [{skip}]')
        self._error(
            "need 'count'", BLOCK + '[CR.X]\nbits = { lsb = 8, skip = [1] }\n')

    def test_field_array_irregular(self):
        text = BLOCK + '[CR.X]\nbits = { lsb = [8, 14, 24], first = 4%s }\n'
        field = _block(text % '').select(())[0].fields[-1]
        self.assertEqual(
            field.expand(), [('X4', 8), ('X5', 14), ('X6', 24)])
        for attribute in ('count = 3', 'step = 2', 'skip = [5]'):
            self._error("can't be used with list", text % f', {attribute}')
        self._error(
            'list of numbers', BLOCK + '[CR.X]\nbits = { lsb = [] }\n')
        self._error('overlaps', text.replace('14', '8') % '')

    def test_field_array_with_number_inside(self):
        field = _block(
            BLOCK + '[CR.CCxE]\n'
            'bits = { lsb = 8, count = 2, first = 1, step = 4 }\n'
            'values = { OFF = 0 }\n').select(())[0].fields[-1]
        self.assertEqual(field.expand(), [('CC1E', 8), ('CC2E', 12)])
        self._error("'x' in name", BLOCK + '[CR.CCxE]\nbits = { lsb = 8 }\n')
        # constants don't have the number
        self._error('collides', BLOCK + (
            '[CR.CCxE]\nbits = { lsb = 8, count = 2 }\nvalues = { OFF = 0 }\n'
            '[CR.CCE_OFF]\nbits = { lsb = 12 }\n'))

    def test_register_array(self):
        text = BLOCK + (
            '[SxCR]\naddress_offset = 0x10\ncount = 3\nstep = 8\n'
            'reset_value = 1\nEN = { bits = { lsb = 0 } }\n')
        register = _block(text).select(())[-1]
        self.assertEqual(
            register.places(),
            [('S0CR', 0x10), ('S1CR', 0x18), ('S2CR', 0x20)])
        elements = register.elements()
        self.assertEqual(
            [(item.name, item.address_offset) for item in elements],
            register.places())
        self.assertEqual(
            {(item.reset_value, item.fields) for item in elements},
            {(1, register.fields)})
        # default step is the size, number is at the end without 'x'
        register = _block(
            BLOCK + '[X]\naddress_offset = 0x10\ncount = 2\nfirst = 1\n'
        ).select(())[-1]
        self.assertEqual(register.places(), [('X1', 0x10), ('X2', 0x14)])

    def test_register_array_with_letters(self):
        text = BLOCK + (
            '[xCR1]\naddress_offset = 0x10\ncount = 2\nstep = 0x20\n'
            'first = "A"%s\n')
        self.assertEqual(
            _block(text % '').select(())[-1].places(),
            [('ACR1', 0x10), ('BCR1', 0x30)])
        self._error("'skip'", text % '\nskip = [1]')
        self._error("'first'", text.replace('"A"', '"a"') % '')
        self._error('too many letters', text.replace('"A"', '"Z"') % '')
        self._error('duplicate register', (
            text % '') + '[BCR1]\naddress_offset = 0x40\n')

    def test_register_array_errors(self):
        text = BLOCK + '[SxCR]\naddress_offset = 0x10\n'
        self._error("'x' in name", text)
        self._error(
            "need 'count'", BLOCK + '[X]\naddress_offset = 8\nstep = 4\n')
        self._error('count is 0', text + 'count = 0\n')
        self._error(
            "with 'aliases'", text + 'count = 2\naliases = { Y = 0x40 }\n')
        self._error(
            'overlaps', text + 'count = 2\n[Y]\naddress_offset = 0x14\n')
        self._error('overlaps', text + 'count = 2\nstep = 0\n')
        self._error('not aligned', text + 'count = 2\nstep = 2\n')
        self._error(
            'duplicate register',
            text + 'count = 2\n[S1CR]\naddress_offset = 0x40\n')

    def test_unknown_attribute(self):
        self._error("'acces'", BLOCK + 'acces = "read-only"\n')

    def test_lower_case_name(self):
        self._error("'Reg'", BLOCK + '[Reg]\naddress_offset = 8\n')

    def test_field_overlap(self):
        self._error('overlaps', BLOCK + '[CR.X]\nbits = { lsb = 7 }\n')

    def test_field_out_of_register(self):
        self._error(
            'out of register', BLOCK + '[EXT.X]\nbits = {lsb = 31, width = 2}')

    def test_register_overlap(self):
        self._error('overlaps', BLOCK + '[X]\naddress_offset = 0\n')

    def test_registers_of_different_variants_can_overlap(self):
        text = BLOCK.replace('["extra"]\n\n[var', '["extra", "x"]\n\n[var')
        text = text.replace('basic = []', 'basic = []\nother = ["x"]')
        _block(text + '[X]\naddress_offset = 4\nfeature = "x"\n')

    def test_constant_collision(self):
        self._error(
            'MODE_INPUT collides',
            BLOCK + '[CR.MODE_INPUT]\nbits = { lsb = 8 }\n')

    def test_unknown_feature(self):
        self._error(
            'feature', BLOCK + '[X]\naddress_offset = 8\nfeature = "y"\n')

    def test_value_out_of_field(self):
        self._error("doesn't fit", BLOCK.replace('OUTPUT = 1', 'OUTPUT = 4'))

    def test_alias(self):
        text = BLOCK + '[X]\naddress_offset = 8\naliases = { X2 = %s }\n'
        self.assertEqual(
            _block(text % 12).registers[2].aliases, (('X2', 12),))
        self._error('overlaps', text % 4)
        self._error(
            'duplicate', (text % 12).replace('X2', 'CR'))

    def test_alternative(self):
        text = BLOCK + '[X]\naddress_offset = %d\nalternative = "CR"\n'
        _block(text % 0)
        self._error('same address', text % 8)
        self._error('same address', (text % 0).replace('"CR"', '"Y"'))

    def test_alternative_array(self):
        text = (
            '[variants]\nbasic = []\n'
            '[Ax]\naddress_offset = 0\ncount = 2\nstep = 8\n'
            '[Bx]\naddress_offset = 0\ncount = 2\nstep = 8\n'
            'alternative = "Ax"\n')
        self.assertEqual(
            [(item.name, item.alternative)
                for item in _block(text).registers[1].elements()],
            [('B0', 'A0'), ('B1', 'A1')])
        self._error(
            'same address', text.replace('step = 8\nalt', 'step = 4\nalt'))

    def test_reset_values_of_array(self):
        text = (
            '[variants]\nbasic = []\n'
            '[Ax]\naddress_offset = 0\ncount = 2\nreset_value = [1, %s]\n'
            'original = [{ ref = "X", reset_value = [3, 4] }]\n')
        self.assertEqual(
            [(item.reset_value, item.original[0]['reset_value'])
                for item in _block(text % 2).registers[0].elements()],
            [(1, 3), (2, 4)])
        self._error('number of reset values', text % '2, 3')
        self._error('list of numbers', text % '"2"')
        self._error("doesn't fit", text % '0x100000000')
        self._error(
            'in original', (text % 2).replace('[3, 4]', '[3]'))
        self._error(
            'number of reset values',
            BLOCK.replace('reset_value = 0x10', 'reset_value = [1, 2]'))

    def test_note_about_header(self):
        """It is only at a block or a chip, with known keys and types"""
        note = '\n[[original]]\nheader = ["test1xx"]\n'
        text = f'{BLOCK}{note}name = {{ "CR" = "CTRL" }}\nextra = ["SR"]\n'
        self.assertEqual(_block(text).original[0]['name'], {'CR': 'CTRL'})
        for message, wrong in (
                ('must be a list', 'extra = "SR"'),
                ('must be a table', 'name = "CTRL"'),
                ('unknown width', 'width = 3')):
            self._error(message, f'{BLOCK}{note}{wrong}\n')
        self._error(
            "'header' must be a list",
            f'{BLOCK}\n[[original]]\nheader = "test1xx"\n')
        self._error(
            'only at a block or a chip',
            f'{BLOCK}\n[[CR.original]]\nheader = ["test1xx"]\n')

    def test_write_action(self):
        text = BLOCK + (
            '[SR]\naddress_offset = 0x10\nwrite_action = "oneToClear"\n'
            'A = { bits = { lsb = 0, count = 2 } }\n'
            'B = { bits = { lsb = 2 }, write_action = "oneToSet" }\n'
            'C = { bits = { lsb = 3 }, access = "read-only" }\n'
            '[SR2]\naddress_offset = 0x14\n'
            'A = { bits = { lsb = 0 }, write_action = "zeroToClear" }\n'
            'B = { bits = { lsb = 1 } }\n')
        self.assertEqual(
            [[field.write_action for field in register.fields]
                for register in _block(text).select(())[-2:]],
            [['oneToClear', 'oneToSet', None], ['zeroToClear', None]])

    def test_write_action_errors(self):
        register = BLOCK + '[SR]\naddress_offset = 0x10\n'
        action = 'write_action = "oneToClear"\n'
        field = 'A = { bits = { lsb = 0 }%s }\n'
        self._error(
            "unknown write_action 'clear'",
            register + 'write_action = "clear"\n' + field % '')
        self._error(
            "SR.A: unknown write_action 'modify'",
            register + field % ', write_action = "modify"')
        self._error(
            'SR.A: .* read-only field', register + field % (
                ', access = "read-only", write_action = "oneToClear"'))
        # access of the field is the one of the register
        self._error(
            'SR.A: .* read-only field',
            register + 'access = "read-only"\n'
            + field % ', write_action = "oneToClear"')
        self._error(
            'read-only register',
            register + 'access = "read-only"\n' + action + field % '')
        # nothing would use it
        self._error('no field uses', register + action)
        self._error(
            'no field uses',
            register + action + field % ', access = "read-only"')

    def test_reset_mask(self):
        self._error(
            'reset mask', BLOCK + '[X]\naddress_offset = 8\nsize = 8\n'
            'reset_mask = 0x100\n')


class TestChip(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        # chip/2.toml is CHIP2
        self.path = pathlib.Path(directory.name) / 'chip'
        self._write('blocks/test_v1', BLOCK)
        self._write('_base', BASE)
        self._write('1', CHIP)

    def _write(self, name, text):
        path = self.path / f'{name}.toml'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def _chip(self, name='CHIP1'):
        return _reader.Data(self.path.parent).chip(name)

    def _error(self, message, text):
        self._write('2', text)
        with self.assertRaisesRegex(_reader.DataError, message):
            self._chip('CHIP2')

    def test_include(self):
        chip = self._chip()
        self.assertEqual(list(chip.peripherals), ['P1', 'P2', 'P3'])
        first = chip.peripherals['P1']
        self.assertEqual((first.base, first.features), (0x1000, ()))
        self.assertEqual(first.irq, {'P1': 5})
        self.assertEqual(first.registers[0].reset_value, 0x20)
        self.assertEqual(
            chip.peripherals['P2'].registers[0].reset_value, 0x10)

    def test_block_include(self):
        """Block takes over another one and changes only the differences"""
        self._write('blocks/test_v1_1b', '''
include = ["test_v1"]

[variants]
full = []

[CR.MODE]
bits = { width = 1, step = 2 }
''')
        self._write('2', BASE + (
            '[P3]\nblock = "test_v1_1b"\nbase = 0x3000\n'))
        chip = self._chip('CHIP2')
        self.assertEqual(
            chip.variants(), {'test_v1': 'full', 'test_v1_1b': 'full'})
        fields = [
            chip.peripherals[name].registers[0].fields[0]
            for name in ('P2', 'P3')]
        self.assertEqual([field.width for field in fields], [2, 1])
        self.assertEqual(fields[0].expand(), fields[1].expand())
        self.assertEqual(fields[0].values, fields[1].values)
        self._write('blocks/test_v1', 'include = ["test_v1_1b"]\n')
        with self.assertRaisesRegex(_reader.DataError, 'include cycle'):
            self._chip('CHIP2')

    def test_block_include_remove(self):
        self._write(
            'blocks/test_v2',
            'include = ["test_v1"]\nEXT = false\n[variants]\nbasic = []\n'
            '[CR.MODE.values]\nOUTPUT = false\n')
        self._write('2', '[P1]\nblock = "test_v2"\nbase = 0x1000\n')
        registers = self._chip('CHIP2').peripherals['P1'].registers
        self.assertEqual([item.name for item in registers], ['CR'])
        self.assertEqual(
            [item.name for item in registers[0].fields[0].values], ['INPUT'])

    def test_shared_table_is_not_chip(self):
        self.assertEqual(
            _reader.Data(self.path.parent).chip_names(), ['CHIP1'])

    def test_remove_included(self):
        self._write('2', 'include = ["CHIP1"]\nP2 = false\n')
        self.assertEqual(list(self._chip('CHIP2').peripherals), ['P1', 'P3'])

    def test_variant_is_union_of_instances(self):
        self._write('2', 'include = ["_base"]\n')
        self.assertEqual(self._chip('CHIP2').variants(), {'test_v1': 'full'})

    def test_reset_values_of_array(self):
        self._write(
            'blocks/array_v1',
            '[variants]\nall = []\n[Ax]\naddress_offset = 0\ncount = 3\n'
            'reset_value = [1, 2, 3]\n')
        text = '[P]\nblock = "array_v1"\nbase = 0\nreset_value = { %s }\n'
        for changes, expected in (
                ('A1 = 7', [1, 7, 3]), ('Ax = 7', [7, 7, 7]),
                ('Ax = 7, A2 = 8', [7, 7, 8])):
            self._write('2', text % changes)
            register = self._chip('CHIP2').peripherals['P'].registers[0]
            self.assertEqual(
                [item.reset_value for item in register.elements()], expected)
        self._error('unknown register A3', text % 'A3 = 1')
        self._error("A1 doesn't fit", text % 'A1 = 0x100000000')

    def test_errors(self):
        self._error('include cycle', 'include = ["CHIP2"]\n')
        self._error('not found', 'include = ["CHIP9"]\n')
        self._error('not found', '[P]\nblock = "x"\nbase = 0\n')
        self._error('no feature', BASE + '[P3]\nblock = "test_v1"\nbase = 1\n'
            'features = ["y"]\n')
        self._error('same address', BASE.replace('0x2000', '0x1000'))
        self._error('unknown register', 'include = ["_base"]\n'
            '[P2]\nreset_value = { EXT = 1 }\n')

    def test_combination_without_variant(self):
        self._write(
            'blocks/test_v1', BLOCK.replace('full = ["extra"]\n', ''))
        self._error('no variant', BASE)

    def _write_clocks(self):
        self._write('blocks/clocks', '''
[variants]
basic = []

[ENR]
address_offset = 0x00
role = "enable"
aliases = { ENR2 = 0x10 }
P2EN = { bits = { lsb = 2 }, peripheral = "P2" }
P9EN = { bits = { lsb = 9 }, peripheral = "P9" }
P12EN = { bits = { lsb = 12 }, peripheral = ["P1", "P9"] }
RAMEN = { bits = { lsb = 20 } }

[RSTR]
address_offset = 0x04
role = "reset"
P2RST = { bits = { lsb = 2 }, peripheral = "P2" }
''')
        return BASE + '[CLK]\nblock = "clocks"\nbase = 0x4000\n'

    def _fields(self, name):
        register = self._chip(name).peripherals['CLK'].registers[0]
        return [field.name for field in register.fields]

    def test_linked_fields(self):
        """Chip has only fields which are linked to its peripherals"""
        table = self._write_clocks()
        self._write('2', table)
        self.assertEqual(self._fields('CHIP2'), ['P2EN', 'P12EN', 'RAMEN'])
        self._write('3', 'include = ["CHIP2"]\nP2 = false\n')
        self.assertEqual(self._fields('CHIP3'), ['P12EN', 'RAMEN'])
        self._write('4', 'incomplete = true\n' + table)
        self.assertEqual(
            self._fields('CHIP4'), ['P2EN', 'P9EN', 'P12EN', 'RAMEN'])
        self.assertEqual(self._chip('CHIP4').unknown_peripherals(), ['P9'])
        chip = self._chip('CHIP2')
        self.assertEqual(chip.linked('P2'), {0x4000: 1 << 2})
        self.assertEqual(chip.linked('P2', 'reset'), {0x4004: 1 << 2})
        self.assertEqual(chip.linked('P9'), {0x4000: 1 << 12})

    def test_names_by_path(self):
        """Name is the path without slashes, in blocks they are '_'"""
        self._write('f3/03xC', '[P1]\nblock = "a_v1_b"\nbase = 0x1000\n')
        self._write('blocks/a/v1_b', BLOCK)
        data = _reader.Data(self.path.parent)
        self.assertEqual(data.chip_names(), ['CHIP1', 'CHIPF303xC'])
        self.assertIn(('chip', 'a_v1_b'), data.block_names())
        self.assertEqual(
            data.chip('CHIPF303xC').peripherals['P1'].block.name, 'a_v1_b')
        self._error(
            'no_v1: not found in blocks',
            '[P1]\nblock = "no_v1"\nbase = 0x1000\n')
        self._write('blocks/a_v1/b', BLOCK)
        with self.assertRaisesRegex(_reader.DataError, 'a_v1_b: in .* and '):
            _reader.Data(self.path.parent).block_names()

    def test_imported(self):
        """Mark of chips which nobody has reviewed"""
        self.assertFalse(self._chip().imported)
        for value in ('true', '"changed"'):
            self._write('2', f'imported = {value}\n{BASE}')
            self.assertTrue(self._chip('CHIP2').imported)
        for value in ('false', '1', '"no"'):
            with self.subTest(value=value):
                self._error("'imported'", f'imported = {value}\n{BASE}')

    def test_export_alias(self):
        self._write('2', self._write_clocks())
        clocks = _export.export(self._chip('CHIP2')).peripherals()[-1]
        self.assertEqual(
            [(_svd.text(register, 'name'),
                _svd.text(register, 'addressOffset'),
                len(register.findall('fields/field')))
                for register in clocks.iter('register')],
            [('ENR', '0x0', 3), ('ENR2', '0x10', 3), ('RSTR', '0x4', 1)])
        self.assertEqual(_svd.text(clocks, 'addressBlock/size'), '0x14')

    def test_export(self):
        document = _svd.loads(_svd.dumps(_export.export(self._chip())))
        self.assertEqual(document.name, 'CHIP1')
        first, second, third = document.peripherals()
        self.assertIsNone(second.get('derivedFrom'))
        self.assertEqual(third.get('derivedFrom'), 'P2')
        self.assertEqual(_svd.text(first, 'interrupt/value'), '5')
        self.assertEqual(
            _svd.text(first, 'registers/register/resetValue'), '0x00000020')
        self.assertEqual(
            [_svd.text(f, 'name') for f in first.iter('field')],
            ['MODE0', 'MODE1', 'MODE2', 'MODE3'])

    def _write_actions(self):
        self._write('blocks/test_v1', BLOCK + (
            '[SR]\naddress_offset = 0x10\nwrite_action = "oneToClear"\n'
            'read_action = "modify"\n'
            'A = { bits = { lsb = 0 }, read_action = "modify" }\n'
            'B = { bits = { lsb = 1 }, access = "read-only" }\n'))

    def test_export_write_action(self):
        self._write_actions()
        document = _export.export(self._chip())
        register = document.peripherals()[0].findall('registers/register')[-1]
        # it is only at fields, they have the final value
        self.assertIsNone(register.find('modifiedWriteValues'))
        first, second = register.findall('fields/field')
        self.assertEqual(
            [item.tag for item in first][-3:],
            ['access', 'modifiedWriteValues', 'readAction'])
        self.assertEqual(_svd.text(first, 'modifiedWriteValues'), 'oneToClear')
        self.assertIsNone(second.find('modifiedWriteValues'))

    def test_compare_write_action(self):
        """Only another value in the original is a difference"""
        self._write_actions()
        ours = _export.export(self._chip())
        text = _svd.dumps(ours)
        action = b'<modifiedWriteValues>oneToClear</modifiedWriteValues>'
        self.assertIn(action, text)
        self.assertEqual(
            _compare.compare(ours, _svd.loads(text.replace(action, b''))), [])
        differences = _compare.compare(ours, _svd.loads(
            text.replace(b'oneToClear', b'zeroToClear')))
        self.assertEqual(differences[0], _compare.Difference(
            'P1', 'SR', 'A', 'write_action', 'oneToClear', 'zeroToClear'))

    def test_compare_field_with_number_of_register(self):
        """Fields in the original can have the number of their register"""
        self._write('blocks/test_v1', BLOCK + (
            '[CxISR]\naddress_offset = 0x40\ncount = 2\n'
            'original = [{ svd = ["CHIP1"], name = "CxSR" }]\n'
            'TEIF = { bits = { lsb = 0 },'
            ' original = [{ svd = ["CHIP1"], name = "TEIFx" }] }\n'
            'TCIF = { bits = { lsb = 1 },'
            ' original = [{ svd = ["CHIP1"], name = "TC" }] }\n'))
        chip = self._chip()
        ours = _export.export(chip)

        def unknown(first, second):
            vendor = _svd.loads(_svd.dumps(ours))
            registers = vendor.peripherals()[0].findall('registers/register')
            for register, names in zip(registers[-2:], (first, second)):
                fields = register.findall('fields/field')
                for field, name in zip(fields, names):
                    field.find('name').text = name
            return [
                (item.register, item.vendor)
                for item in _compare.compare(ours, vendor)
                if item.peripheral == 'P1'
                and not _compare.is_intended(chip, 'CHIP1', item)]

        self.assertEqual(unknown(('TEIF0', 'TC'), ('TEIF1', 'TC')), [])
        # number of another register, and a number which is not in the note
        self.assertEqual(
            unknown(('TEIF1', 'TC'), ('TEIF1', 'TC1')),
            [('C0ISR', 'TEIF1'), ('C1ISR', 'TC1')])

    def test_compare_alternatives_with_other_names(self):
        """Registers at one address are paired by their fields"""
        self._write('blocks/test_v1', BLOCK + (
            '[AR]\naddress_offset = 0x40\n'
            'A = { bits = { lsb = 0 } }\n'
            '[BR]\naddress_offset = 0x40\nalternative = "AR"\n'
            'B = { bits = { lsb = 0 } }\n'))
        ours = _export.export(self._chip())
        vendor = _svd.loads(_svd.dumps(ours))
        registers = vendor.peripherals()[0].find('registers')
        first, second = registers.findall('register')[-2:]
        first.find('name').text = 'FIRST'
        second.find('name').text = 'SECOND'
        registers.remove(first)
        registers.append(first)
        self.assertEqual(
            [(item.register, item.attribute, item.vendor)
                for item in _compare.compare(ours, vendor)
                if item.peripheral == 'P1'],
            [('AR', 'name', 'FIRST'), ('BR', 'name', 'SECOND')])

    def test_compare(self):
        chip = self._chip()
        ours = _export.export(chip)
        self.assertEqual(_compare.compare(ours, ours), [])
        vendor = _svd.dumps(ours).replace(b'<name>MODE', b'<name>MODER')
        differences = _compare.compare(ours, _svd.loads(vendor))
        self.assertEqual(len(differences), 12)
        self.assertTrue(all(
            _compare.is_intended(chip, 'CHIP1', item)
            for item in differences))
        self.assertFalse(
            _compare.is_intended(chip, 'OTHER', differences[0]))
        # names are compared in upper case
        self.assertEqual(_compare.compare(ours, _svd.loads(
            _svd.dumps(ours).replace(b'<name>MODE', b'<name>Mode'))), [])
        vendor = vendor.replace(b'0x00000020', b'0x00000021')
        unknown = [
            item for item in _compare.compare(ours, _svd.loads(vendor))
            if not _compare.is_intended(chip, 'CHIP1', item)]
        self.assertEqual(unknown, [_compare.Difference(
            'P1', 'CR', None, 'reset_value', 0x20, 0x21)])


    def test_register_array(self):
        self._write('blocks/test_v1', BLOCK + (
            '[SxCR]\naddress_offset = 0x10\ncount = 2\nstep = 8\n'
            'original = [{ svd = ["CHIP1"], name = "T_CRx", first = 1 }]\n'
            'EN = { bits = { lsb = 0 } }\n'))
        chip = self._chip()
        ours = _export.export(chip)
        text = _svd.dumps(ours)
        self.assertIn(b'<name>S1CR</name>', text)
        self.assertNotIn(b'SxCR', text)
        # original is numbered from 1
        for first, unknown in ((1, 0), (2, 6)):
            vendor = text
            for number in (0, 1):
                vendor = vendor.replace(
                    b'<name>S%dCR<' % number,
                    b'<name>T_CR%d<' % (number + first))
            differences = _compare.compare(ours, _svd.loads(vendor))
            self.assertEqual(len(differences), 6)
            self.assertEqual(sum(
                not _compare.is_intended(chip, 'CHIP1', item)
                for item in differences), unknown)

    def test_compare_divided(self):
        """One peripheral of the original is more of ours"""
        self._write(
            'blocks/other_v1',
            '[variants]\nall = []\n[OTHER]\naddress_offset = 0\n')
        self._write(
            'blocks/joined_v1',
            'include = ["test_v1"]\n[variants]\nall = ["extra"]\n'
            '[OTHER]\naddress_offset = 8\n')
        note = 'original = [{ svd = ["JOINED"], name = "P1_P2" }]\n'
        self._write('2', (
            'svd = "JOINED"\n'
            '[P1]\nblock = "test_v1"\nbase = 0x1000\nfeatures = ["extra"]\n'
            'irq = { P1 = 5 }\n' + note
            + '[P2]\nblock = "other_v1"\nbase = 0x1008\n' + note))
        self._write('3', (
            '[P1_P2]\nblock = "joined_v1"\nbase = 0x1000\n'
            'features = ["extra"]\nirq = { P1 = 5 }\n'))
        chip = self._chip('CHIP2')
        differences = _compare.compare(
            _export.export(chip), _export.export(self._chip('CHIP3')),
            _compare.renamed(chip, chip.svd))
        self.assertEqual(differences, [
            _compare.Difference(name, None, None, 'name', name, 'P1_P2')
            for name in ('P1', 'P2')])
        self.assertTrue(all(
            _compare.is_intended(chip, chip.svd, item)
            for item in differences))

    def test_compare_divided_same_name(self):
        """One of ours has the name of the divided one (ADC of STM32F0)"""
        self._write(
            'blocks/other_v1',
            '[variants]\nall = []\n[OTHER]\naddress_offset = 0\n')
        self._write(
            'blocks/joined_v1',
            'include = ["test_v1"]\n[variants]\nall = ["extra"]\n'
            '[OTHER]\naddress_offset = 8\n')
        note = 'original = [{ svd = ["JOINED"], name = "P1" }]\n'
        first = '[P1]\nblock = "%s"\nbase = 0x1000\nfeatures = ["extra"]\n'
        self._write('2', (
            'svd = "JOINED"\n' + first % 'test_v1' + note
            + '[P1_COMMON]\nblock = "other_v1"\nbase = 0x1008\n' + note))
        self._write('3', first % 'joined_v1')
        chip = self._chip('CHIP2')
        differences = _compare.compare(
            _export.export(chip), _export.export(self._chip('CHIP3')),
            _compare.renamed(chip, chip.svd))
        self.assertEqual(differences, [_compare.Difference(
            'P1_COMMON', None, None, 'name', 'P1_COMMON', 'P1')])

    def test_svd_name(self):
        """Name of the SVD file is the one of the chip, or is given"""
        self.assertEqual(self._chip().svd, 'CHIP1')
        self._write('2', 'svd = "FILE"\n' + BASE)
        self.assertEqual(self._chip('CHIP2').svd, 'FILE')
        self._write('2', 'svd = 1\n' + BASE)
        with self.assertRaisesRegex(_reader.DataError, "'svd'"):
            self._chip('CHIP2')

    def test_compare_extra(self):
        self._write('2', BASE)
        vendor = _export.export(self._chip('CHIP2'))
        note = 'original = [{ svd = ["CHIP2"], extra = [%s] }]\n'
        base = BASE.replace('features = ["extra"]\n', '')
        for names, unknown in (('"EXT"', 0), ('"E*"', 0), ('"CR"', 1)):
            self._write('2', base.replace(
                'base = 0x1000\n', 'base = 0x1000\n' + note % names))
            chip = self._chip('CHIP2')
            differences = _compare.compare(_export.export(chip), vendor)
            self.assertEqual(differences, [_compare.Difference(
                'P1', 'EXT', None, 'extra', None, 4)])
            self.assertEqual(sum(
                not _compare.is_intended(chip, 'CHIP2', item)
                for item in differences), unknown)

    def test_compare_extra_field(self):
        chip = self._chip()
        chip.peripherals['P1'] = dataclasses.replace(
            chip.peripherals['P1'],
            original=({'svd': ['CHIP1'], 'extra': ['CR.X']},))
        for name, intended in (('X', True), ('Y', False)):
            self.assertEqual(_compare.is_intended(
                chip, 'CHIP1', _compare.Difference(
                    'P1', 'CR', name, 'extra', None, 9)), intended)

    def test_compare_rules(self):
        """Tables of a note are rules for more registers and fields"""
        chip = self._chip()
        peripheral = chip.peripherals['P1']
        note = {
            'svd': ['CHIP1'], 'missing': ['EXT*', 'C?.MODE[12]'],
            'name': {'CR': 'CONTROL', 'C?.MODE*': ['M*', 'MD*']},
            'width': {'CR.MODE?': 1}, 'access': {'CR': 'read-only'},
            'reset_value': {'C*': 3}, 'irq': {'P9': 9}}
        for level in ('block', 'peripheral'):
            chip.peripherals['P1'] = (
                dataclasses.replace(peripheral, original=(note,))
                if level == 'peripheral' else dataclasses.replace(
                    peripheral, block=dataclasses.replace(
                        peripheral.block, original=(note,))))
            # table with names isn't another name of the peripheral
            self.assertEqual(_compare.renamed(chip, 'CHIP1'), {})
            for register, field, attribute, vendor, intended in (
                    ('EXT', None, 'missing', None, True),
                    # a wildcard doesn't match the dot
                    ('EXT', 'EN', 'missing', None, False),
                    ('CR', 'MODE1', 'missing', None, True),
                    ('CR', 'MODE3', 'missing', None, False),
                    ('CR', None, 'name', 'CONTROL', True),
                    ('CR', None, 'name', 'SR', False),
                    ('CR', 'MODE3', 'name', 'MD3', True),
                    ('CR', 'MODE3', 'name', 'MD2', False),
                    ('CR', 'MODE0', 'width', 1, True),
                    ('CR', 'MODE0', 'width', 3, False),
                    ('CR', None, 'access', 'read-only', True),
                    # it is inherited from the register
                    ('CR', 'MODE0', 'access', 'read-only', True),
                    ('EXT', 'EN', 'access', 'read-only', False),
                    ('CR', None, 'reset_value', 3, True),
                    ('EXT', None, 'reset_value', 3, False),
                    (None, None, 'irq', {'P9': 9}, True),
                    (None, None, 'irq', {}, False)):
                with self.subTest(
                        level=level, register=register, field=field,
                        attribute=attribute, vendor=vendor):
                    self.assertEqual(_compare.is_intended(
                        chip, 'CHIP1', _compare.Difference(
                            'P1', register, field, attribute, None,
                            vendor)), intended)

    def test_compare_prefix(self):
        chip = self._chip()
        peripheral = chip.peripherals['P1']
        chip.peripherals['P1'] = dataclasses.replace(
            peripheral, block=dataclasses.replace(
                peripheral.block,
                original=({'svd': ['CHIP1'], 'prefix': 'P1_'},)))
        for register, field, vendor, intended in (
                ('CR', None, 'P1_CR', True), ('CR', None, 'P1_SR', False),
                ('CR', None, 'CR1', False), ('CR', 'MODE', 'P1_MODE', False)):
            self.assertEqual(_compare.is_intended(
                chip, 'CHIP1', _compare.Difference(
                    'P1', register, field, 'name', field or register,
                    vendor)), intended)

    def test_compare_one_register_of_array(self):
        chip = self._chip()
        block = _block(
            '[variants]\nbasic = []\n[FIFO]\naddress_offset = 0\ncount = 2\n'
            'original = [{ svd = ["CHIP1"], name = "FIFO", missing = true }]\n')
        chip.peripherals['P1'] = dataclasses.replace(
            chip.peripherals['P1'], block=block, registers=block.registers)
        for register, attribute, vendor, intended in (
                ('FIFO0', 'name', 'FIFO', True),
                ('FIFO0', 'name', 'DATA', False),
                ('FIFO1', 'missing', None, True)):
            self.assertEqual(_compare.is_intended(
                chip, 'CHIP1', _compare.Difference(
                    'P1', register, None, attribute, register,
                    vendor)), intended)

    def test_compare_renamed_peripheral(self):
        self._write('2', BASE.replace(
            'base = 0x2000\n', 'base = 0x2000\n'
            'original = [{ svd = ["CHIP2"], name = "P9" }]\n'))
        chip = self._chip('CHIP2')
        ours = _export.export(chip)
        vendor = _svd.loads(
            _svd.dumps(ours).replace(b'<name>P2<', b'<name>P9<'))
        self.assertEqual(_compare.renamed(chip, 'CHIP1'), {})
        names = _compare.renamed(chip, 'CHIP2')
        self.assertEqual(names, {'P2': 'P9'})
        differences = _compare.compare(ours, vendor, names)
        self.assertEqual(differences, [_compare.Difference(
            'P2', None, None, 'name', 'P2', 'P9')])
        self.assertTrue(
            _compare.is_intended(chip, 'CHIP2', differences[0]))
        self.assertEqual(
            {item.attribute for item in _compare.compare(ours, vendor)},
            {'missing', 'extra'})

    def test_compare_divided_peripheral(self):
        """One peripheral of ours is in more peripherals in the original"""
        def document(*peripherals):
            return _svd.loads((
                '<device><peripherals>' + ''.join(
                    f'<peripheral><name>{name}</name>'
                    f'<baseAddress>{base}</baseAddress>'
                    f'<interrupt><name>{name}</name><value>{base}</value>'
                    '</interrupt><registers>' + ''.join(
                        f'<register><name>{register}</name>'
                        f'<addressOffset>{offset}</addressOffset></register>'
                        for register, offset in registers.items())
                    + '</registers></peripheral>'
                    for name, base, registers in peripherals)
                + '</peripherals></device>').encode())
        ours = document(('P', 16, {'CR': 0, 'SR': 4, 'DR': 8}))
        parts = ['P_A', 'P_B']
        vendor = document(
            ('P_A', 16, {'CR': 0}), ('P_B', 20, {'SR': 0, 'DR': 4}))
        self.assertEqual(
            _compare.compare(ours, vendor, {'P': parts}), [
                _compare.Difference('P', None, None, 'name', 'P', parts),
                _compare.Difference(
                    'P', None, None, 'irq', {'P': 16},
                    {'P_A': 16, 'P_B': 20})])

    def test_compare_moved_register(self):
        """Register with wrong address, where also another one is"""
        chip = self._chip()
        registers = _block(
            '[variants]\nbasic = []\n[CR]\naddress_offset = 0\n'
            '[SR]\naddress_offset = 4\n').registers
        block = dataclasses.replace(
            chip.peripherals['P1'].block, original=(
                {'svd': ['CHIP1'], 'address_offset': {'SR': 0}},))
        chip.peripherals['P1'] = dataclasses.replace(
            chip.peripherals['P1'], block=block, registers=registers)
        ours = _export.export(chip)
        vendor = _svd.loads(_svd.dumps(ours).replace(
            b'<addressOffset>0x4<', b'<addressOffset>0x0<'))
        offsets = _compare.moved(chip, 'CHIP1')
        self.assertEqual(offsets, {'P1': {'SR': (0, 'SR')}})
        self.assertEqual(_compare.moved(chip, 'CHIP2'), {})
        differences = [
            item for item in _compare.compare(ours, vendor, None, offsets)
            if item.peripheral == 'P1']
        self.assertEqual(differences, [_compare.Difference(
            'P1', 'SR', None, 'address_offset', 4, 0)])
        self.assertTrue(
            _compare.is_intended(chip, 'CHIP1', differences[0]))
        self.assertFalse(_compare.is_intended(
            chip, 'CHIP1', differences[0]._replace(vendor=8)))

    def test_compare_moved_array(self):
        """Array with other name, address and step in the original"""
        chip = self._chip()
        block = _block(
            '[variants]\nbasic = []\n[CHxCR]\naddress_offset = 0\ncount = 2\n'
            'step = 0x20\noriginal = [{ svd = ["CHIP1"], name = "CRx",'
            ' address_offset = 0x40, step = 4 }]\n')
        chip.peripherals['P1'] = dataclasses.replace(
            chip.peripherals['P1'], block=dataclasses.replace(
                chip.peripherals['P1'].block, original=()),
            registers=block.registers)
        ours = _export.export(chip)
        data = _svd.dumps(ours)
        for old, new in (
                (b'<name>CH0CR<', b'<name>P_CR0<'),
                (b'<name>CH1CR<', b'<name>P_CR1<'),
                (b'<addressOffset>0x0<', b'<addressOffset>0x40<'),
                (b'<addressOffset>0x20<', b'<addressOffset>0x44<')):
            data = data.replace(old, new)
        offsets = _compare.moved(chip, 'CHIP1')
        self.assertEqual(
            offsets['P1'], {'CH0CR': (0x40, 'CR0'), 'CH1CR': (0x44, 'CR1')})
        differences = [
            item for item in _compare.compare(
                ours, _svd.loads(data), None, offsets)
            if item.peripheral == 'P1'
            and item.attribute == 'address_offset']
        self.assertEqual(differences, [
            _compare.Difference(
                'P1', 'CH0CR', None, 'address_offset', 0, 0x40),
            _compare.Difference(
                'P1', 'CH1CR', None, 'address_offset', 0x20, 0x44)])
        for difference in differences:
            self.assertTrue(
                _compare.is_intended(chip, 'CHIP1', difference))
            self.assertFalse(_compare.is_intended(
                chip, 'CHIP1', difference._replace(vendor=0x48)))

    def test_compare_missing_list(self):
        chip = self._chip()
        peripheral = chip.peripherals['P1']
        chip.peripherals['P1'] = dataclasses.replace(
            peripheral, block=dataclasses.replace(
                peripheral.block,
                original=({'svd': ['CHIP1'], 'missing': ['CR*']},)))
        for register, field, intended in (
                ('CR', None, True), ('SR', None, False), ('CR', 'X', False)):
            self.assertEqual(_compare.is_intended(
                chip, 'CHIP1', _compare.Difference(
                    'P1', register, field, 'missing', 0, None)), intended)


class TestData(unittest.TestCase):
    """Validation of all data in the package"""

    def test_blocks(self):
        data = _reader.Data()
        self.assertTrue(data.block_names())
        for vendor, name in data.block_names():
            with self.subTest(block=name):
                data.block(vendor, name)

    def test_categories_of_l1(self):
        """What STM32L1 of Cat.1 doesn't have, by notes in RM0038"""
        data = _reader.Data()
        for name, backup, is_new, has_pcrop in (
                ('STM32L100xB', 5, False, False),
                ('STM32L151xB', 20, False, False),
                ('STM32L152xB', 20, False, False),
                ('STM32L100xBA', 5, True, False),
                ('STM32L151xBA', 20, True, True),
                ('STM32L152xBA', 20, True, True),
                ('STM32L152xE', 32, True, False)):
            chip = data.chip(name)
            fields = {
                f'{peripheral}.{register.name}.{field.name}': field
                for peripheral in ('RCC', 'FLASH', 'DBGMCU', 'RTC')
                for register in chip.peripherals[peripheral].registers
                for field in register.fields}
            with self.subTest(name):
                for field in (
                        'RCC.CSR.LSECSSON', 'RCC.CIR.LSECSSF',
                        'DBGMCU.APB1_FZ.DBG_RTC_STOP', 'RTC.SSR.SS',
                        'RTC.CR.BYPSHAD', 'RTC.TAFCR.TAMPFLT'):
                    self.assertEqual(field in fields, is_new, field)
                self.assertEqual('FLASH.OBR.SPRMOD' in fields, has_pcrop)
                self.assertEqual(
                    fields['RTC.PRER.PREDIV_S'].width, 15 if is_new else 13)
                registers = {
                    element.name
                    for register in chip.peripherals['RTC'].registers
                    for element in register.elements()}
                self.assertIn(f'BKP{backup - 1}R', registers)
                self.assertNotIn(f'BKP{backup}R', registers)

    def test_chips(self):
        data = _reader.Data()
        self.assertTrue(data.chip_names())
        for name in data.chip_names():
            with self.subTest(chip=name):
                _svd.loads(_svd.dumps(_export.export(data.chip(name))))
