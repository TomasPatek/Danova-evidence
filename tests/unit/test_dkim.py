"""Bank notifications are trusted only with a valid DKIM signature of the bank."""

from __future__ import annotations

from pathlib import Path

import dkim
import dns.resolver
import pytest

from app.mail import dkim as app_dkim
from app.mail.dkim import DkimTemporaryError, signed_by
from tests import dkim_helper

SAMPLE = Path(__file__).parents[1] / "fixtures" / "airbank" / "prichozi-uhrada.eml"


def raw() -> bytes:
    return SAMPLE.read_bytes()


def test_valid_signature_of_the_bank() -> None:
    assert signed_by(dkim_helper.sign(raw()), "airbank.cz", dkim_helper.dns)


def test_signature_of_a_subdomain_is_accepted() -> None:
    assert signed_by(dkim_helper.sign(raw(), "info.airbank.cz"), "airbank.cz", dkim_helper.dns)


def test_unsigned_mail_is_refused() -> None:
    assert not signed_by(raw(), "airbank.cz", dkim_helper.dns)


@pytest.mark.parametrize("domain", ["evil.cz", "notairbank.cz", "airbank.cz.evil.cz"])
def test_signature_of_another_domain_is_refused(domain: str) -> None:
    assert not signed_by(dkim_helper.sign(raw(), domain), "airbank.cz", dkim_helper.dns)


def test_altered_body_is_refused() -> None:
    signed = dkim_helper.sign(raw())
    forged = signed.replace(b"4 100,00", b"9 100,00")
    assert forged != signed
    assert not signed_by(forged, "airbank.cz", dkim_helper.dns)


def test_signature_with_body_length_limit_is_refused() -> None:
    signed = dkim_helper.sign(raw(), length=True)
    assert not signed_by(signed, "airbank.cz", dkim_helper.dns)


def test_second_from_header_is_refused() -> None:
    signed = b"From: Air Bank <info@airbank.cz>\r\n" + dkim_helper.sign(raw())
    assert not signed_by(signed, "airbank.cz", dkim_helper.dns)


def test_unknown_key_is_refused() -> None:
    assert not signed_by(dkim_helper.sign(raw()), "airbank.cz", lambda name, timeout=5: None)


def test_dns_timeout_is_temporary() -> None:
    def timeout(name: bytes, timeout: int = 5) -> bytes | None:
        raise dkim.DnsTimeoutError("timeout")

    with pytest.raises(DkimTemporaryError):
        signed_by(dkim_helper.sign(raw()), "airbank.cz", timeout)


def test_garbage_is_refused() -> None:
    assert not signed_by(b"\x00\xff not a mail", "airbank.cz", dkim_helper.dns)


@pytest.mark.parametrize(
    ("error", "temporary"),
    [
        (dns.resolver.NoNameservers(), True),  # SERVFAIL
        (dns.resolver.LifetimeTimeout(timeout=10, errors={}), True),
        (dns.resolver.NXDOMAIN(), False),  # the key does not exist
    ],
)
def test_dns_errors_of_the_default_lookup(
    monkeypatch: pytest.MonkeyPatch, error: Exception, temporary: bool
) -> None:
    def resolve(*args: object, **kwargs: object) -> None:
        raise error

    monkeypatch.setattr(app_dkim.dns.resolver, "resolve", resolve)
    signed = dkim_helper.sign(raw())
    if temporary:
        with pytest.raises(DkimTemporaryError):
            signed_by(signed, "airbank.cz")
    else:
        assert not signed_by(signed, "airbank.cz")
