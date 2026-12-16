import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("SECRET_KEY", "card-share-tests-only-not-a-real-secret-key")
os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import images
from app.database import Base, get_db
from app.dependencies import get_current_user
from app.limiter import limiter
from app.models import CardShare, Event, EventType, Person, User
from app.routers import card_shares
from app.seed import seed_default_event_types


class CardShareTests(unittest.TestCase):
    def setUp(self):
        limiter.enabled = False
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        self.dir = tempfile.TemporaryDirectory()
        self.images_dir = Path(self.dir.name)
        for target in (images.settings, card_shares.settings):
            patcher = mock.patch.object(type(target), "images_dir", new_callable=mock.PropertyMock, return_value=self.images_dir)
            patcher.start()
            self.addCleanup(patcher.stop)
        # Don't push anywhere from the background task.
        patcher = mock.patch.object(card_shares, "_notify")
        self.notify = patcher.start()
        self.addCleanup(patcher.stop)

        with self.sessions() as db:
            db.add_all([
                User(id=1, username="alice", email="alice@example.com"),
                User(id=2, username="bob", email="Bob@Example.com"),
            ])
            db.commit()
            seed_default_event_types(db, 1)
            seed_default_event_types(db, 2)
            birthday = db.query(EventType).filter_by(user_id=1, name="Birthday").one()
            (self.images_dir / "orig.jpg").write_bytes(b"photo-bytes")
            person = Person(user_id=1, name="Carol", address="1 Main St", image_filename="orig.jpg")
            db.add(person)
            db.flush()
            db.add(Event(person_id=person.id, event_type_id=birthday.id, month=3, day=4, year=1990, notes="loves tea"))
            db.commit()
            self.person_id = person.id

        app = FastAPI()
        app.include_router(card_shares.router)
        self.current = 1

        def get_test_db():
            with self.sessions() as db:
                yield db

        def get_test_user(db=Depends(get_db)):
            return db.get(User, self.current)

        app.dependency_overrides[get_db] = get_test_db
        app.dependency_overrides[get_current_user] = get_test_user
        self.client = TestClient(app)

    def share(self, email="bob@example.com"):
        return self.client.post(f"/people/{self.person_id}/share", json={"email": email})

    def test_share_creates_offer_with_full_snapshot_and_own_photo(self):
        self.assertEqual(self.share().status_code, 200)  # case-insensitive match on Bob@Example.com
        self.notify.assert_called_once()
        self.current = 2
        offers = self.client.get("/card-shares").json()
        self.assertEqual(len(offers), 1)
        offer = offers[0]
        self.assertEqual((offer["sender_username"], offer["name"], offer["address"]), ("alice", "Carol", "1 Main St"))
        self.assertEqual(offer["events"][0]["notes"], "loves tea")
        self.assertEqual(offer["events"][0]["year"], 1990)
        self.assertEqual(self.client.get("/card-shares/count").json(), {"count": 1})
        photo = self.client.get(offer["image_url"])
        self.assertEqual(photo.content, b"photo-bytes")
        with self.sessions() as db:
            self.assertNotEqual(db.query(CardShare).one().image_filename, "orig.jpg")

    def test_unknown_email_answers_the_same_and_creates_nothing(self):
        self.assertEqual(self.share("nobody@example.com").json(), {"ok": True})
        self.notify.assert_not_called()
        with self.sessions() as db:
            self.assertEqual(db.query(CardShare).count(), 0)

    def test_cannot_share_with_self_or_someone_elses_card(self):
        self.assertEqual(self.share("ALICE@example.com").status_code, 400)
        self.current = 2
        self.assertEqual(self.share("alice@example.com").status_code, 404)

    def test_offer_is_private_to_recipient(self):
        self.share()
        self.assertEqual(self.client.get("/card-shares").json(), [])  # sender sees nothing
        with self.sessions() as db:
            share_id = db.query(CardShare).one().id
        self.assertEqual(self.client.post(f"/card-shares/{share_id}/accept").status_code, 404)
        self.assertEqual(self.client.get(f"/card-shares/{share_id}/image").status_code, 404)

    def test_accept_copies_everything_and_survives_sender_edits(self):
        self.share()
        with self.sessions() as db:  # sender deletes the original afterwards
            db.delete(db.get(Person, self.person_id))
            db.commit()
        self.current = 2
        offer_id = self.client.get("/card-shares").json()[0]["id"]
        resp = self.client.post(f"/card-shares/{offer_id}/accept")
        self.assertEqual(resp.status_code, 201)
        card = resp.json()
        self.assertEqual((card["name"], card["address"]), ("Carol", "1 Main St"))
        self.assertEqual(card["events"][0]["event_type"]["name"], "Birthday")
        self.assertEqual(card["events"][0]["notes"], "loves tea")
        self.assertTrue(card["image_url"])
        self.assertEqual(self.client.get("/card-shares/count").json(), {"count": 0})
        with self.sessions() as db:
            person = db.query(Person).filter_by(user_id=2).one()
            self.assertEqual((self.images_dir / person.image_filename).read_bytes(), b"photo-bytes")
            # Bob's own Birthday type was reused, not duplicated.
            self.assertEqual(db.query(EventType).filter_by(user_id=2, name="Birthday").count(), 1)

    def test_accept_creates_missing_event_type_with_sender_cadence(self):
        with self.sessions() as db:
            custom = EventType(user_id=1, name="Name day", interval=6, unit="month", sort_order=9)
            db.add(custom)
            db.flush()
            db.add(Event(person_id=self.person_id, event_type_id=custom.id, month=5, day=6, year=2020))
            db.commit()
        self.share()
        self.current = 2
        offer_id = self.client.get("/card-shares").json()[0]["id"]
        self.assertEqual(self.client.post(f"/card-shares/{offer_id}/accept").status_code, 201)
        with self.sessions() as db:
            made = db.query(EventType).filter_by(user_id=2, name="Name day").one()
            self.assertEqual((made.interval, made.unit), (6, "month"))

    def test_reject_removes_offer_and_photo_copy(self):
        self.share()
        with self.sessions() as db:
            copy = db.query(CardShare).one().image_filename
        self.assertTrue((self.images_dir / copy).exists())
        self.current = 2
        offer_id = self.client.get("/card-shares").json()[0]["id"]
        self.assertEqual(self.client.post(f"/card-shares/{offer_id}/reject").status_code, 204)
        self.assertFalse((self.images_dir / copy).exists())
        self.assertTrue((self.images_dir / "orig.jpg").exists())
        with self.sessions() as db:
            self.assertEqual(db.query(CardShare).count(), 0)
            self.assertEqual(db.query(Person).filter_by(user_id=2).count(), 0)

    def test_accept_rejects_dates_that_dont_fit_recipients_type(self):
        with self.sessions() as db:
            db.query(EventType).filter_by(user_id=2, name="Birthday").update({"interval": 2, "unit": "year"})
            ev = db.query(Event).one()
            ev.year, ev.year_known = None, False
            db.commit()
        self.share()
        self.current = 2
        offer_id = self.client.get("/card-shares").json()[0]["id"]
        self.assertEqual(self.client.post(f"/card-shares/{offer_id}/accept").status_code, 400)
        with self.sessions() as db:
            self.assertEqual(db.query(CardShare).count(), 1)
            self.assertEqual(db.query(Person).filter_by(user_id=2).count(), 0)


if __name__ == "__main__":
    unittest.main()
