import unittest

from tests.test_native_clients import NativeClientTests as Base
from app.models import ApiKey, PasswordResetToken


class ApiKeyTests(unittest.TestCase):
    setUp = Base.setUp
    login = Base.login

    def key(self, name="alice"):
        self.login(name=name)
        res = self.browser.post("/auth/api-keys", json={"name": "My phone"})
        self.assertEqual(res.status_code, 201, res.text)
        self.browser.post("/auth/logout")
        return res.json()

    def test_key_outlives_the_session_that_made_it(self):
        key = self.key()["key"]
        for headers in ({"X-API-Key": key}, {"Authorization": f"Bearer {key}"}):
            self.assertEqual(self.native.get("/auth/me", headers=headers).json()["username"], "alice")
            self.assertEqual(self.native.get("/people", headers=headers).status_code, 200)
            self.assertEqual(self.native.post("/auth/refresh", headers=headers).json(), {"refreshed": False})
        with self.sessions() as db:
            self.assertNotEqual(db.query(ApiKey).one().key_hash, key)

    def test_bad_key_is_refused_even_with_a_valid_cookie(self):
        self.login()
        for path in ("/auth/me", "/people"):
            self.assertEqual(self.browser.get(path, headers={"X-API-Key": "cnd_wrong"}).status_code, 401)

    def test_key_cannot_make_keys(self):
        key = self.key()["key"]
        res = self.native.post("/auth/api-keys", json={"name": "x"}, headers={"X-API-Key": key})
        self.assertEqual(res.status_code, 403)

    def test_listed_and_revocable_only_by_its_owner(self):
        made = self.key()
        headers = {"X-API-Key": made["key"]}
        listed = self.native.get("/client/sessions", headers=headers).json()
        self.assertEqual([(row["id"], row["current"], row["expires_at"]) for row in listed],
                         [(made["id"], True, None)])
        self.login(name="bob")
        self.assertEqual(self.browser.delete(f"/client/sessions/{made['id']}").status_code, 404)
        self.login()
        self.assertEqual(self.browser.delete(f"/client/sessions/{made['id']}").status_code, 204)
        self.assertEqual(self.native.get("/auth/me", headers=headers).status_code, 401)

    def test_logout_and_password_reset_revoke_keys(self):
        first = {"X-API-Key": self.key()["key"]}
        second = {"X-API-Key": self.key()["key"]}
        self.native.post("/auth/logout", headers=first)
        self.assertEqual(self.native.get("/auth/me", headers=first).status_code, 401)
        self.assertEqual(self.native.get("/auth/me", headers=second).status_code, 200)
        with self.sessions() as db:
            db.add(PasswordResetToken(user_id=1, token="reset-me"))
            db.commit()
        res = self.native.post("/auth/reset-password/reset-me", json={"new_password": "password456"})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.native.get("/auth/me", headers=second).status_code, 401)


if __name__ == "__main__":
    unittest.main()
