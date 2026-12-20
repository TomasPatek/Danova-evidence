"""Daily check for a newer release on GitHub; the app only tells, it never updates itself.

The request carries no data from the records, only a generic User-Agent with the running
version. The last result is kept in ``data/.cache/aktualizace.json`` (not backed up).
Turn it off with ``KONTROLA_AKTUALIZACI=false`` in ``.env``.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import httpx

from app import __version__
from app.storage.atomic import atomic_write_text

log = logging.getLogger(__name__)

REPOSITORY = "TomasPatek/Danova-evidence"
RELEASES_API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPOSITORY}/releases"
UPDATE_GUIDE = f"https://github.com/{REPOSITORY}/blob/main/docs/aktualizace.md"

_VERSION_RE = re.compile(r"v?([0-9]+)\.([0-9]+)\.([0-9]+)")


@dataclass(frozen=True)
class Release:
    version: str
    url: str


Fetcher = Callable[[], Release]


def parse_version(text: str) -> tuple[int, int, int] | None:
    m = _VERSION_RE.fullmatch(text.strip())
    if m is None:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def is_newer(candidate: str, current: str) -> bool:
    new, old = parse_version(candidate), parse_version(current)
    return new is not None and old is not None and new > old


def fetch_latest_release(timeout: float = 10.0) -> Release:
    """Latest published (not draft, not pre-release) release from the GitHub API."""
    resp = httpx.get(
        RELEASES_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"danova-evidence/{__version__}",
        },
        timeout=timeout,
        follow_redirects=True,
    )
    resp.raise_for_status()
    data = resp.json()
    tag = str(data.get("tag_name") or "")
    if parse_version(tag) is None:
        raise ValueError(f"unexpected release tag {tag!r}")
    url = str(data.get("html_url") or "")
    if not url.startswith(f"https://github.com/{REPOSITORY}/"):
        url = RELEASES_PAGE
    return Release(version=tag.lstrip("v"), url=url)


@dataclass
class UpdateState:
    checked_at: str = ""  # ISO timestamp of the last attempt
    latest: str = ""  # last version GitHub reported
    url: str = ""
    error: str = ""  # Czech message of the last failed attempt, empty when it worked

    @property
    def checked(self) -> datetime | None:
        try:
            return datetime.fromisoformat(self.checked_at) if self.checked_at else None
        except ValueError:
            return None


class UpdateChecker:
    def __init__(self, path: Path, fetch: Fetcher, current: str = __version__) -> None:
        self.path = path
        self.fetch = fetch
        self.current = current

    def state(self) -> UpdateState:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return UpdateState()
        if not isinstance(raw, dict):
            return UpdateState()
        fields = UpdateState.__dataclass_fields__
        return UpdateState(**{k: str(v) for k, v in raw.items() if k in fields})

    def check(self, now: datetime | None = None) -> UpdateState:
        """Ask GitHub now; a failure is remembered, the last known version is kept."""
        previous = self.state()
        when = (now or datetime.now()).isoformat(timespec="seconds")
        try:
            release = self.fetch()
        except Exception as exc:  # network, HTTP status, unexpected JSON: never fatal
            log.warning("Update check failed: %s", exc)
            state = UpdateState(
                checked_at=when,
                latest=previous.latest,
                url=previous.url,
                error="GitHub teď neodpovídá nebo není dostupný internet. "
                "Aplikace to zkusí znovu zítra.",
            )
        else:
            state = UpdateState(checked_at=when, latest=release.version, url=release.url)
            if is_newer(release.version, self.current):
                log.info("New version %s is available (running %s)", release.version, self.current)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps(asdict(state), ensure_ascii=False) + "\n")
        return state

    def available(self) -> UpdateState | None:
        """The last check's result when it found a newer version than the running one."""
        state = self.state()
        return state if is_newer(state.latest, self.current) else None


def state_path(data_dir: Path) -> Path:
    return data_dir / ".cache" / "aktualizace.json"
