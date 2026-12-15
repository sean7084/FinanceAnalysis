"""Backfill ``IndexValuationDaily`` for the indices the ETF pool actually tracks.

One call per index covers its whole history, so the cost is the number of *distinct* tracked
indices (a few hundred), not the number of ETFs. Only mapped indices are synced: pulling the
whole index universe would spend the rate limit on codes no ETF references.

``--working-set`` narrows the run to the registered 20-code working set (#157). The API caps
one call at 3000 rows, so the command pages backwards in 3000-row windows: a single call would
silently truncate any index whose history is longer than 3000 sessions.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

import tushare as ts
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.etf_rotation.models import ETFIndexMapping, IndexValuationDaily
from apps.etf_rotation.valuation_qc import VALUATION_WORKING_SET

NUMERIC = ('pe_ttm', 'pb', 'turnover_rate', 'total_mv', 'float_mv')
PAGE_ROWS = 3000


class Command(BaseCommand):
    help = 'Sync index valuation history for every index mapped from an ETF.'

    def add_arguments(self, parser):
        parser.add_argument('--start', default='20100101', help='Start date YYYYMMDD.')
        parser.add_argument('--end', default='', help='End date YYYYMMDD (default today).')
        parser.add_argument('--limit', type=int, default=0, help='Only the first N indices.')
        parser.add_argument('--pause', type=float, default=1.2,
                            help='Seconds between calls (default 1.2; the free tier throttles '
                                 'above roughly one call per second and then returns empty '
                                 'frames instead of an error).')
        parser.add_argument('--only-missing', action='store_true',
                            help='Skip index codes that already have valuation rows.')
        parser.add_argument('--working-set', action='store_true',
                            help='Sync only the registered #157 working set (VALUATION_WORKING_SET, '
                                 'intersected with the ETF mapping).')
        parser.add_argument('--dry-run', action='store_true',
                            help='Print the codes that would be synced and exit (no API calls, no writes).')

    def handle(self, *args, **options):
        token = getattr(settings, 'TUSHARE_TOKEN', None)
        if not token:
            raise CommandError('TUSHARE_TOKEN is not configured.')

        mapped_all = list(
            ETFIndexMapping.objects.order_by('index_code')
            .values_list('index_code', flat=True).distinct()
        )
        if options['working_set']:
            mapped_set = set(mapped_all)
            unmapped = [code for code in VALUATION_WORKING_SET if code not in mapped_set]
            if unmapped:
                self.stdout.write(self.style.WARNING(
                    f'working-set code(s) not in the ETF mapping, skipped: {", ".join(unmapped)}'
                ))
            codes = [code for code in VALUATION_WORKING_SET if code in mapped_set]
        else:
            codes = mapped_all
        if options['only_missing']:
            have = set(IndexValuationDaily.objects.values_list('index_code', flat=True).distinct())
            codes = [code for code in codes if code not in have]
            self.stdout.write(f'{len(codes)} index code(s) still missing valuation')
        if options['limit']:
            codes = codes[:options['limit']]
        if not codes:
            raise CommandError(
                'no ETF -> index mapping yet; run build_etf_index_mapping first.'
            )
        self.stdout.write(f'index valuation: {len(codes)} index code(s)')
        if options['dry_run']:
            self.stdout.write('dry run: ' + ' '.join(codes))
            return

        pro = ts.pro_api(token)
        end = options['end'] or timezone.localdate().strftime('%Y%m%d')
        written = failed = 0
        for position, code in enumerate(codes, start=1):
            frame = _fetch_history(pro, code, options['start'], end, options['pause'], self.stderr)
            if frame is None:
                failed += 1
                self.stdout.write(f'  {code}: no rows after retries')
                continue
            payload = []
            for row in frame.itertuples(index=False):
                payload.append(IndexValuationDaily(
                    index_code=str(row.ts_code),
                    date=_as_date(row.trade_date),
                    **{name: _float(getattr(row, name, None)) for name in NUMERIC},
                ))
            with transaction.atomic():
                IndexValuationDaily.objects.bulk_create(
                    payload, batch_size=2000,
                    update_conflicts=True,
                    unique_fields=['index_code', 'date'],
                    update_fields=list(NUMERIC),
                )
            written += len(payload)
            if position % 25 == 0:
                self.stdout.write(f'  {position}/{len(codes)} indices, {written} rows')
            time.sleep(options['pause'])
        self.stdout.write(
            self.style.SUCCESS(f'synced {written} row(s) for {len(codes) - failed} index code(s)')
        )
        if failed:
            self.stdout.write(self.style.WARNING(f'{failed} index code(s) failed'))


def _fetch_history(pro, code, start, end, pause, stderr):
    """Fetch the full history for one code, paging backwards in 3000-row windows.

    The free tier answers a throttled call with an *empty frame*, not an error, so "no rows" is
    ambiguous between "this index has no valuation" and "slow down": retry with backoff before
    believing a window is empty. Returns None when no window returned rows.
    """
    frames = []
    cursor_end = end
    for _ in range(100):
        frame = None
        for attempt in range(3):
            try:
                frame = pro.index_dailybasic(
                    ts_code=code, start_date=start, end_date=cursor_end,
                )
            except Exception as exc:  # network, rate limit, unknown code
                stderr.write(f'  {code}: {type(exc).__name__} {str(exc)[:80]}')
                frame = None
            if frame is not None and not frame.empty:
                break
            time.sleep(max(3.0, pause * (attempt + 2)))
        if frame is None or frame.empty:
            break
        frames.append(frame)
        if len(frame) < PAGE_ROWS:
            break
        earliest = str(frame['trade_date'].min())
        if earliest <= str(start):
            break
        try:
            cursor_end = (
                datetime.strptime(earliest, '%Y%m%d').date() - timedelta(days=1)
            ).strftime('%Y%m%d')
        except ValueError:
            break
        time.sleep(pause)
    if not frames:
        return None
    if len(frames) == 1:
        return frames[0]
    import pandas as pd

    return pd.concat(frames, ignore_index=True).drop_duplicates(subset=['trade_date'])


def _as_date(value):
    text = str(value).replace('-', '')
    return f'{text[0:4]}-{text[4:6]}-{text[6:8]}'


def _float(value):
    try:
        if value is None or value == '':
            return None
        return float(value)
    except (TypeError, ValueError):
        return None
