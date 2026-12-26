"""Loading and writing of SVD files

SVD is kept as ElementTree, so unknown elements and attributes stay
unchanged. Comments (license headers) and namespace prefix of schema
instance (xs or xsi) are kept, new child elements are inserted in order
given by SVD schema.
"""

import re
import xml.etree.ElementTree as ET

XSI = 'http://www.w3.org/2001/XMLSchema-instance'

_DIM = ('dim', 'dimIncrement', 'dimIndex', 'dimName', 'dimArrayIndex')

# order of child elements by SVD schema 1.3
ORDER = {
    'peripheral': _DIM + (
        'name', 'version', 'description', 'alternatePeripheral',
        'groupName', 'prependToName', 'appendToName', 'headerStructName',
        'disableCondition', 'baseAddress', 'size', 'access', 'protection',
        'resetValue', 'resetMask', 'addressBlock', 'interrupt', 'registers'),
    'cluster': _DIM + (
        'name', 'description', 'alternateCluster', 'headerStructName',
        'addressOffset', 'size', 'access', 'protection', 'resetValue',
        'resetMask', 'register', 'cluster'),
    'register': _DIM + (
        'name', 'displayName', 'description', 'alternateGroup',
        'alternateRegister', 'addressOffset', 'size', 'access',
        'protection', 'resetValue', 'resetMask', 'dataType',
        'modifiedWriteValues', 'writeConstraint', 'readAction', 'fields'),
    'field': _DIM + (
        'name', 'description', 'bitOffset', 'bitWidth', 'lsb', 'msb',
        'bitRange', 'access', 'modifiedWriteValues', 'writeConstraint',
        'readAction', 'enumeratedValues'),
    'enumeratedValues': ('name', 'headerEnumName', 'usage', 'enumeratedValue'),
    'enumeratedValue': ('name', 'description', 'value', 'isDefault'),
}

_XSI_PREFIX = re.compile(
    rb'xmlns:(\w+)\s*=\s*["\']' + re.escape(XSI.encode()) + rb'["\']')
_ROOT = re.compile(rb'<device[\s>]')
_XML_DECLARATION = re.compile(rb'<\?xml.*?\?>', re.S)
_COMMENT = re.compile(rb'<!--.*?-->', re.S)


class SvdError(Exception):
    """Error in SVD file"""


class Document:
    """SVD file

    Attributes:
        root: <device> element
        xsi_prefix: namespace prefix of schema instance in original file
        prolog: comments before root element (license header), bytes
    """

    def __init__(self, root, xsi_prefix='xs', prolog=b''):
        self.root = root
        self.xsi_prefix = xsi_prefix
        self.prolog = prolog

    @property
    def name(self):
        """Device name"""
        return text(self.root, 'name')

    def peripherals(self):
        """List of <peripheral> elements"""
        peripherals = self.root.find('peripherals')
        if peripherals is None:
            return []
        return peripherals.findall('peripheral')


def _prolog(data):
    """Comments before root element (ElementTree keeps only root)"""
    match = _ROOT.search(data)
    if match is None:
        return b''
    prolog = _XML_DECLARATION.sub(b'', data[:match.start()], count=1)
    comments = _COMMENT.findall(prolog)
    return b'\n'.join(comments).replace(b'\r\n', b'\n')


def loads(data):
    """Parse SVD from bytes"""
    match = _XSI_PREFIX.search(data[:4096])
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    try:
        root = ET.fromstring(data, parser=parser)
    except ET.ParseError as err:
        raise SvdError(f"XML: {err}") from err
    if root.tag != 'device':
        raise SvdError(f"root element is <{root.tag}>, not <device>")
    return Document(
        root, match.group(1).decode() if match else 'xs', _prolog(data))


def load(path):
    """Parse SVD file"""
    with open(path, 'rb') as svd_file:
        return loads(svd_file.read())


def dumps(document):
    """Serialize SVD to bytes (UTF-8, indented by 2 spaces)"""
    ET.register_namespace(document.xsi_prefix, XSI)
    ET.indent(document.root, '  ')
    data = b'<?xml version="1.0" encoding="utf-8"?>\n'
    if document.prolog:
        data += document.prolog + b'\n'
    return data + ET.tostring(
        document.root, encoding='utf-8', xml_declaration=False) + b'\n'


def save(document, path):
    """Write SVD file"""
    with open(path, 'wb') as svd_file:
        svd_file.write(dumps(document))


def text(element, tag, default=None):
    """Text of child element with whitespace normalized"""
    child = element.find(tag)
    if child is None or child.text is None:
        return default
    return ' '.join(child.text.split())


def set_text(element, tag, value):
    """Set text of child element, create it in schema order"""
    child = element.find(tag)
    if child is None:
        child = ET.Element(tag)
        insert(element, child)
    child.text = value
    return child


def remove(element, *tags):
    """Remove all child elements with given tags"""
    for tag in tags:
        for child in element.findall(tag):
            element.remove(child)


def insert(element, child):
    """Insert child element in schema order (after all preceding tags)"""
    order = ORDER.get(element.tag)
    if order is None or child.tag not in order:
        element.append(child)
        return
    rank = order.index(child.tag)
    position = 0
    for index, sibling in enumerate(element):
        if sibling.tag in order and order.index(sibling.tag) <= rank:
            position = index + 1
    element.insert(position, child)


def parse_int(value):
    """Integer from SVD number: decimal (also '072'), 0x hex, # binary"""
    if isinstance(value, int):
        return value
    value = value.strip().lower()
    if value.startswith('0x'):
        return int(value[2:], 16)
    if value.startswith('#'):
        return int(value[1:], 2)
    return int(value, 10)


def format_hex(value, digits=1):
    """Number as SVD hex: 0x0000ABCD"""
    return f'0x{value:0{digits}X}'
