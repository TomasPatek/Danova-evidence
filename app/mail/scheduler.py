"""Periodic mail fetching inside the app (APScheduler, one job, never overlapping)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler

from app.backup import Backup
from app.backup import configured as backup_configured
from app.config import FirmaConfig, Settings
from app.mail.fetch import FetchResult, MailProcessor
from app.mail.imap import Mailbox, imap_configured
from app.storage import Storage
from app.updates import Fetcher, UpdateChecker, fetch_latest_release, state_path

log = logging.getLogger(__name__)

MailboxFactory = Callable[[], Mailbox]


def fetch_now(settings: Settings, storage: Storage, factory: MailboxFactory) -> FetchResult:
    firma = FirmaConfig.load(settings.firma_path)
    return MailProcessor(storage, firma, settings).run(factory())


def backup_now(settings: Settings) -> None:
    Backup(settings).backup()


def check_updates_now(settings: Settings, fetch: Fetcher) -> None:
    UpdateChecker(state_path(settings.data_dir), fetch).check()


def start_scheduler(
    settings: Settings,
    storage: Storage,
    factory: MailboxFactory,
    update_fetch: Fetcher = fetch_latest_release,
) -> BackgroundScheduler | None:
    """Mail every N minutes, the nightly backup and the daily update check.

    Nothing runs when none of them is set up.
    """
    mail = settings.posta_interval_min > 0 and imap_configured(settings)
    backup = backup_configured(settings)
    updates = settings.update_check
    if not mail and not backup and not updates:
        log.info("Automatic mail fetching, backup and update check are off")
        return None
    scheduler = BackgroundScheduler(timezone="Europe/Prague")
    if mail:
        scheduler.add_job(
            fetch_now,
            "interval",
            minutes=settings.posta_interval_min,
            args=(settings, storage, factory),
            id="posta",
            max_instances=1,
            coalesce=True,
            # First run shortly after start, then every interval.
            next_run_time=datetime.now(ZoneInfo("Europe/Prague")) + timedelta(seconds=30),
        )
        log.info("Mail fetching every %d minutes", settings.posta_interval_min)
    if backup:
        hour, minute = settings.backup_hour_minute
        scheduler.add_job(
            backup_now,
            "cron",
            hour=hour,
            minute=minute,
            args=(settings,),
            id="zaloha",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=6 * 3600,
        )
        log.info("Nightly backup at %s", settings.backup_time)
    if updates:
        scheduler.add_job(
            check_updates_now,
            "interval",
            hours=24,
            args=(settings, update_fetch),
            id="aktualizace",
            max_instances=1,
            coalesce=True,
            next_run_time=datetime.now(ZoneInfo("Europe/Prague")) + timedelta(minutes=1),
        )
        log.info("Daily check for a new version is on")
    scheduler.start()
    return scheduler
