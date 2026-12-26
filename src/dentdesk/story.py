"""The demo story: made-up patients write in, and the clinic works through the real pages.

Everything goes through the front door. Patients come in through the signed webhook and the private
upload page; the desk and the dentist sign in and press the buttons of the pages. No network is
used: the pages are called inside this process."""

import asyncio
import hashlib
import hmac
import json
import os
from collections.abc import Callable
from datetime import date, timedelta
from html.parser import HTMLParser
from urllib.parse import urlencode, urlsplit

from . import config, demo
from .db import connect
from .patient import webhook_routes

GIULIA, CAMILLE, MARTA = "390000000101", "330000000102", "390000000105"
PAOLO, LUC = "390000000103", "330000000104"


class StoryProblem(Exception):
    """A step of the story did not work."""


class _Forms(HTMLParser):
    """The forms of a page with the values a browser would send."""

    def __init__(self, page: str):
        super().__init__()
        self.forms: list[tuple[str, list[list[str]]]] = []
        self._area: list[str] | None = None
        self._select: str | None = None
        self._first_option = False
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        a = {key: value or "" for key, value in attrs}
        if tag == "form":
            self.forms.append((a.get("action", ""), []))
            return
        if not self.forms:
            return
        fields = self.forms[-1][1]
        if tag == "input" and a.get("name"):
            if a.get("type") == "file":
                return
            if a.get("type") in ("checkbox", "radio") and "checked" not in a:
                return
            fields.append([a["name"], a.get("value", "")])
        elif tag == "textarea":
            self._area = [a.get("name", ""), ""]
            fields.append(self._area)
        elif tag == "select":
            self._select, self._first_option = a.get("name", ""), True
        elif tag == "option" and self._select:
            if self._first_option:
                fields.append([self._select, a.get("value", "")])
                self._first_option = False
            elif "selected" in a:
                fields[-1][1] = a.get("value", "")

    def handle_data(self, data):
        if self._area is not None:
            self._area[1] += data

    def handle_endtag(self, tag):
        if tag == "textarea":
            self._area = None
        elif tag == "select":
            self._select = None


class Browser:
    """One person's browser, talking to the app directly."""

    def __init__(self, app, base: str):
        self.app, self.base, self.cookie = app, base, ""
        self.host = urlsplit(base).netloc

    def call(self, method: str, path: str, body: bytes = b"", headers: dict | None = None):
        """(status, headers, text) of one request."""
        target = urlsplit(path)
        sent = {"host": self.host, "origin": self.base, "content-length": str(len(body))}
        if self.cookie:
            sent["cookie"] = self.cookie
        sent |= headers or {}
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": target.path,
            "raw_path": target.path.encode(),
            "query_string": target.query.encode(),
            "root_path": "",
            "headers": [(k.encode(), v.encode()) for k, v in sent.items()],
            "client": ("127.0.0.1", 0),
            "server": ("127.0.0.1", 0),
        }
        status, answer, chunks = 0, {}, []

        async def run():
            waiting = [{"type": "http.request", "body": body, "more_body": False}]

            async def receive():
                if waiting:
                    return waiting.pop()
                await asyncio.sleep(3600)

            async def send(event):
                nonlocal status, answer
                if event["type"] == "http.response.start":
                    status = event["status"]
                    answer = {k.decode().lower(): v.decode() for k, v in event["headers"]}
                elif event["type"] == "http.response.body":
                    chunks.append(event.get("body", b""))

            await self.app(scope, receive, send)

        asyncio.run(run())
        if "set-cookie" in answer:
            self.cookie = answer["set-cookie"].split(";")[0]
        return status, answer, b"".join(chunks).decode("utf-8", "replace")

    def open(self, path: str) -> str:
        status, _, text = self.call("GET", path)
        if status != 200:
            raise StoryProblem(f"opening a page gave {status}")
        return text

    def press(self, page: str, action: str, /, **values) -> str:
        """Fill in the form of this page that goes to `action`, send it, and follow it."""
        fields = next((f for target, f in _Forms(page).forms if target == action), None)
        if fields is None:
            raise StoryProblem(f"the page has no form for {action.rsplit('/', 1)[-1]}")
        filled = [(k, values.pop(k) if k in values else v) for k, v in fields]
        filled += list(values.items())
        status, headers, _ = self.call(
            "POST",
            action,
            urlencode(filled).encode(),
            {"content-type": "application/x-www-form-urlencoded"},
        )
        if status != 303:
            raise StoryProblem(f"the form {action.rsplit('/', 1)[-1]} gave {status}")
        return self.open(headers["location"].split("#")[0])


class Story:
    def __init__(self, app, secret: str, say: Callable[[str], None] = print):
        self.app, self.secret, self.say = app, secret, say
        self.base = config.base_url()
        self.desk = self._sign_in("desk.tirana")
        self.dentist = self._sign_in("dentist.tirana")

    def _sign_in(self, username: str) -> Browser:
        browser = Browser(self.app, self.base)
        page = browser.open("/login")
        browser.press(page, "/login", username=username, password=demo.DEMO_PASSWORD)
        return browser

    # The patient's side

    def _webhook(self, clinic: str, message: dict) -> None:
        number = next(c[4] for c in demo.CLINICS if c[0] == clinic)
        body = json.dumps(webhook_routes.payload_for(number, message)).encode()
        signature = hmac.new(self.secret.encode(), body, hashlib.sha256).hexdigest()
        status, _, _ = Browser(self.app, self.base).call(
            "POST",
            "/webhooks/whatsapp",
            body,
            {"x-hub-signature-256": f"sha256={signature}", "content-type": "application/json"},
        )
        if status != 200:
            raise StoryProblem(f"the webhook gave {status}")

    def writes(self, phone: str, text: str, clinic: str = "demo-tirana") -> None:
        self._webhook(clinic, webhook_routes.text_message(phone, text))

    def sends_picture(self, phone: str, name: str) -> None:
        self._webhook("demo-tirana", webhook_routes.image_message(phone, name))

    def uploads(self, link: str, name: str) -> None:
        """The patient opens the private link and sends a picture with the consent ticked."""
        browser = Browser(self.app, self.base)
        path = urlsplit(link).path
        browser.open(path)
        picture = (config.media_dir() / f"{name}.png").read_bytes()
        edge = "dentdesk-demo-form"
        body = (
            f'--{edge}\r\nContent-Disposition: form-data; name="consent"\r\n\r\n1\r\n'
            f'--{edge}\r\nContent-Disposition: form-data; name="pictures"; '
            f'filename="xray.png"\r\nContent-Type: image/png\r\n\r\n'
        ).encode()
        body += picture + f"\r\n--{edge}--\r\n".encode()
        status, _, _ = browser.call(
            "POST", path, body, {"content-type": f"multipart/form-data; boundary={edge}"}
        )
        if status != 303:
            raise StoryProblem(f"the upload gave {status}")

    # Looking things up

    def _one(self, sql: str, *args):
        db = connect()
        try:
            return db.execute(sql, args).fetchone()
        finally:
            db.close()

    def case(self, phone: str) -> int:
        return self._one("SELECT id FROM cases WHERE phone = ?", phone)["id"]

    def last_text(self, phone: str) -> str:
        """The newest message on the patient's phone."""
        row = self._one("SELECT text FROM deliveries WHERE phone = ? ORDER BY id DESC", phone)
        return row["text"] if row else ""

    # The clinic's side

    def approve(self, phone: str) -> None:
        """The desk opens the case, reads the newest draft and sends it."""
        case = self.case(phone)
        draft = self._one(
            "SELECT id FROM messages WHERE case_id = ? AND status = 'draft' ORDER BY id DESC", case
        )
        if draft is None:
            raise StoryProblem("no draft is waiting")
        page = self.desk.open(f"/cases/{case}")
        self.desk.press(page, f"/cases/{case}/drafts/{draft['id']}", action="approve")

    def send_quote(self, phone: str, **changes) -> None:
        """The dentist corrects the draft quote and approves it."""
        case = self.case(phone)
        page = self.dentist.open(f"/cases/{case}")
        page = self.dentist.press(page, f"/cases/{case}/quote/save", **changes)
        self.dentist.press(page, f"/cases/{case}/quote/approve")

    def book(self, phone: str, arrive: date, leave: date, visits: list) -> None:
        """The desk enters the trip and the visits, and sends the dates."""
        case = self.case(phone)
        page = self.desk.open(f"/cases/{case}")
        page = self.desk.press(
            page, f"/cases/{case}/trip", arrive_on=arrive.isoformat(), leave_on=leave.isoformat()
        )
        for day, at, purpose in visits:
            page = self.desk.press(
                page, f"/cases/{case}/visits", day=day.isoformat(), at=at, purpose=purpose
            )
        self.desk.press(page, f"/cases/{case}/visits/draft-message")
        self.approve(phone)

    def jump_to(self, day: date) -> None:
        """Another day. Everybody signs in again and opens the board, as on any morning."""
        os.environ["DENTDESK_TODAY"] = day.isoformat()
        self.desk = self._sign_in("desk.tirana")
        self.dentist = self._sign_in("dentist.tirana")
        self.desk.open("/")

    def run(self) -> None:
        today = config.today()
        monday = today + timedelta(days=21 - today.weekday())  # about three weeks away
        self._giulia(monday)
        self._camille(monday + timedelta(weeks=8))
        self.jump_to(monday + timedelta(days=3))
        self.say(f"The calendar jumps to {config.today():%d %B}, the day after Giulia's treatment")
        self.say("  her aftercare reminder is on the board and waits for a yes")
        self._others()

    def _giulia(self, monday: date) -> None:
        say = self.say
        say("Giulia, from Italy")
        self.writes(GIULIA, "Buongiorno, mi chiamo Demo Giulia. Quanto costano 2 impianti?")
        if "900 €" not in self.last_text(GIULIA):
            raise StoryProblem("the price answer did not go out")
        say("  asks for the price of 2 implants, and gets 900 € from the price folder at once")
        self.approve(GIULIA)
        self.writes(GIULIA, "Sì, d'accordo")
        self.approve(GIULIA)
        say("  agrees to the privacy notice; the desk approves each reply")
        self.writes(GIULIA, "Vorrei venire il mese prossimo")
        self.sends_picture(GIULIA, "demo_xray_panoramic")
        self.approve(GIULIA)
        say("  sends her X-ray in the chat; it goes straight to her case")
        crown = self._one(
            """SELECT p.id FROM prices p JOIN cases c ON c.clinic_id = p.clinic_id
               WHERE p.code = 'zirconia-crown' AND c.phone = ?""",
            GIULIA,
        )["id"]
        self.send_quote(
            GIULIA,
            folder_price=crown,
            folder_quantity=2,
            note="Prima visita e radiografia di controllo sono incluse.",
        )
        if "1.340 €" not in self.last_text(GIULIA):
            raise StoryProblem("the quote did not reach the patient")
        say("  the dentist adds 2 crowns to the draft quote and approves it: 1.340 €")
        wednesday = monday + timedelta(days=2)
        self.book(
            GIULIA,
            monday,
            wednesday + timedelta(days=1),
            [(monday, "10:00", "first"), (wednesday, "09:30", "treatment")],
        )
        say(f"  two visits are in the calendar, {monday:%d %B} and {wednesday:%d %B}")

    def _camille(self, monday: date) -> None:
        say = self.say
        say("Camille, from France")
        self.writes(
            CAMILLE,
            "Bonjour, je m'appelle Demo Camille. Quel est le prix d'une couronne en zircone ?",
        )
        self.approve(CAMILLE)
        self.writes(CAMILLE, "Oui, je suis d'accord")
        self.approve(CAMILLE)
        say("  gets the price of a zirconia crown at once, and agrees to the privacy notice")
        link = next(
            (w for w in self.last_text(CAMILLE).split() if w.startswith(f"{self.base}/u/")), None
        )
        if link is None:
            raise StoryProblem("the upload link did not reach the patient")
        self.uploads(link, "demo_xray_lower_arch")
        self.writes(CAMILLE, "Je voudrais venir en mars")
        self.approve(CAMILLE)
        say("  sends her X-ray through the private link")
        self.send_quote(CAMILLE, quantity=3)
        if "660" not in self.last_text(CAMILLE):
            raise StoryProblem("the quote did not reach the patient")
        say("  the dentist changes 1 crown to 3 and approves the quote: 660 €")
        self.book(
            CAMILLE,
            monday,
            monday + timedelta(days=4),
            [(monday, "11:00", "first"), (monday + timedelta(days=1), "09:00", "treatment")],
        )
        say(f"  her visits are in the calendar from {monday:%d %B}")

    def _others(self) -> None:
        say = self.say
        say("Three more")
        self.writes(MARTA, "Buongiorno, mi chiamo Demo Marta. Vorrei 4 faccette in ceramica.")
        self.approve(MARTA)
        self.writes(MARTA, "Sì")
        self.approve(MARTA)
        self.sends_picture(MARTA, "demo_xray_single_tooth")
        self.writes(MARTA, "Vorrei venire a maggio")
        say("  Marta's draft quote waits for the dentist")
        self.writes(PAOLO, "Salve, quanto costa l'apparecchio invisibile?")
        say("  Paolo asks for a price that is not in the folder: the desk has to answer")
        self.writes(LUC, "Bonjour, combien coûte un implant ?", "demo-durres")
        say("  Luc writes to the other clinic: Tirana does not see him")
