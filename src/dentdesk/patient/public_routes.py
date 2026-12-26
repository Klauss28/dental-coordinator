"""Pages for patients, without a sign-in: the privacy notice and the private upload page.

The upload page shows nothing from the case: no name, no treatment, no earlier file, no count."""

import logging
import sqlite3
import tempfile
from dataclasses import dataclass

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from starlette.datastructures import UploadFile

from .. import audit, cases, config, notices, storage
from ..db import get_db
from ..web.render import page
from . import bot, links

log = logging.getLogger(__name__)
router = APIRouter()

MAX_FILES_IN_FORM = 20
MAX_BODY_BYTES = links.MAX_PICTURES * storage.MAX_BYTES + 1024 * 1024
LINK_MESSAGE = "[X-ray sent through the private link]"
LANGUAGE_LABELS = {"it": "Italiano", "fr": "Français", "en": "English"}

TEXTS = {
    "it": {
        "title": "Invio sicuro della radiografia",
        "intro": (
            "Qui può inviare la sua radiografia o le sue foto direttamente al dentista di "
            "{clinic}. Le immagini non passano da WhatsApp e le vede solo la clinica."
        ),
        "notice": "Leggere l'informativa sulla privacy",
        "consent": (
            "Acconsento a che {clinic} usi queste immagini, che sono dati sulla salute, per "
            "preparare il mio preventivo."
        ),
        "files": "Scelga le immagini (JPEG o PNG, al massimo 10 MB ciascuna)",
        "limit": "Con questo link si possono inviare al massimo 10 immagini.",
        "send": "Invia",
        "thanks": "Grazie! Le immagini sono arrivate alla clinica. Può chiudere questa pagina.",
        "again": "Se vuole, può inviarne altre.",
        "gone": "Questo link non funziona più. Chieda alla clinica di mandarle un nuovo link.",
        "languages": "Lingua",
        "no_consent": "Per inviare le immagini serve il suo consenso: spunti la casella.",
        "no_files": "Non ha scelto nessuna immagine.",
        "too_big": "L'invio è troppo grande. Mandi meno immagini alla volta.",
        "bad_form": "Non siamo riusciti a leggere l'invio. Riprovi.",
        "not_picture": "L'immagine {n} non è un JPEG o un PNG valido, quindi non è stata inviata.",
        "too_large": "L'immagine {n} è più grande di 10 MB, quindi non è stata inviata.",
        "over_limit": "L'immagine {n} non è stata inviata: il link accetta al massimo 10 immagini.",
        "full": "L'immagine {n} non è stata inviata: la clinica ha già il massimo di immagini.",
        "some_sent": "Le altre immagini sono arrivate alla clinica.",
    },
    "fr": {
        "title": "Envoi sécurisé de la radiographie",
        "intro": (
            "Vous pouvez envoyer ici votre radiographie ou vos photos directement au dentiste "
            "de {clinic}. Les images ne passent pas par WhatsApp et seule la clinique les voit."
        ),
        "notice": "Lire la politique de confidentialité",
        "consent": (
            "J'accepte que {clinic} utilise ces images, qui sont des données de santé, pour "
            "préparer mon devis."
        ),
        "files": "Choisissez les images (JPEG ou PNG, 10 Mo au maximum chacune)",
        "limit": "Ce lien permet d'envoyer 10 images au maximum.",
        "send": "Envoyer",
        "thanks": (
            "Merci ! Les images sont bien arrivées à la clinique. Vous pouvez fermer cette page."
        ),
        "again": "Si vous le souhaitez, vous pouvez en envoyer d'autres.",
        "gone": (
            "Ce lien ne fonctionne plus. Demandez à la clinique de vous envoyer un nouveau lien."
        ),
        "languages": "Langue",
        "no_consent": (
            "Pour envoyer les images, votre consentement est nécessaire : cochez la case."
        ),
        "no_files": "Vous n'avez choisi aucune image.",
        "too_big": "L'envoi est trop volumineux. Envoyez moins d'images à la fois.",
        "bad_form": "Nous n'avons pas pu lire l'envoi. Veuillez réessayer.",
        "not_picture": "L'image {n} n'est pas un JPEG ou un PNG valide : elle n'a pas été envoyée.",
        "too_large": "L'image {n} dépasse 10 Mo : elle n'a pas été envoyée.",
        "over_limit": "L'image {n} n'a pas été envoyée : le lien accepte 10 images au maximum.",
        "full": "L'image {n} n'a pas été envoyée : la clinique a déjà le maximum d'images.",
        "some_sent": "Les autres images sont bien arrivées à la clinique.",
    },
    "en": {
        "title": "Send your X-ray safely",
        "intro": (
            "Here you can send your X-ray or your photos straight to the dentist of {clinic}. "
            "The pictures do not go through WhatsApp, and only the clinic sees them."
        ),
        "notice": "Read the privacy notice",
        "consent": (
            "I agree that {clinic} uses these pictures, which are health data, to prepare my quote."
        ),
        "files": "Choose the pictures (JPEG or PNG, up to 10 MB each)",
        "limit": "This link takes 10 pictures at most.",
        "send": "Send",
        "thanks": "Thank you! The pictures reached the clinic. You can close this page.",
        "again": "If you like, you can send more.",
        "gone": "This link no longer works. Ask the clinic to send you a new link.",
        "languages": "Language",
        "no_consent": "To send the pictures we need your consent: tick the box.",
        "no_files": "You did not choose any picture.",
        "too_big": "The upload is too large. Send fewer pictures at a time.",
        "bad_form": "We could not read the upload. Please try again.",
        "not_picture": "Picture {n} is not a valid JPEG or PNG, so it was not sent.",
        "too_large": "Picture {n} is larger than 10 MB, so it was not sent.",
        "over_limit": "Picture {n} was not sent: this link takes 10 pictures at most.",
        "full": "Picture {n} was not sent: the clinic already holds the most pictures it can.",
        "some_sent": "The other pictures reached the clinic.",
    },
}
NOT_FOUND = {
    "it": "Questa pagina non esiste.",
    "fr": "Cette page n'existe pas.",
    "en": "This page does not exist.",
}


def _gone(request: Request, texts: dict[str, str]):
    """The same page for every link that does not work, in all three languages."""
    shown = [(code, texts[code]) for code in ("it", "fr", "en")]
    return page(request, "patient/gone.html", status_code=404, messages=shown)


@router.get("/privacy/{slug}")
def privacy(request: Request, slug: str, lang: str = "", db: sqlite3.Connection = Depends(get_db)):
    clinic = db.execute("SELECT * FROM clinics WHERE slug = ?", (slug[:100],)).fetchone()
    if clinic is None:
        return _gone(request, NOT_FOUND)
    lang = lang if lang in cases.LANGUAGES else "en"
    values = {
        "clinic": clinic["name"],
        "city": clinic["city"],
        "email": clinic["email"],
        "months": clinic["retention_months"],
        "xray": notices.PRIVACY_XRAY[lang][clinic["xray_by"]],
    }
    sections = [(head, text.format(**values)) for head, text in notices.PRIVACY[lang]]
    return page(
        request,
        "patient/privacy.html",
        lang=lang,
        clinic=clinic,
        title=notices.PRIVACY_TITLE[lang],
        draft_line=notices.PRIVACY_DRAFT[lang],
        sections=sections,
        languages=[(code, LANGUAGE_LABELS[code]) for code in cases.LANGUAGES],
        language_label=TEXTS[lang]["languages"],
    )


def _upload_page(
    request: Request,
    token: str,
    case: sqlite3.Row,
    db: sqlite3.Connection,
    status_code: int = 200,
    error: str = "",
    notice: str = "",
):
    texts = TEXTS[case["language"]]
    clinic = cases.clinic(db, case["clinic_id"])
    return page(
        request,
        "patient/upload.html",
        status_code=status_code,
        error=error or None,
        notice=notice or None,
        lang=case["language"],
        t=texts,
        clinic=clinic,
        token=token,
        needs_consent=case["consent_at"] is None,
        privacy_url=f"/privacy/{clinic['slug']}?lang={case['language']}",
        intro=texts["intro"].format(clinic=clinic["name"]),
        consent_text=texts["consent"].format(clinic=clinic["name"]),
    )


@router.get("/u/{token}")
def upload_page(request: Request, token: str, db: sqlite3.Connection = Depends(get_db)):
    found = links.lookup(db, token)
    if found is None:
        return _gone(request, {code: TEXTS[code]["gone"] for code in TEXTS})
    case = found[1]
    done = request.query_params.get("done") == "1"
    return _upload_page(
        request, token, case, db, notice=TEXTS[case["language"]]["thanks"] if done else ""
    )


async def _bounded_form(request: Request):
    """The form, read with a hard limit on the whole body whatever the headers say."""
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared) > MAX_BODY_BYTES:
        return "too_big"
    spool = tempfile.SpooledTemporaryFile(max_size=1024 * 1024)  # noqa: SIM115
    try:
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_BODY_BYTES:
                return "too_big"
            spool.write(chunk)
        spool.seek(0)

        async def replay():
            data = spool.read(64 * 1024)
            return {"type": "http.request", "body": data, "more_body": bool(data)}

        again = Request(request.scope, replay)
        return await again.form(max_files=MAX_FILES_IN_FORM, max_fields=MAX_FILES_IN_FORM)
    except Exception as error:  # noqa: BLE001 - a broken form is the patient's problem, not a 500
        log.error("an upload form could not be read: %s", type(error).__name__)
        return "bad_form"
    finally:
        spool.close()


@dataclass
class Stored:
    message_id: int | None
    saved: int
    problems: list[tuple[str, int]]  # (kind, number of the picture as the patient counts)


class LinkEnded(Exception):
    pass


def _store(
    db: sqlite3.Connection, link_id: int, consent: bool, blobs: list[tuple[int, bytes]]
) -> Stored:
    """Everything in one transaction. A picture file written to the disk is removed again when
    the transaction fails."""
    names: list[str] = []
    db.execute("BEGIN IMMEDIATE")
    try:
        link = db.execute("SELECT * FROM upload_links WHERE id = ?", (link_id,)).fetchone()
        case = links.case_of(db, link) if link else None
        if case is None:
            raise LinkEnded
        if consent:
            if case["consent_at"] is None:
                cases.give_consent(db, case["id"], "upload")
                audit.record(db, case["clinic_id"], None, "consent", case["id"])
        elif case["consent_at"] is None:
            raise LinkEnded
        room = links.MAX_PICTURES - link["uploads"]
        message_id, saved, problems = None, 0, []
        for number, data in blobs:
            if saved >= room:
                problems.append(("over_limit", number))
                continue
            if len(data) > storage.MAX_BYTES:
                problems.append(("too_large", number))
                continue
            if storage.media_type(data) is None:
                problems.append(("not_picture", number))
                continue
            if message_id is None:
                message_id = db.execute(
                    """INSERT INTO messages (clinic_id, case_id, direction, kind, author, text,
                       status, created_at)
                       VALUES (?, ?, 'in', 'chat', 'patient', ?, 'received', ?)""",
                    (case["clinic_id"], case["id"], LINK_MESSAGE, config.stamp()),
                ).lastrowid
            try:
                file_id = storage.save(db, case, data, "link", message_id)
            except storage.NotAPicture:
                problems.append(("full", number))
                continue
            names.append(
                db.execute("SELECT stored_name FROM files WHERE id = ?", (file_id,)).fetchone()[0]
            )
            saved += 1
        if saved:
            db.execute(
                "UPDATE upload_links SET uploads = uploads + ? WHERE id = ?", (saved, link_id)
            )
            db.execute("UPDATE cases SET last_in_at = ? WHERE id = ?", (config.stamp(), case["id"]))
        db.commit()
    except BaseException:
        db.rollback()
        storage.remove(names)
        raise
    return Stored(message_id if saved else None, saved, problems)


@router.post("/u/{token}")
async def upload(request: Request, token: str, db: sqlite3.Connection = Depends(get_db)):
    found = await run_in_threadpool(links.lookup, db, token)
    if found is None:
        return _gone(request, {code: TEXTS[code]["gone"] for code in TEXTS})
    link, case = found
    texts = TEXTS[case["language"]]

    def again(message: str, status: int = 400, notice: str = ""):
        return _upload_page(
            request, token, case, db, status_code=status, error=message, notice=notice
        )

    form = await _bounded_form(request)
    if isinstance(form, str):
        return again(texts[form], 413 if form == "too_big" else 400)
    try:
        agreed = form.get("consent") in ("1", "on", "yes")
        pictures = [
            item
            for item in form.getlist("pictures")
            if isinstance(item, UploadFile) and item.filename and item.size
        ]
        if case["consent_at"] is None and not agreed:
            return again(texts["no_consent"])
        if not pictures:
            return again(texts["no_files"])
        blobs = []
        for number, item in enumerate(pictures, 1):
            blobs.append((number, await item.read(storage.MAX_BYTES + 1)))
    finally:
        await form.close()

    try:
        stored = await run_in_threadpool(_store, db, link["id"], agreed, blobs)
    except LinkEnded:
        return _gone(request, {code: TEXTS[code]["gone"] for code in TEXTS})
    if stored.message_id is not None:
        await run_in_threadpool(bot.handle, db, case["id"], stored.message_id)
    if not stored.problems:
        return RedirectResponse(f"/u/{token}?done=1", status_code=303)
    lines = [texts[kind].format(n=number) for kind, number in stored.problems]
    if stored.saved:
        lines.append(texts["some_sent"])
    return _upload_page(
        request,
        token,
        case,
        db,
        status_code=200 if stored.saved else 400,
        error=" ".join(lines),
    )
