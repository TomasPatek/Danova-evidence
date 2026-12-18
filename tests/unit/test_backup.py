"""Nightly backup: restic commands, first-time init, status, no secrets; real round trip."""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from app.backup import Backup, CommandResult, RestoreRefused, configured, restore_into
from app.config import Settings

SECRET = "velmi-tajne-heslo-zalohy"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    (tmp_path / "data" / "2027").mkdir(parents=True)
    (tmp_path / "data" / "2027" / "denik.csv").write_text(
        "id;castka\r\nD2027-0001;10,00\r\n", "utf-8"
    )
    (tmp_path / "data" / "2027" / ".denik.csv.lock").write_text("", "utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "firma.toml").write_text('[firma]\nnazev = "Jana"\n', "utf-8")
    return Settings(
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "config",
        secret_key="k",
        backup_repository=str(tmp_path / "repo"),
        restic_password=SECRET,
    )


class FakeRestic:
    def __init__(self, initialized: bool = True, fail: str = "") -> None:
        self.calls: list[tuple[list[str], dict[str, str]]] = []
        self.initialized = initialized
        self.fail = fail

    def __call__(self, args: Sequence[str], env: dict[str, str]) -> CommandResult:
        self.calls.append((list(args), env))
        sub = args[1]
        if sub == self.fail:
            return CommandResult(
                1, "", f"Fatal: unable to open repository at {env['RESTIC_REPOSITORY']}\nmore"
            )
        if sub == "cat":
            return CommandResult(0 if self.initialized else 1)
        if sub == "backup":
            summary = {
                "message_type": "summary",
                "snapshot_id": "abcdef1234567890",
                "total_files_processed": 3,
                "data_added": 2048,
            }
            return CommandResult(0, '{"message_type":"status"}\n' + json.dumps(summary) + "\n")
        if sub == "snapshots":
            return CommandResult(
                0, json.dumps([{"short_id": "abcdef12", "time": "2027-01-02T01:30:01.123456789Z"}])
            )
        return CommandResult(0)


def test_backup_runs_restic_with_env(settings: Settings) -> None:
    fake = FakeRestic()
    result = Backup(settings, fake).backup()
    assert result.ok and result.snapshot == "abcdef12" and result.files == 3
    commands = [c[0][1] for c in fake.calls]
    assert commands == ["cat", "backup", "forget"]
    backup_args, env = fake.calls[1]
    assert str(settings.data_dir) in backup_args and str(settings.config_dir) in backup_args
    assert "*.lock" in backup_args
    assert env["RESTIC_PASSWORD"] == SECRET
    assert env["RCLONE_CONFIG"].endswith("config/rclone/rclone.conf")
    forget = fake.calls[2][0]
    assert "--prune" in forget and "--keep-daily" in forget
    state = Backup(settings, fake).state()["posledni"]
    assert state["ok"] and state["snapshot"] == "abcdef12"
    assert SECRET not in json.dumps(state)


def test_first_backup_initialises_repository(settings: Settings) -> None:
    fake = FakeRestic(initialized=False)
    assert Backup(settings, fake).backup().ok
    assert [c[0][1] for c in fake.calls] == ["cat", "init", "backup", "forget"]


def test_failure_is_reported_without_secrets(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    result = Backup(settings, FakeRestic(fail="backup")).backup()
    assert not result.ok
    assert result.message.startswith("Záloha selhalo: Fatal: unable to open repository")
    assert SECRET not in result.message and SECRET not in caplog.text


def test_not_configured(settings: Settings) -> None:
    empty = replace(settings, backup_repository="", restic_password="")
    assert not configured(empty)
    assert "není nastavená" in Backup(empty, FakeRestic()).backup().message
    assert Backup(empty, FakeRestic()).snapshots() == []


def test_snapshots_list(settings: Settings) -> None:
    assert Backup(settings, FakeRestic()).snapshots() == [
        {"id": "abcdef12", "cas": "2027-01-02 02:30:01"}
    ]


def test_password_not_in_settings_repr(settings: Settings) -> None:
    assert SECRET not in repr(settings)


@pytest.mark.skipif(shutil.which("restic") is None, reason="restic not installed")
def test_restore_on_a_clean_machine(settings: Settings, tmp_path: Path) -> None:
    """The procedure from docs/zalohovani.md: back up, lose everything, restore."""
    assert Backup(settings).backup().ok
    original = {
        p.relative_to(tmp_path): p.read_bytes()
        for p in (tmp_path / "data").rglob("*")
        if p.is_file()
        and not p.name.endswith(".lock")
        and p.name != "zaloha.json"
        and ".cache" not in p.parts  # restic's cache is not backed up
    }
    original[Path("config/firma.toml")] = (tmp_path / "config" / "firma.toml").read_bytes()
    # A clean machine: empty data and config folders, same repository and password.
    clean = replace(
        settings, data_dir=tmp_path / "novy" / "data", config_dir=tmp_path / "novy" / "config"
    )
    restored = replace(clean, data_dir=settings.data_dir, config_dir=settings.config_dir)
    shutil.rmtree(settings.data_dir)
    shutil.rmtree(settings.config_dir)
    assert restore_into(restored).returncode == 0
    for rel, content in original.items():
        assert (tmp_path / rel).read_bytes() == content, rel
    assert not list((tmp_path / "data").rglob("*.lock"))
    assert clean.data_dir != settings.data_dir


def _fake_restore(settings: Settings, calls: list[list[str]] | None = None, fail: bool = False):  # type: ignore[no-untyped-def]
    """restic restore stand-in: a snapshot with 2027/denik.csv and config/firma.toml."""

    def fake(args: Sequence[str], env: dict[str, str]) -> CommandResult:
        if calls is not None:
            calls.append([*args, env["RESTIC_CACHE_DIR"]])
        target = Path(args[args.index("--target") + 1])
        restored = target / settings.data_dir.relative_to("/") / "2027"
        restored.mkdir(parents=True)
        (restored / "denik.csv").write_text("obnoveno", "utf-8")
        config = target / settings.config_dir.relative_to("/")
        (config / "rclone").mkdir(parents=True)
        (config / "firma.toml").write_text("obnoveno", "utf-8")
        (config / "rclone" / "rclone.conf").write_text("ze zálohy", "utf-8")
        return CommandResult(1, "", "Fatal: snapshot not found") if fail else CommandResult(0)

    return fake


def test_restore_into_empty_folders(settings: Settings, tmp_path: Path) -> None:
    clean = replace(
        settings, data_dir=tmp_path / "novy" / "data", config_dir=tmp_path / "novy" / "config"
    )
    (clean.config_dir / "rclone").mkdir(parents=True)  # set up before restoring (docs)
    (clean.config_dir / "rclone" / "rclone.conf").write_text("funkční", "utf-8")
    calls: list[list[str]] = []
    assert restore_into(clean, _fake_restore(clean, calls)).returncode == 0
    assert (clean.data_dir / "2027" / "denik.csv").read_text("utf-8") == "obnoveno"
    assert (clean.config_dir / "firma.toml").read_text("utf-8") == "obnoveno"
    # The rclone configuration the restore ran with is kept.
    assert (clean.config_dir / "rclone" / "rclone.conf").read_text("utf-8") == "funkční"
    # Staging and the restic cache live on the data volume, not in the RAM-backed /tmp.
    staging, cache = Path(calls[0][calls[0].index("--target") + 1]), Path(calls[0][-1])
    assert staging.is_relative_to(clean.data_dir / ".cache") and not staging.exists()
    assert cache == clean.data_dir / ".cache" / "restic"
    assert not list(clean.data_dir.glob(".pred-obnovou-*"))


def test_restore_refuses_folders_with_data(settings: Settings) -> None:
    with pytest.raises(RestoreRefused, match="--prepsat"):
        restore_into(settings, _fake_restore(settings))
    assert (settings.data_dir / "2027" / "denik.csv").read_text("utf-8").startswith("id;")


def test_forced_restore_replaces_and_keeps_old_data_aside(settings: Settings) -> None:
    later = settings.data_dir / "2028"
    later.mkdir()
    (later / "denik.csv").write_text("novější", "utf-8")
    (settings.data_dir / "2027" / ".uzamceno").write_text("", "utf-8")
    assert restore_into(settings, _fake_restore(settings), force=True).returncode == 0
    data = settings.data_dir
    assert (data / "2027" / "denik.csv").read_text("utf-8") == "obnoveno"
    # Nothing absent from the snapshot survives in the restored folders...
    assert not (data / "2028").exists()
    assert not (data / "2027" / ".uzamceno").exists()
    assert (settings.config_dir / "firma.toml").read_text("utf-8") == "obnoveno"
    # ...but it is not lost either.
    [aside] = data.glob(".pred-obnovou-*")
    assert (aside / "2028" / "denik.csv").read_text("utf-8") == "novější"
    assert (aside / "2027" / ".uzamceno").exists()
    [config_aside] = settings.config_dir.glob(".pred-obnovou-*")
    assert (config_aside / "firma.toml").read_text("utf-8").startswith("[firma]")
    assert not list((data / ".cache").glob("obnova-*"))


def test_failed_restore_leaves_data_untouched(settings: Settings) -> None:
    result = restore_into(settings, _fake_restore(settings, fail=True), force=True)
    assert result.returncode == 1
    assert (settings.data_dir / "2027" / "denik.csv").read_text("utf-8").startswith("id;")
    assert not list(settings.data_dir.glob(".pred-obnovou-*"))
    assert not list((settings.data_dir / ".cache").glob("obnova-*"))


def test_restore_cli_needs_explicit_overwrite(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import backup

    monkeypatch.setattr(backup.Settings, "from_env", staticmethod(lambda: settings))
    monkeypatch.setattr(backup, "run_command", _fake_restore(settings))
    assert backup.main(["obnovit"]) == 3
    assert "--prepsat" in capsys.readouterr().out
    assert backup.main(["obnovit", "--prepsat"]) == 0


def test_backup_excludes_cache(settings: Settings) -> None:
    fake = FakeRestic()
    Backup(settings, fake).backup()
    backup_args, env = fake.calls[1]
    cache = str(settings.data_dir / ".cache")
    assert backup_args[backup_args.index(cache) - 1] == "--exclude"
    assert env["RESTIC_CACHE_DIR"] == str(settings.data_dir / ".cache" / "restic")


def test_restore_ignores_generated_secret_key(settings: Settings, tmp_path: Path) -> None:
    clean = replace(
        settings, data_dir=tmp_path / "novy" / "data", config_dir=tmp_path / "novy" / "config"
    )
    clean.config_dir.mkdir(parents=True)
    # Settings.from_env() writes it when SECRET_KEY is not in .env, also for "obnovit".
    (clean.config_dir / ".secret_key").write_text("nahodny", "utf-8")
    assert restore_into(clean, _fake_restore(clean)).returncode == 0
    assert (clean.config_dir / "firma.toml").read_text("utf-8") == "obnoveno"
