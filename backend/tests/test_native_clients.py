import os
import unittest
from datetime import datetime, timedelta, timezone

os.environ.setdefault("SECRET_KEY", "native-client-tests-only-not-a-real-secret")
os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import hash_password
from app.database import Base, get_db
from app.limiter import limiter
from app.main import app
from app.models import DeviceAuthorization, User, UserSession


class NativeClientTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.addCleanup(engine.dispose)
        self.sessions = sessionmaker(bind=engine)
        with self.sessions() as db:
            for name in ("alice", "bob"):
                db.add(User(username=name, email=f"{name}@example.com", hashed_password=hash_password("password123")))
            db.commit()

        def test_db():
            with self.sessions() as db:
                yield db

        app.dependency_overrides[get_db] = test_db
        self.addCleanup(app.dependency_overrides.clear)
        self.browser = TestClient(app, base_url="https://testserver")
        self.native = TestClient(app, base_url="https://testserver")
        self.addCleanup(self.browser.close)
        self.addCleanup(self.native.close)

    def login(self, client=None, name="alice"):
        result = (client or self.browser).post("/auth/login", json={"username": name, "password": "password123"})
        self.assertEqual(result.status_code, 200)
        return result

    def start(self):
        res = self.native.post("/client/device", json={"device_name": "My phone"})
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def approve(self, codes):
        self.login()
        res = self.browser.post("/client/device/approve", json={"user_code": codes["user_code"]})
        self.assertEqual(res.status_code, 200, res.text)

    def exchange(self, codes):
        return self.native.post("/client/device/exchange", json={"device_code": codes["device_code"]})

    def test_discovery_is_public_and_contains_no_credentials(self):
        res = self.native.get("/client/config")
        self.assertEqual(res.status_code, 200)
        config = res.json()
        self.assertEqual(config["application"], "candlr")
        self.assertEqual(config["api_version"], 1)
        self.assertIn("carddav", config["features"])
        self.assertIn("gotify", config["notification_channels"])
        self.assertEqual(res.headers["cache-control"], "no-store")
        self.assertNotIn("secret", res.text)

    def test_codes_are_hashed_and_pending_poll_does_not_authenticate(self):
        codes = self.start()
        with self.sessions() as db:
            row = db.query(DeviceAuthorization).one()
            self.assertNotEqual(row.device_hash, codes["device_code"])
            self.assertNotEqual(row.user_hash, codes["user_code"].replace("-", ""))
        res = self.exchange(codes)
        self.assertEqual(res.status_code, 202)
        self.assertEqual(res.json()["status"], "authorization_pending")
        self.assertNotIn("set-cookie", res.headers)
        self.assertEqual(self.native.get("/people").status_code, 401)

    def test_user_code_never_grants_app_access_and_approval_needs_login(self):
        codes = self.start()
        for action in ("inspect", "approve"):
            res = self.native.post(f"/client/device/{action}", json={"user_code": codes["user_code"]})
            self.assertEqual(res.status_code, 401)
        res = self.native.post("/client/device/exchange", json={"device_code": codes["user_code"]})
        self.assertEqual(res.status_code, 422)

    def test_browser_flow_issues_one_independent_remembered_session(self):
        codes = self.start()
        self.login()
        res = self.browser.post("/client/device/inspect", json={"user_code": codes["user_code"].lower()})
        self.assertEqual(res.json()["device_name"], "My phone")
        self.assertNotIn("device_code", res.json())
        res = self.browser.post("/client/device/approve", json={"user_code": codes["user_code"].lower()})
        self.assertEqual(res.status_code, 200)
        res = self.exchange(codes)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json(), {"status": "authorized"})
        self.assertEqual(res.headers["cache-control"], "no-store")
        self.assertEqual(self.native.get("/auth/me").json()["username"], "alice")
        self.assertEqual(len(self.browser.get("/client/sessions").json()), 2)
        with self.sessions() as db:
            row = db.query(UserSession).filter_by(device_name="My phone").one()
            self.assertTrue(row.remember)
            self.assertEqual(db.query(DeviceAuthorization).count(), 0)
        self.assertEqual(self.exchange(codes).status_code, 400)
        # Browser sign-out after exchange does not sign out an independent app.
        self.browser.post("/auth/logout")
        self.assertEqual(self.native.get("/auth/me").status_code, 200)

    def test_expired_request_and_revoked_approval_cannot_be_exchanged(self):
        codes = self.start()
        with self.sessions() as db:
            row = db.query(DeviceAuthorization).one()
            row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
        self.assertEqual(self.exchange(codes).status_code, 400)
        self.login()
        self.assertEqual(self.browser.post("/client/device/approve", json={"user_code": codes["user_code"]}).status_code, 400)
        codes = self.start()
        self.assertEqual(self.browser.post("/client/device/approve", json={"user_code": codes["user_code"]}).status_code, 200)
        self.browser.post("/auth/logout")
        self.assertEqual(self.exchange(codes).status_code, 401)

    def test_approval_cannot_be_reassigned_to_another_account(self):
        codes = self.start()
        self.approve(codes)
        self.login(self.native, "bob")
        res = self.native.post("/client/device/approve", json={"user_code": codes["user_code"]})
        self.assertEqual(res.status_code, 409)
        self.assertEqual(self.exchange(codes).status_code, 200)
        self.assertEqual(self.native.get("/auth/me").json()["username"], "alice")

    def test_session_list_and_revocation_are_account_scoped(self):
        codes = self.start()
        self.approve(codes)
        self.exchange(codes)
        sessions = self.browser.get("/client/sessions").json()
        phone = next(row for row in sessions if not row["current"])
        self.assertEqual(phone["device_name"], "My phone")
        self.assertEqual(len(phone["id"]), 64)
        self.assertNotIn("jti", phone)
        bob = TestClient(app, base_url="https://testserver")
        self.addCleanup(bob.close)
        self.login(bob, "bob")
        self.assertEqual(bob.delete(f'/client/sessions/{phone["id"]}').status_code, 404)
        self.assertEqual(self.browser.delete(f'/client/sessions/{phone["id"]}').status_code, 204)
        self.assertEqual(self.native.get("/auth/me").status_code, 401)
        self.assertEqual(self.native.post("/auth/refresh").status_code, 401)
        self.assertEqual(self.browser.get("/auth/me").status_code, 200)

    def test_account_deletion_removes_pending_approvals_and_mobile_sessions(self):
        codes = self.start()
        self.approve(codes)
        self.assertEqual(self.browser.request("DELETE", "/auth/me", json={"password": "password123"}).status_code, 200)
        self.assertEqual(self.exchange(codes).status_code, 400)
        with self.sessions() as db:
            self.assertEqual(db.query(DeviceAuthorization).count(), 0)
            self.assertEqual(db.query(UserSession).count(), 0)

    def test_device_names_and_invalid_codes_are_validated(self):
        for name in (" ", "x\n", "x" * 101):
            self.assertEqual(self.native.post("/client/device", json={"device_name": name}).status_code, 422)
        self.login()
        self.assertEqual(self.browser.post("/client/device/inspect", json={"user_code": "WRONG-WRONG"}).status_code, 400)

    def test_logout_clears_an_already_revoked_or_missing_session(self):
        self.login()
        current = self.browser.get("/client/sessions").json()[0]
        self.assertEqual(self.browser.delete(f'/client/sessions/{current["id"]}').status_code, 204)
        response = self.browser.post("/auth/logout")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Max-Age=0", response.headers["set-cookie"])
        self.assertEqual(self.browser.post("/auth/logout").status_code, 200)

    def test_two_factor_challenge_cannot_approve_a_device(self):
        codes = self.start()
        self.browser.cookies.set("candlr_2fa", "a-pending-challenge")
        response = self.browser.post("/client/device/approve", json={"user_code": codes["user_code"]})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.exchange(codes).status_code, 202)

    def test_complete_card_save_adds_updates_removes_and_keeps_ids(self):
        self.login()
        type_id = self.browser.post("/event-types", json={"name": "Birthday"}).json()["id"]
        first = {"event_type_id": type_id, "month": 2, "day": 29, "year_known": False}
        response = self.browser.post("/cards", json={"name": "  Alex  ", "address": "Street", "events": [first, {**first, "month": 3, "day": 10}]})
        self.assertEqual(response.status_code, 201, response.text)
        card = response.json()
        self.assertEqual(card["name"], "Alex")
        self.assertEqual(len(card["events"]), 2)
        kept_id = card["events"][0]["id"]
        body = {"name": "Alex edited", "events": [{**first, "id": kept_id, "notes": "Kept"}, {**first, "month": 5, "day": 1}]}
        response = self.browser.put(f'/cards/{card["id"]}', json=body)
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()
        self.assertEqual(len(saved["events"]), 2)
        self.assertIn(kept_id, [event["id"] for event in saved["events"]])
        self.assertNotIn(card["events"][1]["id"], [event["id"] for event in saved["events"]])
        self.assertIsNone(saved["address"])

    def test_complete_card_save_rejects_foreign_dates_and_validates_before_mutation(self):
        self.login()
        type_id = self.browser.post("/event-types", json={"name": "Birthday"}).json()["id"]
        event = {"event_type_id": type_id, "month": 1, "day": 1, "year_known": False}
        first = self.browser.post("/cards", json={"name": "First", "events": [event]}).json()
        other = self.browser.post("/cards", json={"name": "Other", "events": [event]}).json()
        event_id = first["events"][0]["id"]
        for events in (
            [{**event, "id": other["events"][0]["id"]}],
            [{**event, "id": event_id}, {**event, "id": event_id}],
            [{**event, "id": event_id}, {**event, "event_type_id": 999999}],
            [],
        ):
            response = self.browser.put(f'/cards/{first["id"]}', json={"name": "Must not change", "events": events})
            self.assertIn(response.status_code, (400, 422))
            saved = self.browser.get(f'/people/{first["id"]}').json()
            self.assertEqual(saved["name"], "First")
            self.assertEqual(saved["events"][0]["id"], event_id)
        self.assertEqual(self.browser.post("/cards", json={"name": "  ", "events": [event]}).status_code, 422)
        self.assertEqual(self.browser.post("/cards", json={"name": "Invalid", "events": [{**event, "id": event_id}]}).status_code, 400)
        self.login(self.native, "bob")
        self.assertEqual(self.native.put(f'/cards/{first["id"]}', json={"name": "Not mine", "events": [event]}).status_code, 404)
        self.assertEqual(self.native.post("/cards", json={"name": "Not my type", "events": [event]}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
