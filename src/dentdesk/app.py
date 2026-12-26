"""The web application: the guard in front of every page, sign-in, and one router per part."""

import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from . import audit, auth, config
from .clinic import plan_routes, price_routes, quote_routes
from .db import connect, get_db
from .desk import board_routes, case_routes, settings_routes
from .patient import public_routes, simulator_routes, webhook_routes
from .web.render import page

# The only addresses that work without signing in. Everything else is closed, also new routes.
WEBHOOK_PREFIX = "/webhooks/"
PUBLIC_PREFIXES = (WEBHOOK_PREFIX, "/static/", "/privacy/", "/u/")
PUBLIC_PATHS = {"/login"}
CSP = (
    "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'none'"
)


def _hostname(value: str) -> str:
    try:
        return urlsplit(f"//{value}").hostname or ""
    except ValueError:
        return ""


def _refusal(request: Request) -> str | None:
    """Foreign Host and Origin headers. The webhook has its own signature check instead."""
    if request.url.path.startswith(WEBHOOK_PREFIX):
        return None
    host = request.headers.get("host", "")
    if _hostname(host) not in config.allowed_hosts():
        return "This address is not allowed."
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        try:
            origin = urlsplit(request.headers.get("origin", "")).netloc
        except ValueError:
            origin = ""
        if origin != host:
            return "This request did not come from this site."
    return None


def _user(token: str | None) -> auth.User | None:
    if not token:
        return None
    db = connect()
    try:
        return auth.user_for(db, token)
    finally:
        db.close()


def _is_public(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)


def create_app() -> FastAPI:
    app = FastAPI(title="Dental coordinator", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        refusal = _refusal(request)
        if refusal:
            return PlainTextResponse(refusal, status_code=403)
        path = request.url.path
        request.state.user = await run_in_threadpool(_user, request.cookies.get(auth.COOKIE))
        if request.state.user is None and not _is_public(path):
            return RedirectResponse("/login", status_code=303)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if not path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(HTTPException)
    async def problem(request: Request, error: HTTPException):
        return page(request, "problem.html", status_code=error.status_code, text=error.detail)

    @app.exception_handler(RequestValidationError)
    async def bad_form(request: Request, error: RequestValidationError):
        text = "Something in the form was missing or not valid. Go back and check it."
        return page(request, "problem.html", status_code=422, text=text)

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        if request.state.user:
            return RedirectResponse("/", status_code=303)
        return page(request, "login.html")

    @app.post("/login")
    def login(
        request: Request,
        username: str = Form(max_length=200),
        password: str = Form(max_length=1000),
        db: sqlite3.Connection = Depends(get_db),
    ):
        token = auth.sign_in(db, username, password)
        if token is None:
            error = (
                "The user name or the password is wrong. After five wrong tries the name is "
                "locked for 15 minutes."
            )
            return page(request, "login.html", status_code=401, error=error, username=username)
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(
            auth.COOKIE,
            token,
            max_age=auth.SESSION_HOURS * 3600,
            httponly=True,
            samesite="strict",
            secure=config.base_url().startswith("https://"),
        )
        return response

    @app.post("/logout")
    def logout(request: Request, db: sqlite3.Connection = Depends(get_db)):
        user = auth.current_user(request)
        auth.sign_out(db, request.cookies.get(auth.COOKIE, ""))
        with db:
            audit.record(db, user.clinic_id, user.id, "sign_out")
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(auth.COOKIE)
        return response

    app.mount(
        "/static", StaticFiles(directory=Path(__file__).parent / "web" / "static"), name="static"
    )
    for part in (
        webhook_routes,
        public_routes,
        simulator_routes,
        price_routes,
        quote_routes,
        plan_routes,
        board_routes,
        case_routes,
        settings_routes,
    ):
        app.include_router(part.router)
    return app
