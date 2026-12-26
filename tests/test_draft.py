import tomllib
import unittest

from cortexm_data import reader as _reader
from cortexm_data import svd as _svd
from tools import draft as _draft
from tools import manual as _manual

SVD = '''<?xml version="1.0"?>
<device><name>CHIP</name><peripherals><peripheral>
<name>TEST1</name><baseAddress>0x1000</baseAddress>
<interrupt><name>TEST1</name><value>7</value></interrupt>
<registers>%s</registers>
</peripheral><peripheral derivedFrom="TEST1">
<name>TEST2</name><baseAddress>0x2000</baseAddress>
</peripheral></peripherals></device>
'''

MANUAL = '''
7        Test unit (TEST)
7.1.1     TEST control register (TEST_CR)
          Address offset: 0x00
          Reset value: 0x0000 0001

  15   14   13   12   11   10    9    8    7    6    5    4    3    2    1    0
 Res. Res. Res. Res. Res. Res. Res. Res. Res. Res. Res. Res.  MODE[1:0]  ON  EN
                                                               rw   rw   r   rw

          Bits 3:2 MODE[1:0]: Mode
          Bit 1 ON: State
          Bit 0 EN: Enable

8        Timers (TIM2 to TIM4)
'''


def _register(name, offset, fields, reset=0):
    return '<register><name>{}</name><addressOffset>{}</addressOffset>' \
        '<resetValue>{}</resetValue><fields>{}</fields></register>'.format(
            name, offset, reset, ''.join(
                f'<field><name>{field}</name><bitOffset>{lsb}</bitOffset>'
                f'<bitWidth>{width}</bitWidth></field>'
                for field, lsb, width in fields))


def _vendor(*registers):
    return _draft.from_svd(
        _svd.loads((SVD % ''.join(registers)).encode()), 'TEST2')


def _field(name, lsb, width=1, **attributes):
    return _draft.Field(name, lsb, width, **attributes)


class TestDraft(unittest.TestCase):

    def test_from_svd(self):
        base, irq, registers = _vendor(
            _register('TEST_CR', 0, [('En', 0, 1)], 1))
        self.assertEqual((base, irq), (0x2000, {}))
        self.assertEqual(registers[0].name, 'CR')
        self.assertEqual(registers[0].reset, 1)
        self.assertEqual(
            [(field.name, field.lsb) for field in registers[0].fields],
            [('EN', 0)])

    def test_read_titles(self):
        titles = _draft.read_titles(MANUAL.splitlines())
        self.assertEqual(titles['7'], {'TEST'})
        self.assertEqual(titles['8'], {'TIM2', 'TIM3', 'TIM4'})

    def test_merge(self):
        _, _, vendor = _vendor(_register(
            'CR', 0, [('EN', 0, 1), ('STATE', 1, 1), ('MODE', 2, 1),
                ('OLD', 8, 1)]))
        lines = MANUAL.splitlines()
        chapters = _draft.from_manual(_manual.read(lines, 'TEST'))
        _, key, found = _draft.find_chapter(
            vendor, chapters, 'TEST1', _draft.read_titles(lines))
        self.assertEqual(key, ('7.1', 'TEST'))
        registers, _ = _draft.merge(vendor, found)
        self.assertEqual(
            {field.name: field.notes for field in registers[0].fields},
            {'EN': {}, 'MODE': {'width': 1},
                'ON': {'name': 'STATE', 'access': 'read-write'}})
        self.assertEqual(
            registers[0].notes, {'extra': ['CR.OLD'], 'reset_value': 0})
        self.assertEqual(registers[0].reset, 1)

    def test_incomplete_register(self):
        fields = [_field('A', 0), _field('B', 4, 2)]
        self.assertTrue(_draft._is_complete(fields, 0b110001))
        # only one type below a wide field
        self.assertTrue(_draft._is_complete(fields, 0b100001))
        # bit 8 was not read, then B, then nothing
        self.assertFalse(_draft._is_complete(fields, 0b100110001))
        self.assertFalse(_draft._is_complete(fields, 1))
        self.assertFalse(_draft._is_complete([], 0))
        self.assertFalse(_draft._is_complete(
            [_field('A', 0, 2), _field('B', 1)], 0b11))
        vendor = _draft.Register('CR', 0, [_field('A', 0)])
        manual = _draft.Register('CR', 0, [_field('X', 0)], complete=False)
        registers, report = _draft.merge([vendor], [manual])
        self.assertEqual(registers[0].fields[0].name, 'A')
        self.assertIn('not read completely', report[0])

    def test_divide(self):
        def divide(field, *vendor):
            return [
                (item.name, item.lsb, item.width) for item in _draft._divide(
                    field, _draft.Register('R', 0, list(vendor)))]

        self.assertEqual(
            divide(_field('SMPX', 0, 6), _field('SMP4', 0, 3),
                _field('SMP5', 3, 3)), [('SMP4', 0, 3), ('SMP5', 3, 3)])
        self.assertEqual(
            divide(_field('OF', 0, 2), _field('OF0', 0), _field('OF1', 1)),
            [('OF0', 0, 1), ('OF1', 1, 1)])
        self.assertEqual(
            divide(_field('MRX', 25), _field('MR25', 25)), [('MR25', 25, 1)])
        # names in SVD are not numbered
        self.assertEqual(
            divide(_field('PSC', 0, 2), _field('PSC', 0, 2)), [('PSC', 0, 2)])

    def test_to_toml(self):
        registers = [
            _draft.Register(f'C{number}CR', 0x10 * number, [
                _field('EN', 0), _field('IE0', 4), _field('IE1', 5),
                _field('MODE', 8, 2, access='read-only',
                    description='a "b" \\c')], reset=number)
            for number in (1, 2, 3)]
        text = 'features = []\n[variants]\nbasic = []\n' + '\n'.join(
            _draft.to_toml(registers, 'CHIP'))
        block = _reader.parse_block('test_v1', tomllib.loads(text))
        register, = block.registers
        self.assertEqual(
            register.places(),
            [('C1CR', 0x10), ('C2CR', 0x20), ('C3CR', 0x30)])
        self.assertEqual(register.reset_values, (1, 2, 3))
        self.assertEqual(
            [name for field in register.fields for name, _ in field.expand()],
            ['EN', 'IE0', 'IE1', 'MODE'])
        self.assertEqual(register.fields[-1].access, 'read-only')

    def test_number_of_register_in_fields(self):
        registers = [
            _draft.Register(f'C{number}ISR', 4 * number, [
                _field(f'TEIF{number}', 0), _field(f'CTCIF{number}', 1)])
            for number in range(3)]
        table = tomllib.loads('\n'.join(_draft.to_toml(registers, 'CHIP')))
        self.assertEqual(list(table), ['CxISR'])
        self.assertIn('TEIF', table['CxISR'])

    def test_alternative(self):
        registers = [
            _draft.Register('ICSCR', 4, [_field('A', 0)]),
            _draft.Register('HSICFGR', 4, [_field('B', 0)])]
        table = tomllib.loads('\n'.join(_draft.to_toml(registers, 'CHIP')))
        self.assertEqual(table['HSICFGR']['alternative'], 'ICSCR')

    def test_different_registers_are_not_array(self):
        registers = [
            _draft.Register('CR1', 0, [_field('EN', 0)]),
            _draft.Register('CR2', 4, [_field('MODE', 0)])]
        text = '\n'.join(_draft.to_toml(registers, 'CHIP'))
        self.assertEqual(list(tomllib.loads(text)), ['CR1', 'CR2'])


if __name__ == '__main__':
    unittest.main()
