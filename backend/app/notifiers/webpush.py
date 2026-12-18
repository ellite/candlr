import json
import logging
from urllib.parse import urlsplit

from pywebpush import webpush, WebPushException
from requests import RequestException
from sqlalchemy.orm import Session

from ..config import settings
from ..models import NotificationChannel, PushSubscription
from .errors import NotifierError


PUSH_TTL_SECONDS = 24 * 60 * 60

log = logging.getLogger(__name__)


def send(db: Session, user_id: int, title: str, body: str, *, url: str | None = None) -> None:
    if not settings.vapid_private_key or not settings.vapid_public_key:
        raise NotifierError("Web push is not configured on this instance")

    subs = db.query(PushSubscription).filter(PushSubscription.user_id == user_id).all()
    if not subs:
        raise NotifierError("No devices are subscribed to push notifications")

    payload = json.dumps({"title": title, "body": body, "url": url or "/"})
    delivered = 0
    pruned = 0
    errors: list[str] = []

    for sub in subs:
        subscription_info = {
            "endpoint": sub.endpoint,
            "keys": {"p256dh": sub.p256dh, "auth": sub.auth},
        }
        try:
            webpush(
                subscription_info=subscription_info,
                data=payload,
                timeout=10,
                # pywebpush defaults to ttl=0, which makes the push service drop
                # the message if the device is asleep or offline at that instant.
                # Keep it queued for a day so a reminder still arrives later.
                ttl=PUSH_TTL_SECONDS,
                headers={"Urgency": "high"},
                vapid_private_key=settings.vapid_private_key,
                vapid_claims={"sub": settings.vapid_subject},
            )
            delivered += 1
        except WebPushException as e:
            status_code = getattr(e.response, "status_code", None)
            # Host and status only: the full endpoint is a capability URL.
            log.warning("Web push rejected host=%s status=%s", urlsplit(sub.endpoint).hostname, status_code)
            if status_code in (404, 410):
                # The browser/OS dropped this subscription; stop targeting it.
                db.delete(sub)
                pruned += 1
            else:
                errors.append(str(e))
        except RequestException as e:
            # One unreachable push service must not stop the other devices. The
            # error text holds the endpoint, so report only its type.
            host = urlsplit(sub.endpoint).hostname
            log.warning("Web push unreachable host=%s error=%s", host, type(e).__name__)
            errors.append(f"Could not reach {host}")

    # The session doesn't autoflush (see database.py), so count what's left
    # from what we already know rather than re-querying stale rows.
    remaining = len(subs) - pruned
    if remaining == 0:
        channel = (
            db.query(NotificationChannel)
            .filter(NotificationChannel.user_id == user_id, NotificationChannel.channel == "webpush")
            .first()
        )
        if channel:
            channel.enabled = False
    db.commit()

    if delivered == 0:
        raise NotifierError("; ".join(errors) if errors else "No active devices could be reached")
