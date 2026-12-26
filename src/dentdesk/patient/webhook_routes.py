"""WhatsApp's door: the signature is checked over the raw body, the clinic is found by the number
the message was sent to, and each message is stored before the bot reads it.

Everything under /webhooks/ skips the Host and Origin checks of the desk, so only this file may
live there. No patient text, phone number or name goes into a log or an exception."""

import hashlib
import hmac
import json
import logging
import re
import sqlite3
import uuid
from typing import Protocol

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from .. import cases, config, storage
from ..db import connect
from . import bot, words

log = logging.getLogger(__name__)
router = APIRouter()

MAX_BODY_BYTES = 256 * 1024
MAX_MESSAGES = 50
MAX_TEXT = 4000
MEDIA_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")

# What a patient sent that is not text, as the desk sees it in the conversation.
NON_TEXT = {
    "audio": "[voice note]",
    "voice": "[voice note]",
    "video": "[video]",
    "document": "[document]",
    "sticker": "[sticker]",
    "location": "[location]",
    "contacts": "[contact]",
    "reaction": "[reaction]",
}


class Media(Protocol):
    """Where pictures come from. WhatsApp's media server later; a local folder for now."""

    def fetch(self, media_id: str) -> bytes | None: ...


class FolderMedia:
    """Made-up pictures: `<media id>.png` or `.jpg` in config.media_dir(). The ID may hold only
    letters, digits, "_" and "-", so it cannot point anywhere else."""

    def fetch(self, media_id: str) -> bytes | None:
        if not isinstance(media_id, str) or not MEDIA_ID.fullmatch(media_id):
            return None
        folder = config.media_dir()
        for suffix in (".png", ".jpg"):
            path = folder / f"{media_id}{suffix}"
            try:
                if path.is_file() and path.resolve().parent == folder.resolve():
                    with path.open("rb") as handle:
                        return handle.read(storage.MAX_BYTES + 1)
            except OSError:
                return None
        return None


def signature_ok(secret: str, body: bytes, header: str | None) -> bool:
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256=").strip().lower())


def _token_ok(expected: str, given: str | None) -> bool:
    return (
        bool(expected)
        and given is not None
        and hmac.compare_digest(expected.encode(), given.encode())
    )


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _incoming(payload) -> list[tuple[str, dict]]:
    """(the clinic's number ID, one message) for every message in the payload."""
    found: list[tuple[str, dict]] = []
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        return found
    for entry in _list(payload.get("entry")):
        for change in _list(_dict(entry).get("changes")):
            value = _dict(_dict(change).get("value"))
            number_id = _dict(value.get("metadata")).get("phone_number_id")
            if not isinstance(number_id, str):
                continue
            for message in _list(value.get("messages")):
                if isinstance(message, dict):
                    found.append((number_id, message))
    return found[:MAX_MESSAGES]


def _prepare(message: dict, media: Media) -> dict | None:
    """What to store for one message, or None when it is not one we can place."""
    external_id, phone, kind = message.get("id"), message.get("from"), message.get("type")
    if not isinstance(external_id, str) or not isinstance(phone, str) or not isinstance(kind, str):
        return None
    if not 1 <= len(external_id) <= 200 or not phone.isascii() or not phone.isdigit():
        return None
    if not 5 <= len(phone) <= 20:
        return None
    item = {"external_id": external_id, "phone": phone, "text": "", "note": "", "data": None}
    if kind == "text":
        body = _dict(message.get("text")).get("body")
        text = body.strip()[:MAX_TEXT] if isinstance(body, str) else ""
        if text:
            item["text"] = text
        else:
            item["text"], item["note"] = "[empty message]", words.NOT_READABLE
    elif kind == "image":
        image = _dict(message.get("image"))
        caption = image.get("caption")
        text = caption.strip()[:MAX_TEXT] if isinstance(caption, str) else ""
        media_id = image.get("id")
        data = media.fetch(media_id) if isinstance(media_id, str) else None
        if data is None:
            item["note"] = words.NOT_READABLE
        item["text"] = text or "[picture]"
        item["data"] = data
    else:
        item["text"], item["note"] = NON_TEXT.get(kind, "[unsupported message]"), words.NOT_READABLE
    return item


def payload_for(number_id: str, message: dict) -> dict:
    """A payload in WhatsApp's real shape with one message. For the simulator, the demo, tests."""
    value = {
        "messaging_product": "whatsapp",
        "metadata": {"display_phone_number": "0", "phone_number_id": number_id},
        "messages": [message],
    }
    return {
        "object": "whatsapp_business_account",
        "entry": [{"id": "0", "changes": [{"field": "messages", "value": value}]}],
    }


def text_message(phone: str, text: str, message_id: str | None = None) -> dict:
    return {
        "from": phone,
        "id": message_id or f"sim.{uuid.uuid4().hex}",
        "type": "text",
        "text": {"body": text},
    }


def image_message(phone: str, media_id: str, caption: str = "", message_id: str | None = None):
    image = {"id": media_id} | ({"caption": caption} if caption else {})
    return {
        "from": phone,
        "id": message_id or f"sim.{uuid.uuid4().hex}",
        "type": "image",
        "image": image,
    }


def process(db: sqlite3.Connection, payload, media: Media | None = None) -> int:
    """Store the messages of one payload and let the bot react. Returns how many new messages
    there were. For the route, the simulator and the demo. Does not raise for odd payloads."""
    media = media or FolderMedia()
    stored: list[tuple[int, int]] = []
    saved_names: list[str] = []
    try:
        with db:
            for number_id, message in _incoming(payload):
                clinic = db.execute(
                    "SELECT id FROM clinics WHERE wa_number_id = ?", (number_id,)
                ).fetchone()
                item = _prepare(message, media)
                if clinic is None or item is None:
                    continue
                if db.execute(
                    "SELECT 1 FROM messages WHERE external_id = ?", (item["external_id"],)
                ).fetchone():
                    continue
                case_id = cases.find_or_create(db, clinic["id"], item["phone"])
                now = config.stamp()
                message_id = db.execute(
                    """INSERT INTO messages (clinic_id, case_id, direction, kind, author, text,
                       status, note, external_id, created_at)
                       VALUES (?, ?, 'in', 'chat', 'patient', ?, 'received', ?, ?, ?)""",
                    (clinic["id"], case_id, item["text"], item["note"], item["external_id"], now),
                ).lastrowid
                db.execute("UPDATE cases SET last_in_at = ? WHERE id = ?", (now, case_id))
                if item["data"] is not None:
                    case = cases.get(db, clinic["id"], case_id)
                    try:
                        file_id = storage.save(db, case, item["data"], "chat", message_id)
                    except storage.NotAPicture:
                        db.execute(
                            "UPDATE messages SET note = ? WHERE id = ?",
                            (words.NOT_READABLE, message_id),
                        )
                    else:
                        name = db.execute(
                            "SELECT stored_name FROM files WHERE id = ?", (file_id,)
                        ).fetchone()["stored_name"]
                        saved_names.append(name)
                stored.append((case_id, message_id))
    except Exception as error:
        storage.remove(saved_names)
        log.error("the webhook could not store messages: %s", type(error).__name__)
        return 0
    for case_id, message_id in stored:
        bot.handle(db, case_id, message_id)
    return len(stored)


async def _read_body(request: Request) -> bytes | None:
    """The raw body, or None when it is larger than the limit. Stops reading at the limit."""
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared) > MAX_BODY_BYTES:
        return None
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            return None
    return bytes(body)


def _work(payload) -> None:
    db = connect()
    try:
        process(db, payload)
    except Exception as error:  # noqa: BLE001 - WhatsApp must always get its 200
        log.error("the webhook failed: %s", type(error).__name__)
    finally:
        db.close()


@router.get("/webhooks/whatsapp")
def verify(request: Request):
    """Meta's one-time check when the webhook is registered."""
    query = request.query_params
    challenge = query.get("hub.challenge", "")
    if (
        query.get("hub.mode") == "subscribe"
        and _token_ok(config.get("WHATSAPP_VERIFY_TOKEN"), query.get("hub.verify_token"))
        and 0 < len(challenge) <= 200
    ):
        return PlainTextResponse(challenge)
    return PlainTextResponse("Refused.", status_code=403)


@router.post("/webhooks/whatsapp")
async def receive(request: Request, background: BackgroundTasks):
    secret = config.get("WHATSAPP_APP_SECRET")
    if not secret:
        return PlainTextResponse("Refused.", status_code=403)
    body = await _read_body(request)
    if body is None:
        return PlainTextResponse("Too large.", status_code=413)
    if not signature_ok(secret, body, request.headers.get("x-hub-signature-256")):
        return PlainTextResponse("Refused.", status_code=403)
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        return JSONResponse({"ok": True})
    background.add_task(_work, payload)  # runs in the threadpool after the answer
    return JSONResponse({"ok": True})
