"""Tests for the bounded catch-up loop: ordering, budget, lock and dedupe."""

import time
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from celery.exceptions import SoftTimeLimitExceeded
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.catchup import registry, repairs, service
from apps.catchup.detectors import CatchUpContext, SeriesGap, calendar_scan_start
from apps.catchup.models import CatchUpRun
from apps.catchup.repairs import MACRO_YIELDS_DENIED_KEY
from apps.catchup.tests_detectors import DAILY_DISPATCHER, seed_periodic_task, watermark_at
from apps.etf_rotation.models import ETFDaily, ETFUniverse
from apps.factors.models import CapitalFlowSnapshot
from apps.markets.full_market_sync import ALL_FAMILIES, CALLS_PER_DATE
from apps.markets.models import (
    Asset,
    BenchmarkIndexDaily,
    ExchangeTradingCalendar,
    Market,
    OHLCV,
)
from apps.markets.tasks import DEFAULT_INDEX_CODES

AS_OF = date(2026, 10, 30)
OPEN_DAYS = [date(2026, 10, 26), date(2026, 10, 27), date(2026, 10, 28),
             date(2026, 10, 29), date(2026, 10, 30)]

# Tests must not depend on a live Redis, and a leaked lock would silently turn
# every later test in the class into a no-op.
LOC_MEM_CACHE = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'catchup-tests',
    },
}


@override_settings(CACHES=LOC_MEM_CACHE, CATCHUP_LOOKBACK_TRADING_DAYS=10)
class CatchUpRunLoopTests(TestCase):
    def setUp(self):
        cache.clear()
        # Seed every calendar day the pre-open_dates scan looks at, not just the open
        # ones: backfill_trading_calendar writes a row for closed days too, so a
        # sparse fixture would make every test start from a phantom calendar gap.
        open_days = set(OPEN_DAYS)
        scan_start = calendar_scan_start(AS_OF)
        day = scan_start
        rows = []
        while day <= AS_OF:
            rows.append(ExchangeTradingCalendar(
                exchange_code='SSE', trade_date=day, is_open=day in open_days))
            day += timedelta(days=1)
        ExchangeTradingCalendar.objects.bulk_create(rows)
        self.market = Market.objects.create(code='CN', name='China')
        self.assets = [
            Asset.objects.create(market=self.market, symbol=f'60000{i}',
                                 ts_code=f'60000{i}.SH', name=f'A{i}',
                                 list_date=date(2015, 1, 1))
            for i in range(4)
        ]
        self.commands = []
        self.backfills = []
        self.backfill_mock = None

    def tearDown(self):
        cache.clear()

    def record_command(self, name, *args, **kwargs):
        self.commands.append((name, kwargs))
        return ''

    def record_backfill(self, dates, **kwargs):
        self.backfills.append((list(dates), kwargs))
        return {'failures': [], 'family_rows': {}, 'capital_flow_rows': 0}

    def seed_dispatcher(self, days_ago=0):
        seed_periodic_task(DAILY_DISPATCHER, watermark_at(AS_OF, days_ago))

    def run_catch_up(self, **kwargs):
        kwargs.setdefault('as_of', AS_OF)
        kwargs.setdefault('max_calls', 500)
        kwargs.setdefault('max_seconds', 600)
        with patch('apps.catchup.repairs.call_command', side_effect=self.record_command), \
                patch('apps.markets.full_market_sync.backfill_dates',
                      side_effect=self.record_backfill) as backfill:
            self.backfill_mock = backfill
            return service.run_catch_up(**kwargs)

    def outcome_for(self, rows, name):
        return next((row for row in rows if row.series == name), None)

    def budget(self, calls=100):
        return service.Budget(max_calls=calls, deadline=time.monotonic() + 60,
                              lock_ttl=600, holder='manual')

    # --- ordering ----------------------------------------------------------

    def test_calendar_repaired_before_dependents(self):
        ExchangeTradingCalendar.objects.filter(trade_date=OPEN_DAYS[-1]).delete()
        self.seed_dispatcher(days_ago=9)
        self.run_catch_up(series=['trading_calendar', 'benchmark_index'])
        self.assertEqual(self.commands[0][0], 'backfill_trading_calendar')

    def test_no_open_dates_stops_before_the_downstream_scan(self):
        # With no calendar rows at all nothing downstream can be scanned, so the run
        # must stop rather than report seventeen meaningless gaps.
        ExchangeTradingCalendar.objects.all().delete()
        rows = self.run_catch_up()
        self.assertEqual([row.series for row in rows], ['trading_calendar'])

    # --- OHLCV is one by-date pass, never the per-asset chord ---------------

    def test_ohlcv_repaired_by_date_through_the_per_date_budget(self):
        OHLCV.objects.bulk_create([
            OHLCV(asset=asset, date=day, open=1, high=1, low=1, close=1,
                  adj_close=1, volume=1, amount=1)
            for asset in self.assets for day in OPEN_DAYS
        ])
        # Collapse three dates. The by-date backfill syncs all of them in one pass
        # of five cross-section calls per date, instead of fanning out a per-asset
        # dispatcher.
        missing = OPEN_DAYS[-3:]
        OHLCV.objects.filter(date__in=missing).delete()
        self.seed_dispatcher()
        rows = self.run_catch_up(series=['ohlcv'])
        row = self.outcome_for(rows, 'ohlcv')
        self.assertEqual(row.outcome, CatchUpRun.Outcome.OK)
        self.assertEqual(row.gap_start, missing[0])
        self.assertEqual(row.gap_end, missing[-1])
        self.assertEqual(row.units_done, 3)
        self.assertEqual(row.units_remaining, 0)
        self.assertEqual(row.estimated_calls, CALLS_PER_DATE * len(missing))
        self.assertEqual(row.repaired_dates, [day.isoformat() for day in missing])
        self.assertEqual(self.backfill_mock.call_count, 1)
        dates, kwargs = self.backfills[0]
        self.assertEqual(dates, list(missing))
        self.assertEqual(kwargs['families'], ALL_FAMILIES)
        self.assertTrue(kwargs['derive_capital_flow'])

    def test_ohlcv_repair_truncates_the_date_list_when_the_budget_runs_out(self):
        OHLCV.objects.bulk_create([
            OHLCV(asset=asset, date=day, open=1, high=1, low=1, close=1,
                  adj_close=1, volume=1, amount=1)
            for asset in self.assets for day in OPEN_DAYS
        ])
        missing = OPEN_DAYS[-3:]
        OHLCV.objects.filter(date__in=missing).delete()
        self.seed_dispatcher()

        # 10 calls at CALLS_PER_DATE=5 per date buys two of the three missing dates.
        rows = self.run_catch_up(series=['ohlcv'], max_calls=10)
        row = self.outcome_for(rows, 'ohlcv')
        self.assertEqual(row.outcome, CatchUpRun.Outcome.PARTIAL)
        self.assertEqual(row.units_done, 2)
        self.assertEqual(row.units_remaining, 1)
        self.assertEqual(row.estimated_calls, 10)
        dates, _ = self.backfills[0]
        self.assertEqual(dates, list(missing[:2]))

    def test_a_failed_by_date_backfill_is_not_recorded_as_success(self):
        OHLCV.objects.bulk_create([
            OHLCV(asset=asset, date=day, open=1, high=1, low=1, close=1,
                  adj_close=1, volume=1, amount=1)
            for asset in self.assets for day in OPEN_DAYS
        ])
        OHLCV.objects.filter(date__in=OPEN_DAYS[-3:]).delete()
        self.seed_dispatcher()
        # Family failures come back in the summary (never raised by the by-date
        # core); a repair that wrapped any return in ``_ok`` would record a sync
        # that wrote nothing as OK and leave the derived layer silently stale.
        with patch('apps.markets.full_market_sync.backfill_dates',
                   return_value={
                       'failures': [{
                           'trade_date': OPEN_DAYS[-1].isoformat(),
                           'family': 'daily',
                           'error': 'RuntimeError: boom',
                       }],
                       'family_rows': {},
                       'capital_flow_rows': 0,
                   }):
            rows = service.run_catch_up(as_of=AS_OF, max_calls=500, max_seconds=600,
                                        series=['ohlcv'])
        row = self.outcome_for(rows, 'ohlcv')
        self.assertTrue(row.pk)  # `_record` persists FAILED rows, never dedupes them
        self.assertEqual(row.outcome, CatchUpRun.Outcome.FAILED)
        self.assertIn('daily', row.detail)
        self.assertIn('boom', row.detail)
        self.assertNotEqual(row.outcome, CatchUpRun.Outcome.OK)

    # --- budget ------------------------------------------------------------

    def test_series_budget_debits_the_parent_exactly_once_per_spend(self):
        # A capped series must stay visible in the run total. If spend() never
        # debited the parent the loop's affordability gate would over-commit;
        # if it debited twice, every later series would starve.
        parent = self.budget(calls=100)
        series = service._SeriesBudget(parent, max_calls=10)
        self.assertEqual(series.remaining_calls, 10)
        series.spend(4)
        self.assertEqual((parent.spent_calls, parent.remaining_calls), (4, 96))
        self.assertEqual(series.remaining_calls, 6)
        series.spend(6)
        self.assertEqual((parent.spent_calls, parent.remaining_calls), (10, 90))
        self.assertEqual(series.remaining_calls, 0)
        # margin_seconds=0: the helper's deadline is 60s out and the default margin
        # is 60s, so only an explicit margin isolates the cap from the wall clock.
        self.assertFalse(series.can_afford(1, margin_seconds=0))

    def test_series_budget_ceiling_bounds_affordability_not_the_parent_budget(self):
        parent = self.budget(calls=100)
        series = service._SeriesBudget(parent, max_calls=7)
        # The cap, not the parent's 100 remaining, decides how many assets fit.
        self.assertEqual(series.affordable_assets(calls_per_asset=3), 2)
        self.assertEqual(series.take_dates(list(range(10)), cost_per_unit=2), [0, 1, 2])
        series.spend(6)
        self.assertTrue(series.can_afford(1, margin_seconds=0))
        self.assertFalse(series.can_afford(2, margin_seconds=0))  # cap spent, parent still has 94
        self.assertEqual(parent.spent_calls, 6)
        # A nearly exhausted parent is still the binding limit when it is smaller.
        tight = service._SeriesBudget(self.budget(calls=2), max_calls=40)
        self.assertEqual(tight.remaining_calls, 2)
        self.assertEqual(tight.affordable_assets(calls_per_asset=3), 1)

    def test_call_budget_stops_run(self):
        ExchangeTradingCalendar.objects.filter(trade_date=OPEN_DAYS[-1]).delete()
        self.seed_dispatcher(days_ago=9)
        rows = self.run_catch_up(series=['trading_calendar', 'benchmark_index'],
                                 max_calls=2)
        partial = [row for row in rows
                   if row.outcome == CatchUpRun.Outcome.PARTIAL
                   and 'budget exhausted' in row.detail]
        self.assertTrue(partial)
        self.assertGreater(partial[0].units_remaining, 0)

    def test_soft_time_limit_marks_partial_and_stops(self):
        ExchangeTradingCalendar.objects.filter(trade_date=OPEN_DAYS[-1]).delete()
        self.seed_dispatcher(days_ago=9)
        with patch('apps.catchup.repairs.call_command',
                   side_effect=SoftTimeLimitExceeded()):
            rows = service.run_catch_up(as_of=AS_OF, max_calls=500, max_seconds=600,
                                        series=['trading_calendar', 'benchmark_index'])
        # The whole run stops: a truncated repair must not be followed by repairs
        # that assume it completed.
        self.assertEqual([row.series for row in rows], ['trading_calendar'])
        self.assertEqual(rows[0].outcome, CatchUpRun.Outcome.PARTIAL)

    def test_throttle_error_stops_whole_run(self):
        ExchangeTradingCalendar.objects.filter(trade_date=OPEN_DAYS[-1]).delete()
        self.seed_dispatcher(days_ago=9)
        error = Exception('抱歉，您每分钟最多访问该接口500次')
        with patch('apps.catchup.repairs.call_command', side_effect=error):
            rows = service.run_catch_up(as_of=AS_OF, max_calls=500, max_seconds=600,
                                        series=['trading_calendar', 'benchmark_index'])
        self.assertEqual([row.series for row in rows], ['trading_calendar'])
        self.assertEqual(rows[0].outcome, CatchUpRun.Outcome.FAILED)
        self.assertEqual(rows[0].cause, CatchUpRun.Cause.THROTTLED)

    # --- lock --------------------------------------------------------------

    def test_lock_prevents_overlap(self):
        cache.set(service.LOCK_KEY, 'startup', 600)
        with patch('apps.catchup.repairs.call_command') as mocked:
            rows = service.run_catch_up(as_of=AS_OF, trigger='beat')
        self.assertEqual(rows, [])
        mocked.assert_not_called()
        self.assertEqual(CatchUpRun.objects.count(), 0)

    def test_lock_is_released_after_a_run(self):
        self.seed_dispatcher()
        service.run_catch_up(as_of=AS_OF, series=['trading_calendar'])
        self.assertIsNone(cache.get(service.LOCK_KEY))

    def test_lock_ttl_outlives_max_seconds(self):
        # A TTL shorter than the run lets the hourly beat entry start a second pass
        # on top of the startup hook, and both then spend the same per-minute quota.
        self.assertGreaterEqual(service.lock_ttl_for(1800), 1800 + 300)
        self.assertGreaterEqual(service.lock_ttl_for(60), 1500)

    # --- dependency gating -------------------------------------------------

    def test_dependent_runs_once_its_upstream_gap_is_filled(self):
        OHLCV.objects.bulk_create([
            OHLCV(asset=asset, date=day, open=1, high=1, low=1, close=1,
                  adj_close=1, volume=1, amount=1)
            for asset in self.assets for day in OPEN_DAYS
        ])
        self.seed_dispatcher()
        rows = self.run_catch_up(series=['ohlcv', 'capital_flow'])
        blocked = self.outcome_for(rows, 'capital_flow')
        self.assertIsNotNone(blocked)
        # capital_flow has no rows at all, so it is either repaired or reported as
        # waiting on ohlcv -- it must never be silently skipped.
        self.assertIn(blocked.outcome, (CatchUpRun.Outcome.BLOCKED_UPSTREAM,
                                        CatchUpRun.Outcome.OK))

    def test_blocked_upstream_is_recorded_when_the_upstream_repair_fails(self):
        ExchangeTradingCalendar.objects.filter(trade_date=OPEN_DAYS[-1]).delete()
        self.seed_dispatcher(days_ago=9)
        with patch('apps.catchup.repairs.call_command', side_effect=Exception('boom')):
            rows = service.run_catch_up(as_of=AS_OF, max_calls=500, max_seconds=600,
                                        series=['trading_calendar', 'benchmark_index'])
        benchmark = self.outcome_for(rows, 'benchmark_index')
        self.assertEqual(benchmark.outcome, CatchUpRun.Outcome.BLOCKED_UPSTREAM)
        self.assertIn('trading_calendar', benchmark.detail)

    def test_an_unclosed_session_in_the_calendar_does_not_block_dependents(self):
        # Between 08:00 and 15:00 Beijing the calendar's newest row is yesterday's --
        # today's is written by the nightly sync -- so its raw gap is today alone,
        # the session still trading. The calendar's repair narrows that away and
        # records SKIPPED; the memo must carry the narrowed gap, because dependents
        # gate on it. Left raw, every dependent reports BLOCKED_UPSTREAM and the
        # whole catch-up becomes a spend-nothing, repair-nothing no-op for seven
        # hours of every trading day.
        #
        # That missing row is also what would make today an open date, so a
        # dependent's own scan legitimately reports NO_GAP here rather than SKIPPED:
        # being considered at all -- not the verdict -- is what this pins.
        ExchangeTradingCalendar.objects.filter(trade_date=AS_OF).delete()
        self.seed_dispatcher()
        OHLCV.objects.bulk_create([
            OHLCV(asset=asset, date=day, open=1, high=1, low=1, close=1,
                  adj_close=1, volume=1, amount=1)
            for asset in self.assets for day in OPEN_DAYS[:-1]
        ])
        CapitalFlowSnapshot.objects.bulk_create([
            CapitalFlowSnapshot(asset=asset, date=day)
            for asset in self.assets for day in OPEN_DAYS[:-1]
        ])
        BenchmarkIndexDaily.objects.bulk_create([
            BenchmarkIndexDaily(index_code=code, index_name=code, trade_date=day,
                                close=Decimal('1'))
            for code in DEFAULT_INDEX_CODES for day in OPEN_DAYS[:-1]
        ])
        etf = ETFUniverse.objects.create(ts_code='510500.SH', symbol='510500',
                                         name='CSI 500 ETF')
        ETFDaily.objects.bulk_create([
            ETFDaily(etf=etf, date=day, open=1, high=1, low=1, close=1,
                     adj_close=1, volume=100, amount=1000)
            for day in OPEN_DAYS[:-1]
        ])

        with patch('apps.catchup.service.session_has_closed', return_value=False):
            rows = self.run_catch_up(series=[
                'trading_calendar', 'suspensions', 'ohlcv', 'benchmark_index',
                'index_membership', 'etf_daily', 'capital_flow'])

        calendar = self.outcome_for(rows, 'trading_calendar')
        self.assertEqual(calendar.outcome, CatchUpRun.Outcome.SKIPPED)
        # The evidence row keeps the raw gap; only the dependency verdict narrowed.
        self.assertEqual((calendar.gap_start, calendar.gap_end), (AS_OF, AS_OF))
        for name in ('suspensions', 'ohlcv', 'benchmark_index', 'index_membership',
                     'etf_daily', 'capital_flow'):
            with self.subTest(series=name):
                row = self.outcome_for(rows, name)
                self.assertIsNotNone(row)
                self.assertEqual(row.outcome, CatchUpRun.Outcome.NO_GAP)

    # --- record keeping ----------------------------------------------------

    def test_no_gap_dedupe_one_row_per_day(self):
        self.seed_dispatcher()
        for _ in range(3):
            service.run_catch_up(as_of=AS_OF, series=['trading_calendar'])
        self.assertEqual(
            CatchUpRun.objects.filter(series='trading_calendar',
                                      outcome=CatchUpRun.Outcome.NO_GAP).count(), 1)

    def test_failed_outcome_always_inserts(self):
        ExchangeTradingCalendar.objects.filter(trade_date=OPEN_DAYS[-1]).delete()
        with patch('apps.catchup.repairs.call_command', side_effect=Exception('boom')):
            for _ in range(2):
                service.run_catch_up(as_of=AS_OF, series=['trading_calendar'])
        self.assertEqual(
            CatchUpRun.objects.filter(series='trading_calendar',
                                      outcome=CatchUpRun.Outcome.FAILED).count(), 2)

    def test_dry_run_spends_nothing(self):
        ExchangeTradingCalendar.objects.filter(trade_date=OPEN_DAYS[-1]).delete()
        self.seed_dispatcher(days_ago=9)
        rows = service.run_catch_up(as_of=AS_OF, dry_run=True,
                                    series=['trading_calendar', 'ohlcv'],
                                    max_calls=500, max_seconds=600)
        with patch('apps.catchup.repairs.call_command') as mocked:
            service.run_catch_up(as_of=AS_OF, dry_run=True,
                                 series=['trading_calendar'], max_calls=500,
                                 max_seconds=600)
        mocked.assert_not_called()
        self.assertTrue(all(row.outcome == CatchUpRun.Outcome.SKIPPED for row in rows))
        # A dry run reports what it found but writes no history.
        self.assertEqual(CatchUpRun.objects.count(), 0)
        self.assertTrue(any(row.units_remaining for row in rows))

    def test_cause_is_beat_outage_after_an_outage(self):
        ExchangeTradingCalendar.objects.filter(trade_date=OPEN_DAYS[-1]).delete()
        self.seed_dispatcher(days_ago=9)
        rows = self.run_catch_up(series=['trading_calendar'])
        self.assertEqual(rows[0].cause, CatchUpRun.Cause.BEAT_OUTAGE)
        self.assertEqual(rows[0].gap_start, OPEN_DAYS[-1])

    # --- command kwargs ----------------------------------------------------

    def test_membership_repair_passes_skip_sync_dispatch(self):
        self.seed_dispatcher(days_ago=9)
        rows = self.run_catch_up(series=['index_membership'])
        calls = [kwargs for name, kwargs in self.commands
                 if name == 'sync_index_constituents']
        self.assertEqual(len(calls), 1)
        # Without this the command fans out one sync_asset_history task per
        # constituent: redundant, and a quota spike nobody budgeted for.
        self.assertTrue(calls[0]['skip_sync_dispatch'])
        self.assertEqual(rows[0].outcome, CatchUpRun.Outcome.OK)

    def test_membership_repair_never_runs_on_a_fresh_watermark(self):
        self.seed_dispatcher()
        self.run_catch_up(series=['index_membership'])
        self.assertEqual(self.commands, [])

    def test_suspensions_repair_uses_the_watermark_window(self):
        self.seed_dispatcher(days_ago=9)
        self.run_catch_up(series=['suspensions'])
        calls = [kwargs for name, kwargs in self.commands
                 if name == 'backfill_asset_suspensions']
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]['end_date'], AS_OF.isoformat())
        self.assertEqual(calls[0]['start_date'], (AS_OF - timedelta(days=9)).isoformat())

    def test_capital_flow_repairs_by_date_within_the_budget(self):
        # capital_flow depends on ohlcv, so a complete cross-section has to exist or
        # the dependency gate reports BLOCKED_UPSTREAM instead of repairing.
        OHLCV.objects.bulk_create([
            OHLCV(asset=asset, date=day, open=1, high=1, low=1, close=1,
                  adj_close=1, volume=1, amount=1)
            for asset in self.assets for day in OPEN_DAYS
        ])
        CapitalFlowSnapshot.objects.bulk_create([
            CapitalFlowSnapshot(asset=asset, date=day)
            for asset in self.assets for day in OPEN_DAYS
        ])
        missing = OPEN_DAYS[-3:]
        CapitalFlowSnapshot.objects.filter(date__in=missing).delete()
        self.seed_dispatcher()
        # 4 calls at 2 per date buys two of the three missing dates.
        rows = self.run_catch_up(series=['capital_flow'], max_calls=4)
        self.assertEqual(len(self.backfills), 1)
        dates, kwargs = self.backfills[0]
        self.assertEqual(dates, list(missing[:2]))
        self.assertEqual(kwargs['families'], ('moneyflow', 'margin'))
        self.assertTrue(kwargs['derive_capital_flow'])
        self.assertEqual(rows[0].outcome, CatchUpRun.Outcome.PARTIAL)
        self.assertEqual(rows[0].units_done, 2)
        self.assertEqual(rows[0].units_remaining, 1)
        self.assertEqual(rows[0].estimated_calls, 4)
        calls = [name for name, _ in self.commands
                 if name == 'backfill_capital_flow_snapshots']
        self.assertEqual(calls, [])

    def test_etf_daily_repair_widens_the_range_without_touching_the_beat_entry(self):
        self.seed_dispatcher()
        gap = SeriesGap('etf_daily', 'dates', missing_dates=tuple(OPEN_DAYS))
        with patch('apps.catchup.repairs.call_command',
                   side_effect=self.record_command):
            repairs.repair_etf_daily(self.ctx(), gap, self.budget(calls=4))
        calls = [kwargs for name, kwargs in self.commands if name == 'sync_etf_daily']
        # 4 calls at 2 per date => two dates this run, oldest first.
        self.assertEqual(calls[0]['start'], OPEN_DAYS[0].isoformat())
        self.assertEqual(calls[0]['end'], OPEN_DAYS[1].isoformat())

    def ctx(self):
        return CatchUpContext(as_of=AS_OF, open_dates=tuple(OPEN_DAYS),
                              window_start=OPEN_DAYS[0], trigger='manual')


@override_settings(CACHES=LOC_MEM_CACHE)
class MacroYieldEntitlementTests(TestCase):
    def setUp(self):
        cache.clear()
        self.ctx = CatchUpContext(as_of=AS_OF, open_dates=tuple(OPEN_DAYS),
                                  window_start=OPEN_DAYS[0], trigger='manual')
        self.gap = SeriesGap('macro_yields', 'dates',
                             missing_dates=(date(2026, 10, 1),))
        self.budget = service.Budget(max_calls=100, deadline=time.monotonic() + 60,
                                     lock_ttl=600, holder='manual')

    def tearDown(self):
        cache.clear()

    def test_denied_entitlement_short_circuits_without_calling_the_provider(self):
        cache.set(MACRO_YIELDS_DENIED_KEY, True, timeout=None)
        with patch('apps.catchup.repairs.call_command') as mocked:
            result = repairs.repair_macro_yields(self.ctx, self.gap, self.budget)
        # yc_cb is refused on this token tier and the yield phase sleeps 31s between
        # calls, so retrying would burn the run's wall clock to learn nothing.
        mocked.assert_not_called()
        self.assertEqual(result.outcome, CatchUpRun.Outcome.SKIPPED)
        self.assertEqual(result.cause, CatchUpRun.Cause.ENTITLEMENT)

    def test_first_refusal_is_cached_permanently(self):
        with patch('apps.catchup.repairs.call_command',
                   side_effect=Exception('抱歉，您没有权限访问该接口')):
            result = repairs.repair_macro_yields(self.ctx, self.gap, self.budget)
        self.assertEqual(result.outcome, CatchUpRun.Outcome.SKIPPED)
        self.assertTrue(cache.get(MACRO_YIELDS_DENIED_KEY))

    def test_a_non_permission_error_still_propagates(self):
        with patch('apps.catchup.repairs.call_command',
                   side_effect=Exception('connection reset')):
            with self.assertRaises(Exception):
                repairs.repair_macro_yields(self.ctx, self.gap, self.budget)
        self.assertIsNone(cache.get(MACRO_YIELDS_DENIED_KEY))


class RegistryIntegrityTests(TestCase):
    def test_every_descriptor_has_a_callable_detector_and_repair(self):
        for descriptor in registry.SERIES:
            self.assertTrue(callable(descriptor.detector), descriptor.name)
            self.assertTrue(callable(descriptor.repair), descriptor.name)

    def test_series_filter_preserves_priority_order(self):
        selected = registry.ordered(['predictions', 'ohlcv'])
        self.assertEqual([d.name for d in selected], ['ohlcv', 'predictions'])
