import tempfile
import unittest
import zipfile
from pathlib import Path
import r43_activation as a
class R43PackageTests(unittest.TestCase):
    def test_exact_package_root_and_reproducibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"a.zip";q=Path(tmp)/"b.zip"
            first=a.package(p);second=a.package(q)
            self.assertEqual(first["sha256"],second["sha256"])
            with zipfile.ZipFile(p) as z:self.assertEqual(set(z.namelist()),set(a.FILES))
            with self.assertRaises(ValueError):a.package(p)
