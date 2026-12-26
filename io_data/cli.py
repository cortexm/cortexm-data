"""Command line: io-data"""

import argparse
import sys

from io_data import export as _export
from io_data import reader as _reader
from io_data import svd as _svd


def _print_chip(chip):
    """Expanded chip table"""
    print(f"{chip.name}: {chip.description}")
    variants = chip.variants()
    if chip.core:
        core = chip.core
        variants |= core.variants()
        print(
            f"core {core.name} {core.revision} [{' '.join(core.features)}],"
            f" {core.interrupts} interrupts, {core.priority_bits} bits of"
            " priority")
    else:
        print("core is not described yet")
    for peripheral in sorted(
            chip.all_peripherals.values(), key=lambda item: item.base):
        name = peripheral.block.name
        irq = ' '.join(
            f'{key}={number}' for key, number in peripheral.irq.items())
        print(
            f"  {peripheral.base:08x} {peripheral.name:<12}"
            f" {name}_{variants[name]}"
            f" [{' '.join(peripheral.features)}] {irq}".rstrip())
    if chip.incomplete:
        print(
            "not described yet, or not in the chip:",
            ' '.join(chip.unknown_peripherals()) or '-')


def _chip(data, name):
    """Chip by its name in any letter case (STM32F303xC)"""
    names = {item.upper(): item for item in data.chip_names()}
    return data.chip(names.get(name.upper(), name))


def main(arguments=None):
    """Entry point of the command"""
    parser = argparse.ArgumentParser(
        prog='io-data', description="Data for ARM Cortex-M MCUs")
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('list', help="list of chips")
    command = commands.add_parser(
        'chip', help="chip table with all includes expanded")
    command.add_argument('chip')
    command = commands.add_parser('svd', help="export SVD file")
    command.add_argument('chip')
    command.add_argument('-o', '--output', help="default: standard output")
    args = parser.parse_args(arguments)
    data = _reader.Data()
    try:
        if args.command == 'list':
            print('\n'.join(data.chip_names()))
        elif args.command == 'chip':
            _print_chip(_chip(data, args.chip))
        else:
            document = _export.export(_chip(data, args.chip))
            if args.output:
                _svd.save(document, args.output)
            else:
                sys.stdout.write(_svd.dumps(document).decode())
    except _reader.DataError as err:
        sys.exit(f"error: {err}")
