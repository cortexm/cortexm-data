"""Helpers for reading of tables, shared by all parts of the reader"""

import dataclasses
import re

NAME = re.compile(r'[A-Z][A-Z0-9_]*')
# array, 'x' is the place of number: SxCR, or of letter: xCR1
ARRAY_NAME = re.compile(r'[A-Z][A-Z0-9_]*(x[A-Z0-9_]*)?|x[A-Z0-9_]+')

# attributes allowed everywhere
COMMON = {'original', 'ref', 'unverified'}


class DataError(Exception):
    """Error in data"""


@dataclasses.dataclass(frozen=True)
class Setting:
    """Value of a field which is needed for a DMA route, a voltage scale, ...

    Register and field are names of single ones, without x of arrays.
    """
    peripheral: str
    register: str
    field: str
    address: int
    lsb: int
    width: int
    value: int


def split(table, allowed, where, name=NAME):
    """Split table to (attributes, named items) and check the keys"""
    if not isinstance(table, dict):
        raise DataError(f"{where}: table expected")
    attributes, items = {}, {}
    for key, value in table.items():
        if name.fullmatch(key):
            items[key] = value
        elif key in allowed:
            attributes[key] = value
        else:
            raise DataError(
                f"{where}: '{key}' is not a known attribute"
                " nor a name in upper case")
    return attributes, items


def no_items(items, where):
    """Error when a table has names, but it can have only attributes"""
    if items:
        raise DataError(f"{where}: unexpected {', '.join(items)}")


def integer(attributes, key, where, default=None):
    """Attribute which is a number, 0 or higher"""
    value = attributes.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise DataError(f"{where}: '{key}' must be a number")
    return value


def boolean(attributes, key, where):
    """Attribute which is true or false (default)"""
    value = attributes.get(key, False)
    if not isinstance(value, bool):
        raise DataError(f"{where}: '{key}' must be true or false")
    return value


def text(attributes, key, where):
    """Attribute which is a text, default is an empty one"""
    value = attributes.get(key, '')
    if not isinstance(value, str):
        raise DataError(f"{where}: '{key}' must be a text")
    return value


def choice(attributes, key, choices, where, default=None):
    """Attribute with one of given values"""
    value = attributes.get(key, default)
    if value is not None and value not in choices:
        raise DataError(f"{where}: unknown {key} '{value}'")
    return value


def name_list(attributes, key, where):
    """Tuple of names in upper case, attribute can be also only one name"""
    names = attributes.get(key, [])
    if isinstance(names, str):
        names = [names]
    if not isinstance(names, list) or not all(
            isinstance(name, str) and NAME.fullmatch(name)
            for name in names):
        raise DataError(f"{where}: wrong name in '{key}'")
    return tuple(names)
