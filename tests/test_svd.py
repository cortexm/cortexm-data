import unittest
import xml.etree.ElementTree as ET

from cortexm_data import svd as _svd
from tests import data


def _signature(element):
    """Comparable structure of element without whitespace"""
    text = ' '.join((element.text or '').split())
    tag = element.tag if isinstance(element.tag, str) else 'comment'
    return (
        tag, sorted(element.attrib.items()), text,
        [_signature(child) for child in element])


class TestLoad(unittest.TestCase):
    def test_roundtrip_keeps_content(self):
        document = _svd.loads(data.SVD)
        output = _svd.dumps(document)
        original = _svd.loads(data.SVD)
        self.assertEqual(
            _signature(_svd.loads(output).root), _signature(original.root))

    def test_keeps_comment_and_prefix(self):
        output = _svd.dumps(_svd.loads(data.SVD))
        self.assertIn(b'<!-- license header of vendor -->', output)
        self.assertIn(b'xmlns:xs="http://www.w3.org/2001/', output)
        self.assertIn(b'xs:noNamespaceSchemaLocation=', output)
        self.assertTrue(output.startswith(
            b'<?xml version="1.0" encoding="utf-8"?>\n'
            b'<!-- license header of vendor -->\n<device '))

    def test_xsi_prefix(self):
        source = data.SVD.replace(b'xmlns:xs=', b'xmlns:xsi=').replace(
            b'xs:noNamespace', b'xsi:noNamespace')
        document = _svd.loads(source)
        self.assertEqual(document.xsi_prefix, 'xsi')
        self.assertIn(b'xsi:noNamespaceSchemaLocation=', _svd.dumps(document))

    def test_name(self):
        self.assertEqual(_svd.loads(data.SVD).name, 'TEST1')

    def test_not_device(self):
        with self.assertRaises(_svd.SvdError):
            _svd.loads(b'<peripheral/>')

    def test_invalid_xml(self):
        with self.assertRaises(_svd.SvdError):
            _svd.loads(b'<device>')


class TestHelpers(unittest.TestCase):
    def test_parse_int(self):
        self.assertEqual(_svd.parse_int('0x1C'), 28)
        self.assertEqual(_svd.parse_int('072'), 72)
        self.assertEqual(_svd.parse_int('#101'), 5)
        self.assertEqual(_svd.parse_int(' 12 '), 12)

    def test_insert_in_schema_order(self):
        register = ET.fromstring(
            '<register><name>R</name><addressOffset>0</addressOffset>'
            '<fields/></register>')
        _svd.set_text(register, 'readAction', 'modify')
        _svd.set_text(register, 'access', 'read-only')
        _svd.set_text(register, 'description', 'Register')
        self.assertEqual(
            [child.tag for child in register],
            ['name', 'description', 'addressOffset', 'access',
                'readAction', 'fields'])

    def test_text_normalizes_whitespace(self):
        element = ET.fromstring('<r><description> a\n   b </description></r>')
        self.assertEqual(_svd.text(element, 'description'), 'a b')
        self.assertEqual(_svd.text(element, 'name', 'x'), 'x')


if __name__ == '__main__':
    unittest.main()
