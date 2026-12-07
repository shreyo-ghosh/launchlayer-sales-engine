import json
import os
import unittest
from unittest.mock import patch
import chat

class PrincipalTests(unittest.TestCase):
    def event(self, **overrides):
        claims = {"token_use":"id","email":chat.MAILBOX,"email_verified":"true",
                  "aud":"test-client","iss":"https://test-issuer","sub":"test-sub",
                  "cognito:username":"Google_123","identities":"[{providerName=Google, providerType=Google}]"}
        claims.update(overrides)
        return {"requestContext":{"authorizer":{"jwt":{"claims":claims}}}}

    @patch.dict(os.environ,{"CLIENT_ID":"test-client","ISSUER":"https://test-issuer"})
    def test_only_verified_google_identity(self):
        self.assertEqual(chat.principal(self.event()),"user#test-sub")
        for overrides in [{"email":"other@example.com"},{"email_verified":"false"},
                          {"token_use":"access"},{"aud":"wrong"},{"iss":"wrong"},
                          {"sub":""},{"cognito:username":"local_user"},{"cognito:username":""},{"cognito:username":"Google_"}]:
            with self.subTest(overrides=overrides), self.assertRaises(PermissionError):
                chat.principal(self.event(**overrides))
        with self.assertRaises(PermissionError):
            chat.principal({})

class SignupTests(unittest.TestCase):
    def test_only_external_verified_google_account(self):
        event = {"triggerSource":"PreSignUp_ExternalProvider","userName":"Google_123",
                 "request":{"userAttributes":{"email":chat.MAILBOX,"email_verified":"true"}}}
        self.assertIs(chat.signup(event,None),event)
        for key,value in (("email","other@example.com"),("email_verified","false")):
            bad = json.loads(json.dumps(event))
            bad["request"]["userAttributes"][key]=value
            with self.assertRaises(PermissionError):
                chat.signup(bad,None)
        for trigger in ("PreSignUp_SignUp","PreSignUp_AdminCreateUser"):
            with self.assertRaises(PermissionError):
                chat.signup({**event,"triggerSource":trigger},None)

class FakeTable:
    def __init__(self,row=None):
        self.row=row or {}
    def get_item(self,**kw):
        return {"Item":self.row}
    def put_item(self,**kw):
        self.row=kw["Item"]
        self.write=kw

class MemoryTests(unittest.TestCase):
    def test_expiry(self):
        t=FakeTable({"rev":3,"expires":10,"messages":"[]"})
        self.assertEqual(chat.get_history(t,"user#a",11),([],3))
    def test_bounded_memory(self):
        t=FakeTable()
        history=[{"role":"user","content":str(i)} for i in range(40)]
        self.assertTrue(chat.save(t,"user#a",history,0,100))
        self.assertEqual(len(json.loads(t.row["messages"])),chat.MAX_MESSAGES)
        self.assertEqual(t.row["expires"],100+chat.TTL)
        self.assertIn("rev",t.write["ConditionExpression"])
    def test_clear_replaces_history(self):
        t=FakeTable()
        chat.save(t,"user#a",[],2,100)
        self.assertEqual(t.row["messages"],"[]")
        self.assertEqual(t.row["rev"],3)
    def test_no_tool_execution(self):
        self.assertIn("cannot execute external actions",chat.SYSTEM)

if __name__ == "__main__":
    unittest.main()
