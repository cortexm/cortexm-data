"""Unique layouts of one peripheral in all SVD files and their differences

Layout is compared by offsets and names of registers (without prefix of
peripheral) and by names and bits of fields. Access, reset values and
enumerated values are not compared. Each layout is printed as a difference
from the nearest one with more users, or whole when nothing is near.

Usage:
    python3 -m tools.variants '(SEC_)?SPI\\d(_S|_NS)?' ../svd-stm32/svd
"""

import argparse
import collections
import glob
import os
import re

from cortexm_data import svd as _svd

# layouts with bigger distance are printed whole
_NEAR = 45


def _number(element, tag, default='0'):
    return _svd.parse_int(_svd.text(element, tag, default))


def _short_name(name, prefixes):
    for prefix in prefixes:
        if prefix and name.startswith(prefix + '_'):
            return name[len(prefix) + 1:]
    return name


def layout(peripheral):
    """Layout: frozenset of ((offset, register), frozenset of fields)

    Field is (lsb, width, name).
    """
    name = _svd.text(peripheral, 'name')
    base = re.sub(r'\d+$', '', name)
    prefixes = (
        name, _svd.text(peripheral, 'groupName'), base, base + 'x')
    registers = {}
    for register in peripheral.findall('registers/register'):
        key = (
            _number(register, 'addressOffset'),
            _short_name(_svd.text(register, 'name'), prefixes))
        registers[key] = frozenset(
            (_number(field, 'bitOffset'), _number(field, 'bitWidth', '1'),
                _svd.text(field, 'name'))
            for field in register.findall('fields/field'))
    return frozenset(registers.items())


def find_variants(pattern, svd_dir):
    """Dict {layout: [(SVD name, peripheral name)]}"""
    pattern = re.compile(pattern)
    variants = collections.defaultdict(list)
    paths = glob.glob(os.path.join(svd_dir, '**', '*.svd'), recursive=True)
    for path in sorted(paths):
        svd_name = os.path.splitext(os.path.basename(path))[0]
        peripherals = {
            _svd.text(peripheral, 'name'): peripheral
            for peripheral in _svd.load(path).peripherals()}
        for name, peripheral in peripherals.items():
            if not pattern.fullmatch(name):
                continue
            source = peripheral
            while (source.find('registers') is None
                    and source.get('derivedFrom') in peripherals):
                source = peripherals[source.get('derivedFrom')]
            variants[layout(source)].append((svd_name, name))
    return variants


def distance(first, second):
    """Number of different fields, different register counts more"""
    first, second = dict(first), dict(second)
    empty = frozenset()
    return sum(
        len(first.get(key, empty) ^ second.get(key, empty))
        + (5 if (key in first) != (key in second) else 0)
        for key in first.keys() | second.keys())


def _fields(fields):
    return ' '.join(
        f"{name}[{lsb}:{width}]" for lsb, width, name in sorted(fields))


def _print_difference(first, second):
    first, second = dict(first), dict(second)
    for key in sorted(first.keys() | second.keys()):
        old, new = first.get(key), second.get(key)
        if old == new:
            continue
        register = f"{key[0]:03x} {key[1]}"
        if old is None:
            print(f"   +REG {register}: {_fields(new)}")
        elif new is None:
            print(f"   -REG {register}: {_fields(old)}")
        else:
            print(
                f"   {register}: -({_fields(old - new)})"
                f" +({_fields(new - old)})")


def main():
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.variants',
        description="Unique layouts of one peripheral in SVD files")
    parser.add_argument('pattern', help="regular expression of names")
    parser.add_argument('svd_dir', help="directory with SVD files")
    args = parser.parse_args()
    variants = sorted(
        find_variants(args.pattern, args.svd_dir).items(),
        key=lambda item: -len(item[1]))
    print(
        f"{sum(len(users) for _, users in variants)} instances,"
        f" {len(variants)} variants")
    for index, (key, users) in enumerate(variants):
        svd_names = sorted({svd_name for svd_name, _ in users})
        names = sorted({name for _, name in users})
        print(f"\n#{index} {len(users)}x {' '.join(names)}")
        print(f"   in {' '.join(svd_names)}")
        nearest = min(
            range(index), default=None,
            key=lambda i: distance(key, variants[i][0]))
        if (nearest is None
                or distance(key, variants[nearest][0]) > _NEAR):
            for (offset, register), fields in sorted(key):
                print(f"   {offset:03x} {register}: {_fields(fields)}")
        else:
            print(f"   differs from #{nearest}:")
            _print_difference(variants[nearest][0], key)


if __name__ == '__main__':
    main()
