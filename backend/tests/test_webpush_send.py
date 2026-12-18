import os
import unittest
from unittest.mock import patch

os.environ.setdefault("SECRET_KEY", "webpush-tests-only-not-a-real-secret-key")
os.environ.setdefault("DATABASE_URL", "sqlite://")

from requests import ConnectionError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.database import Base
from app.models import PushSubscription, User
from app.notifiers import webpush


class WebPushSendTests(unittest.TestCase):
    def test_unreachable_service_does_not_block_other_devices(self):
        engine = create_engine("sqlite://", poolclass=StaticPool)
        Base.metadata.create_all(engine)
        with sessionmaker(bind=engine)() as db:
            user = User(username="a", email="a@example.com", hashed_password="x")
            db.add(user)
            db.commit()
            for name in ("down", "up"):
                db.add(PushSubscription(user_id=user.id, endpoint=f"https://{name}.example/x", p256dh="k", auth="a"))
            db.commit()
            with patch.object(settings, "vapid_public_key", "k"), patch.object(settings, "vapid_private_key", "k"), \
                    patch.object(webpush, "webpush", side_effect=[ConnectionError(), None]) as send:
                webpush.send(db, user.id, "t", "b")
            self.assertEqual(send.call_count, 2)


if __name__ == "__main__":
    unittest.main()
