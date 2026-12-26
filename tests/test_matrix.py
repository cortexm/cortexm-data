"""Tests of the matrix of MCUs"""

import types
import unittest
import xml.etree.ElementTree as ET

from io_data import reader
from tools import matrix


def _chip(names, incomplete=True, extra=(), imported=False):
    return types.SimpleNamespace(
        peripherals=dict.fromkeys(names), incomplete=incomplete,
        imported=imported, original=({'svd': ['X'], 'extra': list(extra)},))


class TestNames(unittest.TestCase):
    """Names of devices and peripherals"""

    def test_split_device(self):
        """Line and code of FLASH size"""
        for device, expected in {
                'STM32F407VG': ('STM32F407', 'G'),
                'STM32L151CBxxA': ('STM32L151', 'B'),
                'STM32WB55VY': ('STM32WB55', 'Y'),
                'STM32WLE4C8': ('STM32WLE4', '8'),
                'STM32WBA52CGU': ('STM32WBA52', 'G'),
                'STM32WBA6MOI': ('STM32WBA6M', 'I'),
                'STM32N657X0': ('STM32N657', '0')}.items():
            with self.subTest(device):
                self.assertEqual(matrix.split_device(device), expected)
        with self.assertRaises(ValueError):
            matrix.split_device('GD32F103C8')

    def test_kind_of(self):
        """Column of a peripheral"""
        for name, expected in {
                'GPIOA': 'GPIO', 'SEC_SPI1': 'SPI', 'LPUART1': 'USART',
                'TIM16': 'TIM', 'LPTIM1': 'LPTIM', 'ADC12_Common': 'ADC',
                'FDCAN1': 'CAN', 'FDCAN1_RAM': 'other', 'DMA2D': 'DMA2D',
                'OTG_FS_HOST': 'USB', 'USART1_NS': 'USART', 'SAES': 'AES',
                'DELAY_BLOCK_SDMMC1': 'DLYB', 'SPDIF_RX': 'SPDIFRX',
                'RADIO': 'other'}.items():
            with self.subTest(name):
                self.assertEqual(matrix.kind_of(name), expected)


class TestHeader(unittest.TestCase):
    """Peripherals from CMSIS headers"""

    def test_header_peripherals(self):
        """Parts are joined, macros of other kinds are ignored"""
        text = '\n'.join([
            '#define TIM2 ((TIM_TypeDef *) TIM2_BASE)',
            '  #define SPI1_NS   ((SPI_TypeDef *) SPI1_BASE_NS)',
            '#define USB_OTG_FS ((USB_OTG_GlobalTypeDef *) USB_OTG_FS_BASE)',
            '#define DMA1_Channel1 ((DMA_Channel_TypeDef *) DMA1_BASE)',
            '#define FMC_Bank1_R ((FMC_Bank1_TypeDef *) FMC_BASE)',
            '#define SAI1_Block_A ((SAI_Block_TypeDef *)SAI1_BASE)',
            '#define OTFDEC1_REGION1_NS ((OTFDEC_Region_TypeDef *) 0x20UL)',
            '#define COMP12_COMMON ((COMP_Common_TypeDef *) COMP2_BASE)',
            '#define RSSLIB_PFUNC ((RSSLIB_pFunc_TypeDef *) 0x0FF9FDBCUL)',
            '#define TIM2_BASE (APB1PERIPH_BASE + 0x0000UL)'])
        self.assertEqual(matrix.header_peripherals(text), {
            'TIM2', 'SPI1', 'USB_OTG_FS', 'DMA1', 'FMC', 'SAI1', 'OTFDEC1',
            'COMP'})


class TestRam(unittest.TestCase):
    """Sizes of RAM"""

    def test_total_size(self):
        """Overlapping regions are counted once"""
        self.assertEqual(matrix.total_size([]), 0)
        self.assertEqual(
            matrix.total_size([
                (0x20000000, 0x10000), (0x20008000, 0x4000),
                (0x2000C000, 0x8000), (0x10000000, 0x2000)]), 88)

    def test_pack_ram(self):
        """Inherited memories, without FLASH and secure aliases"""
        pdsc = ET.fromstring(
            '<package><family>'
            '<memory name="SRAM2" access="rwx" start="0x10000000"'
            ' size="0x8000"/>'
            '<device Dname="STM32L476RG">'
            '<memory name="RAM" access="rwx" start="0x20000000"'
            ' size="0x18000"/>'
            '<memory name="RAM_S" access="rwxs" start="0x30000000"'
            ' size="0x18000"/>'
            '<memory name="FLASH" access="rx" start="0x8000000"'
            ' size="0x100000"/>'
            '</device><device Dname="STM32L496RG">'
            '<memory name="RAM" access="rwx" start="0x20000000"'
            ' size="0x50000"/>'
            '</device></family></package>')
        self.assertEqual(
            matrix.pack_ram(pdsc), {'STM32L476RG': 128, 'STM32L496RG': 320})

    def test_pack_ram_alias(self):
        """CCM of G4 is also a part of RAM, only not in G414"""
        for name, size, expected in (
                ('STM32G474RE', '0x20000', 128),
                ('STM32G414RC', '0xA000', 72)):
            with self.subTest(name):
                pdsc = ET.fromstring(
                    f'<package><family><device Dname="{name}">'
                    '<memory name="CCMSRAM" access="rwx" start="0x10000000"'
                    ' size="0x8000"/>'
                    '<memory name="RAM" access="rwx" start="0x20000000"'
                    f' size="{size}"/></device></family></package>')
                self.assertEqual(matrix.pack_ram(pdsc), {name: expected})

    def test_compare_ram(self):
        """Different size in the other source is doubtful"""
        ram = matrix.compare_ram(
            {'STM32F103C8': 20, 'STM32F103RC': 48, 'STM32F103RE': 64},
            {'STM32F103C8': 20, 'STM32F103RC': 40}, {'STM32F103'})
        self.assertEqual(ram, {
            'ram': {'STM32F103': {'8': 20, 'C': 48, 'E': 64}},
            'doubtful': {'STM32F103': ['C']}})

    def test_ram_cell(self):
        """One size, more sizes, unknown and from the manual"""
        ram = {
            'ram': {
                'STM32F103': {'8': 20, 'B': 20, 'C': 48},
                'STM32L162': {'C': 32, 'D': 80},
                'STM32L476': {'E': 128, 'G': 128}},
            'doubtful': {'STM32F103': ['C'], 'STM32L162': ['D']}}
        for name, flash, expected in (
                ('STM32F103', '8BCE', '8/B=20 C=48* E=?'),
                ('STM32L476', 'EG', '128'),
                ('STM32H743', 'GI', '1056'),
                ('STM32L162', 'CD', 'C=32 D=48,80'),
                ('STM32F768', '', '528'),
                ('STM32X000', '', '?')):
            with self.subTest(name):
                line = matrix.Line(name, name[:7], flash=set(flash))
                self.assertEqual(matrix.ram_cell(line, ram), expected)


class TestCells(unittest.TestCase):
    """Marks of one MCU"""

    def test_without_chip(self):
        """Nothing is described"""
        marks = matrix.cells({'SPI1', 'CRC', 'SAI1', 'XYZ1', 'XYZ2', 'NVIC'})
        self.assertEqual(marks['SPI'], '·')
        self.assertEqual(marks['CRC'], '·')
        self.assertEqual(marks['ETH'], '–')
        self.assertEqual(marks['other'], '0/1')
        self.assertEqual(matrix.cells({'SPI1', 'NVIC'})['other'], '–')

    def test_incomplete(self):
        """Partial, described and measured peripherals"""
        marks = matrix.cells(
            {'SPI1', 'SPI2', 'I2C1', 'GPIOA', 'GPIOJ', 'ABC', 'XYZ'},
            _chip(['SPI1', 'I2C1', 'GPIOA', 'ABC'], extra=['GPIOJ']),
            {'GPIOA'})
        self.assertEqual(marks['SPI'], '◐')
        self.assertEqual(marks['I2C'], '✓')
        self.assertEqual(marks['GPIO'], '★')
        self.assertEqual(marks['other'], '1/2')

    def test_complete(self):
        """Peripheral only in SVD doesn't exist in a complete chip"""
        marks = matrix.cells(
            {'SPI1', 'ETH'}, _chip(['SPI1'], incomplete=False), {'SPI1'})
        self.assertEqual(marks['SPI'], '★')
        self.assertEqual(marks['ETH'], '–')

    def test_imported(self):
        """Imported chip has its own mark"""
        marks = matrix.cells(
            {'SPI1', 'ETH'}, _chip(['SPI1'], imported=True), ())
        self.assertEqual(marks['SPI'], '○')
        self.assertEqual(marks['ETH'], '·')
        marks = matrix.cells(
            {'XYZ1'}, _chip(['XYZ1'], incomplete=False, imported=True), ())
        self.assertEqual(marks['other'], '○')

    def test_same_mark(self):
        """All peripherals of the column must be the same as measured ones"""
        names = ['SPI1', 'SPI2', 'I2C1', 'XYZ1']
        same = {'SPI1', 'I2C1', 'XYZ1'}
        marks = matrix.cells(
            names, _chip(names, incomplete=False, imported=True), (), same)
        self.assertEqual(marks['SPI'], '○')
        self.assertEqual(marks['I2C'], '☆')
        self.assertEqual(marks['other'], '☆')
        marks = matrix.cells(names, _chip(names, incomplete=False), (), same)
        self.assertEqual(marks['I2C'], '✓')

    def test_same_as_measured(self):
        """The same block, address and reset values, by DEV_ID or by headers"""
        def peripheral(
                name='spi_v1', features=('a', 'b'), base=0x100, reset_value=0,
                register='CR1'):
            return types.SimpleNamespace(
                block=types.SimpleNamespace(name=name), features=features,
                base=base, registers=(
                    reader.Register(register, 0, 4, 'read-write', reset_value, ''),))

        def chip(dev_id=0x415, name='STM32L475', **peripherals):
            return types.SimpleNamespace(name=name, peripherals=peripherals | {
                'DBGMCU': peripheral(reset_value=dev_id, register='IDCODE')})
        reference = chip(
            name='STM32L476', SPI1=peripheral(), SPI2=peripheral(),
            TIM1=peripheral())
        spi = {'SPI1'}
        for item, by_dev_id, by_header in (
                (chip(SPI1=peripheral()), spi, spi),
                (chip(SPI1=peripheral(features=('b', 'a'))), spi, spi),
                (chip(SPI1=peripheral(features=('a',))), set(), spi),
                (chip(SPI1=peripheral(name='spi_v2')), set(), set()),
                (chip(SPI1=peripheral(base=0x200)), set(), set()),
                (chip(SPI1=peripheral(reset_value=1)), set(), set()),
                (chip(0x461, SPI1=peripheral()), set(), spi),
                (chip(0, SPI1=peripheral()), set(), spi),
                # header isn't enough for timers
                (chip(TIM1=peripheral()), {'TIM1'}, {'TIM1'}),
                (chip(0x461, TIM1=peripheral()), set(), set()),
                # another series
                (chip(name='STM32F405', SPI1=peripheral()), set(), set()),
                # it isn't measured in the reference
                (chip(SPI2=peripheral()), set(), set())):
            for is_same_header, expected in (
                    (False, by_dev_id), (True, by_header)):
                with self.subTest(item=item, is_same_header=is_same_header):
                    self.assertEqual(
                        matrix.same_as_measured(
                            item, [(reference, {'SPI1', 'TIM1'})],
                            lambda *_, result=is_same_header: result),
                        expected)

    def test_state(self):
        """Chip only for some sizes of FLASH doesn't finish the line"""
        def chip(name, svd, incomplete=False, imported=False):
            return types.SimpleNamespace(
                name=name, svd=svd, incomplete=incomplete, imported=imported,
                devices=())
        for chips, svd, expected in (
                ([], {'A'}, '·'),
                ([chip('OTHER', 'OTHER')], {'A'}, '·'),
                ([chip('A', 'A')], {'A'}, '✓'),
                ([chip('A', 'A', incomplete=True)], {'A'}, '◐'),
                ([chip('AxC', 'A')], {'A'}, '◐'),
                ([chip('A', 'A', imported=True)], {'A'}, '○'),
                ([chip('A', 'A', incomplete=True, imported=True)], {'A'}, '◐'),
                # SVD file is shared by more lines (STM32F0x2)
                ([chip('A', 'Fx2')], {'Fx2'}, '✓'),
                ([chip('B', 'Fx2')], {'Fx2'}, '·'),
                # dual core MCU has one SVD file for each core
                ([chip('A_1', 'A_1')], {'A_1', 'A_2'}, '◐'),
                ([chip('A_1', 'A_1'), chip('A_2', 'A_2')], {'A_1', 'A_2'}, '✓')):
            with self.subTest(chips=chips, svd=svd):
                line = matrix.Line('A', 'A', svd=svd)
                self.assertEqual(matrix.state_of(line, chips), expected)

    def test_state_by_flash(self):
        """The line is done when chips have all its sizes of FLASH"""
        def chip(devices, incomplete=False, imported=False):
            return types.SimpleNamespace(
                name=devices[-1], svd='Fx0', incomplete=incomplete,
                imported=imported, devices=devices)
        small = chip(['STM32X100x4', 'STM32X100x6'])
        big = ['STM32X100xC']
        for chips, expected in (
                ([small], '◐'),
                ([small, chip(big)], '✓'),
                ([small, chip(big, imported=True)], '○'),
                ([small, chip(big, incomplete=True)], '◐'),
                ([small, chip(['STM32X200xC'])], '◐')):
            with self.subTest(chips=chips):
                line = matrix.Line(
                    'STM32X100', 'STM32X100', flash={'4', '6', 'C'},
                    svd={'Fx0'})
                self.assertEqual(matrix.state_of(line, chips), expected)

    def test_ranks(self):
        """The same usage has the same rank"""
        self.assertEqual(
            matrix.ranks({'A': 5, 'B': 9, 'C': 5, 'D': 1}),
            {'A': 2, 'B': 1, 'C': 2, 'D': 4})


if __name__ == '__main__':
    unittest.main()
