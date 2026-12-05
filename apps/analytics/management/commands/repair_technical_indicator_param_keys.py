"""Repair ``TechnicalIndicator.param_key`` rows whose stored key no longer canonicalises.

Before the STOCH/ADX strip list was widened, both writers embedded their computed outputs
in the key, so those rows carry a key that no longer equals what ``canonical_param_key``
derives from their own payload. ``backfill_indicator_param_key`` cannot find them: its
predicate is ``param_key IS NULL`` and these rows have keys.

Bounded by day, one statement (or a small batch of per-row trims) per chunk, no
transaction spanning a chunk -- a long transaction on this shared database blocks vacuum.
Collisions on ``ti_session_variant_uniq`` are checked and reported before any write,
because a rewrite must never have to merge two rows.

Dry-run by default; ``--execute`` is an owner-gated production write.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone as dt_timezone

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from apps.analytics.indicator_params import COMPUTED_OUTPUT_KEYS
from apps.analytics.models import TechnicalIndicator

from .backfill_indicator_param_key import KEY_SQL, compare_sql_and_python, sql_param_keys

INDICATOR_TYPES = ('STOCH', 'ADX')
DEFAULT_START_DATE = date(2026, 12, 1)


class Command(BaseCommand):
    help = ('Repair TechnicalIndicator.param_key drift for STOCH/ADX rows written before '
            'their computed outputs were stripped from the key (dry-run unless --execute).')

    def add_arguments(self, parser):
        parser.add_argument('--execute', action='store_true',
                            help='Actually rewrite. Without this the command only reports.')
        parser.add_argument('--start-date', default=DEFAULT_START_DATE.isoformat(),
                            help='First day (inclusive) to scan, ISO format. Default 2026-12-01, '
                                 'the first day the pre-fix writers ran.')
        parser.add_argument('--end-date', default=None,
                            help='Last day (inclusive) to scan, ISO format. Default: today (UTC).')
        parser.add_argument('--max-assets', type=int, default=None,
                            help='Restrict to the N lowest asset ids present in the window, '
                                 'for a single-asset smoke test before a full run.')
        parser.add_argument('--verify-sample', type=int, default=2000,
                            help='Candidates to cross-check between SQL and Python before any '
                                 'write; a mismatch aborts the run. 0 disables the check.')
        parser.add_argument('--statement-timeout', type=int, default=300,
                            help='Per-statement timeout in seconds. Bounds the command so it '
                                 'cannot leave an orphan backend behind.')
        parser.add_argument('--collision-limit', type=int, default=20,
                            help='How many colliding candidate rows to print before aborting.')

    def handle(self, *args, **options):
        execute = options['execute']
        start = date.fromisoformat(options['start_date'])
        end = (date.fromisoformat(options['end_date']) if options['end_date']
               else datetime.now(dt_timezone.utc).date())
        if end < start:
            raise CommandError('--end-date is before --start-date.')

        with connection.cursor() as cursor:
            cursor.execute(f"SET statement_timeout = '{int(options['statement_timeout'])}s'")

        scope_assets = None
        if options['max_assets'] is not None:
            scope_assets = self._window_asset_ids(start, end, options['max_assets'])

        self.stdout.write(
            f'window={start}..{end} execute={execute} '
            f'assets={len(scope_assets) if scope_assets is not None else "all"}'
        )

        total_candidates = 0
        total_repaired = 0
        day = start
        while day <= end:
            lower = datetime(day.year, day.month, day.day, tzinfo=dt_timezone.utc)
            upper = lower + timedelta(days=1)
            rows = self._candidates(lower, upper, scope_assets)
            if rows:
                day_candidates, day_repaired = self._process_chunk(
                    rows, execute, options['verify_sample'], options['collision_limit']
                )
                total_candidates += day_candidates
                total_repaired += day_repaired
                self.stdout.write(
                    f'  {day} candidates={day_candidates} repaired={day_repaired}'
                )
            day = upper.date()

        verb = 'repaired' if execute else 'would repair'
        self.stdout.write(f'candidates={total_candidates} {verb}={total_repaired}')

        if execute and total_candidates != total_repaired:
            raise CommandError(
                f'{total_candidates - total_repaired} candidates were not repaired; re-run.'
            )

    def _window_asset_ids(self, start, end, limit):
        lower = datetime(start.year, start.month, start.day, tzinfo=dt_timezone.utc)
        upper = datetime(end.year, end.month, end.day, tzinfo=dt_timezone.utc) + timedelta(days=1)
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT DISTINCT asset_id FROM analytics_technicalindicator '
                'WHERE "timestamp" >= %s AND "timestamp" < %s '
                'AND indicator_type = ANY(%s) ORDER BY asset_id LIMIT %s',
                [lower, upper, list(INDICATOR_TYPES), limit],
            )
            return [row[0] for row in cursor.fetchall()]

    def _candidates(self, lower, upper, scope_assets):
        filters = ['t."timestamp" >= %s', 't."timestamp" < %s', 't.indicator_type = ANY(%s)']
        params = [lower, upper, list(INDICATOR_TYPES)]
        if scope_assets is not None:
            filters.append('t.asset_id = ANY(%s)')
            params.append(scope_assets)
        sql = (
            'SELECT t.id, t.indicator_type, t.parameters, t.param_key '
            'FROM analytics_technicalindicator t WHERE '
            + ' AND '.join(filters)
            + f' AND t.param_key IS DISTINCT FROM ({KEY_SQL})'
            ' ORDER BY t.id'
        )
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            columns = [col[0] for col in cursor.description]
            rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
        # A raw cursor hands jsonb back as text; the Python half of the verify and the
        # payload trim both need the mapping. (The ORM decodes, which is why
        # backfill_indicator_param_key never had to do this.)
        for row in rows:
            if isinstance(row['parameters'], str):
                row['parameters'] = json.loads(row['parameters'])
        return rows

    def _process_chunk(self, rows, execute, verify_sample, collision_limit):
        ids = [row['id'] for row in rows]

        if verify_sample > 0:
            mismatches = compare_sql_and_python(rows[:verify_sample], sql_param_keys(ids[:verify_sample]))
            if mismatches:
                for mismatch in mismatches[:10]:
                    self.stderr.write(f'  MISMATCH id={mismatch[0]} type={mismatch[1]} '
                                      f'python={mismatch[2]!r} sql={mismatch[3]!r}')
                raise CommandError(
                    f'{len(mismatches)} sampled keys differ between SQL and Python; '
                    'aborting before any write.'
                )

        collisions = self._collisions(ids)
        if collisions:
            for collision in collisions[:collision_limit]:
                self.stderr.write(
                    f'  COLLISION id={collision[0]} asset={collision[1]} '
                    f'type={collision[2]} new_key={collision[4]!r} '
                    f'conflicts_with={collision[5]}'
                )
            raise CommandError(
                f'{len(collisions)} candidate row(s) would collide with an existing key; '
                'nothing was written. Resolve the duplicates before repairing.'
            )

        if not execute:
            return len(rows), 0

        with connection.cursor() as cursor:
            cursor.execute(
                f'UPDATE analytics_technicalindicator t SET param_key = ({KEY_SQL}) '
                'WHERE t.id = ANY(%s) AND t.param_key IS DISTINCT FROM (' + KEY_SQL + ')',
                [ids],
            )
            rewritten = cursor.rowcount

        # Trim the payload so the row matches what the fixed writer produces; the key is
        # already derived, this only removes the computed outputs from the jsonb.
        with connection.cursor() as cursor:
            for row in rows:
                outputs = COMPUTED_OUTPUT_KEYS.get(row['indicator_type'], frozenset())
                trimmed = {k: v for k, v in (row['parameters'] or {}).items()
                           if k not in outputs}
                cursor.execute(
                    'UPDATE analytics_technicalindicator SET parameters = %s::jsonb WHERE id = %s',
                    [json.dumps(trimmed, sort_keys=True), row['id']],
                )
        return len(rows), rewritten

    def _collisions(self, ids):
        with connection.cursor() as cursor:
            cursor.execute(
                'WITH cand AS ('
                '  SELECT t.id, t.asset_id, t.indicator_type, t."timestamp", '
                f'         ({KEY_SQL}) AS new_key '
                '  FROM analytics_technicalindicator t WHERE t.id = ANY(%s)'
                ') '
                'SELECT c.id, c.asset_id, c.indicator_type, c."timestamp", c.new_key, x.id '
                'FROM cand c JOIN analytics_technicalindicator x '
                '  ON x.asset_id = c.asset_id AND x.indicator_type = c.indicator_type '
                ' AND x."timestamp" = c."timestamp" AND x.param_key = c.new_key '
                ' AND x.id <> c.id',
                [ids],
            )
            return cursor.fetchall()
