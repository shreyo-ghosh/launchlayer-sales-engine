import unittest
import json
from unittest.mock import patch

class Renewal(unittest.TestCase):
    @patch("connect_youtube.subprocess.run")
    @patch("connect_youtube.subprocess.check_output")
    def test_renewal_requires_same_client(self, get, put):
        import connect_youtube as oauth
        put.return_value.returncode=0
        config={"client_id":"expected"}
        oauth.save_credentials(["aws"],config,False)
        self.assertNotIn("--overwrite",put.call_args.args[0])
        get.assert_not_called()
        for kind,client in [("String","expected"),("SecureString","other"),("SecureString","expected")]:
            get.return_value=json.dumps({"Parameter":{"Type":kind,"Value":json.dumps({"client_id":client})}})
            if kind=="SecureString" and client=="expected":
                oauth.save_credentials(["aws"],config,True)
                self.assertIn("--overwrite",put.call_args.args[0])
            else:
                with self.assertRaises(SystemExit):
                    oauth.save_credentials(["aws"],config,True)
        self.assertEqual(put.call_count,2)
