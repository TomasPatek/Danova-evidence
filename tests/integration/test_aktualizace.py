"""The new-version notice on Přehled and in Nastavení."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app import __version__
from app.config import Settings
from app.main import create_app
from app.updates import Release, parse_version
from tests.conftest import FakeAres, FakeMailer, complete_wizard, get_csrf

major, minor, patch = parse_version(__version__)  # type: ignore[misc]
NEWER = f"{major}.{minor + 1}.0"
RELEASE_URL = f"https://github.com/TomasPatek/Danova-evidence/releases/tag/v{NEWER}"


class FakeGitHub:
    def __init__(self, version: str = NEWER) -> None:
        self.version = version
        self.calls = 0

    def __call__(self) -> Release:
        self.calls += 1
        return Release(self.version, RELEASE_URL)


def make_client(settings: Settings, github: FakeGitHub) -> Iterator[TestClient]:
    app = create_app(settings, ares=FakeAres(), mailer=FakeMailer(), update_fetch=github)
    with TestClient(app, follow_redirects=False) as c:
        complete_wizard(c)
        yield c


@pytest.fixture
def github() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def on(settings: Settings, github: FakeGitHub) -> Iterator[TestClient]:
    yield from make_client(replace(settings, update_check=True), github)


def test_check_now_then_notice_on_dashboard_and_settings(
    on: TestClient, github: FakeGitHub
) -> None:
    assert "Je k dispozici nová verze" not in on.get("/").text
    page = on.get("/nastaveni").text
    assert "zatím neproběhla" in page and "Zkontrolovat teď" in page

    token = get_csrf(on, "/nastaveni")
    resp = on.post("/nastaveni/aktualizace", data={"csrf_token": token})
    assert resp.status_code == 303 and github.calls == 1

    home = on.get("/").text
    assert f"Je k dispozici nová verze aplikace <strong>{NEWER}</strong>" in home
    assert RELEASE_URL in home and "docs/aktualizace.md" in home
    page = on.get("/nastaveni").text
    assert f"Je k dispozici nová verze <strong>{NEWER}</strong>" in page


def test_up_to_date(settings: Settings) -> None:
    for c in make_client(replace(settings, update_check=True), FakeGitHub(__version__)):
        token = get_csrf(c, "/nastaveni")
        c.post("/nastaveni/aktualizace", data={"csrf_token": token})
        assert "Máte nejnovější verzi." in c.get("/nastaveni?zkontrolovano=1").text
        assert "Je k dispozici nová verze" not in c.get("/").text


def test_disabled_never_asks_github(settings: Settings, github: FakeGitHub) -> None:
    for c in make_client(settings, github):  # update_check is off in test settings
        page = c.get("/nastaveni").text
        assert "KONTROLA_AKTUALIZACI=false" in page and "Zkontrolovat teď" not in page
        token = get_csrf(c, "/nastaveni")
        assert c.post("/nastaveni/aktualizace", data={"csrf_token": token}).status_code == 303
        assert github.calls == 0


def test_check_needs_csrf(on: TestClient, github: FakeGitHub) -> None:
    assert on.post("/nastaveni/aktualizace").status_code == 403
    assert github.calls == 0
