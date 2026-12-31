"""Passkeys (WebAuthn) of the single user, kept in /config/passkeys.json.

Available only with PUBLIC_URL set: a passkey is bound to one https address. As soon as
one passkey is registered, the password alone no longer logs in. Way back when all
passkeys are lost: delete config/passkeys.json on the server.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.storage.atomic import atomic_write_text

CHALLENGE_TTL = 5 * 60
MAX_NAME_LENGTH = 60
RP_NAME = "Daňová evidence"
USER_NAME = "admin"


class PasskeyError(Exception):
    """The passkey was refused; the message is Czech and safe to show."""


@dataclass(frozen=True)
class Passkey:
    id: str  # base64url credential id
    public_key: str  # base64url COSE key
    sign_count: int
    name: str
    created: str  # ISO date


class PasskeyStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"user_id": "", "passkeys": []}
        # A damaged file raises: silently allowing the password again would be worse.
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("passkeys"), list):
            raise ValueError(f"{self.path} is damaged")
        return data

    def _write(self, data: dict[str, Any]) -> None:
        atomic_write_text(self.path, json.dumps(data, ensure_ascii=False, indent=2))
        self.path.chmod(0o600)

    def all(self) -> list[Passkey]:
        return [Passkey(**p) for p in self._read()["passkeys"]]

    def any(self) -> bool:
        return bool(self.all())

    def get(self, credential_id: str) -> Passkey | None:
        return next((p for p in self.all() if p.id == credential_id), None)

    def user_id(self) -> bytes:
        """Stable random handle, so a device replaces its passkey instead of adding another."""
        with self._lock:
            data = self._read()
            if not data.get("user_id"):
                data["user_id"] = bytes_to_base64url(secrets.token_bytes(32))
                self._write(data)
            return base64url_to_bytes(data["user_id"])

    def add(self, passkey: Passkey) -> None:
        with self._lock:
            data = self._read()
            if any(p["id"] == passkey.id for p in data["passkeys"]):
                raise PasskeyError("Tento přístupový klíč už je přidaný.")
            data["passkeys"].append(asdict(passkey))
            self._write(data)

    def remove(self, credential_id: str) -> bool:
        with self._lock:
            data = self._read()
            kept = [p for p in data["passkeys"] if p["id"] != credential_id]
            removed = len(kept) < len(data["passkeys"])
            if removed:
                data["passkeys"] = kept
                self._write(data)
            return removed

    def set_sign_count(self, credential_id: str, count: int) -> None:
        with self._lock:
            data = self._read()
            for p in data["passkeys"]:
                if p["id"] == credential_id and p["sign_count"] != count:
                    p["sign_count"] = count
                    self._write(data)


class Passkeys:
    """Registration and login ceremonies for one public address."""

    def __init__(self, store: PasskeyStore, public_url: str) -> None:
        self.store = store
        self.origin = public_url
        self.rp_id = urlsplit(public_url).hostname or ""
        # Challenges travel in the signed session cookie, which can be replayed.
        # Remembering the used ones makes each valid only once.
        self._used: dict[str, float] = {}
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.rp_id)

    @property
    def required(self) -> bool:
        """A passkey exists, so the password alone must not log in.

        Deliberately independent of PUBLIC_URL: losing that setting must not quietly
        bring the password back.
        """
        return self.store.any()

    def registration_options(self) -> tuple[str, dict[str, Any]]:
        options = generate_registration_options(
            rp_id=self.rp_id,
            rp_name=RP_NAME,
            user_name=USER_NAME,
            user_display_name=RP_NAME,
            user_id=self.store.user_id(),
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED,
                user_verification=UserVerificationRequirement.REQUIRED,
            ),
            exclude_credentials=[
                PublicKeyCredentialDescriptor(id=base64url_to_bytes(p.id)) for p in self.store.all()
            ],
        )
        return options_to_json(options), _pending("registrace", options.challenge)

    def register(self, credential: dict[str, Any], pending: object, name: str) -> Passkey:
        challenge = self._challenge("registrace", pending)
        try:
            result = verify_registration_response(
                credential=credential,
                expected_challenge=base64url_to_bytes(challenge),
                expected_rp_id=self.rp_id,
                expected_origin=self.origin,
                require_user_verification=True,
            )
        except (WebAuthnException, ValueError, KeyError, TypeError) as exc:
            raise PasskeyError("Přístupový klíč se nepodařilo ověřit. Zkuste to znovu.") from exc
        self._use(challenge)
        passkey = Passkey(
            id=bytes_to_base64url(result.credential_id),
            public_key=bytes_to_base64url(result.credential_public_key),
            sign_count=result.sign_count,
            name=name.strip()[:MAX_NAME_LENGTH] or "Přístupový klíč",
            created=date.today().isoformat(),
        )
        self.store.add(passkey)
        return passkey

    def login_options(self) -> tuple[str, dict[str, Any]]:
        # No list of credentials: this page is public and must not reveal them.
        options = generate_authentication_options(
            rp_id=self.rp_id, user_verification=UserVerificationRequirement.REQUIRED
        )
        return options_to_json(options), _pending("prihlaseni", options.challenge)

    def login(self, credential: dict[str, Any], pending: object) -> Passkey:
        challenge = self._challenge("prihlaseni", pending)
        credential_id = credential.get("id")
        passkey = self.store.get(credential_id) if isinstance(credential_id, str) else None
        if passkey is None:
            raise PasskeyError("Tento přístupový klíč aplikace nezná.")
        try:
            result = verify_authentication_response(
                credential=credential,
                expected_challenge=base64url_to_bytes(challenge),
                expected_rp_id=self.rp_id,
                expected_origin=self.origin,
                credential_public_key=base64url_to_bytes(passkey.public_key),
                credential_current_sign_count=passkey.sign_count,
                require_user_verification=True,
            )
        except (WebAuthnException, ValueError, KeyError, TypeError) as exc:
            raise PasskeyError("Přístupový klíč se nepodařilo ověřit. Zkuste to znovu.") from exc
        self._use(challenge)
        self.store.set_sign_count(passkey.id, result.new_sign_count)
        return passkey

    def _challenge(self, purpose: str, pending: object) -> str:
        expired = PasskeyError("Platnost požadavku vypršela. Zkuste to znovu.")
        if not isinstance(pending, dict) or pending.get("ucel") != purpose:
            raise expired
        value, issued = pending.get("vyzva"), pending.get("cas")
        if not isinstance(value, str) or not isinstance(issued, int | float):
            raise expired
        if not 0 <= time.time() - issued <= CHALLENGE_TTL:
            raise expired
        return value

    def _use(self, challenge: str) -> None:
        now = time.time()
        with self._lock:
            self._used = {c: t for c, t in self._used.items() if t > now - 2 * CHALLENGE_TTL}
            if challenge in self._used:
                raise PasskeyError("Platnost požadavku vypršela. Zkuste to znovu.")
            self._used[challenge] = now


def _pending(purpose: str, challenge: bytes) -> dict[str, Any]:
    return {"ucel": purpose, "vyzva": bytes_to_base64url(challenge), "cas": time.time()}
