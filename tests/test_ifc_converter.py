"""
ifc/converter.py: the IFC import delegates to the external package open223-ifc.

Run from the project root:  python -m unittest tests.test_ifc_converter -v
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from open223Builder.ifc import converter as ifc_converter  # noqa: E402
from open223Builder.ifc.reference import IfcImportError  # noqa: E402
from open223Builder.core.namespaces import BLDG  # noqa: E402


class PackageLookupTest(unittest.TestCase):

    def test_missing_package_is_an_import_error(self):
        with mock.patch.dict(sys.modules, {"open223_ifc": None}), \
                mock.patch.object(ifc_converter, "SIBLING_SRC", "/does/not/exist"), \
                mock.patch.dict(os.environ, {"OPEN223_IFC_SRC": ""}):
            self.assertFalse(ifc_converter.available())
            with self.assertRaises(IfcImportError) as ctx:
                ifc_converter.convert("x.ifc")
            self.assertIn("open223-ifc", str(ctx.exception))

    @unittest.skipUnless(ifc_converter.available(), "open223-ifc not installed and no ../open223-ifc checkout")
    def test_errors_of_the_package_are_reraised(self):
        with self.assertRaises(IfcImportError):
            ifc_converter.convert(os.path.join(os.path.dirname(__file__), "data", "missing.ifc"))

    @unittest.skipUnless(ifc_converter.available(), "open223-ifc not installed and no ../open223-ifc checkout")
    def test_base_iri_is_the_builder_namespace(self):
        captured = {}

        def fake_convert(path, **kwargs):
            captured.update(kwargs)
            return None, None
        pkg = ifc_converter._package()
        with mock.patch.object(pkg, "convert", fake_convert):
            ifc_converter.convert("x.ifc")
        self.assertEqual(captured["base_iri"], str(BLDG))


if __name__ == "__main__":
    unittest.main()
