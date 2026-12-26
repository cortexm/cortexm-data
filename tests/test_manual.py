import tomllib
import unittest

from io_data import reader as _reader
from tools import manual as _manual

TEXT = '''
9.1.1 Contents of chapter (TEST_CR) . . . . . . . . . . . . . . 12
9.1.1     TEST control register (TEST_CR)
          Address offset: 0x04
          Reset value: 0x0000 00X5
          Bits 31:9 Reserved, must be kept at reset value.
          Bit 8 ON: Enable
             0: disabled
             1: enabled
          Bits 1:0 MODE[1:0]: Mode

9.1.2     TEST trigger register
          (TEST_TR)
          Address Offset: 0x08
          Reset Value: 0x0000 0000
          Bits 5:4 TRx: Trigger
          Bits 2:0 TRx: Trigger

9.1.3     TEST stream x register (TEST_SxCR)
          Address offset: 0x010 + 0x08 * x, (x = 0 to 2)
          Reset value: 0x0000 0000
          Bits 15:8 OF[7:0]: Overrun
          Bits 6, 0 IF[3:2]: Stream x flag (x = 3 to 2)

9.2.1     TEST offset y register (TEST_OFRy)
          Address offset: 0x40 + 0x04 * (y-1), (y = 1 to 2)
          Reset value: 0x0000 0000
          Bits 31:16 DATA[31:16]: High part
          Bits 15:0 DATA[15:0]: Low part

9.2.2     TEST mode register (TEST_MR)
          Address offset: 0x50
          Reset value: 0x0000
          Bits 16, 6:4 OCM[3:0]: Mode
'''

BLOCK = '''
[variants]
basic = []

[CR]
address_offset = 0x04
reset_value = 0x05
reset_mask = 0xFFFFFF0F
ON = { bits = { lsb = 8 } }
MODE = { bits = { lsb = 0, width = 2 } }

[TR]
address_offset = 0x08
TR = { bits = { lsb = 0, count = 6, skip = [3] } }

[SxCR]
address_offset = 0x10
count = 3
step = 8
OF = { bits = { lsb = 8, count = 8 } }
IF = { bits = { lsb = [0, 6], first = 2 } }

[OFRx]
address_offset = 0x40
count = 2
first = 1
DATA = { bits = { lsb = 0, width = 32 } }

[MR]
address_offset = 0x50
OCM = { bits = { lsb = 4, width = 3 } }
OCM_3 = { bits = { lsb = 16 } }
'''


class TestManual(unittest.TestCase):
    def _compare(self, text=TEXT, block=BLOCK):
        registers = _manual.read(text.splitlines(), 'TEST')
        ours = _reader.parse_block('test', tomllib.loads(block)).select(())
        self.assertEqual(
            [item['name'] for item in registers],
            [item.name.upper() for item in ours])
        return [
            difference for item, our in zip(registers, ours)
            for difference in _manual.compare(item, our)]

    def test_read(self):
        register = _manual.read(TEXT.splitlines(), 'TEST')[0]
        self.assertEqual(
            (register['section'], register['offset'], register['reset']),
            ('9.1.1', 4, '0x000000X5'))
        field = register['fields'][0]
        self.assertEqual(
            (field['name'], field['lsb'], field['width'], field['values']),
            ('ON', 8, 1, [('0', 'disabled'), ('1', 'enabled')]))

    def test_read_section_with_one_space(self):
        text = TEXT.replace('9.2.2     TEST', '9.2.12 TEST')
        self.assertNotEqual(text, TEXT)
        self.assertEqual(
            [item['section'] for item in _manual.read(
                text.splitlines(), 'TEST')],
            ['9.1.1', '9.1.2', '9.1.3', '9.2.1', '9.2.12'])

    def test_read_offset_for_read(self):
        text = '9.1.1      TEST data register (TEST_DR)\n%s: 0x01C\n'
        for offset in (
                'Address offset', 'Address offset for read',
                'Address offset for pop'):
            register, = _manual.read(
                (text % offset).splitlines(), 'TEST')
            self.assertEqual(register['offset'], 0x1C)

    def test_read_instances_in_name(self):
        """Numbers of instances can be in the parentheses or behind them"""
        for title in (
                '(TESTx_DR, x=1..4)', '(TESTx_DR, x=12 or 34)',
                '(TESTx_DR)(x = 1 to 4)'):
            with self.subTest(title):
                register, = _manual.read((
                    f'9.1.1      TEST data register {title}\n'
                    'Address offset: 0x01C\n').splitlines(), 'TESTx')
                self.assertEqual(
                    (register['name'], register['offset']), ('DR', 0x1C))

    def test_read_more_registers_in_section(self):
        """Registers without own section, divided only by headings"""
        text = (
            '9.1.1      TEST registers\n\n\n\n\n'
            '     Control register (TEST_CR)\n\n'
            '     Address offset: 0x00\n'
            '     Bit 0 EN: Enable, see Status register\n'
            '     (TEST_SR)\n'
            '     Bit 1 ON: On\n'
            '     Status register\n'
            '     (TEST_SR)\n'
            '     Address offset: 0x04\n'
            '     Bit 0 BUSY: Busy\n')
        self.assertEqual(
            [(register['name'], register['section'], register['offset'],
                [field['name'] for field in register['fields']])
                for register in _manual.read(text.splitlines(), 'TEST')],
            [('CR', '9.1.1', 0, ['EN', 'ON']),
                ('SR', '9.1.1', 4, ['BUSY'])])

    def test_read_access(self):
        """Types are in the table before the first field, below their bits"""
        text = (
            '9.1.1      TEST status register (TEST_SR)\n'
            '     Address offset: 0x00\n'
            '  31    30    29    28    27    26    25    24\n'
            ' Res.  Res.  EN    MODE[2:0]     Res.  OVR\n'
            '             rs          rw               rc1\n'
            '   7     6     5     4     3     2     1     0\n'
            ' Res.  Res.  FLAG  Res.  Res.  Res.  BUSY  A\n'
            '             rc_                      r   rc_w0\n'
            '              w1\n'
            '     Bits 31:30 Reserved\n'
            '     Bit 29 EN: Enable\n'
            '   7     6     5     4     3     2     1     0\n'
            '   t\n')
        register, = _manual.read(text.splitlines(), 'TEST')
        self.assertEqual(register['access'], {
            29: 'rs', 27: 'rw', 24: 'rc1', 5: 'w1', 1: 'r', 0: 'rc_w0'})

    def test_write_action(self):
        text = (
            '9.1.1      TEST status register (TEST_SR)\n'
            '     Address offset: 0x00\n'
            '     Reset value: 0x0000 0000\n'
            '   7     6     5     4     3     2     1     0\n'
            '   w    rw    rc_w1 rs    rc_w1 rc_w1 rw    rc_w0\n'
            '     Bit 7 W: Write-only\n'
            '     Bit 6 X: No action\n'
            '     Bits 5:0 Fx: Flags\n')
        block = (
            '[variants]\nbasic = []\n[SR]\naddress_offset = 0\n'
            'W = { bits = { lsb = 7 }, access = "write-only" }\n'
            'X = { bits = { lsb = 6 } }\n'
            'F5 = { bits = { lsb = 5 }, write_action = "oneToClear" }\n'
            'F4 = { bits = { lsb = 4 },'
            ' original = [{ ref = "X", write_action = "oneToSet" }] }\n'
            'F3 = { bits = { lsb = 3 } }\n'
            'F2 = { bits = { lsb = 2 }, access = "read-only" }\n'
            # the table has only rw, but the text can say something else
            'F1 = { bits = { lsb = 1 }, write_action = "oneToClear" }\n'
            'F0 = { bits = { lsb = 0 }, write_action = "oneToClear" }\n')
        self.assertEqual(self._compare(text, block), [
            'F3: rc_w1, ours read-write', 'F2: rc_w1, ours read-only',
            'F0: rc_w0, ours oneToClear'])

    def test_described_write_actions(self):
        registers = _reader.parse_block('test', tomllib.loads(
            '[variants]\nbasic = []\n'
            '[A]\naddress_offset = 0\ndescription = "Cleared by writing 1"\n'
            'X = { bits = { lsb = 0 } }\n'
            '[B]\naddress_offset = 4\ndescription = "Cleared by writing 1"\n'
            'write_action = "oneToClear"\nX = { bits = { lsb = 0 } }\n'
            '[C]\naddress_offset = 8\n'
            'X = { bits = { lsb = 0 }, description = "Writing 0 clears" }\n'
            'Y = { bits = { lsb = 1 }, description = "clear by writing 0" }\n'
            'Z = { bits = { lsb = 2 }, access = "write-only",'
            ' description = "clear by writing 1" }\n')).select(())
        self.assertEqual(
            _manual.described_write_actions(registers), ['A', 'C.X', 'C.Y'])

    def test_equal(self):
        self.assertEqual(self._compare(), [])

    def test_reset_value(self):
        self.assertEqual(
            self._compare(TEXT.replace('00X5', '00X4')),
            ['reset value 0x000000X4, ours 0x5'])
        # undefined digit must be also in our mask
        self.assertEqual(
            self._compare(block=BLOCK.replace('0xFFFFFF0F', '0xFFFFFFFF')),
            ['reset value 0x000000X5, ours has mask 0xffffffff'])

    def test_field(self):
        self.assertEqual(
            self._compare(TEXT.replace('Bit 8 ON', 'Bit 9 ON')),
            ['bits (8, 1): None, ours ON', 'bits (9, 1): ON, ours None'])

    def test_array(self):
        # TR3 is only in our data
        result = self._compare(block=BLOCK.replace('3]', '4]'))
        self.assertIn('bits (3, 1): None, ours TR3', result)

    def test_register_array(self):
        self.assertEqual(
            self._compare(block=BLOCK.replace('step = 8', 'step = 12')),
            ['array ((0, 16), (1, 24), (2, 32)),'
             ' ours ((0, 16), (1, 28), (2, 40))'])

    def test_register_array_from_one(self):
        register = _manual.read(TEXT.splitlines(), 'TEST')[3]
        self.assertEqual(register['name'], 'OFRX')
        self.assertEqual(register['positions'], ((1, 0x40), (2, 0x44)))

    def test_field_in_two_parts(self):
        self.assertEqual(
            self._compare(block=BLOCK.replace('lsb = 16 ', 'lsb = 17 ')),
            ['bits (16, 1): OCM_3, ours None',
             'bits (17, 1): None, ours OCM_3'])

    def test_find(self):
        ours = _reader.parse_block('test', tomllib.loads(
            '[variants]\nbasic = []\n'
            '[MR_INPUT]\naddress_offset = 0x50\n'
            '[MR_OUTPUT]\naddress_offset = 0x50\nalternative = "MR_INPUT"\n'
            '[MR_LOW]\naddress_offset = 0x54\n')).select(())
        register = _manual.read(TEXT.splitlines(), 'TEST')[4]
        self.assertEqual(
            _manual._find(register, {item.name: item for item in ours}),
            ['MR_INPUT', 'MR_OUTPUT'])

    def test_letters(self):
        """Array of timers A and B, offset is relative and names have x"""
        text = (
            '37.5.1  Timerx counter (TEST_CNTxR)\n'
            'Address offset: 0x10 (relative to timer x base address)\n'
            'Reset value: 0x0000 0000\n'
            'Bits 15:0 CNTx[15:0]: Counter\n'
            '37.5.2  Timerx second counter (TEST_SECxR)\n'
            'Address offset: 0x14\n'
            'Reset value: 0x0000 0000\n'
            'Bits 31:0 Refer to TEST_CNTxR bits description\n')
        block = (
            '[variants]\nbasic = []\n'
            '[CNTxR]\naddress_offset = 0x90\ncount = 2\nstep = 0x80\n'
            'first = "A"\nCNT = { bits = { lsb = 0, width = 16 } }\n'
            '[SECxR]\naddress_offset = 0x94\ncount = 2\nstep = 0x80\n'
            'first = "A"\nSEC = { bits = { lsb = 0, width = 16 } }\n')
        self.assertEqual(self._compare(text, block), [])
        self.assertEqual(
            self._compare(text.replace('0x10', '0x18'), block),
            ['address offset 24'])
        self.assertEqual(
            self._compare(text.replace('CNTx[', 'COUNTx['), block),
            ['bits (0, 16): COUNTX, ours CNT'])

    def test_not_found(self):
        registers = _reader.parse_block('test', tomllib.loads(
            '[variants]\nbasic = []\n[CR]\naddress_offset = 0\n'
            '[xSR]\naddress_offset = 4\ncount = 2\nfirst = "A"\n'
        )).select(())
        self.assertEqual(_manual._not_found(registers, set()), ['CR', 'XSR'])
        self.assertEqual(_manual._not_found(registers, {'CR', 'XSR'}), [])
        self.assertEqual(
            _manual._not_found(registers, {'CR', 'ASR'}), ['BSR'])
        self.assertEqual(
            _manual._not_found(registers, {'CR', 'ASR', 'BSR'}), [])

    def test_bit_list(self):
        self.assertEqual(
            self._compare(block=BLOCK.replace('[0, 6]', '[0, 7]')),
            ['bits (6, 1): IF3, ours None', 'bits (7, 1): None, ours IF3'])

    def test_array_without_x(self):
        # manual has more of them than our data
        result = self._compare(block=BLOCK.replace('count = 8', 'count = 7'))
        self.assertIn('bits (8, 8): OF, ours None', result)
