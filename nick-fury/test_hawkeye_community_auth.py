import json
import unittest
from unittest.mock import Mock
import hawkeye as h

SCOPE="https://www.googleapis.com/auth/youtube.force-ssl"
CFG={"scope":SCOPE,"client_id":"fixture","client_secret":"fixture","refresh_token":"fixture"}
class AuthProbeTests(unittest.TestCase):
    def ssm(self,config=CFG,kind="SecureString"):
        s=Mock()
        s.get_parameter.return_value={"Parameter":{"Type":kind,"Value":json.dumps(config)}}
        return s
    def check(self,config=CFG,token_scope=SCOPE,channel=h.YT_CHANNEL_ID):
        s=self.ssm(config)
        http=Mock(side_effect=[{"access_token":"fixture-token","scope":token_scope},{"items":[{"id":channel}]}])
        r=h.community_auth_status(s,http)
        self.assertFalse(r["publication_authorized"])
        self.assertFalse(r["comment_write_attempted"])
        self.assertNotIn("fixture-token",json.dumps(r))
        return r,http
    def test_missing_scope_no_refresh(self):
        r,http=self.check(CFG|{"scope":"https://www.googleapis.com/auth/youtube.upload"})
        self.assertEqual(r["status"],"COMMENT_SCOPE_NOT_CONFIGURED")
        http.assert_not_called()
    def test_actual_scope_unverified(self):
        r,http=self.check(token_scope="")
        self.assertEqual(r["status"],"COMMENT_SCOPE_NOT_PROVIDER_VERIFIED")
        self.assertEqual(http.call_count,1)
    def test_wrong_brand(self):
        r,http=self.check(channel="wrong")
        self.assertEqual(r["status"],"WRONG_BRAND_CHANNEL")
        self.assertEqual(http.call_count,2)
    def test_success_only_auth_and_channels(self):
        r,http=self.check()
        self.assertEqual(r["status"],"VERIFIED_BRAND_AND_SCOPE")
        self.assertEqual([c.args[0] for c in http.call_args_list],
            ["https://oauth2.googleapis.com/token","https://www.googleapis.com/youtube/v3/channels?part=id&mine=true"])
    def test_ssm_error_sanitized(self):
        s=Mock()
        s.get_parameter.side_effect=RuntimeError("fixture-secret")
        http=Mock()
        r=h.community_auth_status(s,http)
        self.assertEqual(r["status"],"EXISTING_SSM_CREDENTIAL_UNAVAILABLE")
        self.assertNotIn("fixture-secret",json.dumps(r))
        http.assert_not_called()
    def test_plain_parameter_rejected(self):
        http=Mock()
        r=h.community_auth_status(self.ssm(kind="String"),http)
        self.assertEqual(r["status"],"SECURESTRING_REQUIRED")
        http.assert_not_called()
if __name__=="__main__":
    unittest.main()
