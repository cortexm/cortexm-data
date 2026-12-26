"""Tests of the matrix of MCUs"""

import types
import unittest

from tools import matrix


def _chip(names, incomplete=True, extra=()):
    return types.SimpleNamespace(
        peripherals=dict.fromkeys(names), incomplete=incomplete,
        original=({'svd': ['X'], 'extra': list(extra)},))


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
                'FDCAN1': 'CAN', 'FDCAN1_RAM': 'other', 'DMA2D': 'other',
                'OTG_FS_HOST': 'USB', 'USART1_NS': 'USART'}.items():
            with self.subTest(name):
                self.assertEqual(matrix.kind_of(name), expected)


class TestCells(unittest.TestCase):
    """Marks of one MCU"""

    def test_without_chip(self):
        """Nothing is described"""
        marks = matrix.cells({'SPI1', 'CRC', 'SAI1', 'SAI2'})
        self.assertEqual(marks['SPI'], '·')
        self.assertEqual(marks['ETH'], '–')
        self.assertEqual(marks['other'], '0/2')

    def test_incomplete(self):
        """Partial, described and measured peripherals"""
        marks = matrix.cells(
            {'SPI1', 'SPI2', 'I2C1', 'GPIOA', 'GPIOJ', 'CRC', 'RNG'},
            _chip(['SPI1', 'I2C1', 'GPIOA', 'CRC'], extra=['GPIOJ']),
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

    def test_ranks(self):
        """The same usage has the same rank"""
        self.assertEqual(
            matrix.ranks({'A': 5, 'B': 9, 'C': 5, 'D': 1}),
            {'A': 2, 'B': 1, 'C': 2, 'D': 4})


if __name__ == '__main__':
    unittest.main()
