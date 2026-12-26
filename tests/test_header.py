import tomllib
import unittest

from io_data import reader as _reader
from tools import header as _header

HEADER = '''
#ifndef TEST_H
#define TEST_H
typedef enum
{
  SysTick_IRQn = -1, /*!< core */
  TEST1_IRQn   = 5,  /*!< TEST1 */
} IRQn_Type;
#include "core_cm7.h"

typedef struct
{
  __IO uint32_t CR;          /*!< Control, Address offset: 0x00 */
  __I  uint32_t SR;          /*!< Status */
  uint32_t RESERVED1[2];     /*!< Reserved */
  __IO uint32_t MR[2];       /*!< Modes */
} TEST_TypeDef;

typedef struct
{
  __IO uint16_t CR;
  uint16_t RESERVED0;
  __IO uint32_t DR;
} TEST_Stream_TypeDef;

typedef struct {
  TEST_Stream_TypeDef sStream[2];
}TEST_Group_TypeDef;

#define PERIPH_BASE    (0x40000000UL) /*!< Base */
#define TEST1_BASE     (PERIPH_BASE + 0x1000UL)
#define TEST1_Stream0_BASE (TEST1_BASE + 0x020UL)
#define TEST1          ((TEST_TypeDef *) TEST1_BASE)
#define TEST1_Stream0  ((TEST_Stream_TypeDef *)TEST1_Stream0_BASE)
#define TEST1_Stream1  ((TEST_Stream_TypeDef *) (TEST1_BASE + 0x28UL))

#define TEST_CR_EN_Pos       (0U)
#define TEST_CR_EN_Msk       (0x1UL << TEST_CR_EN_Pos) /*!< 0x00000001 */
#define TEST_CR_EN           TEST_CR_EN_Msk
#define TEST_CR_OCM_Pos      (4U)
#define TEST_CR_OCM_Msk      (0x1007UL << TEST_CR_OCM_Pos)
#define TEST_CR_OCM_0        (0x1UL << TEST_CR_OCM_Pos)
#define TEST_CR_DIV_Pos      (8U)
#define TEST_CR_DIV_Msk      (0x3UL << TEST_CR_DIV_Pos)
#define TEST_CR_DIV_BY2_Pos  (8U)
#define TEST_CR_DIV_BY2_Msk  (0x1UL << TEST_CR_DIV_BY2_Pos)
#define TEST_CR_DIV_BY2      TEST_CR_DIV_BY2_Msk
#define TEST_CR_DIV_BY4      (0x00000200U)
#define TEST_SR_IF_Pos       (0U)
#define TEST_SR_IF_Msk       (0x3UL << TEST_SR_IF_Pos)
#define TEST_SR_IF0_Pos      (0U)
#define TEST_SR_IF0_Msk      (0x1UL << TEST_SR_IF0_Pos)
#define TEST_SR_IF1_Pos      (1U)
#define TEST_SR_IF1_Msk      (0x1UL << TEST_SR_IF1_Pos)
#define TEST_MRx_MODE_Pos    (0U)
#define TEST_MRx_MODE_Msk    (0xFUL << TEST_MRx_MODE_Pos)
#define TEST_SxCR_EN_Pos     (0U)
#define TEST_SxCR_EN_Msk     (0x1UL << TEST_SxCR_EN_Pos)
#endif
'''

BLOCK = '''
[variants]
basic = []

[CR]
address_offset = 0x00
EN = { bits = { lsb = 0 } }
OCM = { bits = { lsb = 4, width = 3 } }
OCM_3 = { bits = { lsb = 16 } }
DIV = { bits = { lsb = 8, width = 2 }, values = { BY1 = 0, BY2 = 1, BY4 = 2 } }

[SR]
address_offset = 0x04
access = "read-only"
IF = { bits = { lsb = 0, count = 2 } }

[MRx]
address_offset = 0x10
count = 2
first = 1
MODE = { bits = { lsb = 0, width = 4 } }

[SxCR]
address_offset = 0x20
count = 2
step = 8
size = 16
EN = { bits = { lsb = 0 } }

[SxDR]
address_offset = 0x24
count = 2
step = 8
'''


class TestHeader(unittest.TestCase):
    def _compare(self, header=HEADER, block=BLOCK, base=0x40001000, irq=None):
        block = _reader.parse_block('test', tomllib.loads(block))
        chip = _reader.Chip('TEST', '', {'TEST1': _reader.Peripheral(
            'TEST1', block, base, (), irq or {'TEST1': 5},
            block.select(()))})
        return [
            (item.kind, item.where, item.text)
            for item in _header.compare(chip, _header.Header(header))]

    def _replaced(self, text, old, new):
        self.assertIn(old, text)
        return text.replace(old, new)

    def test_read(self):
        header = _header.Header(HEADER)
        self.assertEqual(header.interrupts, {5: 'TEST1'})
        self.assertEqual(
            header.instances['TEST1_Stream1'],
            ('TEST_Stream_TypeDef', 0x40001028))
        self.assertEqual(
            {hex(address): [(place.instance, place.name) for place in places]
                for address, places in header.registers.items()
                if address >= 0x40001014},
            {
                '0x40001014': [('TEST1', 'MR[1]')],
                '0x40001020': [('TEST1_Stream0', 'CR')],
                '0x40001024': [('TEST1_Stream0', 'DR')],
                '0x40001028': [('TEST1_Stream1', 'CR')],
                '0x4000102c': [('TEST1_Stream1', 'DR')],
            })

    def test_invalid_mask(self):
        """Macro which isn't a valid expression is as a missing one"""
        self.assertEqual(
            self._compare(self._replaced(
                HEADER, '(0x1UL << TEST_SR_IF1_Pos)',
                '(0x1UL << /*TEST_SR_IF1_Pos*/)')),
            self._compare(self._replaced(self._replaced(
                HEADER, '#define TEST_SR_IF1_Pos      (1U)', ''),
                '#define TEST_SR_IF1_Msk      (0x1UL << TEST_SR_IF1_Pos)',
                '')))

    def test_union_with_struct(self):
        header = _header.Header('''
typedef struct
{
  __IO uint32_t CR;
  union {
  __IO uint32_t MAIR[2];
  struct {
  __IO uint32_t MAIR0;
  __IO uint32_t MAIR1;
  };
  };
  __IO uint32_t SR;
} TEST_TypeDef;
#define TEST1 ((TEST_TypeDef *) 0x40001000UL)
''')
        self.assertEqual(
            {hex(address): [place.name for place in places]
                for address, places in header.registers.items()},
            {
                '0x40001000': ['CR'], '0x40001004': ['MAIR0'],
                '0x40001008': ['MAIR1'], '0x4000100c': ['SR'],
            })

    def test_nested_type(self):
        """Type made only from other types, as HRTIM"""
        header = _header.Header(self._replaced(
            HEADER, '#endif', '#define G ((TEST_Group_TypeDef *) 0x100)\n#endif'))
        self.assertEqual(
            [address for address, places in header.registers.items()
                if places[0].instance == 'G'], [0x100, 0x104, 0x108, 0x10C])

    def test_same(self):
        self.assertEqual(self._compare(), [])

    def test_field_bits(self):
        self.assertEqual(
            self._compare(block=self._replaced(
                BLOCK, 'MODE = { bits = { lsb = 0, width = 4 } }',
                'MODE = { bits = { lsb = 0, width = 3 } }')),
            [('bits', 'TEST1.MR1, TEST1.MR2', 'MODE (0, 4), ours (0, 3)')])

    def test_field_missing_and_extra(self):
        self.assertEqual(
            self._compare(block=self._replaced(
                BLOCK, 'OCM_3 = { bits = { lsb = 16 } }',
                'ON = { bits = { lsb = 20 } }')),
            [('extra', 'TEST1.CR', 'OCM_3 (16, 1)'),
                ('missing', 'TEST1.CR', 'ON (20, 1)')])

    def test_field_name(self):
        self.assertEqual(
            self._compare(block=self._replaced(
                BLOCK, 'OCM_3 =', 'OCMH =')),
            [('name', 'TEST1.CR', '(16, 1): OCM_3, ours OCMH')])

    def test_constant(self):
        """Constants with _Pos and also only with a number"""
        for old, new, text in (
                ('BY2 = 1', 'BY2 = 3', 'DIV.BY2 1, ours 3'),
                ('BY4 = 2', 'BY8 = 3', 'DIV.BY4 2, not in ours')):
            self.assertEqual(
                self._compare(block=self._replaced(BLOCK, old, new)),
                [('value', 'TEST1.CR', text)])

    def test_registers(self):
        self.assertEqual(
            self._compare(block=self._replaced(
                BLOCK, '[SR]\naddress_offset = 0x04',
                '[SR]\naddress_offset = 0x08'))[:2],
            [('missing', 'TEST1.SR', 'no register at 0x8'),
                ('extra', 'TEST1.SR', 'TEST_TypeDef at 0x40001004')])

    def test_register_missing_in_one_instance(self):
        """Type is shared, not all instances need to have all registers"""
        self.assertEqual(
            self._compare(block=self._replaced(
                BLOCK, '[SxDR]\naddress_offset = 0x24\ncount = 2',
                '[SxDR]\naddress_offset = 0x24\ncount = 1')), [])

    def test_access(self):
        self.assertEqual(
            self._compare(block=self._replaced(
                BLOCK, 'access = "read-only"\n', '')),
            [('access', 'TEST1.SR', 'read-only, ours read-write')])

    def test_interrupt(self):
        self.assertEqual(
            self._compare(irq={'TEST1': 6}),
            [('extra', 'irq 5', 'TEST1'), ('missing', 'irq 6', 'TEST1')])
        self.assertEqual(
            self._compare(irq={'OTHER': 5}),
            [('name', 'irq 5', 'TEST1, ours OTHER')])

    def test_interrupt_letter_case(self):
        self.assertEqual(
            self._compare(header=self._replaced(
                HEADER, 'TEST1_IRQn', 'Test1_IRQn')), [])

    def test_incomplete_chip(self):
        """What it doesn't have at all isn't a difference"""
        header = _header.Header(self._replaced(
            HEADER, '#endif',
            '#define TEST2 ((TEST_TypeDef *) 0x50000000UL)\n'
            '#define OTHER_CR_ON_Pos 1U\n'
            '#define OTHER_CR_ON_Msk (0x1UL << OTHER_CR_ON_Pos)\n'
            '#endif'))
        block = _reader.parse_block('test', tomllib.loads(BLOCK))
        for incomplete in (False, True):
            chip = _reader.Chip('TEST', '', {'TEST1': _reader.Peripheral(
                'TEST1', block, 0x40001000, (), {}, block.select(()))},
                incomplete=incomplete)
            self.assertEqual(
                [item.kind for item in _header.compare(chip, header)],
                [] if incomplete else ['unused', 'extra'])

    def test_wrong_mask_and_unused_macro(self):
        self.assertEqual(
            self._compare(header=self._replaced(
                HEADER, '#endif',
                '#define TEST_CR_ON_Pos 21U\n'
                '#define TEST_CR_ON_Msk (0x2UL << TEST_CR_ON_Pos)\n'
                '#define OTHER_CR_ON_Pos 1U\n'
                '#define OTHER_CR_ON_Msk (0x1UL << OTHER_CR_ON_Pos)\n'
                '#endif')),
            [('unused', 'OTHER_CR_ON', '(1, 2)'),
                ('mask', 'TEST1.CR', 'TEST_CR_ON: 0x400000 at bit 21')])


class TestNotes(unittest.TestCase):
    """Differences described by `original` with `header`"""

    def _unknown(
            self, note, header=HEADER, block=BLOCK, chip_note=None, irq=None,
            name='test1xx'):
        """Kinds of differences without a note, note is TOML of the block"""
        block = _reader.parse_block('test', tomllib.loads(
            f'[[original]]\nheader = ["test1*"]\n{note}\n{block}'))
        chip = _reader.Chip('TEST', '', {'TEST1': _reader.Peripheral(
            'TEST1', block, 0x40001000, (), irq or {'TEST1': 5},
            block.select(()))}, original=(chip_note or {},))
        return [
            item.kind for item in _header.compare(chip, _header.Header(header))
            if not _header.is_intended(chip, name, item)]

    def test_name(self):
        block = BLOCK.replace('OCM_3 =', 'OCMH =')
        for rule in (
                '"CR.OCMH" = "OCM_3"', '"C?.OCM*" = ["X", "OCM_3"]',
                '"*.O*H" = "O*_3"', '"CR.OC[A-M]?" = "OCM_3"'):
            self.assertEqual(
                self._unknown(f'name = {{ {rule} }}', block=block), [], rule)
        for rule in (
                '"CR.OCMH" = "OCM_4"', '"SR.OCMH" = "OCM_3"',
                '"OCMH" = "OCM_3"'):
            self.assertEqual(
                self._unknown(f'name = {{ {rule} }}', block=block), ['name'],
                rule)

    def test_name_of_other_header(self):
        self.assertEqual(
            self._unknown(
                'name = { "CR.OCMH" = "OCM_3" }', name='test2xx',
                block=BLOCK.replace('OCM_3 =', 'OCMH =')), ['name'])

    def test_name_of_register(self):
        """Array in the header is also without the index"""
        block = BLOCK.replace('[MRx]', '[WAITx]')
        for new_name, count in (('MR', 0), ('MR1', 1)):
            self.assertEqual(
                self._unknown(
                    f'name = {{ "WAIT?" = "{new_name}" }}', block=block
                ).count('name'), count)

    def test_bits(self):
        block = BLOCK.replace(
            'MODE = { bits = { lsb = 0, width = 4 } }',
            'MODE = { bits = { lsb = 1, width = 3 } }')
        for bits, unknown in (
                ('lsb = 0, width = 4', []), ('width = 4', ['bits']),
                ('lsb = 0', ['bits'])):
            self.assertEqual(
                self._unknown(
                    f'bits = {{ "MR?.MODE" = {{ {bits} }} }}', block=block),
                unknown)

    def test_missing_and_extra(self):
        block = BLOCK.replace(
            'OCM_3 = { bits = { lsb = 16 } }', 'ON = { bits = { lsb = 20 } }')
        self.assertEqual(
            self._unknown('missing = ["CR.ON"]', block=block), ['extra'])
        self.assertEqual(
            self._unknown('extra = ["CR.OCM_*"]', block=block), ['missing'])

    def test_constant(self):
        """Only a constant which we don't have can have a note"""
        for new, note, unknown in (
                ('BY8 = 3', 'CR.DIV.BY4', []),
                ('BY8 = 3', 'C?.D*.BY?', []),
                ('BY8 = 3', 'CR.DIV', ['value']),
                ('BY4 = 3', 'CR.DIV.BY4', ['value'])):
            self.assertEqual(
                self._unknown(
                    f'extra = ["{note}"]',
                    block=BLOCK.replace('BY4 = 2', new)), unknown, note)

    def test_missing_register(self):
        """All registers of an array must be described"""
        block = BLOCK.replace(
            '[SR]', '[Dx]\naddress_offset = 0x40\ncount = 2\n[SR]')
        self.assertEqual(self._unknown('missing = ["D?"]', block=block), [])
        self.assertEqual(
            self._unknown('missing = ["D1"]', block=block), ['missing'])

    def test_extra_register(self):
        """Item of an array in the header has its index in the name"""
        block = BLOCK.partition('[MRx]')[0]
        self.assertEqual(
            self._unknown(
                'extra = ["MR1", "CR", "DR"]', block=block,
                chip_note={'header': ['test1xx'], 'unused': ['*']}),
            ['extra'])

    def test_mask(self):
        header = HEADER.replace(
            '#endif', '#define TEST_CR_ON_Pos 21U\n'
            '#define TEST_CR_ON_Msk (0x2UL << TEST_CR_ON_Pos)\n#endif')
        self.assertEqual(self._unknown('mask = ["CR.ON"]', header=header), [])
        self.assertEqual(
            self._unknown('extra = ["CR.ON"]', header=header), ['mask'])

    def test_chip(self):
        """Interrupts and unused macros are at the chip"""
        header = HEADER.replace(
            '#endif', '#define OTHER_xCR_ON_Pos 1U\n'
            '#define OTHER_xCR_ON_Msk (0x1UL << OTHER_xCR_ON_Pos)\n#endif')
        irq = {'TST5': 5, 'NEW': 7}
        self.assertEqual(
            self._unknown('', header=header, irq=irq),
            ['unused', 'name', 'missing'])
        self.assertEqual(
            self._unknown('', header=header, irq=irq, chip_note={
                'header': ['test1xx'], 'unused': ['OTHER_XCR_*'],
                'name': {'irq.TST?': 'TEST1'}, 'missing': ['irq.NEW']}), [])


if __name__ == '__main__':
    unittest.main()
