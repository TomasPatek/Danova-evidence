"""DKIM check of bank notifications: the mail was really sent by the bank's domain.

The ``From`` header alone can be written by anyone. Without this check a forged
"Zvýšení zůstatku" mail with the variable symbol and amount of an open invoice would
mark the invoice as paid and write an income into the cash book.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import dkim
import dns.exception
import dns.rdatatype
import dns.resolver
from dkim.util import InvalidTagValueList, parse_tag_value

log = logging.getLogger(__name__)

DnsFunc = Callable[..., bytes | None]
DNS_TIMEOUT_S = 10


class DkimTemporaryError(Exception):
    """The DNS lookup of the signing key did not answer; try the message again later."""


def get_txt(name: bytes, timeout: float = DNS_TIMEOUT_S) -> bytes | None:
    """TXT record of ``name``; None when it does not exist, DnsTimeoutError when DNS fails.

    dkimpy's own lookup treats a failing DNS server like a missing key, which would turn
    a short outage into a rejected notification.
    """
    try:
        answer = dns.resolver.resolve(
            name.decode("ascii"), dns.rdatatype.TXT, raise_on_no_answer=False, lifetime=timeout
        )
    except dns.resolver.NXDOMAIN:
        return None
    except (dns.resolver.NoNameservers, dns.resolver.NoResolverConfiguration) as exc:
        raise dkim.DnsTimeoutError(type(exc).__name__) from exc
    except dns.exception.Timeout as exc:
        raise dkim.DnsTimeoutError(type(exc).__name__) from exc
    for rrset in answer.response.answer:
        if rrset.rdtype == dns.rdatatype.TXT:
            return b"".join(next(iter(rrset)).strings)
    return None


def signed_by(raw: bytes, domain: str, dnsfunc: DnsFunc | None = None) -> bool:
    """True when ``raw`` carries a valid DKIM signature of ``domain`` (or its subdomain).

    ``raw`` must be the message exactly as the server delivered it. Signatures with a body
    length limit (``l=``) are ignored, text appended after the signed part would pass.
    """
    domain = domain.lower()
    lookup = dnsfunc or get_txt
    dns_failed = False

    def tracked(name: bytes, timeout: float = DNS_TIMEOUT_S) -> bytes | None:
        nonlocal dns_failed
        try:
            return lookup(name, timeout=timeout)
        except dkim.DnsTimeoutError:
            dns_failed = True
            raise

    try:
        checker = dkim.DKIM(raw, minkey=1024, timeout=DNS_TIMEOUT_S)
    except Exception:  # unparsable message
        return False
    headers: list[tuple[bytes, bytes]] = checker.headers
    if sum(1 for name, _ in headers if name.lower() == b"from") != 1:
        # A second From could show a different sender than the signed one.
        return False
    signatures = [value for name, value in headers if name.lower() == b"dkim-signature"]
    for idx, value in enumerate(signatures):
        try:
            tags = parse_tag_value(value)
        except InvalidTagValueList:
            continue
        signer = tags.get(b"d", b"").decode("ascii", "replace").strip().lower()
        if signer != domain and not signer.endswith("." + domain):
            continue
        if b"l" in tags:
            continue
        try:
            if checker.verify(idx=idx, dnsfunc=tracked):
                return True
        except dkim.DKIMException as exc:
            log.info("DKIM signature of %s is not valid: %s", signer, type(exc).__name__)
        if dns_failed:
            # dkimpy reports a DNS failure as an invalid signature.
            raise DkimTemporaryError(f"DNS lookup of the DKIM key of {signer} failed")
    return False
