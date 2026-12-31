"""Runtime settings (environment / .env) and company configuration (firma.toml)."""

from __future__ import annotations

import os
import re
import secrets
import tomllib
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import tomli_w

from app.storage.atomic import atomic_write_text

INVOICE_NUMBER_FORMATS = ("RRRRNNNN", "RRRRNNN")

_TIME_RE = re.compile(r"^([0-9]{1,2})(?::([0-9]{2}))?$")


class ConfigError(Exception):
    """Invalid configuration (.env or firma.toml); the message is Czech and names the fix."""


def parse_time(value: str) -> tuple[int, int]:
    """``HH:MM`` (or just ``H``, a full hour) → (hour, minute); ValueError for anything else."""
    m = _TIME_RE.match(value.strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2) or 0) > 59:
        raise ValueError(value)
    return int(m.group(1)), int(m.group(2) or 0)


def _env_int(name: str, default: int) -> int:
    value = (os.environ.get(name) or "").strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        raise ConfigError(
            f"{name} v .env musí být celé číslo (nyní „{value}“). Opravte .env "
            "a spusťte docker compose up -d."
        ) from None


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "ano", "yes", "on")


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    config_dir: Path
    secret_key: str
    cookie_secure: bool = False
    session_max_age: int = 12 * 3600
    setup_token: str | None = None
    # Address the browser uses (https://...); turns passkeys on. Empty = local network only.
    public_url: str = ""
    log_level: str = "INFO"
    max_upload_bytes: int = 20 * 1024 * 1024
    # Non-secret mail settings, shown in the setup wizard. Passwords stay in env only.
    imap_host: str = ""
    imap_user: str = ""
    smtp_host: str = ""
    smtp_user: str = ""
    imap_port: int = 993
    imap_security: str = "ssl"  # ssl | starttls | none (none only for local test servers)
    imap_done_folder: str = "Zpracováno"
    posta_interval_min: int = 15  # 0 = no automatic fetching
    imap_password: str = field(default="", repr=False)
    backup_repository: str = ""
    backup_time: str = "02:30"
    restic_password: str = field(default="", repr=False)
    smtp_port: int = 465
    smtp_security: str = "ssl"  # ssl | starttls | none (none only for local test servers)
    smtp_from: str = ""
    # Never printed: excluded from repr so it cannot end up in a log line.
    smtp_password: str = field(default="", repr=False)
    # Daily check for a newer release on GitHub (on by default via .env, off in tests).
    update_check: bool = False

    def __post_init__(self) -> None:
        if self.public_url and not _is_origin(self.public_url):
            raise ConfigError(
                "PUBLIC_URL v .env musí být adresa bez cesty a začínat https://, např. "
                f"https://ucty.example.cz (nyní „{self.public_url}“). Opravte .env "
                "a spusťte docker compose up -d."
            )
        try:
            parse_time(self.backup_time)
        except ValueError:
            raise ConfigError(
                f"BACKUP_TIME v .env musí být čas ve tvaru HH:MM, např. 02:30 "
                f"(nyní „{self.backup_time}“). Opravte .env a spusťte docker compose up -d."
            ) from None

    @property
    def backup_hour_minute(self) -> tuple[int, int]:
        return parse_time(self.backup_time)

    @property
    def branding_dir(self) -> Path:
        return self.config_dir / "branding"

    @property
    def firma_path(self) -> Path:
        return self.config_dir / "firma.toml"

    @property
    def auth_path(self) -> Path:
        return self.config_dir / "auth.json"

    @property
    def passkeys_path(self) -> Path:
        return self.config_dir / "passkeys.json"

    @classmethod
    def from_env(cls) -> Settings:
        config_dir = Path(os.environ.get("CONFIG_DIR", "/config"))
        return cls(
            data_dir=Path(os.environ.get("DATA_DIR", "/data")),
            config_dir=config_dir,
            secret_key=os.environ.get("SECRET_KEY") or _persisted_secret(config_dir),
            cookie_secure=_env_bool("COOKIE_SECURE", False),
            session_max_age=_env_int("SESSION_MAX_AGE", 12 * 3600),
            setup_token=os.environ.get("SETUP_TOKEN") or None,
            public_url=(os.environ.get("PUBLIC_URL") or "").strip().rstrip("/").lower(),
            log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
            imap_host=os.environ.get("IMAP_HOST", ""),
            imap_user=os.environ.get("IMAP_USER", ""),
            imap_port=_env_int("IMAP_PORT", 993),
            imap_security=(os.environ.get("IMAP_SECURITY") or "ssl").strip().lower(),
            imap_done_folder=os.environ.get("IMAP_SLOZKA_ZPRACOVANO") or "Zpracováno",
            posta_interval_min=_env_int("POSTA_INTERVAL_MIN", 15),
            imap_password=os.environ.get("IMAP_PASSWORD", ""),
            backup_repository=os.environ.get("BACKUP_REPOSITORY", ""),
            backup_time=os.environ.get("BACKUP_TIME") or "02:30",
            restic_password=os.environ.get("RESTIC_PASSWORD", ""),
            smtp_host=os.environ.get("SMTP_HOST", ""),
            smtp_user=os.environ.get("SMTP_USER", ""),
            smtp_port=_env_int("SMTP_PORT", 465),
            smtp_security=_smtp_security(),
            smtp_from=os.environ.get("SMTP_FROM", ""),
            smtp_password=os.environ.get("SMTP_PASSWORD", ""),
            update_check=_env_bool("KONTROLA_AKTUALIZACI", True),
        )


def _is_origin(value: str) -> bool:
    """``https://host[:port]``; browsers allow passkeys over http only on localhost."""
    parts = urlsplit(value)
    if not parts.hostname or value != f"{parts.scheme}://{parts.netloc}" or "@" in parts.netloc:
        return False
    return parts.scheme == "https" or (parts.scheme == "http" and parts.hostname == "localhost")


def _smtp_security() -> str:
    value = os.environ.get("SMTP_SECURITY", "").strip().lower()
    if value in ("ssl", "starttls", "none"):
        return value
    # Default by port: 465 is implicit TLS, anything else upgrades with STARTTLS.
    return "ssl" if (os.environ.get("SMTP_PORT") or "465") == "465" else "starttls"


def _persisted_secret(config_dir: Path) -> str:
    """Fallback when SECRET_KEY is not set: generate once and keep it in /config."""
    path = config_dir / ".secret_key"
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    key = secrets.token_urlsafe(48)
    atomic_write_text(path, key)
    path.chmod(0o600)
    return key


@dataclass
class Firma:
    nazev: str = ""
    ico: str = ""
    dic: str = ""
    ulice: str = ""
    mesto: str = ""
    psc: str = ""
    email: str = ""
    telefon: str = ""
    web: str = ""
    zapis_rejstrik: str = ""


@dataclass
class Banka:
    ucet: str = ""
    iban: str = ""


@dataclass
class Fakturace:
    format_cisla: str = "RRRRNNNN"
    pocatecni_cislo: int = 1
    splatnost_dni: int = 14
    text_dph: str = "Nejsem plátce DPH."


@dataclass
class Evidence:
    """Start of the cash book in the app and opening balances (amounts as CSV text)."""

    zacatek: str = ""  # ISO date, e.g. 2027-01-01; empty = not set up yet
    pocatecni_hotovost: str = "0,00"
    pocatecni_banka: str = "0,00"


@dataclass
class Aplikace:
    pruvodce_dokoncen: bool = False


@dataclass
class FirmaConfig:
    firma: Firma = field(default_factory=Firma)
    banka: Banka = field(default_factory=Banka)
    fakturace: Fakturace = field(default_factory=Fakturace)
    evidence: Evidence = field(default_factory=Evidence)
    aplikace: Aplikace = field(default_factory=Aplikace)

    @classmethod
    def load(cls, path: Path) -> FirmaConfig:
        if not path.exists():
            return cls()
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(_toml_message(path, exc)) from None
        except UnicodeDecodeError:
            raise ConfigError(f"Soubor {path} není uložený v kódování UTF-8.") from None
        return cls(
            firma=_section(Firma, data, "firma", path),
            banka=_section(Banka, data, "banka", path),
            fakturace=_section(Fakturace, data, "fakturace", path),
            evidence=_section(Evidence, data, "evidence", path),
            aplikace=_section(Aplikace, data, "aplikace", path),
        )

    def save(self, path: Path) -> None:
        header = "# Konfigurace firmy pro Daňovou evidenci. Popis v docs/konfigurace.md.\n\n"
        atomic_write_text(path, header + tomli_w.dumps(asdict(self)))


_FIX_HINT = "Opravte ho v textovém editoru (popis v docs/konfigurace.md) a obnovte stránku."


def _toml_message(path: Path, exc: tomllib.TOMLDecodeError) -> str:
    text = str(exc)
    m = re.search(r"\s*\(at line ([0-9]+), column ([0-9]+)\)$", text)
    where = ""
    if m:
        where = f" na řádku {m.group(1)}, sloupec {m.group(2)}"
        text = text[: m.start()]
    elif "end of document" in text:
        where = " na konci souboru"
    return f"Soubor {path} má chybu v zápisu{where} ({text}). {_FIX_HINT}"


_TYPE_NAMES = {
    "str": (str, "text v uvozovkách"),
    "int": (int, "celé číslo"),
    "bool": (bool, "true nebo false"),
}


def _section[T](cls: type[T], data: dict[str, Any], name: str, path: Path) -> T:
    section = data.get(name)
    if section is None:
        return cls()
    if not isinstance(section, dict):
        raise ConfigError(f"Soubor {path}: [{name}] musí být sekce. {_FIX_HINT}")
    known = {f.name: f for f in fields(cls)}  # type: ignore[arg-type]
    values = {}
    for key, value in section.items():
        if key not in known:
            continue
        expected, label = _TYPE_NAMES[str(known[key].type)]
        # bool is a subclass of int, but `pocatecni_cislo = true` is still a mistake.
        if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
            raise ConfigError(
                f"Soubor {path}: v sekci [{name}] musí být {key} {label} (nyní {value!r}). "
                f"{_FIX_HINT}"
            )
        values[key] = value
    return cls(**values)
