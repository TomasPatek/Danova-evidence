"""Signing test mails with a throw-away DKIM key and answering its DNS lookup."""

from __future__ import annotations

import base64
from functools import cache

import dkim
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

SELECTOR = b"test"


@cache
def _key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def sign(raw: bytes, domain: str = "airbank.cz", length: bool = False) -> bytes:
    pem = _key().private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    header: bytes = dkim.sign(
        raw,
        SELECTOR,
        domain.encode(),
        pem,
        canonicalize=(b"relaxed", b"relaxed"),
        include_headers=[b"from", b"subject", b"date", b"message-id"],
        length=length,
    )
    return header + raw


def dns(name: bytes, timeout: int = 5) -> bytes | None:
    """TXT record of the test key, for any domain (the key of "the bank")."""
    if not name.startswith(SELECTOR + b"._domainkey."):
        return None
    der = (
        _key()
        .public_key()
        .public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    return b"v=DKIM1; k=rsa; p=" + base64.b64encode(der)
