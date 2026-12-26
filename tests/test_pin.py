"""Tests of pins and their functions, and of the tool which makes their tables"""

import collections
import contextlib
import fnmatch
import io
import types
import unittest

from io_data import cli as _cli
from io_data import pin as _pin
from io_data import reader as _reader
from tools import pins as _pins

TABLE = {
    'PA0': {'TIM1_CH1': 1, 'USART1_TX': 7, 'ADC1_IN0': True},
    'PA8': {'I2S1_CK': 5, 'SPI1_SCK': 5, 'SWDIO': 0},
    'PB1': {'TIM1_CH1': 2, 'COMP3_OUT': 8, 'CEC': 4},
    'PC0': {'EVENTOUT': 0}}


def _peripheral(name, features=(), registers=('AFRL', 'AFRH')):
    """What reading of pins needs from a peripheral"""
    return types.SimpleNamespace(
        name=name, features=features,
        block=types.SimpleNamespace(features=('i2s',)),
        registers=[types.SimpleNamespace(name=item) for item in registers])


def _peripherals(*names, **changed):
    return {
        **{name: _peripheral(name) for name in names},
        **{name: _peripheral(name, *item) for name, item in changed.items()}}


def _parse(attributes, peripherals, incomplete=False, table=None):
    tables = {'t1': _pin.parse_table(table or TABLE, 't1')}
    return _pin.parse_pins(
        {'table': 't1'} | attributes, tables.__getitem__, peripherals,
        incomplete, 'X.pins')


class TestOwner(unittest.TestCase):
    """Peripheral of a function"""

    def test_owner(self):
        """The longest name, names shared by more units, and functions of the core"""
        peripherals = _peripherals(
            'OTG_FS', 'OTG', 'CEC', 'COMP', 'RCC', 'RI', 'SPI1',
            SPI2=(('i2s',),), I2S2EXT=())
        for function, expected in (
                ('OTG_FS_DM', 'OTG_FS'), ('OTG_HS_DM', 'OTG'), ('CEC', 'CEC'),
                ('COMP7_OUT', 'COMP'), ('SPI1_SCK', 'SPI1'), ('SPI3_SCK', None),
                # this SPI doesn't have I2S
                ('I2S1_CK', None), ('I2S2_CK', 'SPI2'),
                ('I2S2EXT_SD', 'I2S2EXT'), ('I2S_CKIN', 'RCC'),
                ('TIMX_IC1', 'RI'), ('TS_G1_IO2', 'RI'), ('VREF_OUT', 'COMP'),
                ('SWDIO', ''), ('TRACED3', ''), ('EVENTOUT', ''),
                ('TRACED4', None), ('ADC1_IN1', None)):
            with self.subTest(function):
                self.assertEqual(_pin.owner(function, peripherals), expected)


class TestParse(unittest.TestCase):
    """Pins of a chip"""

    def test_pins(self):
        """Only ports and peripherals which the chip has"""
        self.assertEqual(
            _parse({}, _peripherals('GPIOA', 'GPIOB', 'TIM1', 'SPI1', 'ADC1')), {
                'PA0': {'TIM1_CH1': 1, 'ADC1_IN0': None},
                'PA8': {'SPI1_SCK': 5, 'SWDIO': 0},
                'PB1': {'TIM1_CH1': 2}})

    def test_incomplete(self):
        """Peripherals which aren't described yet keep their functions"""
        self.assertIn(
            'USART1_TX', _parse({}, _peripherals('GPIOA'), True)['PA0'])

    def test_missing(self):
        """Pins, functions and functions of one pin"""
        pins = _parse(
            {'missing': ['PA8', 'COMP3_*', 'PB1.TIM1_CH1']},
            _peripherals('GPIOA', 'GPIOB', 'TIM1', 'COMP', 'CEC'))
        self.assertEqual(pins, {'PA0': {'TIM1_CH1': 1}, 'PB1': {'CEC': 4}})
        # also when one of them is enough
        self.assertEqual(
            list(_parse({'missing': ['PA*', 'SWDIO']}, _peripherals('GPIOA'))),
            [])

    def test_errors(self):
        """Wrong tables"""
        for attributes, message in (
                ({'missing': ['PA9']}, "PA9 in 'missing' is not in the table"),
                ({'missing': 'PA0'}, 'must be a list'),
                ({'missing': [5]}, 'must be a list'),
                ({'pins': 5}, 'not a known attribute'), ({'PA0': {}}, 'unexpected')):
            with self.subTest(attributes), self.assertRaisesRegex(
                    _reader.DataError, message):
                _parse(attributes, _peripherals('GPIOA'))
        for table, message in (
                ({'PA16': {}}, 'wrong name'), ({'PA01': {}}, 'wrong name'),
                ({'PA1': {'EVENTOUT': 16}}, 'number of alternate'),
                ({'PA1': {'EVENTOUT': False}}, 'number of alternate'),
                ({'PA1': {'EVENTOUT': '1'}}, 'number of alternate'),
                ({'PA1': {'swdio': 1}}, 'not a known attribute'),
                ({'PA1': 5}, 'table expected')):
            with self.subTest(table), self.assertRaisesRegex(
                    _reader.DataError, message):
                _parse({}, {}, table=table)

    def test_register(self):
        """Number needs a register, only 0 is possible without it"""
        with self.assertRaisesRegex(_reader.DataError, 'GPIOA has no AFRH'):
            _parse({}, _peripherals('SPI1', GPIOA=((), ('AFRL',))))
        self.assertEqual(
            _parse({}, _peripherals(GPIOA=((), ('AFRL',))))['PA8'], {'SWDIO': 0})


class TestTool(unittest.TestCase):
    """Tables of pins from STM32_open_pin_data, without its files"""

    def test_missing(self):
        """The shortest patterns which say what a chip doesn't have"""
        table = _pin.parse_table({
            **{f'PA{number}': {'EVENTOUT': 15} for number in range(16)},
            'PB0': {'TIM1_CH1': 1, 'COMP3_OUT': 2, 'COMP3_INP': True},
            'PB1': {'TIM1_CH1': 1, 'TIM1_CH2': 1, 'CEC': 1, 'ADC1_IN1': True},
            'PC0': {}, 'PD1': {}}, 't1')
        ours = {
            'PA5': {'EVENTOUT': 15}, 'PB0': {'TIM1_CH1': 1}, 'PB1': {}}
        peripherals = _peripherals(
            'GPIOA', 'GPIOB', 'GPIOC', 'TIM1', 'COMP', 'CEC')
        patterns = _pins.missing(table, ours, peripherals)
        self.assertEqual(patterns, [
            'PA[012346789]', 'PA1[0-5]', 'PC*', 'CEC', 'COMP3_*', 'PB1.TIM1_CH1', 'TIM1_CH2'])
        self.assertEqual(
            _pin.parse_pins(
                {'table': 't1', 'missing': patterns}, lambda _: table,
                peripherals, False, 'X'), ours)

    def test_text(self):
        """Written table is read back the same"""
        table = _pin.parse_table(TABLE, 't1')
        text = _pins.table_text('STM32X1_gpio_v1_0', table, 'DS1')
        self.assertIn('compared with DS1', text)
        self.assertIn(
            'PA8 = { SWDIO = 0, I2S1_CK = 5, SPI1_SCK = 5 }\n\nPB1', text)
        self.assertEqual(
            _pin.parse_table(_reader.tomllib.loads(text), 't1'), table)

    def test_datasheet(self):
        """Words of a page are divided to pins and columns by their coordinates"""
        def word(x, y, text):
            return x - 5., y - 2., x + 5., y + 2., text
        cells = {}
        _pins._page([
            word(100, 10, 'AF0'), word(150, 10, 'AF1'),
            # a bit lower than others
            word(200, 25, 'AF7'),
            word(50, 40, 'PA0'), word(100, 40, '-'), word(150, 40, 'TIM1_'),
            word(150, 44, 'CH1'), word(200, 40, 'UART1_TX'),
            word(50, 60, 'PA1-WKUP'), word(100, 60, 'SWDIO')], cells)
        cells = {
            key: ''.join(item[2] for item in sorted(words))
            for key, words in cells.items()}
        self.assertEqual(cells, {
            ('PA0', 0): '-', ('PA0', 1): 'TIM1_CH1', ('PA0', 7): 'UART1_TX',
            ('PA1', 0): 'SWDIO', ('PA1', 1): '', ('PA1', 7): ''})
        pins = {
            'PA0': {'TIM1_CH1': 1, 'USART1_TX': 7, 'ADC1_IN0': None},
            'PA1': {'SWDIO': 0}}
        self.assertEqual(_pins.compare_datasheet(pins, cells), [])
        pins['PA0'] = {'TIM1_CH2': 1}
        self.assertEqual(_pins.compare_datasheet(pins, cells), [
            "PA0.TIM1_CH2 = 1: 'TIM1_CH1' in the datasheet",
            "PA0 = 7: only 'UART1_TX' in the datasheet"])


class TestData(unittest.TestCase):
    """Pins of all chips"""

    @classmethod
    def setUpClass(cls):
        cls.data = _reader.Data()
        cls.chips = {
            name: cls.data.chip(name) for name in cls.data.chip_names()}

    def test_all_chips(self):
        """Each chip has pins in all its ports, unless no package has the port"""
        for name, chip in self.chips.items():
            with self.subTest(name):
                self.assertTrue(chip.pins)
                self.assertLessEqual(
                    {f'GPIO{pin[1]}' for pin in chip.pins},
                    chip.peripherals.keys())
                self.assertEqual(
                    [pin for pin, items in chip.pins.items()
                     if 'SWDIO' in items], ['PA13'])

    def test_tables(self):
        """Each function of a table is used, so none has an unknown name"""
        used = collections.defaultdict(set)
        for name, chip in self.chips.items():
            table = self.data.chip_table(name)['pins']['table']
            used[table].update(
                (pin, function) for pin, items in chip.pins.items()
                for function in items)
        self.assertEqual(
            sorted(used), [name for _, name in self.data.pin_table_names()])
        for name, functions in used.items():
            with self.subTest(name):
                self.assertEqual({
                    (pin, function) for pin, items in self.data.pin_table(
                        'stm32', name).items() for function in items
                } - functions, set())

    def test_one_function(self):
        """Pin can't have two signals of one USART or SPI at one number"""
        for name, chip in self.chips.items():
            for pin, items in chip.pins.items():
                signals = collections.Counter(
                    (function.split('_')[0], number)
                    for function, number in items.items()
                    if fnmatch.fnmatchcase(function, '*ART?_[RT]X')
                    or fnmatch.fnmatchcase(function, 'SPI?_*'))
                with self.subTest(name, pin=pin):
                    self.assertLessEqual(max(signals.values(), default=0), 1)

    def test_known(self):
        """Some values from datasheets"""
        for name, pin, function, number in (
                # DS8626 table 9
                ('STM32F407', 'PA9', 'USART1_TX', 7),
                ('STM32F407', 'PG14', 'ETH_RMII_TXD1', 11),
                ('STM32F407', 'PA5', 'DAC_OUT2', None),
                # DS9118 tables 14 and 16, port C has other numbers
                ('STM32F303xC', 'PA11', 'USB_DM', 14),
                ('STM32F303xC', 'PC10', 'EVENTOUT', 1),
                # DS12110 table 10
                ('STM32H743', 'PC3', 'PWR_CSLEEP', 0),
                ('STM32H743', 'PG12', 'SPDIFRX_IN2', 8),
                # DS10198 table 18
                ('STM32L476', 'PB12', 'SWPMI1_IO', 12),
                # DS10002 table 9
                ('STM32L152xE', 'PF6', 'TIM5_ETR', 2),
                # DS9773 table 16
                ('STM32F030xC', 'PF0', 'I2C1_SDA', 1),
                ('STM32F030x8', 'PF6', 'I2C2_SCL', 0)):
            with self.subTest(name, function=function):
                self.assertEqual(self.chips[name].pins[pin][function], number)
        chip = self.chips['STM32F407']
        self.assertEqual(
            chip.function_pins('USART1_TX'), {'PA9': 7, 'PB6': 7})
        self.assertEqual(chip.function_pins('USART9_TX'), {})
        # neither PI8 nor what only F415 or F303 have
        self.assertNotIn('EVENTOUT', chip.pins['PI8'])
        self.assertEqual(self.chips['STM32F302xC'].function_pins('COMP3_OUT'), {})

    def test_print(self):
        """Command line prints pins"""
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            _cli.main(['chip', 'STM32F030x6'])
        self.assertIn('  PA13: SWDIO=0 IR_OUT=1\n', output.getvalue())


if __name__ == '__main__':
    unittest.main()
