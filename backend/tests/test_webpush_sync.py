import os
import unittest

os.environ.setdefault("SECRET_KEY", "webpush-tests-only-not-a-real-secret-key")
os.environ.setdefault("DATABASE_URL", "sqlite://")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import NotificationChannel, PushSubscription, User
from app.routers.notifications import webpush_sync
from app.schemas import PushSubscriptionCreate


class WebPushSyncTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine)()
        self.owner = User(username="a", email="a@example.com", hashed_password="x")
        self.other = User(username="b", email="b@example.com", hashed_password="x")
        self.db.add_all([self.owner, self.other])
        self.db.commit()
        self.data = PushSubscriptionCreate(endpoint="https://push.example/x", keys={"p256dh": "new", "auth": "new"})

    def tearDown(self):
        self.db.close()

    def add_subscription(self):
        self.db.add(PushSubscription(user_id=self.owner.id, endpoint=self.data.endpoint, p256dh="old", auth="old"))
        self.db.commit()

    def test_unknown_subscription_is_not_created(self):
        self.assertEqual(webpush_sync(self.data, self.owner, self.db), {"status": "missing"})
        self.assertEqual(self.db.query(PushSubscription).count(), 0)

    def test_other_accounts_subscription_is_untouched(self):
        self.add_subscription()
        self.assertEqual(webpush_sync(self.data, self.other, self.db), {"status": "other"})
        sub = self.db.query(PushSubscription).one()
        self.assertEqual((sub.user_id, sub.p256dh), (self.owner.id, "old"))

    def test_own_subscription_is_refreshed_and_channel_enabled(self):
        self.add_subscription()
        self.db.add(NotificationChannel(user_id=self.owner.id, channel="webpush", enabled=False, config={}))
        self.db.commit()
        self.assertEqual(webpush_sync(self.data, self.owner, self.db), {"status": "ok"})
        self.assertEqual(self.db.query(PushSubscription).one().p256dh, "new")
        self.assertTrue(self.db.query(NotificationChannel).one().enabled)


if __name__ == "__main__":
    unittest.main()
