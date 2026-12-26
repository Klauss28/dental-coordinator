"""The price folder page: list, edit, approve, archive, CSV, and the try-a-sentence box."""

import sqlite3

from fastapi import APIRouter, Depends, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from .. import auth, cases
from ..auth import User
from ..db import get_db
from ..notices import UNITS
from ..web.render import page
from . import prices

router = APIRouter()

TEXT_FIELDS = (
    "code",
    "unit",
    "price",
    "name_it",
    "name_fr",
    "name_en",
    "words_it",
    "words_fr",
    "words_en",
)


def _list(
    request: Request,
    db: sqlite3.Connection,
    user: User,
    status: int = 200,
    **extra,
) -> HTMLResponse:
    rows = prices.entries(db, user.clinic_id)
    summary = None
    query = request.query_params
    if query.get("done") == "imported" and all(
        query.get(k, "").isdigit() for k in ("added", "changed", "same")
    ):
        summary = (
            f"{int(query['added'])} added, {int(query['changed'])} changed, "
            f"{int(query['same'])} unchanged."
        )
    context = {
        "rows": rows,
        "archived": prices.entries(db, user.clinic_id, archived=True),
        "waiting": prices.waiting(rows),
        "shared": prices.shared_words(rows),
        "units": UNITS["en"],
        "missing": {row["id"]: prices.missing_words(row) for row in rows},
        "words": {
            row["id"]: {lang: prices.word_list(row[f"words_{lang}"]) for lang in prices.LANGS}
            for row in rows
        },
        "summary": summary,
        "clinic": cases.clinic(db, user.clinic_id),
        "try_text": "",
        "matches": None,
        "import_errors": [],
    }
    context.update(extra)
    return page(request, "clinic/prices.html", status_code=status, **context)


@router.get("/prices", response_class=HTMLResponse)
def show(
    request: Request, user: User = Depends(auth.current_user), db=Depends(get_db)
) -> HTMLResponse:
    return _list(request, db, user)


@router.get("/prices.csv")
def download(user: User = Depends(auth.current_user), db=Depends(get_db)) -> Response:
    """Also the example file: it holds the clinic's own entries in the format that is accepted."""
    data = prices.export_csv(prices.entries(db, user.clinic_id))
    slug = cases.clinic(db, user.clinic_id)["slug"]
    return Response(
        data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="prices-{slug}.csv"'},
    )


@router.post("/prices/import")
def upload(
    request: Request,
    file: UploadFile,
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
):
    data = file.file.read(prices.MAX_BYTES + 1)
    rows, problems = prices.parse_csv(data)
    if problems:
        return _list(request, db, user, status=400, import_errors=problems)
    try:
        with db:
            result = prices.import_rows(db, user, rows)
    except prices.Refused as error:
        return _list(request, db, user, status=409, error=str(error))
    return RedirectResponse(
        f"/prices?done=imported&added={result.added}&changed={result.changed}&same={result.same}",
        status_code=303,
    )


@router.post("/prices/try", response_class=HTMLResponse)
def try_sentence(
    request: Request,
    text: str = Form("", max_length=500),
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
) -> HTMLResponse:
    """Shows what a patient's sentence would match. Changes nothing."""
    from ..patient import words

    rows = prices.entries(db, user.clinic_id)
    by_id = {row["id"]: row for row in rows}
    try:
        found = words.match_prices(rows, text)
    except NotImplementedError:
        return _list(
            request,
            db,
            user,
            try_text=text,
            error="The matching of words is not built yet, so nothing can be tried.",
            status=501,
        )
    matches = [
        {
            "entry": by_id[match.price_id],
            "quantity": match.quantity,
            "phrase": match.phrase,
        }
        for match in found
        if match.price_id in by_id
    ]
    return _list(request, db, user, try_text=text, matches=matches)


@router.post("/prices/approve-all")
def approve_all(
    request: Request,
    seen: list[str] = Form(default=[]),
    user: User = Depends(auth.dentist_only),
    db=Depends(get_db),
):
    pairs = []
    for item in seen:
        left, _, right = item.partition(":")
        if left.isdigit() and right.isdigit():
            pairs.append((int(left), int(right)))
    try:
        with db:
            prices.approve_many(db, user, pairs)
    except prices.Refused as error:
        return _list(request, db, user, status=409, error=str(error))
    return RedirectResponse("/prices?done=approved", status_code=303)


def _form_page(
    request: Request,
    user: User,
    form: dict,
    entry: sqlite3.Row | None,
    problems: list[str],
    status: int = 200,
) -> HTMLResponse:
    return page(
        request,
        "clinic/price_form.html",
        status_code=status,
        form=form,
        entry=entry,
        problems=problems,
        units=UNITS["en"],
    )


def _values(row: sqlite3.Row | None) -> dict:
    if row is None:
        return {name: "" for name in TEXT_FIELDS} | {"unit": "tooth"}
    return {
        "code": row["code"],
        "unit": row["unit"],
        "price": prices.amount_text(row["price_cents"]),
        **{f"name_{lang}": row[f"name_{lang}"] for lang in prices.LANGS},
        **{f"words_{lang}": row[f"words_{lang}"] for lang in prices.LANGS},
    }


@router.get("/prices/new", response_class=HTMLResponse)
def new_form(request: Request, user: User = Depends(auth.current_user)) -> HTMLResponse:
    return _form_page(request, user, _values(None), None, [])


@router.post("/prices/new")
def new_save(
    request: Request,
    code: str = Form("", max_length=100),
    unit: str = Form("", max_length=20),
    price: str = Form("", max_length=30),
    name_it: str = Form("", max_length=300),
    name_fr: str = Form("", max_length=300),
    name_en: str = Form("", max_length=300),
    words_it: str = Form("", max_length=2000),
    words_fr: str = Form("", max_length=2000),
    words_en: str = Form("", max_length=2000),
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
):
    form = dict(
        zip(
            TEXT_FIELDS,
            (code, unit, price, name_it, name_fr, name_en, words_it, words_fr, words_en),
            strict=True,
        )
    )
    return _save(request, db, user, form, None)


@router.get("/prices/{price_id}/edit", response_class=HTMLResponse)
def edit_form(
    request: Request,
    price_id: int,
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
) -> HTMLResponse:
    row = prices.get(db, user.clinic_id, price_id)
    return _form_page(request, user, _values(row), row, [])


@router.post("/prices/{price_id}/edit")
def edit_save(
    request: Request,
    price_id: int,
    code: str = Form("", max_length=100),
    unit: str = Form("", max_length=20),
    price: str = Form("", max_length=30),
    name_it: str = Form("", max_length=300),
    name_fr: str = Form("", max_length=300),
    name_en: str = Form("", max_length=300),
    words_it: str = Form("", max_length=2000),
    words_fr: str = Form("", max_length=2000),
    words_en: str = Form("", max_length=2000),
    user: User = Depends(auth.current_user),
    db=Depends(get_db),
):
    row = prices.get(db, user.clinic_id, price_id)
    form = dict(
        zip(
            TEXT_FIELDS,
            (code, unit, price, name_it, name_fr, name_en, words_it, words_fr, words_en),
            strict=True,
        )
    )
    return _save(request, db, user, form, row)


def _save(request: Request, db, user: User, form: dict, row: sqlite3.Row | None):
    checked = prices.check(
        form["code"],
        form["unit"],
        form["price"],
        {lang: form[f"name_{lang}"] for lang in prices.LANGS},
        {lang: form[f"words_{lang}"] for lang in prices.LANGS},
    )
    if checked.entry is None:
        return _form_page(request, user, form, row, checked.problems, status=400)
    try:
        with db:
            if row is None:
                prices.create(db, user, checked.entry)
            else:
                prices.update(db, user, row["id"], checked.entry)
    except prices.Refused as error:
        return _form_page(request, user, form, row, [str(error)], status=409)
    return RedirectResponse("/prices?done=saved", status_code=303)


@router.post("/prices/{price_id}/approve")
def approve(
    request: Request,
    price_id: int,
    revision: int = Form(),
    user: User = Depends(auth.dentist_only),
    db=Depends(get_db),
):
    prices.get(db, user.clinic_id, price_id)
    try:
        with db:
            prices.approve(db, user, price_id, revision)
    except prices.Refused as error:
        return _list(request, db, user, status=409, error=str(error))
    return RedirectResponse("/prices?done=approved", status_code=303)


@router.post("/prices/{price_id}/archive")
def archive(
    price_id: int, user: User = Depends(auth.current_user), db=Depends(get_db)
) -> RedirectResponse:
    with db:
        prices.archive(db, user, price_id, True)
    return RedirectResponse("/prices?done=saved", status_code=303)


@router.post("/prices/{price_id}/restore")
def restore(
    price_id: int, user: User = Depends(auth.current_user), db=Depends(get_db)
) -> RedirectResponse:
    with db:
        prices.archive(db, user, price_id, False)
    return RedirectResponse("/prices?done=saved", status_code=303)
