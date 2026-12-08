import io,zipfile,unittest
from worker_release_plan import members,FILES
class ReleasePlanTest(unittest.TestCase):
    def test_exact_layout(self):
        b=io.BytesIO()
        with zipfile.ZipFile(b,"w") as z:
            for n in FILES:z.writestr(n,b"synthetic")
        self.assertEqual(set(members(b.getvalue())),set(FILES))
        with self.assertRaises(Exception):members(b"not zip")
