import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import hosted_review_intake as intake


class ExactMediaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.target = Path(self.temp.name) / "video.mp4"
        self.data = b"fixture"
        self.ref = dict(sha256=hashlib.sha256(self.data).hexdigest(),
                        bytes=len(self.data), version_id="v1")
        self.s3 = Mock()
        self.s3.get_object.return_value = dict(VersionId="v1",
            ContentLength=len(self.data), Body=io.BytesIO(self.data))

    def test_exact_version(self):
        intake.exact_media(self.s3, self.ref, ".mp4", self.target, 100)
        self.assertEqual(self.target.read_bytes(), self.data)
        self.assertEqual(self.s3.get_object.call_args.kwargs["VersionId"], "v1")

    def test_wrong_version(self):
        self.s3.get_object.return_value["VersionId"] = "v2"
        with self.assertRaises(ValueError):
            intake.exact_media(self.s3, self.ref, ".mp4", self.target, 100)
        self.assertFalse(self.target.exists())

    def test_tampered_media(self):
        self.s3.get_object.return_value["Body"] = io.BytesIO(b"changed")
        with self.assertRaises(ValueError):
            intake.exact_media(self.s3, self.ref, ".mp4", self.target, 100)
        self.assertFalse(self.target.exists())

    def test_oversize(self):
        with self.assertRaises(ValueError):
            intake.exact_media(self.s3, self.ref, ".mp4", self.target, 1)
        self.assertFalse(self.target.exists())

    def test_missing_version(self):
        self.ref["version_id"] = "null"
        with self.assertRaises(ValueError):
            intake.exact_media(self.s3, self.ref, ".mp4", self.target, 100)
        self.s3.get_object.assert_not_called()
