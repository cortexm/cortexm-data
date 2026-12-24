import unittest

from cortexm_data import svd as _svd
from tools import cmsis as _cmsis

HEADER = '''/*
 * Copyright (c) 2009-2024 Arm Limited. All rights reserved.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

#ifndef __CORE_TEST_H_GENERIC
#define __CORE_TEST_H_GENERIC

#define __IM     volatile const
#define __OM     volatile
#define __IOM    volatile

/**
  \\brief  Structure type to access the System Control Block (SCB).
 */
typedef struct
{
  __IM  uint32_t CPUID;                  /*!< Offset: 0x000 (R/ )  CPUID Base Register */
  __IOM uint32_t CFSR;                   /*!< Offset: 0x004 (R/W)  Configurable Fault Status Register */
#if defined (__VTOR_PRESENT) && (__VTOR_PRESENT == 1U)
  __IOM uint32_t VTOR;                   /*!< Offset: 0x008 (R/W)  Vector Table Offset Register */
#else
        uint32_t RESERVED0;
#endif
  __IOM uint8_t  SHPR[12U];              /*!< Offset: 0x00C (R/W)  System Handlers Priority Registers */
        uint32_t RESERVED1[2U];
  __OM  uint32_t STIR;                   /*!< Offset: 0x020 ( /W)  Software Triggered Interrupt Register */
} SCB_Type;

#define SCB_CPUID_PARTNO_Pos                4U                                            /*!< SCB CPUID: PARTNO Position */
#define SCB_CPUID_PARTNO_Msk               (0xFFFUL << SCB_CPUID_PARTNO_Pos)
#define SCB_CFSR_DACCVIOL_Pos               1U                                            /*!< SCB CFSR: Data access violation Position */
#define SCB_CPUID_REVISION_Pos              0U
#define SCB_CPUID_REVISION_Msk             (0xFUL /*<< SCB_CPUID_REVISION_Pos*/)
#define SCB_CFSR_MEMFAULTSR_Pos             0U
#define SCB_CFSR_MEMFAULTSR_Msk            (0xFFUL /*<< SCB_CFSR_MEMFAULTSR_Pos*/)
#define SCB_CFSR_IACCVIOL_Pos               0U
#define SCB_CFSR_IACCVIOL_Msk              (1UL /*<< SCB_CFSR_IACCVIOL_Pos*/)
#define SCB_CFSR_DACCVIOL_Msk              (1UL << SCB_CFSR_DACCVIOL_Pos)
#define SCB_CFSR_BAD_Pos                    4U
#define SCB_CFSR_BAD_Msk                   (0xFUL)

/**
  \\brief  Structure type to access the Instrumentation Trace Macrocell Register (ITM).
 */
typedef struct
{
  __OM  union
  {
    __OM  uint8_t    u8;                 /*!< Offset: 0x000 ( /W)  Stimulus Port 8-bit */
    __OM  uint16_t   u16;                /*!< Offset: 0x000 ( /W)  Stimulus Port 16-bit */
    __OM  uint32_t   u32;                /*!< Offset: 0x000 ( /W)  Stimulus Port 32-bit */
  }  PORT [32U];                         /*!< Offset: 0x000 ( /W)  Stimulus Port Registers */
  __IOM uint32_t TER;                    /*!< Offset: 0x080 (R/W)  Trace Enable Register */
  union {
  __IOM uint32_t MAIR[2];
  struct {
  __IOM uint32_t MAIR0;                  /*!< Offset: 0x084 (R/W)  Attribute Register 0 */
  __IOM uint32_t MAIR1;                  /*!< Offset: 0x088 (R/W)  Attribute Register 1 */
  };
  };
} ITM_Type;

typedef union
{
  struct
  {
    uint32_t _reserved0:28;
    uint32_t V:1;
  } b;
  uint32_t w;
} APSR_Type;

#define SCS_BASE            (0xE000E000UL)
#define ITM_BASE            (0xE0000000UL)
#define SCB_BASE            (SCS_BASE +  0x0D00UL)
#define SCB                 ((SCB_Type       *)     SCB_BASE         ) /*!< SCB configuration struct */
#define ITM                 ((ITM_Type       *)     ITM_BASE         ) /*!< ITM configuration struct */
#if defined (__ARM_FEATURE_CMSE) && (__ARM_FEATURE_CMSE == 3U)
#define SCS_BASE_NS         (0xE002E000UL)
#define SCB_BASE_NS         (SCS_BASE_NS +  0x0D00UL)
#define SCB_NS              ((SCB_Type       *)     SCB_BASE_NS      ) /*!< SCB configuration struct (non-secure address space) */
#endif
#endif
'''


def _peripheral(document, name):
    for peripheral in document.peripherals():
        if _svd.text(peripheral, 'name') == name:
            return peripheral
    return None


def _registers(peripheral):
    return [
        (_svd.text(register, 'name'), _svd.text(register, 'addressOffset'),
            _svd.text(register, 'size'), _svd.text(register, 'access'),
            _svd.text(register, 'dim'))
        for register in peripheral.find('registers').findall('register')]


def _fields(peripheral, register_name):
    for register in peripheral.find('registers').findall('register'):
        if _svd.text(register, 'name') == register_name:
            return [
                (_svd.text(field, 'name'), int(_svd.text(field, 'bitOffset')),
                    int(_svd.text(field, 'bitWidth')))
                for field in register.iter('field')]
    return None


class TestPreprocessor(unittest.TestCase):
    def test_conditions(self):
        preprocessor = _cmsis.Preprocessor({'A': 1, 'B': '0x10U'})
        lines = preprocessor.process(
            '#if defined (A) && (A == 1U)\nyes1\n#else\nno1\n#endif\n'
            '#ifdef C\nno2\n#elif B >= 16\nyes2\n#else\nno3\n#endif\n'
            '#ifndef D\n#define D 5\n#endif\n#if D == 05\nyes3\n#endif\n'
            '/*\n#if 0\n*/\nyes4\n')
        self.assertEqual(
            [line for line in lines if not line.startswith(('#', '/*', '*/'))],
            ['yes1', 'yes2', 'yes3', 'yes4'])

    def test_value(self):
        preprocessor = _cmsis.Preprocessor({'BASE': '(0xE000E000UL)'})
        self.assertEqual(
            preprocessor.value('(BASE +  0x0D00UL)'), 0xE000ED00)
        self.assertEqual(preprocessor.value('(0xFUL << 4U)'), 0xF0)
        self.assertEqual(preprocessor.value('!defined(X) || 0'), 1)
        self.assertEqual(preprocessor.value('__CM4_REV >= 0x200U'), 1)


class TestConvert(unittest.TestCase):
    def setUp(self):
        self.report = []
        self.document = _cmsis.convert(HEADER, 'TEST', report=self.report)

    def test_peripherals(self):
        names = [
            (_svd.text(peripheral, 'name'),
                _svd.text(peripheral, 'baseAddress'),
                peripheral.get('derivedFrom'))
            for peripheral in self.document.peripherals()]
        self.assertEqual(names, [
            ('SCB', '0xE000ED00', None),
            ('ITM', '0xE0000000', None),
            ('SCB_NS', '0xE002ED00', 'SCB')])
        scb = _peripheral(self.document, 'SCB')
        self.assertEqual(
            _svd.text(scb, 'description'), 'System Control Block (SCB)')
        self.assertEqual(
            _svd.text(scb.find('addressBlock'), 'size'), '0x24')

    def test_registers(self):
        self.assertEqual(_registers(_peripheral(self.document, 'SCB')), [
            ('CPUID', '0x000', '32', 'read-only', None),
            ('CFSR', '0x004', '32', 'read-write', None),
            ('VTOR', '0x008', '32', 'read-write', None),
            ('SHPR[%s]', '0x00C', '8', 'read-write', '12'),
            ('STIR', '0x020', '32', 'write-only', None)])

    def test_unions(self):
        self.assertEqual(_registers(_peripheral(self.document, 'ITM')), [
            ('PORT[%s]', '0x000', '32', 'write-only', '32'),
            ('TER', '0x080', '32', 'read-write', None),
            ('MAIR0', '0x084', '32', 'read-write', None),
            ('MAIR1', '0x088', '32', 'read-write', None)])

    def test_fields(self):
        scb = _peripheral(self.document, 'SCB')
        self.assertEqual(
            _fields(scb, 'CPUID'), [('REVISION', 0, 4), ('PARTNO', 4, 12)])
        self.assertEqual(
            _fields(scb, 'CFSR'), [('IACCVIOL', 0, 1), ('DACCVIOL', 1, 1)])
        self.assertIn(
            'SCB.CFSR.MEMFAULTSR: left out, contains IACCVIOL, DACCVIOL',
            self.report)
        self.assertIn(
            'SCB.CFSR.BAD: mask 0xF is not contiguous from bit 4',
            self.report)

    def test_field_descriptions(self):
        scb = _peripheral(self.document, 'SCB')
        descriptions = {
            _svd.text(field, 'name'): _svd.text(field, 'description')
            for field in scb.iter('field')}
        # description same as name is left out
        self.assertEqual(descriptions, {
            'REVISION': None, 'PARTNO': None, 'IACCVIOL': None,
            'DACCVIOL': 'Data access violation'})

    def test_configuration(self):
        document = _cmsis.convert(
            HEADER, 'TEST', defines={'__VTOR_PRESENT': 0})
        names = [name for name, *_ in _registers(
            _peripheral(document, 'SCB'))]
        self.assertNotIn('VTOR', names)
        self.assertIsNone(_peripheral(document, 'SCB_NS'))

    def test_cpu(self):
        cpu = self.document.root.find('cpu')
        self.assertEqual(self.document.name, 'TEST')
        # core unknown to SVD schema
        self.assertEqual(_svd.text(cpu, 'name'), 'other')
        self.assertEqual(_svd.text(cpu, 'mpuPresent'), 'false')
        self.assertEqual(_svd.text(cpu, 'vtorPresent'), 'true')
        document = _cmsis.convert(HEADER, 'CM4')
        self.assertEqual(
            _svd.text(document.root.find('cpu'), 'name'), 'CM4')

    def test_license(self):
        document = _cmsis.convert(
            HEADER, 'CM4', source='core_cm4.h (ARM.CMSIS 6.4.0)')
        self.assertEqual(document.prolog, (
            b'<!--\n'
            b' Generated by cortexm-data from core_cm4.h (ARM.CMSIS 6.4.0)\n'
            b'\n'
            b' Copyright (c) 2009-2024 Arm Limited. All rights reserved.\n'
            b'\n'
            b' SPDX-License-Identifier: Apache-2.0\n'
            b'-->'))

    def test_valid_svd(self):
        document = _svd.loads(_svd.dumps(self.document))
        self.assertEqual(document.name, 'TEST')

    def test_offset_mismatch(self):
        header = HEADER.replace('Offset: 0x020 ( /W)', 'Offset: 0x024 ( /W)')
        with self.assertRaisesRegex(_cmsis.CmsisError, 'SCB.STIR'):
            _cmsis.convert(header, 'TEST')


if __name__ == '__main__':
    unittest.main()
