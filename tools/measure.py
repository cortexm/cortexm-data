"""Measure reset values on a real MCU and compare them with our data

MCU is reset and halted on the reset vector, so firmware doesn't change
anything, then registers of peripherals are read. Clock of each peripheral is
enabled by the bits which are linked to it in our data (RCC), or by --set
when the chip doesn't have them yet. At the end MCU is reset again and runs.
Flash is not changed, but running firmware is interrupted.

Write-only registers and registers which reading changes are not read. These
differences are printed but not counted as an error:
- bits out of reset_mask and read-only bits, they can depend on pins
- register marked as unverified, or one of alternatives at the same address
- value which is noted in `original` for this MCU and its revision

Peripherals of the core can be selected, too. For debug components also
DEMCR.TRCENA is set. The connected debugger changes DHCSR and DEMCR.

Only the core can be measured on a MCU without a chip table, the name of the
core is then used instead of the chip:
    python3 -m tools.measure cm0 '.*'

Reset doesn't change the backup domain and registers which are written only
once after power on.

Needs pyswd (branch v2-port) in the used Python environment:
    python3 -m tools.measure STM32H743 'SPI.*'
    python3 -m tools.measure STM32L476 'GPIO.*' --set 0x4002104C=0xFF
"""

import argparse
import re
import sys

from io_data import reader as _reader

# peripherals of the core which are enabled by TRCENA, not by RCC
_TRACE = ('DWT', 'ITM', 'TPIU', 'ETM')
_CPUID = 0xE000ED00
_CPUID_PARTNO = 0xFFF0
_DEMCR = 0xE000EDFC
_DEMCR_TRCENA = 1 << 24


def _write(text):
    address, _, value = text.partition('=')
    return int(address, 0), int(value, 0)


def _readable(register):
    return (
        register.access != 'write-only' and register.read_action is None
        and all(field.read_action is None for field in register.fields))


def read(memory, peripheral):
    """List of tuples (register, value) of one peripheral"""
    getters = {
        8: memory.get_mem8, 16: memory.get_mem16, 32: memory.get_mem32}
    return [
        (register, getters[register.size](
            peripheral.base + register.address_offset))
        for array in peripheral.registers if _readable(array)
        for register in array.elements()]


def _defined(register):
    """Mask of bits with a defined reset value"""
    if register.access == 'read-only':
        return 0
    mask = register.reset_mask
    for field in register.fields:
        if field.access != 'read-only':
            continue
        for _, lsb in field.expand():
            mask &= ~(((1 << field.width) - 1) << lsb)
    return mask


def _expected(register, value, mcu):
    """True if data say that this MCU has another reset value"""
    return any(
        note.get('measured') == mcu and 'reset_value' in note
        and not (value ^ note['reset_value']) & _defined(register)
        for note in register.original)


def compare(values, mcu=None):
    """Tuples (register, value, difference, is error) of measured values

    MCU and its revision is the same text as in `measured` in data.
    """
    # only one of registers at the same address is valid, but which one?
    alternatives = {
        register.alternative for register, _ in values
        if register.alternative}
    alternatives |= {
        register.name for register, _ in values if register.alternative}
    result = []
    for register, value in values:
        difference = value ^ register.reset_value
        error = bool(
            difference & _defined(register) and not register.unverified
            and register.name not in alternatives
            and not _expected(register, value, mcu))
        result.append((register, value, difference, error))
    return result


def _print(peripheral, values, mcu):
    """Print measured values, return number of differences"""
    errors = 0
    for register, value, difference, error in compare(values, mcu):
        note = ''
        if error:
            note = f'DIFFERENT, data: {register.reset_value:#010x}'
        elif difference:
            note = f'not an error, data: {register.reset_value:#010x}'
        errors += error
        print(f"  {peripheral.name}.{register.name:<10} {value:#010x} {note}")
    return errors


def _set(memory, address, value):
    old = memory.get_mem32(address)
    memory.set_mem32(address, value)
    print(
        f"  {address:#010x}: {old:#010x} -> {memory.get_mem32(address):#010x}")


def check_core(core, cpuid):
    """Error message when the CPUID is from another core, or None"""
    register, = (
        register for register in core.peripherals['SCB'].registers
        if register.name == 'CPUID')
    if (cpuid ^ register.reset_value) & _CPUID_PARTNO:
        return f"connected MCU has CPUID {cpuid:#010x}, it isn't {core.name}"
    return None


def main():
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.measure',
        description="Measure reset values on a real MCU (it will be reset)")
    parser.add_argument('chip', help="chip, or a core")
    parser.add_argument('peripherals', help="regular expression of names")
    parser.add_argument(
        '--set', type=_write, action='append', default=[],
        metavar='ADDRESS=VALUE', help="32 bit write after reset (clocks)")
    parser.add_argument('--serial', default='', help="serial number of ST-Link")
    parser.add_argument(
        '--under-reset', action='store_true',
        help="connect and reset by NRST pin, when firmware is sleeping")
    args = parser.parse_args()
    # only this tool needs a debugger
    import swd  # pylint: disable=import-outside-toplevel
    data = _reader.Data()
    is_core = args.chip in data.core_names()
    if is_core:
        chip = data.core(args.chip)
        peripherals = chip.peripherals
    else:
        chip = data.chip(args.chip)
        peripherals = chip.all_peripherals
    peripherals = [
        peripheral for name, peripheral in peripherals.items()
        if re.fullmatch(args.peripherals, name)]
    if not peripherals:
        sys.exit("no peripheral is selected")
    memory = swd.Swd(
        serial_no=args.serial, connect_under_reset=args.under_reset)
    cortexm = swd.CortexM(memory)
    if args.under_reset:
        cortexm.hw_reset_halt()
    mcu = cortexm.detect_mcu()
    if is_core:
        error = check_core(chip, memory.get_mem32(_CPUID))
        if error:
            sys.exit(error)
    elif not any(name.startswith(chip.name) for name in mcu.names):
        sys.exit(f"connected MCU is {mcu.name}, not {chip.name}")
    print(f"{mcu.name}, revision {mcu.revision:#x}")
    errors = 0
    try:
        cortexm.reset_halt()
        # before clocks are enabled, they are also registers
        values = {
            name: read(memory, peripheral)
            for name, peripheral in chip.peripherals.items()
            if name in ('RCC', 'PWR') and peripheral in peripherals}
        for address, value in args.set:
            _set(memory, address, value)
        for peripheral in peripherals:
            linked = {} if is_core else chip.linked(peripheral.name)
            for address, mask in linked.items():
                _set(memory, address, memory.get_mem32(address) | mask)
        if any(peripheral.name in _TRACE for peripheral in peripherals):
            _set(memory, _DEMCR, memory.get_mem32(_DEMCR) | _DEMCR_TRCENA)
        for peripheral in peripherals:
            if peripheral.name not in values:
                values[peripheral.name] = read(memory, peripheral)
            errors += _print(
                peripheral, values[peripheral.name],
                f"DEV_ID {mcu.dev_id:#x}, REV_ID {mcu.revision:#x}")
    finally:
        cortexm.reset()
        cortexm.nodebug()
    print(f"{errors} different reset values")
    sys.exit(1 if errors else 0)


if __name__ == '__main__':
    main()
