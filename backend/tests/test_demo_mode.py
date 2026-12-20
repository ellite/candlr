import os
import unittest
from unittest import mock

os.environ.setdefault("SECRET_KEY", "demo-mode-tests-only-not-a-real-secret-key")
os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.database import Base, get_db
from app.demo import DETAIL
from app.main import app

BLOCKED = """
POST /auth/forgot-password
POST /auth/reset-password/x
POST /auth/change-password
POST /auth/api-keys
DELETE /auth/me
POST /auth/2fa/setup
POST /auth/2fa/enable
POST /auth/2fa/disable
POST /auth/2fa/recovery-codes
GET /client/sessions
DELETE /client/sessions/x
GET /oidc/authorize
POST /oidc/exchange
PUT /notifications/channels/ntfy
POST /notifications/channels/ntfy/test
POST /notifications/webpush/subscribe
POST /notifications/webpush/sync
DELETE /people
POST /people/1/image
DELETE /people/1/image
POST /images/preview
POST /people/1/share
GET /data/export
POST /data/import
POST /settings/users
PUT /settings/users/1
DELETE /settings/users/1
GET /calendar/feed
POST /calendar/feed
DELETE /calendar/feed
GET /calendar/feed/x.ics
GET /shares
POST /shares
DELETE /shares/1
GET /share/x
GET /share/x/images/y.jpg
GET /carddav
PUT /carddav
POST /carddav/sync
DELETE /carddav
"""


class DemoModeTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)

        def get_test_db():
            with sessions() as db:
                yield db

        app.dependency_overrides[get_db] = get_test_db
        self.addCleanup(app.dependency_overrides.clear)
        patcher = mock.patch.object(settings, "demo_mode", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(app)

    def register(self, name):
        return self.client.post("/auth/register", json={"username": name, "email": f"{name}@example.com", "password": "demo-password-1"})

    def test_blocked_routes_are_refused(self):
        self.assertEqual(self.register("demo").status_code, 201)
        for line in BLOCKED.split("\n"):
            if not line:
                continue
            method, path = line.split()
            with self.subTest(line):
                response = self.client.request(method, path)
                self.assertEqual((response.status_code, response.json().get("detail")), (403, DETAIL))

    def test_only_the_first_account_can_register(self):
        with mock.patch.object(settings, "enable_registrations", True):
            self.assertEqual(self.register("demo").status_code, 201)
            self.assertEqual(self.register("other").status_code, 403)

    def test_cards_stay_editable_but_not_bulk_deletable(self):
        self.register("demo")
        type_id = self.client.get("/event-types").json()[0]["id"]
        created = self.client.post("/people", json={"name": "Alex", "event": {"event_type_id": type_id, "month": 3, "day": 5}})
        self.assertEqual(created.status_code, 201)
        card = created.json()["id"]
        bulk = self.client.post("/people/bulk", json={"action": "delete", "ids": [card]})
        self.assertEqual((bulk.status_code, bulk.json()["detail"]), (403, DETAIL))
        self.assertEqual(self.client.delete(f"/people/{card}").status_code, 200)

    def test_status_endpoints_hide_reset_and_sso(self):
        with mock.patch.object(settings, "smtp_address", "smtp.example.com"), mock.patch.object(settings, "oidc_enabled", True):
            self.assertFalse(self.client.get("/auth/password-reset-status").json()["enabled"])
            self.assertFalse(self.client.get("/oidc/config").json()["enabled"])

    def test_nothing_is_refused_without_demo_mode(self):
        with mock.patch.object(settings, "demo_mode", False):
            self.register("demo")
            self.assertEqual(self.client.get("/data/export").status_code, 200)
            self.assertEqual(self.client.get("/shares").status_code, 200)


if __name__ == "__main__":
    unittest.main()
