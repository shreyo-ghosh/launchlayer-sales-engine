import io,zipfile,unittest
from verify_daredevil import verify_archive
class PackageReviewTest(unittest.TestCase):
    def test_exact_layout(self):
        f=io.BytesIO()
        with zipfile.ZipFile(f,"w") as z:z.writestr("a.py","pass")
        self.assertEqual(verify_archive(f.getvalue(),{"a.py":b"pass"})["state"],"VERIFIED")
        self.assertEqual(verify_archive(f.getvalue(),{"a.py":b"other"})["state"],"DRIFT")
        with self.assertRaises(ValueError):verify_archive(f.getvalue(),{"b.py":b"pass"})
