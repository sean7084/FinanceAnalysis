"""Backfill the five TuShare daily cross-sections over explicit trading dates, by date.

The iteration order is DESCENDING (newest session first) and is load-bearing.
``build_ohlcv_rows`` / ``_resolve_adj_basis`` prefer the stored newest bar's
adjustment factor whenever it is newer than the window being written, so with a
descending walk the very first row written for each asset -- its newest session --
pins the final basis for every older session: zero rebases, a single quantization,
row-for-row identical to a per-asset full-window ``sync_asset_history`` fetch.
Ascending order (the nightly path) instead sees each ex-dividend event inside the
window and re-bases the already-written prefix. Do not flip this ordering.

Each date is fetched and written through ``apps.markets.full_market_sync``
(``backfill_dates``): one date is five TuShare calls, family failures are recorded
per family and never abort the remaining dates, and the checkpoint file
(``{iso_date: {family: "ok"}}``) is rewritten atomically after every synced date.
``--dry-run`` plans the dates from the local exchange calendar with no provider
calls, no writes and no checkpoint mutation.
"""

from __future__ import annotations

import json
import os
import time
from datetime import date
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.core.date_floor import get_historical_data_floor
from apps.core.tushare_client import pro as tushare_pro
from apps.markets.full_market_sync import (
    ALL_FAMILIES,
    backfill_dates,
    normalize_families,
    open_session_dates,
)


def _parse_date(value, name):
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise CommandError(f'Invalid {name}: {value}. Expected YYYY-MM-DD.') from exc


class Command(BaseCommand):
    help = (
        'Backfill full-market daily cross-sections (daily, adj_factor, daily_basic, '
        'moneyflow, margin) over the exchange calendar, newest session first.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--start-date', default=get_historical_data_floor().isoformat())
        parser.add_argument('--end-date', default=timezone.localdate().isoformat())
        parser.add_argument(
            '--families',
            default=','.join(ALL_FAMILIES),
            help='Comma-separated families to sync. Default: all five.',
        )
        parser.add_argument(
            '--checkpoint-file',
            default='',
            help='JSON file recording {iso_date: {family: "ok"}}, rewritten atomically after each date.',
        )
        parser.add_argument(
            '--resume-from-checkpoint',
            action='store_true',
            help='Reuse --checkpoint-file and skip dates whose requested families are all ok.',
        )
        parser.add_argument(
            '--limit-dates',
            type=int,
            default=0,
            help='Stop after this many synced dates. 0 means no cap.',
        )
        parser.add_argument(
            '--pause',
            type=float,
            default=float(getattr(settings, 'FULL_MARKET_REQUEST_SLEEP_SECONDS', 0.35)),
            help='Seconds to sleep between synced dates. Default: FULL_MARKET_REQUEST_SLEEP_SECONDS.',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='List dates that would be synced; no provider calls, no writes, no checkpoint changes.',
        )
        group = parser.add_mutually_exclusive_group()
        group.add_argument(
            '--derive-capital-flow',
            dest='derive_capital_flow',
            action='store_true',
            default=None,
            help='Force capital-flow snapshot derivation (default: on iff moneyflow and margin are requested).',
        )
        group.add_argument(
            '--no-derive-capital-flow',
            dest='derive_capital_flow',
            action='store_false',
            default=None,
            help='Skip capital-flow snapshot derivation.',
        )

    def _load_checkpoint(self, checkpoint_path, resume):
        if checkpoint_path is None:
            return {}
        if not checkpoint_path.exists():
            if resume:
                self.stdout.write(self.style.WARNING(
                    f'Checkpoint file {checkpoint_path} does not exist yet; starting a fresh checkpoint.'
                ))
            return {}
        if not resume:
            self.stdout.write(self.style.WARNING(
                f'Checkpoint file exists at {checkpoint_path}; pass --resume-from-checkpoint to reuse it. It will be overwritten.'
            ))
            return {}
        try:
            loaded = json.loads(checkpoint_path.read_text(encoding='utf-8') or '{}')
        except (OSError, json.JSONDecodeError) as exc:
            raise CommandError(f'Checkpoint file {checkpoint_path} could not be read as JSON: {exc}') from exc
        if not isinstance(loaded, dict):
            raise CommandError(
                f'Checkpoint file {checkpoint_path} must hold a JSON object of {{iso_date: {{family: "ok"}}}}.'
            )
        return loaded

    def _write_checkpoint(self, checkpoint_path, checkpoint):
        """Atomic tmp+rename so a kill mid-write cannot corrupt the checkpoint."""
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(checkpoint, ensure_ascii=True, indent=2, sort_keys=True)
        temp_path = checkpoint_path.with_name(f'{checkpoint_path.name}.{uuid4().hex}.tmp')
        temp_path.write_text(payload, encoding='utf-8')
        os.replace(temp_path, checkpoint_path)

    def handle(self, *args, **options):
        floor_date = get_historical_data_floor()
        start_date = _parse_date(options['start_date'], 'start-date')
        end_date = _parse_date(options['end_date'], 'end-date')
        if start_date < floor_date:
            raise CommandError(
                f'--start-date {start_date.isoformat()} is before HISTORICAL_DATA_FLOOR='
                f'{floor_date.isoformat()}; refusing to request pre-floor history.'
            )
        if end_date < start_date:
            raise CommandError('--end-date must be on or after --start-date.')
        try:
            families = normalize_families(options['families'])
        except ValueError as exc:
            raise CommandError(str(exc)) from exc

        dry_run = bool(options['dry_run'])
        limit_dates = max(int(options['limit_dates'] or 0), 0)
        pause_seconds = max(float(options['pause'] or 0.0), 0.0)
        checkpoint_file = str(options.get('checkpoint_file') or '').strip()
        checkpoint_path = Path(checkpoint_file).expanduser() if checkpoint_file else None
        checkpoint = self._load_checkpoint(checkpoint_path, bool(options['resume_from_checkpoint']))

        dates = open_session_dates(start_date, end_date)
        # Newest session first: pins each asset's adjustment basis on its first
        # write so older sessions need no rebase. See the module docstring.
        dates.reverse()
        if not dates:
            raise CommandError(
                f'No ExchangeTradingCalendar open sessions between {start_date.isoformat()} and {end_date.isoformat()}.'
            )

        pro = None
        if not dry_run:
            if not getattr(settings, 'TUSHARE_TOKEN', None):
                raise CommandError('TUSHARE_TOKEN is not configured.')
            pro = tushare_pro()

        processed = 0

        def on_date(record):
            nonlocal processed
            iso = record['trade_date']
            status = record.get('status')
            if status == 'skipped':
                self.stdout.write(f'{iso}: skipped ({record.get("reason", "checkpoint")})')
                return
            if status == 'dry_run':
                processed += 1
                self.stdout.write(f'{iso}: would sync families={",".join(families)}')
                return
            processed += 1
            parts = [
                f'{family}={record["families"].get(family, {}).get("status", "skipped")}'
                f'({record["families"].get(family, {}).get("rows", 0)})'
                for family in families
            ]
            self.stdout.write(
                f'[{processed}] {iso}: ' + ', '.join(parts)
                + f', capital_flow_rows={record.get("capital_flow_rows", 0)}'
            )
            for failure in record.get('failures', []):
                self.stderr.write(self.style.ERROR(f'  {iso} {failure["family"]}: {failure["error"]}'))
            if checkpoint_path is not None:
                self._write_checkpoint(checkpoint_path, checkpoint)
            if pause_seconds > 0:
                time.sleep(pause_seconds)

        summary = backfill_dates(
            dates,
            families=families,
            pro=pro,
            checkpoint=checkpoint,
            derive_capital_flow=options['derive_capital_flow'],
            dry_run=dry_run,
            max_dates=limit_dates or None,
            on_date=on_date,
        )

        if dry_run:
            self.stdout.write(self.style.SUCCESS(
                f'Dry run: {summary["dates_dry_run"]} date(s) would be synced '
                f'({summary["dates_skipped_checkpoint"]} already ok in checkpoint), '
                f'families={",".join(families)}; no provider calls, no writes, no checkpoint changes.'
            ))
            return ''
        self.stdout.write(self.style.SUCCESS(
            'Full-market backfill complete: '
            f'dates_total={summary["dates_total"]}, dates_processed={summary["dates_processed"]}, '
            f'dates_skipped_checkpoint={summary["dates_skipped_checkpoint"]}, '
            f'dates_with_failures={summary["dates_with_failures"]}, '
            f'family_rows={summary["family_rows"]}, capital_flow_rows={summary["capital_flow_rows"]}'
        ))
        return ''
