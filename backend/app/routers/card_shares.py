"""Sharing a card with another user of the same installation.

The sender offers a card by the recipient's account email. Nothing is added
to the recipient's calendar until they accept. Sharing answers the same way
whether or not the email belongs to an account, so it can't be used to probe
for registered addresses.
"""
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from ..config import settings
from ..database import SessionLocal, get_db
from ..demo import block_in_demo
from ..dependencies import get_current_user
from ..events_logic import start_year_problem
from ..images import copy_image, delete_image
from ..limiter import limiter
from ..models import CardShare, Event, EventType, NotificationChannel, Person, User
from ..notifiers import dispatch
from ..schemas import CardShareCount, CardShareOut, PersonOut, ShareCardRequest
from .people import _get_person

log = logging.getLogger("candlr.card_shares")
router = APIRouter(tags=["card-shares"])

# Pending offers one sender may leave with one recipient.
MAX_PENDING_PER_PAIR = 50


def _notify(share_id: int) -> None:
    """Best-effort push through the recipient's enabled channels. The in-app
    badge is the reliable notification, so failures only get logged."""
    with SessionLocal() as db:
        share = db.get(CardShare, share_id)
        if not share:
            return
        recipient = db.get(User, share.recipient_id)
        title = "Card shared with you"
        body = f"{share.sender.username} shared {share.name} with you."
        url = "/shared-with-me"
        channels = db.query(NotificationChannel).filter_by(user_id=recipient.id, enabled=True).all()
        for channel in channels:
            try:
                if channel.channel == "webpush":
                    dispatch.send(db, recipient, channel.channel, channel.config, title, body, url=url)
                else:
                    link = f"{settings.server_url.rstrip('/')}{url}"
                    dispatch.send(db, recipient, channel.channel, channel.config, title, f"{body}\n{link}")
            except Exception as exc:
                db.rollback()
                log.warning("Card share notification failed channel=%s error=%s", channel.channel, type(exc).__name__)


@router.post("/people/{person_id}/share", dependencies=[block_in_demo])
@limiter.limit("30/minute")
def share_card(
    request: Request,
    person_id: int,
    data: ShareCardRequest,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    person = _get_person(db, current_user.id, person_id)
    email = data.email.strip().lower()
    if email == current_user.email.lower():
        raise HTTPException(status_code=400, detail="You can't share a card with yourself")

    recipient = db.query(User).filter(func.lower(User.email) == email).first()
    if recipient:
        pending = db.query(CardShare).filter_by(sender_id=current_user.id, recipient_id=recipient.id).count()
        if pending >= MAX_PENDING_PER_PAIR:
            raise HTTPException(status_code=429, detail="Too many pending shares for that person")
        share = CardShare(
            sender_id=current_user.id,
            recipient_id=recipient.id,
            name=person.name,
            address=person.address,
            image_filename=copy_image(person.image_filename),
            events=[
                {
                    "type_name": e.event_type.name,
                    "interval": e.event_type.interval,
                    "unit": e.event_type.unit,
                    "month": e.month,
                    "day": e.day,
                    "year": e.year,
                    "year_known": e.year_known,
                    "notes": e.notes,
                    "notify": e.notify,
                }
                for e in person.events
            ],
        )
        db.add(share)
        db.commit()
        background.add_task(_notify, share.id)
    return {"ok": True}


def _incoming(db: Session, user: User):
    return (
        db.query(CardShare)
        .options(joinedload(CardShare.sender))
        .filter(CardShare.recipient_id == user.id)
        .order_by(CardShare.created_at.desc(), CardShare.id.desc())
    )


def _get_incoming(db: Session, user: User, share_id: int) -> CardShare:
    share = _incoming(db, user).filter(CardShare.id == share_id).first()
    if not share:
        raise HTTPException(status_code=404, detail="Share not found")
    return share


@router.get("/card-shares", response_model=list[CardShareOut])
def list_incoming(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _incoming(db, current_user).all()


@router.get("/card-shares/count", response_model=CardShareCount)
def count_incoming(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return CardShareCount(count=db.query(CardShare).filter_by(recipient_id=current_user.id).count())


@router.get("/card-shares/{share_id}/image")
def share_image(share_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    share = _get_incoming(db, current_user, share_id)
    path = settings.images_dir / (share.image_filename or "")
    if not share.image_filename or not path.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(str(path), headers={"Cache-Control": "private, max-age=3600"})


@router.post("/card-shares/{share_id}/accept", response_model=PersonOut, status_code=201)
def accept_share(share_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    share = _get_incoming(db, current_user, share_id)
    types = db.query(EventType).filter(EventType.user_id == current_user.id).all()
    by_name = {t.name.lower(): t for t in types}

    # Check every date against the recipient's own types before adding anything.
    for item in share.events:
        existing = by_name.get(item["type_name"].lower())
        if existing:
            problem = start_year_problem(existing.interval, existing.unit, item["year"] is not None and item["year_known"])
            if problem:
                raise HTTPException(status_code=400, detail=f"{item['type_name']}: {problem}")

    next_order = max((t.sort_order for t in types), default=-1) + 1
    person = Person(user_id=current_user.id, name=share.name, address=share.address, image_filename=share.image_filename)
    db.add(person)
    for item in share.events:
        event_type = by_name.get(item["type_name"].lower())
        if not event_type:
            event_type = EventType(
                user_id=current_user.id,
                name=item["type_name"],
                interval=item["interval"],
                unit=item["unit"],
                sort_order=next_order,
            )
            next_order += 1
            db.add(event_type)
            by_name[item["type_name"].lower()] = event_type
        db.flush()
        person.events.append(
            Event(
                event_type_id=event_type.id,
                month=item["month"],
                day=item["day"],
                year=item["year"],
                year_known=item["year_known"],
                notes=item["notes"],
                notify=item["notify"],
            )
        )
    db.delete(share)  # the photo file now belongs to the new card
    db.commit()
    return _get_person(db, current_user.id, person.id)


@router.post("/card-shares/{share_id}/reject")
def reject_share(share_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    share = _get_incoming(db, current_user, share_id)
    filename = share.image_filename
    db.delete(share)
    db.commit()
    delete_image(filename)
    return Response(status_code=204)


def delete_user_share_files(db: Session, user_id: int) -> None:
    """Photo copies held by offers that go away with this account (as sender
    or recipient). The rows cascade; the files don't."""
    for share in db.query(CardShare).filter((CardShare.sender_id == user_id) | (CardShare.recipient_id == user_id)):
        delete_image(share.image_filename)
