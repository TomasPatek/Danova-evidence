"""Passkeys: login on the login page, registration and removal in Nastavení."""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, RedirectResponse, Response

from app.passkeys import PasskeyError, Passkeys
from app.web.routes_auth import log_in, safe_next
from app.web.security import verify_csrf

log = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(verify_csrf)])

SESSION_PENDING = "passkey"
MAX_BODY_BYTES = 64 * 1024


def _passkeys(request: Request) -> Passkeys:
    passkeys: Passkeys = request.app.state.passkeys
    if not passkeys.enabled:
        raise HTTPException(status_code=404)
    return passkeys


async def _json(request: Request) -> dict[str, Any]:
    # Reachable without login, so the size is limited while reading.
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Požadavek je příliš velký.")
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("klic"), dict):
        raise HTTPException(status_code=400, detail="Neplatný požadavek.")
    return data


def _options(request: Request, result: tuple[str, dict[str, Any]]) -> Response:
    text, request.session[SESSION_PENDING] = result
    return Response(text, media_type="application/json")


def _refused(exc: PasskeyError) -> Response:
    return JSONResponse({"chyba": str(exc)}, status_code=400)


@router.post("/prihlaseni/passkey/moznosti")
def login_options(request: Request) -> Response:
    return _options(request, _passkeys(request).login_options())


@router.post("/prihlaseni/passkey")
async def login(request: Request) -> Response:
    passkeys = _passkeys(request)
    data = await _json(request)
    pending = request.session.pop(SESSION_PENDING, None)
    try:
        passkey = await run_in_threadpool(passkeys.login, data["klic"], pending)
    except PasskeyError as exc:
        log.warning("Failed passkey login")
        return _refused(exc)
    log_in(request)
    log.info("User logged in with passkey %s", passkey.id[:8])
    target = data.get("next")
    return JSONResponse({"url": safe_next(target if isinstance(target, str) else None)})


@router.post("/nastaveni/passkey/moznosti")
def registration_options(request: Request) -> Response:
    return _options(request, _passkeys(request).registration_options())


@router.post("/nastaveni/passkey")
async def register(request: Request) -> Response:
    passkeys = _passkeys(request)
    data = await _json(request)
    pending = request.session.pop(SESSION_PENDING, None)
    name = data.get("nazev")
    try:
        passkey = await run_in_threadpool(
            passkeys.register, data["klic"], pending, name if isinstance(name, str) else ""
        )
    except PasskeyError as exc:
        return _refused(exc)
    log.info("Passkey %s added", passkey.id[:8])
    return JSONResponse({"url": "/nastaveni?ulozeno=1#passkey"})


@router.post("/nastaveni/passkey/smazat")
def remove(request: Request, id: Annotated[str, Form()] = "") -> Response:
    if request.app.state.passkeys.store.remove(id):
        log.info("Passkey %s removed", id[:8])
    return RedirectResponse("/nastaveni?ulozeno=1#passkey", status_code=303)
