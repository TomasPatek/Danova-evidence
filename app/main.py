"""Application factory. Run with ``uvicorn app.main:create_app --factory``."""

from __future__ import annotations

import logging
import mimetypes
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPStatus
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import Response

from app import __version__
from app.ares.client import AresClient, HttpAresClient
from app.auth import LoginThrottle, PasswordStore
from app.config import ConfigError, FirmaConfig, Settings
from app.mail.imap import ImapMailbox
from app.mail.scheduler import MailboxFactory, start_scheduler
from app.mail.smtp import MailSender, SmtpSender
from app.passkeys import Passkeys, PasskeyStore
from app.received import backfill_internal_numbers
from app.storage import InvalidYearError, LockedYearError, Storage
from app.updates import Fetcher, fetch_latest_release
from app.web import (
    routes_auth,
    routes_backup,
    routes_bank,
    routes_contacts,
    routes_invoices,
    routes_jobs,
    routes_journal,
    routes_main,
    routes_passkeys,
    routes_receipts,
    routes_received,
    routes_reports,
    routes_wizard,
)
from app.web.security import AuthGateMiddleware, SecurityHeadersMiddleware
from app.web.templating import render

log = logging.getLogger("app")
mimetypes.add_type("application/manifest+json", ".webmanifest")

STATIC_DIR = Path(__file__).parent / "web" / "static"

GENERIC_MESSAGES = {
    400: "Adresa obsahuje neplatnou hodnotu.",
    404: "Stránka nebo záznam neexistuje.",
    405: "Tuto akci na této adrese nejde provést.",
}


def _phrase(status_code: int) -> str:
    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return ""


def create_app(
    settings: Settings | None = None,
    ares: AresClient | None = None,
    mailer: MailSender | None = None,
    mailbox_factory: MailboxFactory | None = None,
    update_fetch: Fetcher | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        scheduler = start_scheduler(
            app.state.settings,
            app.state.storage,
            app.state.mailbox_factory,
            app.state.update_fetch,
        )
        try:
            yield
        finally:
            if scheduler is not None:
                scheduler.shutdown(wait=False)

    app = FastAPI(
        lifespan=lifespan,
        title="Daňová evidence",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    app.state.storage = Storage(settings.data_dir)
    app.state.passwords = PasswordStore(settings.auth_path)
    app.state.passkeys = Passkeys(PasskeyStore(settings.passkeys_path), settings.public_url)
    app.state.throttle = LoginThrottle()
    # Ten wrong setup codes block further attempts for 15 minutes (the code is short).
    app.state.setup_throttle = LoginThrottle(
        per_client=routes_wizard.SETUP_MAX_ATTEMPTS, global_limit=routes_wizard.SETUP_MAX_ATTEMPTS
    )
    app.state.ares = ares or HttpAresClient()
    app.state.mailer = mailer or SmtpSender(settings)
    app.state.mailbox_factory = mailbox_factory or (lambda: ImapMailbox(settings))
    app.state.update_fetch = update_fetch or fetch_latest_release
    app.state.setup_token = settings.setup_token or secrets.token_hex(4).upper()

    settings.config_dir.mkdir(parents=True, exist_ok=True)
    settings.branding_dir.mkdir(parents=True, exist_ok=True)
    app.state.storage.ensure_layout()
    numbered = backfill_internal_numbers(app.state.storage)
    if numbered:
        log.info("Internal numbers given to %d confirmed received documents", numbered)

    try:
        FirmaConfig.load(settings.firma_path)
    except ConfigError as exc:
        # Pages explain it too; the log tells whoever starts the container.
        log.error("%s", exc)

    if not app.state.passwords.is_set():
        # Printed at WARNING so it is visible in `docker compose logs` by default.
        log.warning("První spuštění: kód pro nastavení hesla je %s", app.state.setup_token)

    # Middleware order: the last added runs first. Session must wrap the auth gate.
    app.add_middleware(AuthGateMiddleware)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="de_session",
        max_age=settings.session_max_age,
        same_site="strict",
        https_only=settings.cookie_secure,
    )
    app.add_middleware(SecurityHeadersMiddleware)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(routes_auth.router)
    app.include_router(routes_passkeys.router)
    app.include_router(routes_wizard.router)
    app.include_router(routes_contacts.router)
    app.include_router(routes_jobs.router)
    app.include_router(routes_invoices.router)
    app.include_router(routes_received.router)
    app.include_router(routes_receipts.router)
    app.include_router(routes_journal.router)
    app.include_router(routes_bank.router)
    app.include_router(routes_reports.router)
    app.include_router(routes_backup.router)
    app.include_router(routes_main.router)

    @app.exception_handler(LockedYearError)
    async def locked_year(request: Request, exc: LockedYearError) -> Response:
        return render(request, "chyba.html", status_code=409, message=str(exc), code=409)

    @app.exception_handler(InvalidYearError)
    async def invalid_year(request: Request, exc: InvalidYearError) -> Response:
        return render(
            request,
            "chyba.html",
            status_code=404,
            message=GENERIC_MESSAGES[404],
            code=404,
        )

    @app.exception_handler(ConfigError)
    async def config_error(request: Request, exc: ConfigError) -> Response:
        return render(request, "chyba.html", status_code=500, message=str(exc), code=500)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> Response:
        # Starlette's own errors (unknown address, wrong method) carry an English phrase.
        message = str(exc.detail)
        if message == _phrase(exc.status_code):
            message = GENERIC_MESSAGES.get(exc.status_code, "Požadavek se nepodařilo zpracovat.")
        response = render(
            request,
            "chyba.html",
            status_code=exc.status_code,
            message=message,
            code=exc.status_code,
        )
        for name, value in (exc.headers or {}).items():
            response.headers[name] = value
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> Response:
        # A mistyped address (``/prehledy/abc.pdf``, ``?strana=abc``) gets the usual page,
        # not FastAPI's JSON. A bad part of the path means the record does not exist.
        in_path = any(e.get("loc", ("",))[0] == "path" for e in exc.errors())
        code = 404 if in_path else 400
        return render(
            request, "chyba.html", status_code=code, message=GENERIC_MESSAGES[code], code=code
        )

    return app
