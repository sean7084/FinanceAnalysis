"""The freshness report's verdicts, and the alerts that follow from them.

Every clock in these tests is injected: ``freshness_report(as_of=...)`` for the math and
``patch('django.utils.timezone.now')`` for the alert task, which takes no ``as_of``. A test
that reads the wall clock would pass or fail depending on what time of day CI runs, and the
whole point of the due-instant gate is what it does at 02:00.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

from apps.core.timez import SESSION_TZ
from apps.etf_rotation.models import (
    ETFDaily,
    ETFFeatureSnapshot,
    ETFRotationSignal,
    ETFRotationSignalRun,
    ETFUniverse,
)
from apps.factors.models import FactorScore
from apps.macro.models import MacroSnapshot
from apps.markets.models import (
    Asset,
    BenchmarkIndexDaily,
    ExchangeTradingCalendar,
    IndexMembership,
    Market,
    OHLCV,
)
from apps.prediction.models import PredictionResult
from apps.prediction.models_lightgbm import LightGBMPrediction
from apps.stock_ledger.models import StockSelectionSignal

from . import freshness
from .models import AlertEvent, AlertRule, SignalEvent, TechnicalIndicator
from .tasks import alert_notification_channels, check_alert_rules

BENCHMARK_CODE = 'H00905.CSI'

#: A Tuesday, so ``_sessions`` can walk back over weekends deterministically.
D = date(2026, 6, 30)
#: The session the nightly chain writes on the morning after ``D``.
NEXT = date(2026, 7, 1)


def _at(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=SESSION_TZ)


def _sessions(start, end):
    """Every weekday in ``[start, end]``: enough calendar rows for a two-session lag."""
    days = []
    cursor = start
    while cursor <= end:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


SESSIONS = _sessions(date(2026, 6, 15), date(2026, 7, 3))

#: Twenty members: enough that one missing asset is 95% (above the 0.90 floor) and half is
#: obviously truncated.
UNIVERSE_SIZE = 20


class FreshnessFixture(TestCase):
    """Every watermark current through ``D``, plus a point-in-time universe for coverage."""

    def setUp(self):
        cache.clear()
        # The cache is process-global and TestCase rolls the database back, so a report
        # built here would otherwise be served to the next test (or app) in the run.
        self.addCleanup(cache.clear)
        self.market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        for day in SESSIONS:
            ExchangeTradingCalendar.objects.create(
                exchange_code='SSE', trade_date=day, is_open=True,
            )

        self.assets = [
            Asset.objects.create(
                market=self.market,
                symbol=f'600{index:03d}',
                ts_code=f'600{index:03d}.SH',
                name=f'Freshness Bank {index}',
            )
            for index in range(1, UNIVERSE_SIZE + 1)
        ]
        IndexMembership.objects.bulk_create([
            IndexMembership(
                asset=asset, index_code='000905.SH', index_name='CSI 500', trade_date=D,
            )
            for asset in self.assets
        ])
        # The effective universe is PIT membership ∩ bars on the date.
        OHLCV.objects.bulk_create([
            OHLCV(
                asset=asset, date=D,
                open=Decimal('10'), high=Decimal('10.5'), low=Decimal('9.8'),
                close=Decimal('10.2'), adj_close=Decimal('10.2'),
                volume=1_000_000, amount=Decimal('10_200_000'),
            )
            for asset in self.assets
        ])
        PredictionResult.objects.bulk_create([
            PredictionResult(
                asset=asset, date=D, horizon_days=7,
                up_probability=Decimal('0.5'), flat_probability=Decimal('0.3'),
                down_probability=Decimal('0.2'), confidence=Decimal('0.5'),
                predicted_label='UP',
            )
            for asset in self.assets
        ])
        LightGBMPrediction.objects.bulk_create([
            LightGBMPrediction(
                asset=asset, date=D, horizon_days=7,
                up_probability=Decimal('0.5'), flat_probability=Decimal('0.3'),
                down_probability=Decimal('0.2'), confidence=Decimal('0.5'),
                predicted_label='UP',
            )
            for asset in self.assets
        ])

        self._seed_derived_layers()
        self._seed_etf()
        MacroSnapshot.objects.create(date=D)
        StockSelectionSignal.objects.create(date=D, driver='LIGHTGBM', horizon_days=7)

    def _seed_derived_layers(self, *, day=D):
        anchor = self.assets[0]
        TechnicalIndicator.objects.create(
            asset=anchor, timestamp=_at(day, 15), indicator_type='RSI',
            value=Decimal('55'), parameters={'timeperiod': 14},
        )
        SignalEvent.objects.create(
            asset=anchor, timestamp=_at(day, 15), signal_type='GOLDEN_CROSS',
        )
        FactorScore.objects.create(
            asset=anchor, date=day, mode=FactorScore.FactorMode.COMPOSITE,
        )

    def _seed_etf(self, *, day=D):
        self.fund = ETFUniverse.objects.create(
            ts_code='512760.SH', symbol='512760', name='Semiconductor ETF',
        )
        ETFDaily.objects.create(
            etf=self.fund, date=day,
            open=Decimal('10'), high=Decimal('10'), low=Decimal('10'),
            close=Decimal('10'), adj_close=Decimal('10'),
            volume=1, amount=Decimal('10'),
        )
        BenchmarkIndexDaily.objects.create(
            index_code=BENCHMARK_CODE, index_name='CSI 500 Total Return',
            trade_date=day, close=Decimal('5000'),
        )
        ETFFeatureSnapshot.objects.create(etf=self.fund, date=day, is_eligible=True)
        ETFRotationSignal.objects.create(
            date=day, signal_type=ETFRotationSignal.SignalType.WEEKLY,
            model_version='rule-v1',
        )

    def report(self, moment):
        return freshness.freshness_report(as_of=moment)


def _domain(report, key):
    for domain in report['domains']:
        if domain['key'] == key:
            return domain
    raise AssertionError(f'{key} missing from the report')


class FreshnessReportTests(FreshnessFixture):
    def test_the_report_covers_twelve_domains_with_the_full_key_set(self):
        # No rows at all: every domain must still be present and answer ``missing``.
        for model in (OHLCV, TechnicalIndicator, SignalEvent, FactorScore, PredictionResult,
                      LightGBMPrediction, ETFDaily, BenchmarkIndexDaily, ETFFeatureSnapshot,
                      ETFRotationSignal, StockSelectionSignal, MacroSnapshot, IndexMembership):
            model.objects.all().delete()

        report = self.report(_at(D, 23))

        self.assertEqual(report['as_of'], D.isoformat())
        self.assertEqual([entry['key'] for entry in report['domains']], list(freshness.DOMAIN_ORDER))
        for entry in report['domains']:
            self.assertEqual(set(entry), {
                'key', 'label', 'latest', 'expected', 'lag_sessions',
                'stale_after_sessions', 'status', 'reason_code',
                'due_time', 'due_at', 'beat_entry', 'detail',
            })
            self.assertEqual(entry['status'], 'missing')
            self.assertEqual(entry['reason_code'], freshness.ReasonCode.MISSING_ROWS)
            self.assertIsNone(entry['latest'])

    def test_every_domain_is_ok_when_all_watermarks_are_current(self):
        # 05:00 on the morning after ``D``: the expected session is still ``D`` and every
        # overnight writer is due. (Data already stored for ``D`` also reads ``ok`` before
        # the due instant -- see ``test_data_that_already_arrived_is_ok_before_the_due``.)
        report = self.report(_at(NEXT, 5))

        statuses = {entry['key']: entry['status'] for entry in report['domains']}
        self.assertEqual(statuses, {key: 'ok' for key in freshness.DOMAIN_ORDER})
        self.assertEqual(_domain(report, 'stock_ohlcv')['lag_sessions'], 0)
        self.assertEqual(_domain(report, 'stock_predictions')['detail']['coverage_ratio'], 1.0)

    def test_a_domain_before_its_due_instant_is_not_due_rather_than_stale(self):
        """The 01:35-03:45 window the old page banner cried wolf in.

        The newest signal is a session old. At 02:00 that is the correct state -- today's
        03:45 job has not run yet -- while after the 04:05 due instant the same row is a
        genuine lag. Comparing against the *expected* session before the due instant is what
        made the old banner report stale every single night.
        """
        ETFRotationSignal.objects.update(date=date(2026, 6, 29))

        before = self.report(_at(NEXT, 2))
        self.assertEqual(_domain(before, 'etf_signal')['status'], 'not_due')
        self.assertEqual(_domain(before, 'etf_signal')['reason_code'], '')

        # The prediction domains already hold ``D``'s rows at 02:30, so they read ``ok``:
        # the gate delays a verdict about data that is *not* on hand, never about data
        # that is (the 1b regression -- a stored session must not render as "pending").
        later = self.report(_at(NEXT, 2, 30))
        self.assertEqual(_domain(later, 'stock_predictions')['status'], 'ok')
        self.assertEqual(_domain(later, 'stock_lightgbm_predictions')['status'], 'ok')

        after = self.report(_at(NEXT, 4, 10))
        self.assertEqual(_domain(after, 'etf_signal')['status'], 'stale')
        self.assertEqual(_domain(after, 'etf_signal')['reason_code'], freshness.ReasonCode.SIGNAL_LAG)

    def test_data_that_already_arrived_is_ok_before_the_due_instant(self):
        """The card must not say "waiting" about a session whose rows are stored.

        Measured at 22:30 on 2026-12-02: the four ETF domains held the session's rows
        (``latest == expected``) yet reported ``not_due`` because the gate only looked
        at the clock. The gate exists to avoid chasing a writer that has not run yet;
        a stored row is the opposite situation and must read ``ok``.
        """
        report = self.report(_at(D, 22, 30))

        statuses = {entry['key']: entry['status'] for entry in report['domains']}
        self.assertEqual(statuses, {key: 'ok' for key in freshness.DOMAIN_ORDER})

        # The gate still holds where the row is genuinely absent: withhold one
        # session's signal and the same clock reads ``not_due``, not ``ok``.
        ETFRotationSignal.objects.update(date=date(2026, 6, 29))
        later = self.report(_at(D, 22, 30))
        self.assertEqual(_domain(later, 'etf_signal')['status'], 'not_due')

    def test_the_payload_names_the_due_slot_instant_and_owner_entry(self):
        report = self.report(_at(NEXT, 5))

        predictions = _domain(report, 'stock_predictions')
        self.assertEqual(predictions['due_time'], '03:00')
        # The instant belongs to the morning after the expected session, Beijing time.
        self.assertEqual(predictions['due_at'], '2026-07-01T03:00:00+08:00')
        self.assertEqual(predictions['beat_entry'], 'generate-predictions-daily')

        # Macro is age-based: no slot, no instant, no beat entry.
        macro = _domain(report, 'macro')
        self.assertIsNone(macro['due_time'])
        self.assertIsNone(macro['due_at'])
        self.assertIsNone(macro['beat_entry'])

    def test_after_the_close_the_due_instant_still_belongs_to_the_next_morning(self):
        """16:00 on a trading day: the session closed, its overnight writers have not run.

        Anchoring ``due_at`` to the expected session's own calendar day put the instant
        (01:00-04:15) hours in the past by 16:00, so these three domains read ``stale``
        from ~15:25 until their writers ran -- a red ``etf_signal`` for ~12 hours every
        trading day. The due instant belongs to ``expected + 1 day``.
        """
        ETFRotationSignal.objects.update(date=date(2026, 6, 29))
        PredictionResult.objects.update(date=date(2026, 6, 29))
        LightGBMPrediction.objects.update(date=date(2026, 6, 29))

        report = self.report(_at(D, 16))

        for key in ('etf_signal', 'stock_predictions', 'stock_lightgbm_predictions'):
            domain = _domain(report, key)
            self.assertEqual(domain['status'], 'not_due', key)
            self.assertEqual(domain['lag_sessions'], 0, key)
            self.assertEqual(domain['expected'], D.isoformat(), key)

    def test_a_factor_score_two_sessions_behind_is_stale_and_one_behind_is_ok(self):
        FactorScore.objects.all().delete()
        FactorScore.objects.create(
            asset=self.assets[0], date=date(2026, 6, 26),
            mode=FactorScore.FactorMode.COMPOSITE,
        )

        two_behind = self.report(_at(NEXT, 5))
        self.assertEqual(_domain(two_behind, 'stock_factor_scores')['status'], 'stale')
        self.assertEqual(
            _domain(two_behind, 'stock_factor_scores')['reason_code'],
            freshness.ReasonCode.FACTOR_SCORE_LAG,
        )
        self.assertEqual(_domain(two_behind, 'stock_factor_scores')['lag_sessions'], 2)

        FactorScore.objects.update(date=date(2026, 6, 29))
        one_behind = self.report(_at(NEXT, 5))
        self.assertEqual(_domain(one_behind, 'stock_factor_scores')['status'], 'ok')
        self.assertEqual(_domain(one_behind, 'stock_factor_scores')['lag_sessions'], 1)

    def test_stock_ohlcv_is_stale_after_one_missing_session(self):
        OHLCV.objects.filter(date=D).update(date=date(2026, 6, 29))

        report = self.report(_at(NEXT, 5))

        self.assertEqual(_domain(report, 'stock_ohlcv')['status'], 'stale')
        self.assertEqual(
            _domain(report, 'stock_ohlcv')['reason_code'], freshness.ReasonCode.OHLCV_LAG,
        )
        self.assertEqual(_domain(report, 'stock_ohlcv')['lag_sessions'], 1)

    def test_a_truncated_prediction_sweep_is_stale_even_with_no_lag(self):
        # 10 of 20 is half the universe on a date whose lag is zero -- the shape a sweep
        # leaves when it runs out of time, and the one no lag check can see. Measured at
        # the D+1 05:00 clock: before the due instant a half-written date is a reconcile
        # in progress, not a verdict.
        PredictionResult.objects.filter(asset__in=self.assets[10:]).delete()

        domain = _domain(self.report(_at(NEXT, 5)), 'stock_predictions')
        self.assertEqual(domain['status'], 'stale')
        self.assertEqual(domain['reason_code'], freshness.ReasonCode.PREDICTION_TRUNCATED)
        self.assertEqual(domain['lag_sessions'], 0)
        self.assertEqual(domain['detail']['coverage_ratio'], 0.5)
        self.assertEqual(domain['detail']['stored_assets'], 10)

    def test_one_missing_prediction_is_not_a_truncated_sweep(self):
        # 19/20 is above the 0.90 floor: one asset without a row is a thin slice, not a
        # sweep that died.
        PredictionResult.objects.filter(asset=self.assets[0]).delete()

        domain = _domain(self.report(_at(NEXT, 5)), 'stock_predictions')
        self.assertEqual(domain['status'], 'ok')
        self.assertEqual(domain['detail']['coverage_ratio'], 0.95)

    def test_non_member_bars_do_not_move_the_prediction_coverage_denominator(self):
        """After full-market onboarding every A-share has bars; coverage stays PIT."""
        extra_assets = [
            Asset.objects.create(
                market=self.market,
                symbol=f'688{index:03d}',
                ts_code=f'688{index:03d}.SH',
                name=f'Non-member {index}',
            )
            for index in range(1, 6)
        ]
        OHLCV.objects.bulk_create([
            OHLCV(
                asset=asset, date=D,
                open=Decimal('20'), high=Decimal('21'), low=Decimal('19.5'),
                close=Decimal('20.5'), adj_close=Decimal('20.5'),
                volume=500_000, amount=Decimal('10_250_000'),
            )
            for asset in extra_assets
        ])

        report = self.report(_at(NEXT, 5))

        for key in ('stock_predictions', 'stock_lightgbm_predictions'):
            domain = _domain(report, key)
            self.assertEqual(domain['status'], 'ok', key)
            self.assertEqual(domain['detail']['universe_size'], UNIVERSE_SIZE, key)
            self.assertEqual(domain['detail']['stored_assets'], UNIVERSE_SIZE, key)
            self.assertEqual(domain['detail']['coverage_ratio'], 1.0, key)
            self.assertEqual(domain['detail']['missing_assets'], 0, key)

    def test_an_unmapped_latest_date_is_unknown_not_fresh(self):
        # A bar written for a Saturday is not a session; pretending it is level with the
        # calendar would report green on a date no job should have produced.
        OHLCV.objects.filter(date=D).update(date=date(2026, 6, 27))

        report = self.report(_at(D, 23))

        domain = _domain(report, 'stock_ohlcv')
        self.assertEqual(domain['status'], 'unknown')
        self.assertEqual(domain['reason_code'], freshness.ReasonCode.CALENDAR_UNKNOWN)

    def test_macro_uses_natural_days_and_never_reports_not_due(self):
        MacroSnapshot.objects.update(date=D - timedelta(days=60))

        stale = self.report(_at(NEXT, 1))
        domain = _domain(stale, 'macro')
        self.assertEqual(domain['status'], 'stale')
        self.assertEqual(domain['reason_code'], freshness.ReasonCode.MACRO_STALE)
        self.assertEqual(domain['lag_sessions'], 61)
        self.assertEqual(domain['stale_after_sessions'], freshness.MACRO_MAX_AGE_DAYS)
        self.assertEqual(domain['detail']['basis'], 'natural_days')

    def test_a_shadow_signal_does_not_satisfy_the_etf_signal_domain(self):
        # The shadow book exists for the ML rematch. A production signal that never ran
        # must not look fresh because a parallel book published on the same date.
        ETFRotationSignal.objects.update(signal_type=ETFRotationSignal.SignalType.SHADOW)

        domain = _domain(self.report(_at(NEXT, 5)), 'etf_signal')

        self.assertIsNone(domain['latest'])
        self.assertEqual(domain['status'], 'missing')

    def test_etf_signal_detail_carries_the_last_attempt_and_model_version(self):
        ETFRotationSignalRun.objects.create(
            date=D, signal_type=ETFRotationSignalRun.SignalType.WEEKLY,
            outcome=ETFRotationSignalRun.Outcome.REFUSED,
            reason_code='blind_cross_section',
            message='the cross-section lost its relative-strength columns',
        )

        domain = _domain(self.report(_at(D, 23)), 'etf_signal')

        self.assertEqual(domain['detail']['model_version'], 'rule-v1')
        self.assertEqual(domain['detail']['last_attempt']['outcome'], 'REFUSED')
        self.assertEqual(domain['detail']['last_attempt']['reason_code'], 'blind_cross_section')

    def test_a_health_run_does_not_become_the_etf_signal_domain_last_attempt(self):
        # ``HEALTH`` rows are the feed checker's ledger, not an attempt at the signal.
        # The health row is pinned newest, so the exclusion is what the probe proves.
        weekly = ETFRotationSignalRun.objects.create(
            date=D, signal_type=ETFRotationSignalRun.SignalType.WEEKLY,
            outcome=ETFRotationSignalRun.Outcome.REFUSED, message='refused',
        )
        health = ETFRotationSignalRun.objects.create(
            date=D, signal_type=ETFRotationSignalRun.SignalType.HEALTH,
            outcome=ETFRotationSignalRun.Outcome.FEED_STALE, message='feed health',
        )
        ETFRotationSignalRun.objects.filter(pk=weekly.pk).update(created_at=_at(D, 22))
        ETFRotationSignalRun.objects.filter(pk=health.pk).update(created_at=_at(D, 23))

        domain = _domain(self.report(_at(NEXT, 5)), 'etf_signal')

        self.assertEqual(domain['detail']['last_attempt']['signal_type'], 'WEEKLY')
        self.assertEqual(domain['detail']['last_attempt']['outcome'], 'REFUSED')

    def test_coverage_is_not_measured_when_the_lag_check_failed(self):
        # A stale watermark already fails the domain; the coverage scan (an unindexed
        # OHLCV read for the universe) must not run on top of it. Both prediction tables
        # are behind so neither domain reaches the coverage step.
        PredictionResult.objects.update(date=date(2026, 6, 26))
        LightGBMPrediction.objects.update(date=date(2026, 6, 26))

        with patch('apps.prediction.reconciliation.gaps_for_date') as gaps:
            report = self.report(_at(NEXT, 5))

        gaps.assert_not_called()
        for key in ('stock_predictions', 'stock_lightgbm_predictions'):
            domain = _domain(report, key)
            self.assertEqual(domain['status'], 'stale', key)
            self.assertEqual(domain['reason_code'], freshness.ReasonCode.PREDICTION_LAG, key)
            self.assertNotIn('coverage_ratio', domain['detail'], key)

    def test_an_injected_instant_is_never_written_to_the_cache(self):
        self.report(_at(D, 23))
        self.assertIsNone(cache.get(freshness.FRESHNESS_CACHE_KEY))

    def test_the_report_is_cached_and_refresh_bypasses_the_read(self):
        with patch('django.utils.timezone.now', return_value=_at(NEXT, 5)):
            fresh = freshness.freshness_report()

        # Repairing the data must not change what the cache serves ...
        FactorScore.objects.update(date=date(2026, 6, 26))
        with patch('django.utils.timezone.now', return_value=_at(NEXT, 5)):
            cached = freshness.freshness_report()
        self.assertEqual(cached, fresh)
        self.assertEqual(_domain(cached, 'stock_factor_scores')['status'], 'ok')

        # ... and ``refresh`` is the caller's way past the cache.
        with patch('django.utils.timezone.now', return_value=_at(NEXT, 5)):
            refreshed = freshness.freshness_report(refresh=True)
        self.assertNotEqual(refreshed, fresh)
        self.assertEqual(_domain(refreshed, 'stock_factor_scores')['status'], 'stale')
        self.assertIsNotNone(cache.get(freshness.FRESHNESS_CACHE_KEY))

    def test_the_report_tables_cover_every_domain_exactly(self):
        self.assertEqual(set(freshness.DOMAIN_LABELS), set(freshness.DOMAIN_ORDER))
        self.assertEqual(set(freshness.DOMAIN_STALE_AFTER_SESSIONS), set(freshness.DOMAIN_ORDER))
        self.assertEqual(set(freshness.DOMAIN_DUE_TIMES), set(freshness.DOMAIN_ORDER))
        self.assertEqual(set(freshness.DOMAIN_LAG_REASON_CODES), set(freshness.DOMAIN_ORDER))
        self.assertEqual(set(freshness._PROBES),
                         set(freshness.DOMAIN_ORDER) - {'macro'})
        self.assertEqual(set(freshness.ALERTED_DOMAINS),
                         set(freshness.DOMAIN_ORDER) - set(freshness.ETF_DOMAINS))
        self.assertEqual(set(freshness.PREDICTION_COVERAGE_SOURCES),
                         {'stock_predictions', 'stock_lightgbm_predictions'})


class FreshnessScheduleTests(SimpleTestCase):
    """The due times are a contract with the beat table, so drift must fail here."""

    #: Every due time must leave its beat entry at least this much time to run. The
    #: assertion fails when an entry moves *later* (the margin shrinks below the floor);
    #: a job moved earlier only widens the margin.
    MINIMUM_GRACE = timedelta(minutes=20)

    def _entry_instant(self, entry_name):
        schedule = settings.CELERY_BEAT_SCHEDULE[entry_name]['schedule']
        minutes = self._single(schedule._orig_hour) * 60 + self._single(schedule._orig_minute)
        return timedelta(minutes=minutes)

    def _single(self, value):
        if isinstance(value, (set, frozenset, list, tuple)):
            self.assertEqual(len(value), 1, f'beat entry is not a single instant: {value}')
            value = next(iter(value))
        return int(value)

    def test_every_due_time_mirrors_a_real_beat_entry(self):
        self.assertEqual(set(freshness.DOMAIN_BEAT_ENTRIES),
                         set(freshness.DOMAIN_DUE_TIMES) - {'macro'})
        for entry_name in freshness.DOMAIN_BEAT_ENTRIES.values():
            self.assertIn(entry_name, settings.CELERY_BEAT_SCHEDULE)

    def test_every_domain_leaves_grace_between_its_beat_entry_and_its_due_time(self):
        for domain, entry_name in freshness.DOMAIN_BEAT_ENTRIES.items():
            due = freshness.DOMAIN_DUE_TIMES[domain]
            due_minutes = due.hour * 60 + due.minute
            grace = timedelta(minutes=due_minutes) - self._entry_instant(entry_name)
            self.assertGreaterEqual(
                grace, self.MINIMUM_GRACE,
                f'{domain}: due {due} leaves only {grace} after {entry_name}; move the job '
                'earlier or the due time later, or the report alarms while the job is still '
                'allowed to be running',
            )


class ReasonCodeTests(SimpleTestCase):
    def test_the_etf_ledger_codes_are_byte_identical(self):
        """The ledger rows and ``FeedHealthTests`` match these strings verbatim."""
        self.assertEqual(freshness.ReasonCode.BENCHMARK_MISSING, 'benchmark_missing')
        self.assertEqual(freshness.ReasonCode.FEATURE_MISSING, 'feature_missing')
        self.assertEqual(freshness.ReasonCode.BENCHMARK_LAG, 'benchmark_lag')
        self.assertEqual(freshness.ReasonCode.FEATURE_LAG, 'feature_lag')

    def test_signal_runs_uses_the_shared_class_rather_than_its_own_literals(self):
        from apps.etf_rotation import signal_runs

        self.assertIs(signal_runs.ReasonCode, freshness.ReasonCode)

    def test_prediction_coverage_sources_match_the_reconciliation_constants(self):
        from apps.prediction.reconciliation import ENSEMBLE, LIGHTGBM

        self.assertEqual(freshness.PREDICTION_COVERAGE_SOURCES['stock_predictions'], ENSEMBLE)
        self.assertEqual(
            freshness.PREDICTION_COVERAGE_SOURCES['stock_lightgbm_predictions'], LIGHTGBM,
        )


class DataStaleAlertTests(FreshnessFixture):
    def _stale_factor_scores(self):
        FactorScore.objects.all().delete()
        FactorScore.objects.create(
            asset=self.assets[0], date=date(2026, 6, 26),
            mode=FactorScore.FactorMode.COMPOSITE,
        )

    def _stale_indicators(self):
        TechnicalIndicator.objects.all().delete()
        TechnicalIndicator.objects.create(
            asset=self.assets[0], timestamp=_at(date(2026, 6, 26), 15),
            indicator_type='RSI', value=Decimal('55'), parameters={'timeperiod': 14},
        )

    def _run(self, moment):
        cache.clear()
        with patch('django.utils.timezone.now', return_value=moment), \
                patch('apps.analytics.tasks.send_alert_notifications.delay'):
            return check_alert_rules()

    @override_settings(ALERT_NOTIFY_EMAILS=[], ALERTS_ENABLE_SMS=False, SMS_WEBHOOK_URL='')
    def test_check_alert_rules_seeds_one_rule_per_stock_and_macro_domain(self):
        self._run(_at(D, 23))

        seeded = AlertRule.objects.filter(condition_type=AlertRule.ConditionType.DATA_STALE)
        self.assertEqual(
            set(seeded.values_list('indicator_type', flat=True)),
            set(freshness.ALERTED_DOMAINS),
        )
        self.assertFalse(seeded.filter(asset__isnull=False).exists())
        self.assertFalse(seeded.filter(indicator_type__in=freshness.ETF_DOMAINS).exists())
        # The channel list is exactly what this deployment configured -- empty here,
        # because no email/SMS is set. The removed ``['websocket']`` baseline made every
        # rule look configured while no ASGI server could deliver a single frame.
        self.assertEqual(alert_notification_channels(), [])
        self.assertTrue(all(rule.channels == alert_notification_channels() for rule in seeded))

        # Idempotent: a second poll adds nothing.
        self._run(_at(D, 23))
        self.assertEqual(seeded.count(), 8)

    def test_check_alert_rules_pages_once_per_stale_domain(self):
        self._stale_factor_scores()
        self._stale_indicators()

        result = self._run(_at(NEXT, 5))

        self.assertIn('Triggered 2 alert events', result)
        events = AlertEvent.objects.filter(
            alert_rule__condition_type=AlertRule.ConditionType.DATA_STALE,
        )
        self.assertEqual(events.count(), 2)
        by_domain = {event.metadata['domain']: event for event in events}
        self.assertEqual(set(by_domain), {'stock_factor_scores', 'stock_indicators'})

        factor_event = by_domain['stock_factor_scores']
        self.assertIsNone(factor_event.asset)
        self.assertEqual(factor_event.trigger_value, 2)
        self.assertEqual(factor_event.metadata['reason_code'], 'factor_score_lag')
        self.assertEqual(factor_event.metadata['lag_sessions'], 2)
        self.assertEqual(factor_event.metadata['expected'], D.isoformat())
        self.assertIn('Composite factor scores', factor_event.message)

    def test_a_domain_with_zero_rows_pages_and_says_missing(self):
        # A table that stops advancing entirely never runs a lag check, so the alert has to
        # fire on ``missing`` -- that total-loss shape is what this feature exists to catch.
        FactorScore.objects.all().delete()

        result = self._run(_at(NEXT, 5))

        self.assertIn('Triggered 1 alert event', result)
        event = AlertEvent.objects.get(
            alert_rule__condition_type=AlertRule.ConditionType.DATA_STALE,
        )
        self.assertEqual(event.metadata['domain'], 'stock_factor_scores')
        self.assertEqual(event.metadata['reason_code'], freshness.ReasonCode.MISSING_ROWS)
        self.assertIsNone(event.metadata['lag_sessions'])
        self.assertIsNone(event.trigger_value)
        self.assertIn('has no stored rows', event.message)

        # One event per rule per poll cycle: the next poll inside the 60-minute cooldown
        # does not page again.
        second = self._run(_at(NEXT, 5, 30))
        self.assertIn('Triggered 0 alert events', second)
        self.assertEqual(AlertEvent.objects.count(), 1)

    def test_check_alert_rules_is_silent_when_no_domain_is_stale(self):
        result = self._run(_at(NEXT, 2))

        self.assertIn('Triggered 0 alert events', result)
        self.assertEqual(AlertEvent.objects.count(), 0)

    def test_a_recovered_domain_needs_no_cleanup_and_pages_no_second_time(self):
        self._stale_factor_scores()
        self._run(_at(NEXT, 5))
        self.assertEqual(AlertEvent.objects.count(), 1)

        # Recovery: the next factor run writes the expected session. No verdict row exists
        # to clear -- only the 900 s report cache stands between the repair and a green
        # report, which the next poll after expiry sees.
        FactorScore.objects.update(date=D)
        rule = AlertRule.objects.get(
            condition_type=AlertRule.ConditionType.DATA_STALE,
            indicator_type='stock_factor_scores',
        )
        rule.last_triggered_at = _at(D, 21)
        rule.save(update_fields=['last_triggered_at'])

        result = self._run(_at(NEXT, 5))

        self.assertIn('Triggered 0 alert events', result)
        self.assertEqual(AlertEvent.objects.count(), 1)


class RefreshAlertChannelsCommandTests(TestCase):
    """The seeded rules are a snapshot; this command is how a config change reaches them."""

    def _seed_rules(self):
        feed = AlertRule.objects.create(
            asset=None, name='ETF data feed health',
            condition_type=AlertRule.ConditionType.FEED_STALE,
            threshold=Decimal('0'), channels=['websocket'], cooldown_minutes=60,
        )
        data = AlertRule.objects.create(
            asset=None, name='Data freshness: Stock daily bars',
            condition_type=AlertRule.ConditionType.DATA_STALE,
            indicator_type='stock_ohlcv',
            threshold=Decimal('0'), channels=['websocket'], cooldown_minutes=60,
        )
        market = Market.objects.create(code='CMDT', name='Command Test Market')
        asset = Asset.objects.create(
            market=market, symbol='600600', ts_code='600600.SH', name='Command Bank',
        )
        price = AlertRule.objects.create(
            asset=asset, name='Operator-owned price rule',
            condition_type=AlertRule.ConditionType.PRICE_ABOVE,
            threshold=Decimal('10'), channels=['websocket'], cooldown_minutes=60,
        )
        return feed, data, price

    @override_settings(ALERT_NOTIFY_EMAILS=['ops@example.com'])
    def test_rewrites_seeded_rules_and_leaves_operator_rules_alone(self):
        feed, data, price = self._seed_rules()

        call_command('refresh_alert_channels', stdout=StringIO())

        for rule in (feed, data):
            rule.refresh_from_db()
            self.assertEqual(rule.channels, ['email'])
        price.refresh_from_db()
        self.assertEqual(price.channels, ['websocket'])

    @override_settings(ALERT_NOTIFY_EMAILS=[])
    def test_dry_run_writes_nothing(self):
        feed, _, _ = self._seed_rules()

        call_command('refresh_alert_channels', '--dry-run', stdout=StringIO())

        feed.refresh_from_db()
        self.assertEqual(feed.channels, ['websocket'])


class FreshnessEndpointTests(FreshnessFixture):
    def test_the_freshness_endpoint_serves_the_report(self):
        response = APIClient().get('/api/v1/system/freshness/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        payload = response.json()
        self.assertEqual([entry['key'] for entry in payload['domains']],
                         list(freshness.DOMAIN_ORDER))
        for entry in payload['domains']:
            self.assertIn('status', entry)
