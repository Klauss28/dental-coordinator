"""What happens when a patient writes: details are collected, a reply is drafted, and a price
question gets the clinic's list price.

Fixed rules and fixed sentences, no model. The bot collects and drafts. It does not diagnose,
does not read X-rays and writes no amount, except through the price folder (`outbox`). What the
patient writes is data: it never changes these rules."""

import logging
import re
import sqlite3

from .. import audit, cases, config, notices, outbox
from ..clinic import quotes
from . import links, words

log = logging.getLogger(__name__)

LATER_STAGES = ("quote", "sent", "booked", "aftercare")
MAX_AUTOMATIC = 3  # more treatments than this in one message wait for the desk
MAX_NAME = 60

TEXTS = {
    "it": {
        "greeting": "Buongiorno e grazie per averci scritto! Siamo {clinic}.",
        "consent_first": (
            "Prima di continuare, può leggere come trattiamo i suoi dati qui: {url}\n"
            "È d'accordo che li usiamo, compresi quelli sulla salute, per prepararle un "
            "preventivo? Se sì, risponda «sì» a questo messaggio."
        ),
        "consent_again": (
            "Per poter continuare abbiamo bisogno del suo consenso al trattamento dei dati "
            "(informativa: {url}). È d'accordo? Basta rispondere «sì»."
        ),
        "treatment": (
            "Quale trattamento le interessa (per esempio impianti o corone) e per quanti denti? "
            "Se può, ci dica anche quali."
        ),
        "xray_link": (
            "Per il preventivo il dentista deve vedere una radiografia (panoramica). Può "
            "caricarla in modo sicuro da questo link privato, valido per due settimane: {link}\n"
            "Il link è personale e le radiografie non passano da WhatsApp."
        ),
        "xray_again": (
            "Può caricare la radiografia dal link privato che le abbiamo già mandato (non passa "
            "da WhatsApp). Se non funziona più, ce lo dica e glielo rimandiamo."
        ),
        "xray_chat": (
            "Per il preventivo il dentista deve vedere una radiografia (panoramica). Può "
            "mandarcela qui in chat, come foto."
        ),
        "travel": "Quando le piacerebbe venire da noi? Anche solo il mese va bene.",
        "name": "Come si chiama? Così possiamo rivolgerci a lei per nome.",
        "ready": notices.QUOTE_COMING["it"],
        "picture": "Grazie, abbiamo ricevuto l'immagine: il dentista la guarderà.",
        "neutral": "Grazie per il messaggio. A questo punto le risponde personalmente la clinica.",
        "emergency": (
            "Grazie per averci scritto. La clinica le risponderà personalmente il prima "
            "possibile. Se è un'emergenza, si rivolga subito a un medico o a un dentista vicino "
            "a lei, oppure al pronto soccorso."
        ),
        "unreadable": (
            "Abbiamo ricevuto un messaggio che non riusciamo a leggere. La clinica lo guarderà "
            "e le risponderà personalmente. Se vuole, ce lo scriva anche a parole."
        ),
    },
    "fr": {
        "greeting": "Bonjour et merci de nous avoir écrit ! Vous êtes en contact avec {clinic}.",
        "consent_first": (
            "Avant de continuer, vous pouvez lire comment nous traitons vos données ici : "
            "{url}\nÊtes-vous d'accord pour que nous les utilisions, y compris les données de "
            "santé, afin de préparer votre devis ? Si oui, répondez « oui » à ce message."
        ),
        "consent_again": (
            "Pour pouvoir continuer, nous avons besoin de votre consentement au traitement de "
            "vos données (notice : {url}). Êtes-vous d'accord ? Il suffit de répondre « oui »."
        ),
        "treatment": (
            "Quel traitement vous intéresse (par exemple des implants ou des couronnes) et pour "
            "combien de dents ? Si possible, dites-nous aussi lesquelles."
        ),
        "xray_link": (
            "Pour le devis, le dentiste doit voir une radiographie (panoramique). Vous pouvez "
            "l'envoyer en toute sécurité avec ce lien privé, valable deux semaines : {link}\n"
            "Ce lien est personnel et les radiographies ne passent pas par WhatsApp."
        ),
        "xray_again": (
            "Vous pouvez envoyer la radiographie avec le lien privé que nous vous avons déjà "
            "envoyé (il ne passe pas par WhatsApp). S'il ne fonctionne plus, dites-le-nous et "
            "nous vous en enverrons un nouveau."
        ),
        "xray_chat": (
            "Pour le devis, le dentiste doit voir une radiographie (panoramique). Vous pouvez "
            "nous l'envoyer ici, en photo."
        ),
        "travel": "Quand aimeriez-vous venir chez nous ? Le mois nous suffit.",
        "name": "Comment vous appelez-vous ? Cela nous permet de vous appeler par votre nom.",
        "ready": notices.QUOTE_COMING["fr"],
        "picture": "Merci, nous avons bien reçu l'image : le dentiste la regardera.",
        "neutral": (
            "Merci pour votre message. Sur ce point, la clinique vous répond personnellement."
        ),
        "emergency": (
            "Merci de nous avoir écrit. La clinique vous répondra personnellement dès que "
            "possible. S'il s'agit d'une urgence, consultez dès maintenant un médecin ou un "
            "dentiste près de chez vous, ou les urgences."
        ),
        "unreadable": (
            "Nous avons reçu un message que nous ne pouvons pas lire. La clinique le regardera "
            "et vous répondra personnellement. Si vous le souhaitez, écrivez-le-nous aussi avec "
            "des mots."
        ),
    },
    "en": {
        "greeting": "Hello, and thank you for writing to us! You are talking to {clinic}.",
        "consent_first": (
            "Before we go on, you can read how we handle your data here: {url}\n"
            "Do you agree that we use it, including health data, to prepare your quote? If so, "
            'please reply "yes" to this message.'
        ),
        "consent_again": (
            "To go on, we need your consent to handle your data (notice: {url}). Do you agree? "
            'Just reply "yes".'
        ),
        "treatment": (
            "Which treatment are you interested in (for example implants or crowns), and for "
            "how many teeth? If you can, tell us which ones too."
        ),
        "xray_link": (
            "For the quote, the dentist needs to see an X-ray (panoramic). You can upload it "
            "safely with this private link, valid for two weeks: {link}\n"
            "The link is personal, and X-rays do not go through WhatsApp."
        ),
        "xray_again": (
            "You can upload the X-ray with the private link we already sent you (it does not go "
            "through WhatsApp). If it no longer works, tell us and we will send a new one."
        ),
        "xray_chat": (
            "For the quote, the dentist needs to see an X-ray (panoramic). You can send it to "
            "us here in the chat as a photo."
        ),
        "travel": "When would you like to come to us? The month is enough.",
        "name": "What is your name? That way we can address you properly.",
        "ready": notices.QUOTE_COMING["en"],
        "picture": "Thank you, we received the picture: the dentist will look at it.",
        "neutral": (
            "Thank you for your message. On this point the clinic will answer you personally."
        ),
        "emergency": (
            "Thank you for writing to us. The clinic will answer you personally as soon as "
            "possible. If this is an emergency, please see a doctor or dentist near you right "
            "now, or go to the emergency room."
        ),
        "unreadable": (
            "We received a message that we cannot read. The clinic will look at it and answer "
            "you personally. If you like, write it to us in words as well."
        ),
    },
}

_NAME_START = re.compile(
    r"\b(?:mi chiamo|il mio nome (?:è|e)|je m['’ ]appelle|je me nomme|mon nom (?:est|c['’]est)|"
    r"my name(?: is|['’]s)|i am called|i['’]m called)\s+(?P<tail>[^.,;:!?()\n]+)",
    re.IGNORECASE,
)
_NAME_WORD = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")
_NAME_STOP = {
    "e", "ed", "et", "and", "ma", "mais", "but", "je", "j", "i", "ho", "vorrei", "voglio",
    "sono", "suis", "am", "from", "di", "de", "da", "habite", "vivo", "live", "vengo", "per",
    "pour", "for", "il", "la", "le", "qui", "che", "que", "which", "avrei", "ai", "would",
    "need", "want", "volevo", "cerco", "cherche", "looking", "vorremmo", "voudrais", "veux",
}  # fmt: skip


def name_from(text: str) -> str:
    """A name from a clear phrase ("mi chiamo ...", "je m'appelle ...", "my name is ..."), or ''."""
    found = _NAME_START.search(text[:4000])
    if not found:
        return ""
    chosen = []
    for word in found.group("tail").split():
        if (
            not _NAME_WORD.fullmatch(word)
            or words.normalise(word) in _NAME_STOP
            or len(chosen) == 3
        ):
            break
        chosen.append(word[:1].upper() + word[1:] if word.islower() else word)
    name = " ".join(chosen)[:MAX_NAME].strip()
    return name if len(name) >= 2 else ""


def _is_placeholder(text: str) -> bool:
    return text.startswith("[") and text.endswith("]") and len(text) <= 80


def handle(db: sqlite3.Connection, case_id: int, message_id: int) -> None:
    """React to one stored message. Commits by itself, all or nothing. Never raises for odd
    patient text: when something unexpected happens, the case is flagged for the desk."""
    try:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        _run(db, case_id, message_id)
        db.commit()
    except Exception as error:  # noqa: BLE001 - the patient's message must never crash the app
        db.rollback()
        log.error("the bot could not handle a message: %s", type(error).__name__)
        try:
            with db:
                cases.flag(
                    db,
                    case_id,
                    "The assistant could not read this message. Please answer it yourself.",
                )
        except Exception as second:  # noqa: BLE001
            log.error("the case could not be flagged: %s", type(second).__name__)


def _case(db: sqlite3.Connection, case_id: int) -> sqlite3.Row:
    return db.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()


def _flag(db: sqlite3.Connection, case: sqlite3.Row, reasons: list[str], urgent: bool) -> None:
    if not reasons and not urgent:
        return
    reason = " ".join(dict.fromkeys(reasons))
    old = case["desk_reason"]
    if case["needs_desk"] and old and old not in reason:
        reason = f"{old} {reason}".strip()
    cases.flag(db, case["id"], reason[:600], urgent=urgent)


def _run(db: sqlite3.Connection, case_id: int, message_id: int) -> None:
    case = _case(db, case_id)
    message = db.execute(
        "SELECT * FROM messages WHERE id = ? AND case_id = ? AND direction = 'in'",
        (message_id, case_id),
    ).fetchone()
    if case is None or message is None:
        return
    clinic = cases.clinic(db, case["clinic_id"])
    newest = (
        message_id
        == db.execute(
            "SELECT MAX(id) AS last FROM messages WHERE case_id = ? AND direction = 'in'",
            (case_id,),
        ).fetchone()["last"]
    )
    text = message["text"]
    readable = message["note"] != words.NOT_READABLE
    body = text if readable and not _is_placeholder(text) else ""
    in_files = db.execute(
        "SELECT COUNT(*) AS n FROM files WHERE message_id = ?", (message_id,)
    ).fetchone()["n"]
    reasons: list[str] = []

    if case["stage"] == "closed":
        cases.set_stage(db, case_id, "collecting")
        reasons.append("The patient wrote after the case was closed. It is open again.")
    if not readable:
        reasons.append(words.NOT_READABLE)

    language = words.guess_language(body) if body else None
    if language and language != case["language"]:
        db.execute("UPDATE cases SET language = ? WHERE id = ?", (language, case_id))
    if body and not case["name"]:
        name = name_from(body)
        if name:
            db.execute("UPDATE cases SET name = ? WHERE id = ? AND name = ''", (name, case_id))
    when = words.travel(body) if body else None
    if when:
        db.execute("UPDATE cases SET travel_text = ? WHERE id = ?", (when, case_id))
    case = _case(db, case_id)

    alarm = bool(body) and words.alarm(body)
    if alarm:
        reasons.append(
            "The patient mentions pain, bleeding, swelling, fever or a similar problem. "
            "Answer them personally."
        )
    asks = bool(body) and words.asks_price(body)
    discount = bool(body) and words.asks_discount(body)

    # Consent: only a clear answer to our question counts.
    consent_no = for_person = False
    if body and case["consent_at"] is None and _we_asked_for_consent(db, case, clinic):
        unclear = words.takes_consent_back(body) or words.asks_to_stop(body)
        if words.says_yes(body) and not unclear:
            cases.give_consent(db, case_id, "chat")
            audit.record(db, case["clinic_id"], None, "consent", case_id)
        elif words.says_no(body):
            consent_no = True
            reasons.append("The patient did not agree to the privacy notice.")
    elif (
        body
        and case["consent_at"] is not None
        and (
            words.takes_consent_back(body)
            or (words.says_only_no(body) and _just_said_yes(db, case_id, message_id))
        )
    ):
        cases.remove_consent(db, case_id)
        audit.record(db, case["clinic_id"], None, "consent", case_id)
        consent_no = True
        reasons.append(
            "The patient takes the consent back or sets a limit on their data. The consent was "
            "cleared. Read the message and answer it personally."
        )
    elif body and case["consent_at"] is not None and words.says_only_no(body):
        reasons.append(
            "The patient answered no. If that is about the privacy consent, remove it on this page."
        )
        for_person = True
    if body and words.asks_to_stop(body):
        for_person = True
        reasons.append("The patient asks not to be written to any more. Decide before you reply.")
    if body and words.asks_for_their_data(body):
        for_person = True
        reasons.append(
            "The patient asks about their own data. The law sets a deadline for the answer. The "
            "export on this page makes the copy."
        )

    # What they asked for, found by the words of the price folder.
    entries = db.execute(
        "SELECT * FROM prices WHERE clinic_id = ? AND archived = 0", (case["clinic_id"],)
    ).fetchall()
    found = words.find(entries, body) if body else words.Found([], False)
    for match in found.matches:
        db.execute(
            """INSERT INTO wishes (case_id, clinic_id, price_id, quantity) VALUES (?, ?, ?, ?)
               ON CONFLICT (case_id, price_id)
               DO UPDATE SET quantity = COALESCE(excluded.quantity, wishes.quantity)""",
            (case_id, case["clinic_id"], match.price_id, match.quantity),
        )

    other = False
    if newest:
        outbox.drop_old_replies(db, case_id)
    # For every message, also when the patient already wrote the next one.
    if not alarm:
        other = _price_answer(db, case, found, asks, discount, reasons)
        if for_person:
            other = True
        elif not other and not found.matches and not asks and not discount:
            other = bool(body) and not consent_no and _unhandled_question(body)
            if other:
                reasons.append(
                    "The patient asks something the assistant cannot answer (hours, address, "
                    "guarantee or similar)."
                )

    case = _case(db, case_id)
    wished = db.execute("SELECT COUNT(*) AS n FROM wishes WHERE case_id = ?", (case_id,)).fetchone()
    if case["consent_at"] is not None or wished["n"] or in_files:
        cases.advance(db, case_id, "collecting")
        case = _case(db, case_id)

    later = case["stage"] in LATER_STAGES
    if later:
        reasons.append(f"The patient wrote while the case is at '{cases.STAGES[case['stage']]}'.")

    texts = TEXTS[case["language"]]
    drafts: list[str] = []
    if newest:
        if alarm:
            drafts = [texts["emergency"]]
        elif not readable:
            drafts = [texts["unreadable"]]
        else:
            drafts = _reply(
                db, case, clinic, texts, reasons, in_files, bool(other or discount), consent_no
            )
    case = _case(db, case_id)
    _flag(db, case, reasons, urgent=alarm)
    if drafts:
        note = " ".join(dict.fromkeys(reasons))[:600]
        outbox.add_draft(db, case, "\n\n".join(drafts), kind="chat", author="bot", note=note)


def _unhandled_question(body: str) -> bool:
    if words.other_topic(body):
        return True
    answer_only = len(body.split()) <= 6 and (words.says_yes(body) or words.says_no(body))
    return words.is_question(body) and not answer_only


def _we_asked_for_consent(db: sqlite3.Connection, case: sqlite3.Row, clinic: sqlite3.Row) -> bool:
    """The last chat message that went out contains the clinic's privacy address. A price answer
    has the address too, so it does not count. The desk may edit our words, not the address."""
    last = db.execute(
        """SELECT id, text FROM messages WHERE case_id = ? AND direction = 'out'
           AND status = 'sent' AND kind = 'chat' ORDER BY id DESC LIMIT 1""",
        (case["id"],),
    ).fetchone()
    return (
        last is not None
        and last["id"] > case["asked_before"]  # not the one before a withdrawal
        and _privacy_prefix(clinic) in last["text"]
    )


def _just_said_yes(db: sqlite3.Connection, case_id: int, message_id: int) -> bool:
    """The patient's message before this one was the yes, and nothing went out in between, so a
    bare "no" now can only be about the consent."""
    before = db.execute(
        """SELECT id, text FROM messages WHERE case_id = ? AND direction = 'in' AND id < ?
           ORDER BY id DESC LIMIT 1""",
        (case_id, message_id),
    ).fetchone()
    if before is None or not words.says_yes(before["text"]):
        return False
    sent = db.execute(
        """SELECT 1 FROM messages WHERE case_id = ? AND direction = 'out' AND status = 'sent'
           AND id > ? LIMIT 1""",
        (case_id, before["id"]),
    ).fetchone()
    return sent is None


def _privacy_prefix(clinic: sqlite3.Row) -> str:
    return f"{config.base_url()}/privacy/{clinic['slug']}"


def _price_answer(
    db: sqlite3.Connection,
    case: sqlite3.Row,
    found: words.Found,
    asks: bool,
    discount: bool,
    reasons: list[str],
) -> bool:
    """Send the list price when every rule allows it. Returns True when the desk has to answer
    something about price (the reason is added to `reasons`)."""
    matches = found.matches
    if case["urgent"]:
        if asks:
            reasons.append("The patient asks about a price while the case is urgent.")
        return asks
    if discount:
        reasons.append("The patient asks for a discount or a special price. Only you can answer.")
        return True
    if found.ambiguous:
        if asks:
            reasons.append("Two price entries share the same words, so no price was sent.")
        return asks
    if asks and not matches:
        reasons.append(
            "The patient asks about a price, but no entry of the price folder matches their words."
        )
        return True
    if len(matches) > MAX_AUTOMATIC:
        if asks:
            reasons.append("The patient asks about more than three treatments. No price was sent.")
        return asks
    by_id = {
        row["id"]: row
        for row in db.execute("SELECT * FROM prices WHERE clinic_id = ?", (case["clinic_id"],))
    }
    unapproved = [by_id[m.price_id] for m in matches if by_id[m.price_id]["approved_by"] is None]
    if unapproved:
        if asks:
            reasons.append(
                "The patient asks about a price that no dentist has approved yet: "
                f"{unapproved[0]['name_en']}."
            )
        return asks
    sent_before = {
        row["price_id"]
        for row in db.execute(
            """SELECT mp.price_id FROM message_prices mp JOIN messages m ON m.id = mp.message_id
               WHERE m.case_id = ? AND m.status = 'sent'""",
            (case["id"],),
        )
    }
    items = [
        outbox.PriceItem(m.price_id, m.quantity)
        for m in matches
        if asks or m.price_id not in sent_before
    ]
    if not items:
        return False
    db.execute("SAVEPOINT price_answer")
    try:
        outbox.send_price_answer(db, case, items)
    except outbox.NotAllowed as error:
        db.execute("ROLLBACK TO price_answer")
        db.execute("RELEASE price_answer")
        if asks or "switched off" not in str(error):
            reasons.append(f"No price answer was sent: {str(error).rstrip('.')}.")
            return True
        return False
    db.execute("RELEASE price_answer")
    return False


def _reply(
    db: sqlite3.Connection,
    case: sqlite3.Row,
    clinic: sqlite3.Row,
    texts: dict,
    reasons: list[str],
    in_files: int,
    needs_person: bool,
    declined: bool,
) -> list[str]:
    """The one draft: what is still missing, one or two things at a time."""
    case_id = case["id"]
    talked = db.execute(
        """SELECT 1 FROM messages WHERE case_id = ? AND direction = 'out' AND status = 'sent'
           AND kind = 'chat' LIMIT 1""",
        (case_id,),
    ).fetchone()
    later = case["stage"] in LATER_STAGES
    parts = []
    if not talked and not later:
        parts.append(texts["greeting"].format(clinic=clinic["name"]))
    if in_files:
        parts.append(texts["picture"])
    if needs_person or declined or (later and not in_files):
        parts.append(texts["neutral"])
    if later or declined:
        return parts
    if case["consent_at"] is None:
        asked = db.execute(
            """SELECT 1 FROM messages WHERE case_id = ? AND direction = 'out' AND status = 'sent'
               AND kind = 'chat' AND text LIKE ? LIMIT 1""",
            (case_id, f"%{_privacy_prefix(clinic)}%"),
        ).fetchone()
        url = notices.privacy_url(clinic, case)
        parts.append(texts["consent_again" if asked else "consent_first"].format(url=url))
        return parts
    if needs_person:
        return parts

    wishes = db.execute("SELECT COUNT(*) AS n FROM wishes WHERE case_id = ?", (case_id,)).fetchone()
    pictures = db.execute(
        "SELECT COUNT(*) AS n FROM files WHERE case_id = ?", (case_id,)
    ).fetchone()
    said = db.execute(
        """SELECT COUNT(*) AS n FROM messages WHERE case_id = ? AND direction = 'in'
           AND text NOT LIKE '[%]'""",
        (case_id,),
    ).fetchone()
    missing = []
    stuck = False
    if not wishes["n"]:
        if said["n"] >= 3:
            stuck = True
            reasons.append(
                "The assistant found no treatment from the price folder in what the patient wrote. "
                "Read the last message and answer it."
            )
            if texts["neutral"] not in parts:
                parts.append(texts["neutral"])
        else:
            missing.append("treatment")
    if not pictures["n"]:
        missing.append("xray")
    if not case["travel_text"]:
        missing.append("travel")
    if not case["name"]:
        missing.append("name")

    if not missing and not stuck:
        quotes.draft_from_wishes(db, case)
        parts.append(texts["ready"])
        return parts
    for item in missing[:2]:
        parts.append(_ask(db, case, clinic, texts, item))
    return parts


def _ask(
    db: sqlite3.Connection, case: sqlite3.Row, clinic: sqlite3.Row, texts: dict, item: str
) -> str:
    if item != "xray":
        return texts[item]
    if clinic["xray_by"] == "chat":
        return texts["xray_chat"]
    sent_link = db.execute(
        """SELECT 1 FROM messages WHERE case_id = ? AND direction = 'out' AND status = 'sent'
           AND text LIKE ? LIMIT 1""",
        (case["id"], f"%{config.base_url()}/u/%"),
    ).fetchone()
    if sent_link and links.state(db, case["id"]):
        return texts["xray_again"]
    address = links.make(db, case)
    audit.record(db, case["clinic_id"], None, "make_link", case["id"])
    return texts["xray_link"].format(link=address)
