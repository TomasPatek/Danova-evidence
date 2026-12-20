"""Daily check for a newer release: comparison, remembered state, failures."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.mail.scheduler import start_scheduler
from app.storage import Storage
from app.updates import Release, UpdateChecker, is_newer, parse_version, state_path

NOW = datetime(2027, 1, 4, 8, 30)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.6.0", (1, 6, 0)),
        ("v1.10.2", (1, 10, 2)),
        (" 2.0.0 ", (2, 0, 0)),
        ("1.6", None),
        ("1.6.0-rc1", None),
        ("١.٦.٠", None),
        ("", None),
    ],
)
def test_parse_version(text: str, expected: tuple[int, int, int] | None) -> None:
    assert parse_version(text) == expected


def test_is_newer_compares_numbers_not_text() -> None:
    assert is_newer("1.10.0", "1.9.3")
    assert not is_newer("1.6.0", "1.6.0")
    assert not is_newer("1.5.9", "1.6.0")
    assert not is_newer("nonsense", "1.6.0")


def checker(tmp_path: Path, version: str = "1.7.0", current: str = "1.6.0") -> UpdateChecker:
    url = f"https://github.com/TomasPatek/Danova-evidence/releases/tag/v{version}"
    return UpdateChecker(state_path(tmp_path), lambda: Release(version, url), current=current)


def test_newer_release_is_remembered_and_offered(tmp_path: Path) -> None:
    c = checker(tmp_path)
    assert c.available() is None  # never checked
    state = c.check(NOW)
    assert (state.latest, state.error, state.checked) == ("1.7.0", "", NOW)
    found = c.available()
    assert found is not None and found.url.endswith("/v1.7.0")
    # A new process reads the same file (e.g. the web page after the scheduler ran).
    assert checker(tmp_path).available() is not None


def test_same_or_older_release_offers_nothing(tmp_path: Path) -> None:
    assert checker(tmp_path, "1.6.0").check(NOW).latest == "1.6.0"
    assert checker(tmp_path, "1.6.0").available() is None
    # After updating, the remembered 1.7.0 is no longer news.
    checker(tmp_path, "1.7.0").check(NOW)
    assert checker(tmp_path, "1.7.0", current="1.7.0").available() is None


def test_failure_keeps_last_known_version(tmp_path: Path) -> None:
    checker(tmp_path).check(NOW)

    def offline() -> Release:
        raise httpx.ConnectError("no route to host")

    broken = UpdateChecker(state_path(tmp_path), offline, current="1.6.0")
    state = broken.check(datetime(2027, 1, 5, 8, 30))
    assert "GitHub" in state.error and state.latest == "1.7.0"
    assert broken.available() is not None


def test_corrupt_state_file_is_ignored(tmp_path: Path) -> None:
    path = state_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    assert checker(tmp_path).available() is None
    assert checker(tmp_path).check(NOW).latest == "1.7.0"


def test_state_lives_in_cache_excluded_from_backup(tmp_path: Path) -> None:
    from app.backup import CACHE_DIR

    assert state_path(tmp_path).parent.name == CACHE_DIR


def test_scheduler_runs_the_check_only_when_enabled(tmp_path: Path) -> None:
    base = Settings(data_dir=tmp_path / "data", config_dir=tmp_path / "config", secret_key="x")
    storage = Storage(base.data_dir)
    assert start_scheduler(base, storage, lambda: None) is None  # type: ignore[arg-type,return-value]
    on = Settings(
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "config",
        secret_key="x",
        update_check=True,
    )
    scheduler = start_scheduler(on, storage, lambda: None)  # type: ignore[arg-type,return-value]
    try:
        assert scheduler is not None and scheduler.get_job("aktualizace") is not None
    finally:
        assert scheduler is not None
        scheduler.shutdown(wait=False)


def test_env_switch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "x")
    monkeypatch.delenv("KONTROLA_AKTUALIZACI", raising=False)
    assert Settings.from_env().update_check is True
    monkeypatch.setenv("KONTROLA_AKTUALIZACI", "false")
    assert Settings.from_env().update_check is False
