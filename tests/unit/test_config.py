"""Configuration is validated on load, with Czech messages naming the fix."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config import ConfigError, FirmaConfig, Settings


def _settings(tmp_path: Path, **kw: object) -> Settings:
    return Settings(data_dir=tmp_path, config_dir=tmp_path, secret_key="k", **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["2.30", "25:00", "02:60", "dvě", "2:3"])
def test_invalid_backup_time_fails_at_startup(tmp_path: Path, value: str) -> None:
    with pytest.raises(ConfigError, match=r"BACKUP_TIME .* HH:MM"):
        _settings(tmp_path, backup_time=value)


def test_backup_time_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "k")
    monkeypatch.setenv("BACKUP_TIME", "3:05")
    assert Settings.from_env().backup_hour_minute == (3, 5)
    monkeypatch.setenv("BACKUP_TIME", "2.30")
    with pytest.raises(ConfigError, match=r"2\.30"):
        Settings.from_env()


def test_non_numeric_port_names_the_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "k")
    monkeypatch.setenv("SMTP_PORT", "465a")
    with pytest.raises(ConfigError, match=r"SMTP_PORT v \.env musí být celé číslo"):
        Settings.from_env()


def test_toml_syntax_error_names_file_and_line(tmp_path: Path) -> None:
    path = tmp_path / "firma.toml"
    path.write_text('[firma]\nnazev = "Jana"\nico 12345678\n', "utf-8")
    with pytest.raises(ConfigError) as exc:
        FirmaConfig.load(path)
    assert str(path) in str(exc.value)
    assert "na řádku 3" in str(exc.value)


@pytest.mark.parametrize(
    ("toml", "message"),
    [
        ('[fakturace]\npocatecni_cislo = "5"\n', "pocatecni_cislo celé číslo"),
        ("[fakturace]\nsplatnost_dni = true\n", "splatnost_dni celé číslo"),
        ("[firma]\nico = 12345678\n", "ico text v uvozovkách"),
        ('[aplikace]\npruvodce_dokoncen = "ano"\n', "pruvodce_dokoncen true nebo false"),
        ('fakturace = "x"\n', r"\[fakturace\] musí být sekce"),
    ],
)
def test_wrong_value_types_are_reported_on_load(tmp_path: Path, toml: str, message: str) -> None:
    path = tmp_path / "firma.toml"
    path.write_text(toml, "utf-8")
    with pytest.raises(ConfigError, match=message):
        FirmaConfig.load(path)


def test_valid_config_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "firma.toml"
    cfg = FirmaConfig()
    cfg.fakturace.pocatecni_cislo = 5
    cfg.aplikace.pruvodce_dokoncen = True
    cfg.save(path)
    assert FirmaConfig.load(path) == cfg


def test_backup_time_can_be_a_full_hour(tmp_path: Path) -> None:
    # Worked before 1.6 (BACKUP_TIME=3); must not stop the app from starting now.
    assert _settings(tmp_path, backup_time="3").backup_hour_minute == (3, 0)
