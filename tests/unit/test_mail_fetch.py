"""Mailbox processing with an in-memory mailbox (no network)."""

from __future__ import annotations

import imaplib
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from email.message import EmailMessage
from pathlib import Path
from types import TracebackType

import pytest

from app.banks.book import BankBook
from app.config import FirmaConfig, Settings
from app.contacts import KONTAKTY_SCHEMA
from app.invoices.service import DraftLine, InvoiceDraft, InvoiceService
from app.mail.dkim import DkimTemporaryError, signed_by
from app.mail.fetch import MailProcessor
from app.mail.imap import ImapMailbox, MailError, RawMessage
from app.mail.scheduler import start_scheduler
from app.receipts import Receipts
from app.received import ReceivedDocs
from app.storage import Storage
from tests import dkim_helper

AIRBANK = Path(__file__).parents[1] / "fixtures" / "airbank"
DOKLADY = Path(__file__).parents[1] / "fixtures" / "doklady"


def bank_mail(name: str) -> bytes:
    """Sample notification signed like the bank does (test key)."""
    return dkim_helper.sign((AIRBANK / name).read_bytes())


def check_dkim(raw: bytes, domain: str) -> bool:
    return signed_by(raw, domain, dkim_helper.dns)


class FakeMailbox:
    def __init__(self, messages: list[bytes], fail: bool = False) -> None:
        self.inbox = {str(i + 1): data for i, data in enumerate(messages)}
        self.moved: dict[str, list[str]] = {}
        self.fail = fail

    def __enter__(self) -> FakeMailbox:
        if self.fail:
            raise MailError("Připojení ke schránce selhalo (TimeoutError).")
        return self

    def __exit__(
        self, t: type[BaseException] | None, e: BaseException | None, tb: TracebackType | None
    ) -> None:
        pass

    def messages(self) -> Iterator[RawMessage]:
        for uid, data in list(self.inbox.items()):
            yield RawMessage(uid, data)

    def move(self, uid: str, folder: str) -> None:
        self.moved.setdefault(folder, []).append(uid)
        del self.inbox[uid]


@pytest.fixture
def firma() -> FirmaConfig:
    cfg = FirmaConfig()
    cfg.firma.ico = "99999994"
    cfg.banka.ucet = "1000000005/3030"
    cfg.evidence.zacatek = "2026-01-01"
    return cfg


@pytest.fixture
def storage(tmp_path: Path) -> Storage:
    s = Storage(tmp_path / "data")
    s.table(KONTAKTY_SCHEMA).insert(
        {
            "id": "K0001",
            "typ": "odběratel",
            "ico": "",
            "dic": "",
            "nazev": "Petr Zákazník",
            "ulice": "",
            "mesto": "",
            "psc": "",
            "email": "",
            "telefon": "",
            "poznamka": "",
            "ares_aktualizovano": None,
        }
    )
    return s


@pytest.fixture
def processor(storage: Storage, firma: FirmaConfig, tmp_path: Path) -> MailProcessor:
    settings = Settings(data_dir=storage.data_dir, config_dir=tmp_path / "config", secret_key="k")
    return MailProcessor(storage, firma, settings, verify_sender=check_dkim)


def other_mail(subject: str = "Pozvánka na veletrh") -> bytes:
    msg = EmailMessage()
    msg["From"] = "obchod@example.cz"
    msg["Subject"] = subject
    msg["Message-ID"] = f"<{abs(hash(subject))}@example.cz>"
    msg.set_content("Dobrý den, zveme vás.")
    return msg.as_bytes()


def doc_mail() -> bytes:
    msg = EmailMessage()
    msg["From"] = "faktury@dily-vzor.example"
    msg["Subject"] = "Faktura 2027000123"
    msg["Message-ID"] = "<faktura-1@dily-vzor.example>"
    msg.set_content("V příloze posíláme fakturu.")
    msg.add_attachment(
        (DOKLADY / "faktura-radky.pdf").read_bytes(),
        maintype="application",
        subtype="pdf",
        filename="faktura.pdf",
    )
    msg.add_attachment(
        b"MZ\x90\x00", maintype="application", subtype="octet-stream", filename="x.exe"
    )
    return msg.as_bytes()


def test_notification_is_imported_matched_and_moved(
    processor: MailProcessor, storage: Storage, firma: FirmaConfig
) -> None:
    svc = InvoiceService(storage, firma)
    inv = svc.issue(
        InvoiceDraft(
            "K0001",
            date(2026, 10, 1),
            date(2026, 10, 15),
            [DraftLine("Práce", Decimal("1"), "ks", Decimal("4100"))],
        )
    )
    assert inv["cislo"] == "20260001"
    box = FakeMailbox([bank_mail("prichozi-uhrada.eml")])
    result = processor.run(box)
    assert (result.notifications, result.matched, result.other) == (1, 1, 0)
    assert box.moved == {"Zpracováno": ["1"]}
    assert svc.get("20260001")["stav"] == "uhrazena"  # type: ignore[index]


def test_all_samples_and_duplicates(
    processor: MailProcessor, storage: Storage, firma: FirmaConfig
) -> None:
    originals = [p.read_bytes() for p in sorted(AIRBANK.glob("*.eml"))]
    samples = [dkim_helper.sign(data) for data in originals]
    # The same notification delivered twice (different Message-ID) is stored once.
    duplicate = dkim_helper.sign(originals[0].replace(b"Message-ID: <n", b"Message-ID: <dup-n"))
    result = processor.run(FakeMailbox([*samples, duplicate]))
    assert result.notifications == len(samples) + 1
    assert len(BankBook(storage, firma).all()) == len(samples)


def test_attachment_goes_to_review_queue(
    processor: MailProcessor, storage: Storage, firma: FirmaConfig
) -> None:
    box = FakeMailbox([doc_mail()])
    result = processor.run(box)
    assert result.documents == 1 and box.moved == {"Zpracováno": ["1"]}
    (doc,) = ReceivedDocs(storage, firma).queue()
    assert doc["zdroj"] == "e-mail" and doc["castka"] == Decimal("1500.00")


def test_other_mail_stays_and_is_not_read_twice(processor: MailProcessor) -> None:
    box = FakeMailbox([other_mail()])
    assert processor.run(box).other == 1
    assert box.inbox and not box.moved
    assert processor.run(box).other == 0  # remembered


def test_notification_for_other_account_stays(processor: MailProcessor, firma: FirmaConfig) -> None:
    firma.banka.ucet = "2000000018/3030"
    box = FakeMailbox([bank_mail("prichozi-uhrada.eml")])
    result = processor.run(box)
    assert result.notifications == 0 and "jinému účtu" in result.errors[0]
    assert not box.moved


def test_connection_error_is_reported(processor: MailProcessor) -> None:
    result = processor.run(FakeMailbox([], fail=True))
    assert result.errors == ["Připojení ke schránce selhalo (TimeoutError)."]
    assert processor.state()["posledni_beh"]["chyby"] == result.errors


def test_one_broken_message_does_not_stop_the_run(
    processor: MailProcessor, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"n": 0}
    original = processor._process

    def flaky(msg, raw, result):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return original(msg, raw, result)

    monkeypatch.setattr(processor, "_process", flaky)
    box = FakeMailbox([other_mail("a"), doc_mail()])
    result = processor.run(box)
    assert result.errors == ["Zpráva 1: RuntimeError"] and result.documents == 1


def test_scheduler_only_when_configured(storage: Storage, tmp_path: Path) -> None:
    base = Settings(data_dir=storage.data_dir, config_dir=tmp_path, secret_key="k")
    assert start_scheduler(base, storage, lambda: FakeMailbox([])) is None
    configured = Settings(
        data_dir=storage.data_dir,
        config_dir=tmp_path,
        secret_key="k",
        imap_host="imap.example.cz",
        imap_user="u",
        imap_password="p",
    )
    scheduler = start_scheduler(configured, storage, lambda: FakeMailbox([]))
    assert scheduler is not None
    try:
        job = scheduler.get_job("posta")
        assert job is not None and job.trigger.interval.total_seconds() == 15 * 60
    finally:
        scheduler.shutdown(wait=False)


def test_scheduler_with_backup_only(storage: Storage, tmp_path: Path) -> None:
    settings = Settings(
        data_dir=storage.data_dir,
        config_dir=tmp_path,
        secret_key="k",
        backup_repository=str(tmp_path / "repo"),
        restic_password="x",
        backup_time="03:15",
    )
    scheduler = start_scheduler(settings, storage, lambda: FakeMailbox([]))
    assert scheduler is not None
    try:
        assert scheduler.get_job("posta") is None
        job = scheduler.get_job("zaloha")
        assert (
            job is not None and "hour='3'" in str(job.trigger) and "minute='15'" in str(job.trigger)
        )
    finally:
        scheduler.shutdown(wait=False)


def apple_forward_mail() -> bytes:
    """Apple Mail forward: PDF inline, nested in multipart/alternative > multipart/mixed."""
    from email.mime.application import MIMEApplication
    from email.mime.image import MIMEImage
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText

    mixed = MIMEMultipart("mixed")
    mixed.attach(MIMEText("<p>Přeposlaná zpráva</p>", "html", "utf-8"))
    icon = MIMEImage(b"\x89PNG\r\n\x1a\n" + b"\0" * 64, "png")
    icon.add_header("Content-Disposition", "inline", filename="mime-attachment.png")
    mixed.attach(icon)
    mixed.attach(MIMEText("<p></p>", "html", "utf-8"))
    pdf = MIMEApplication((DOKLADY / "faktura-radky.pdf").read_bytes(), "pdf")
    pdf.add_header("Content-Disposition", "inline", filename="2636398.pdf")
    mixed.attach(pdf)
    mixed.attach(MIMEText("<p></p>", "html", "utf-8"))
    outer = MIMEMultipart("alternative")
    outer.attach(mixed)
    outer["From"] = "Tomáš <info@example.cz>"
    outer["Subject"] = "Fwd: Zálohová faktura"
    outer["Message-ID"] = "<fwd-1@example.cz>"
    return outer.as_bytes()


def test_inline_nested_pdf_is_found_but_inline_image_is_not(
    processor: MailProcessor, storage: Storage, firma: FirmaConfig
) -> None:
    box = FakeMailbox([apple_forward_mail()])
    result = processor.run(box)
    assert (result.documents, result.other) == (1, 0)
    assert box.moved == {"Zpracováno": ["1"]}
    (doc,) = ReceivedDocs(storage, firma).queue()
    assert doc["castka"] == Decimal("1500.00")
    assert processor.unknown() == []


def test_unknown_mail_is_listed_until_dismissed(processor: MailProcessor) -> None:
    processor.run(FakeMailbox([other_mail("a"), other_mail("b"), doc_mail()]))
    unknown = processor.unknown()
    assert [m["predmet"] for m in unknown] == ["b", "a"]  # newest first
    assert unknown[0]["od"] == "obchod@example.cz" and unknown[0]["klic"]
    processor.run(FakeMailbox([other_mail("a"), other_mail("b")]))  # seen: not listed twice
    assert len(processor.unknown()) == 2
    processor.dismiss_unknown(unknown[0]["klic"])
    assert [m["predmet"] for m in processor.unknown()] == ["a"]
    processor.dismiss_unknown()
    assert processor.unknown() == []
    # Still remembered as seen while in the inbox; the moved doc_mail is forgotten.
    processor.run(FakeMailbox([other_mail("a"), other_mail("b")]))
    assert len(processor.state()["videne"]) == 2 and processor.unknown() == []


def _issue_invoice(storage: Storage, firma: FirmaConfig) -> InvoiceService:
    svc = InvoiceService(storage, firma)
    svc.issue(
        InvoiceDraft(
            "K0001",
            date(2026, 10, 1),
            date(2026, 10, 15),
            [DraftLine("Práce", Decimal("1"), "ks", Decimal("4100"))],
        )
    )
    return svc


@pytest.mark.parametrize(
    "forged",
    [
        pytest.param(lambda: (AIRBANK / "prichozi-uhrada.eml").read_bytes(), id="unsigned"),
        pytest.param(
            lambda: dkim_helper.sign((AIRBANK / "prichozi-uhrada.eml").read_bytes(), "evil.cz"),
            id="signed-by-other-domain",
        ),
        pytest.param(
            lambda: bank_mail("prichozi-uhrada.eml").replace(b"o \xc4", b"o  \xc4"),
            id="altered-after-signing",
        ),
    ],
)
def test_forged_notification_does_not_pay_an_invoice(
    processor: MailProcessor, storage: Storage, firma: FirmaConfig, forged: Callable[[], bytes]
) -> None:
    svc = _issue_invoice(storage, firma)
    box = FakeMailbox([forged()])
    result = processor.run(box)
    assert (result.notifications, result.other) == (0, 1)
    assert box.moved == {} and set(box.inbox) == {"1"}
    assert BankBook(storage, firma).all() == []
    assert svc.get("20260001")["stav"] != "uhrazena"  # type: ignore[index]
    assert [m["predmet"] for m in processor.unknown()] == [
        "Zvýšení zůstatku na účtu Podnikatelský účet VZOR"
    ]


def test_dns_failure_leaves_notification_for_next_run(
    storage: Storage, firma: FirmaConfig, tmp_path: Path
) -> None:
    settings = Settings(data_dir=storage.data_dir, config_dir=tmp_path / "config", secret_key="k")
    calls = {"n": 0}

    def flaky(raw: bytes, domain: str) -> bool:
        calls["n"] += 1
        if calls["n"] == 1:
            raise DkimTemporaryError("timeout")
        return check_dkim(raw, domain)

    processor = MailProcessor(storage, firma, settings, verify_sender=flaky)
    box = FakeMailbox([bank_mail("prichozi-uhrada.eml")])
    first = processor.run(box)
    assert (first.notifications, first.other) == (0, 0) and len(first.errors) == 1
    assert set(box.inbox) == {"1"} and processor.unknown() == []
    second = processor.run(box)
    assert second.notifications == 1 and box.moved == {"Zpracováno": ["1"]}


def test_balance_message_is_stored_for_the_check(
    processor: MailProcessor, storage: Storage, firma: FirmaConfig
) -> None:
    from app.banks.balance import Balances

    box = FakeMailbox([bank_mail("zustatky/2026-09-30.eml")])
    result = processor.run(box)
    assert (result.balances, result.notifications, result.other) == (1, 0, 0)
    assert box.moved == {"Zpracováno": ["1"]}
    assert Balances(storage, firma).latest().banka == Decimal("12340.50")  # type: ignore[union-attr]
    assert processor.state()["posledni_beh"]["zustatky"] == 1


def test_forged_balance_message_stays(processor: MailProcessor) -> None:
    box = FakeMailbox([(AIRBANK / "zustatky" / "2026-09-30.eml").read_bytes()])
    result = processor.run(box)
    assert result.balances == 0 and result.other == 1 and not box.moved


class BrokenMailbox(FakeMailbox):
    """Fails the way a dropped IMAP connection does: on a move or in the middle of a fetch."""

    def __init__(
        self, messages: list[bytes], move_error: Exception | None = None, fetch_after: int = -1
    ) -> None:
        super().__init__(messages)
        self.move_error = move_error
        self.fetch_after = fetch_after

    def messages(self) -> Iterator[RawMessage]:
        for n, item in enumerate(super().messages()):
            if n == self.fetch_after:
                raise MailError("Čtení schránky selhalo (abort).")
            yield item

    def move(self, uid: str, folder: str) -> None:
        if self.move_error is not None:
            raise self.move_error
        super().move(uid, folder)


@pytest.mark.parametrize(
    "error", [MailError("Přesun zprávy selhal (abort)."), RuntimeError("unexpected")]
)
def test_failed_move_does_not_duplicate_the_document(
    processor: MailProcessor, storage: Storage, firma: FirmaConfig, error: Exception
) -> None:
    box = BrokenMailbox([doc_mail(), other_mail("a")], move_error=error)
    result = processor.run(box)
    assert result.documents == 1 and result.errors
    state = processor.state()
    assert state["posledni_beh"]["chyby"] == result.errors
    assert "<faktura-1@dily-vzor.example>" in state["videne"]
    box.move_error = None  # connection is fine again
    result = processor.run(box)
    assert result.documents == 0 and not result.errors
    assert len(ReceivedDocs(storage, firma).queue()) == 1
    assert box.moved == {"Zpracováno": ["1"]}  # the pending move is retried
    assert [m["predmet"] for m in processor.unknown()] == ["a"]


def test_fetch_failing_midway_keeps_what_was_done(
    processor: MailProcessor, storage: Storage, firma: FirmaConfig
) -> None:
    box = BrokenMailbox([doc_mail(), other_mail("a"), other_mail("b")], fetch_after=2)
    result = processor.run(box)
    assert result.errors == ["Čtení schránky selhalo (abort)."]
    assert (result.documents, result.other) == (1, 1)
    assert [m["predmet"] for m in processor.unknown()] == ["a"]
    box.fetch_after = -1
    result = processor.run(box)
    assert (result.documents, result.other) == (0, 1)
    assert len(ReceivedDocs(storage, firma).queue()) == 1
    assert [m["predmet"] for m in processor.unknown()] == ["b", "a"]


def test_seen_keys_follow_the_inbox(processor: MailProcessor) -> None:
    box = FakeMailbox([other_mail(str(n)) for n in range(5)])
    processor.run(box)
    assert len(processor.state()["videne"]) == 5
    del box.inbox["1"], box.inbox["2"]  # the user deleted or filed two of them
    processor.run(box)
    assert len(processor.state()["videne"]) == 3
    processor.dismiss_unknown()
    assert processor.run(box).other == 0  # the rest is still remembered
    # A run that could not list the whole inbox forgets nothing.
    processor.run(BrokenMailbox(list(box.inbox.values()), fetch_after=0))
    assert len(processor.state()["videne"]) == 3


class _DeadImapBox:
    """Stands in for an imap_tools mailbox whose connection has just dropped."""

    def __init__(self, error: BaseException) -> None:
        self.error = error

    def fetch(self, *args: object, **kwargs: object) -> Iterator[object]:
        raise self.error

    def move(self, *args: object) -> None:
        raise self.error


@pytest.mark.parametrize(
    "error",
    [imaplib.IMAP4.abort("socket error: EOF"), imaplib.IMAP4.error("BAD"), TimeoutError()],
)
def test_imap_errors_become_mail_errors(tmp_path: Path, error: BaseException) -> None:
    box = ImapMailbox(Settings(data_dir=tmp_path, config_dir=tmp_path, secret_key="k"))
    box._box = _DeadImapBox(error)  # type: ignore[assignment]
    with pytest.raises(MailError, match=type(error).__name__):
        list(box.messages())
    with pytest.raises(MailError, match=type(error).__name__):
        box.move("1", "Zpracováno")


def test_same_attachment_twice_waits_as_duplicate(
    processor: MailProcessor, storage: Storage, firma: FirmaConfig
) -> None:
    again = doc_mail().replace(b"<faktura-1@", b"<faktura-2@")
    result = processor.run(FakeMailbox([doc_mail(), again]))
    assert result.documents == 2
    docs = ReceivedDocs(storage, firma)
    first, second = sorted(docs.queue(), key=lambda d: d["id"])
    assert [d.doc["id"] for d in docs.duplicates(second)] == [first["id"]]
    assert second["navazuje_na"] == ""


def receipt_mail(n: int, subject: str = "Účtenka") -> bytes:
    """A receipt from MOJE eet forwarded to the app's mailbox."""
    msg = EmailMessage()
    msg["From"] = "jana@example.cz"
    msg["Subject"] = subject
    msg["Message-ID"] = f"<uctenka-{n}@example.cz>"
    msg.set_content("Účtenka z MOJE eet.")
    msg.add_attachment(
        (Path(__file__).parents[1] / "fixtures" / "eet" / "uctenka-hotove.pdf").read_bytes(),
        maintype="application",
        subtype="pdf",
        filename="doklad_EJ100200_00001-2027.pdf",
    )
    return msg.as_bytes()


def test_eet_receipt_goes_to_receipts_and_duplicate_is_skipped(
    processor: MailProcessor, storage: Storage, firma: FirmaConfig
) -> None:
    box = FakeMailbox([receipt_mail(1), receipt_mail(2, "Fwd: Účtenka")])
    result = processor.run(box)
    assert (result.receipts, result.duplicates, result.documents, result.other) == (1, 1, 0, 0)
    # Both mails are done: the second only carried a receipt already recorded.
    assert box.moved == {"Zpracováno": ["1", "2"]}
    (rec,) = Receipts(storage, firma).queue()
    assert rec["zdroj"] == "e-mail" and rec["cislo"] == "EJ100200_00001/2027"
    # Never taken for the user's own invoice in Výdaje.
    assert ReceivedDocs(storage, firma).all() == []
    last = processor.state()["posledni_beh"]
    assert (last["uctenky"], last["duplicitni_uctenky"], last["doklady"]) == (1, 1, 0)
