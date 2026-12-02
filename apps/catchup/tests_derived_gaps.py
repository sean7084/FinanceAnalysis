"""The derived layer fills from the data, not from the beat watermark.

Three separate defects hid behind one stale ETF page after the 2026-11-29
outage, and each test class below pins one of them:

* ``compute-etf-features-daily`` publishes at cold start, so its
  ``PeriodicTask.last_run_at`` stayed fresh while the snapshots froze --
  ``replay.py`` already documents that ``last_run_at`` proves publication, not
  success. ``etf_features`` has to compare stored dates.
* ``ETFRotationSignal`` was not a catch-up series at all, so a missed signal was
  never replayed. It is one unit, not one per missed session: a signal is an
  as-of plan, and replaying the sessions in between would write a trade history
  that never happened.
* A backlogged ``capital_flow`` spent the whole run budget before the loop
  reached priority >= 80, so the derived layer was never visited. The per-series
  call cap is what lets one run cover every layer.
"""

from datetime import date, timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings

from apps.catchup import detectors, registry, service
from apps.catchup.detectors import CatchUpContext, calendar_scan_start
from apps.catchup.models import CatchUpRun
from apps.catchup.tests_detectors import (
    DAILY_DISPATCHER,
    seed_periodic_task,
    watermark_at,
)
from apps.catchup.tests_service import LOC_MEM_CACHE
from apps.etf_rotation.models import (
    ETFDaily,
    ETFFeatureSnapshot,
    ETFRotationSignal,
    ETFUniverse,
)
from apps.factors.models import CapitalFlowSnapshot, FundamentalFactorSnapshot
from apps.markets.models import (
    Asset,
    BenchmarkIndexDaily,
    ExchangeTradingCalendar,
    Market,
    OHLCV,
)

AS_OF = date(2026, 10, 30)
OPEN_DAYS = [date(2026, 10, 26), date(2026, 10, 27), date(2026, 10, 28),
             date(2026, 10, 29), date(2026, 10, 30)]

DERIVED_PRIORITY = 80


class EtfSeedMixin:
    def seed_etf(self):
        return ETFUniverse.objects.create(
            ts_code='510300.SH', symbol='510300', name='沪深300ETF')

    def seed_bars(self, days=OPEN_DAYS):
        ETFDaily.objects.bulk_create([
            ETFDaily(etf=self.etf, date=day, open=1, high=1, low=1, close=1,
                     adj_close=1, volume=1, amount=1)
            for day in days
        ])

    def seed_features(self, days, eligible=True):
        ETFFeatureSnapshot.objects.bulk_create([
            ETFFeatureSnapshot(etf=self.etf, date=day, is_eligible=eligible)
            for day in days
        ])

    def seed_signal(self, day, signal_type='MONTHLY'):
        return ETFRotationSignal.objects.create(
            date=day, signal_type=signal_type, model_type='RULE')


class EtfFeaturesGapTests(EtfSeedMixin, TestCase):
    """G2: the feature job's rows, never its beat watermark."""

    def setUp(self):
        self.etf = self.seed_etf()
        self.ctx = CatchUpContext(as_of=AS_OF, open_dates=tuple(OPEN_DAYS),
                                  window_start=OPEN_DAYS[0])

    def test_gap_measures_stored_dates_even_when_the_watermark_is_fresh(self):
        seed_periodic_task('compute-etf-features-daily', watermark_at(AS_OF, 0))
        self.seed_bars()
        self.seed_features(OPEN_DAYS[:2])
        gap = detectors.detect_etf_features_gap(self.ctx)
        self.assertEqual(gap.kind, detectors.KIND_REPLAY)
        self.assertEqual(gap.missing_dates, tuple(OPEN_DAYS[2:]))
        self.assertEqual(gap.estimated_calls, 0)
        self.assertIn(OPEN_DAYS[1].isoformat(), gap.detail)
        self.assertIn(AS_OF.isoformat(), gap.detail)

    def test_ineligible_rows_still_count_as_feature_output(self):
        # The detector asks whether the job produced rows. Filtering is_eligible
        # here would report a permanent unrepairable gap on any day the whole
        # pool happens to be ineligible.
        self.seed_bars()
        self.seed_features(OPEN_DAYS, eligible=False)
        self.assertTrue(detectors.detect_etf_features_gap(self.ctx).is_empty)

    def test_empty_side_yields_an_empty_gap(self):
        # An empty feed is feed_health's job; a gap catch-up cannot repair would
        # block every dependent series forever.
        self.seed_bars()
        self.assertTrue(detectors.detect_etf_features_gap(self.ctx).is_empty)
        ETFDaily.objects.all().delete()
        self.seed_features(OPEN_DAYS)
        self.assertTrue(detectors.detect_etf_features_gap(self.ctx).is_empty)

    def test_open_dates_after_the_newest_bar_are_left_to_etf_daily(self):
        # Only feature_max..bar_max is this series' hole; a bar-less session has
        # nothing for the feature job to compute.
        self.seed_bars(OPEN_DAYS[:-1])
        self.seed_features(OPEN_DAYS[:1])
        gap = detectors.detect_etf_features_gap(self.ctx)
        self.assertEqual(gap.missing_dates, tuple(OPEN_DAYS[1:-1]))


class EtfSignalGapTests(EtfSeedMixin, TestCase):
    """G1: one as-of unit at the newest eligible snapshot date."""

    def setUp(self):
        self.etf = self.seed_etf()
        self.ctx = CatchUpContext(as_of=AS_OF, open_dates=tuple(OPEN_DAYS),
                                  window_start=OPEN_DAYS[0])

    def test_gap_is_exactly_one_unit_at_the_newest_eligible_snapshot(self):
        # Three eligible sessions separate the two watermarks, but a rotation
        # signal is an as-of plan: replaying them would invent trades.
        self.seed_features(OPEN_DAYS[1:4])
        self.seed_signal(OPEN_DAYS[0])
        gap = detectors.detect_etf_signal_gap(self.ctx)
        self.assertEqual(gap.kind, detectors.KIND_DATES)
        self.assertEqual(gap.missing_dates, (OPEN_DAYS[3],))
        self.assertEqual(gap.unit_count, 1)

    def test_ineligible_snapshots_do_not_move_the_target(self):
        self.seed_features(OPEN_DAYS[3:], eligible=False)
        self.seed_features(OPEN_DAYS[1:2])
        self.seed_signal(OPEN_DAYS[0])
        gap = detectors.detect_etf_signal_gap(self.ctx)
        self.assertEqual(gap.missing_dates, (OPEN_DAYS[1],))

    def test_a_signal_on_or_after_the_target_is_current(self):
        self.seed_features([OPEN_DAYS[2]])
        self.seed_signal(OPEN_DAYS[2])
        self.assertTrue(detectors.detect_etf_signal_gap(self.ctx).is_empty)
        self.seed_signal(OPEN_DAYS[3])
        self.assertTrue(detectors.detect_etf_signal_gap(self.ctx).is_empty)

    def test_a_shadow_signal_on_the_target_date_does_not_satisfy_the_gap(self):
        # The signal page hides SHADOW by default
        # (ETFRotationSignalViewSet.get_queryset) and freshness reads through it,
        # so a shadow row leaves the page red. A detector that counted it would
        # report NO_GAP against exactly that red page.
        self.seed_features([OPEN_DAYS[2]])
        self.seed_signal(OPEN_DAYS[0])
        self.seed_signal(OPEN_DAYS[2], signal_type='SHADOW')
        gap = detectors.detect_etf_signal_gap(self.ctx)
        self.assertEqual(gap.missing_dates, (OPEN_DAYS[2],))
        # A production row at the target date still clears it, shadow or not.
        self.seed_signal(OPEN_DAYS[2])
        self.assertTrue(detectors.detect_etf_signal_gap(self.ctx).is_empty)

    def test_nothing_to_rank_or_nothing_to_compare_is_empty(self):
        self.assertTrue(detectors.detect_etf_signal_gap(self.ctx).is_empty)
        self.seed_features([OPEN_DAYS[2]])
        self.assertTrue(detectors.detect_etf_signal_gap(self.ctx).is_empty)


@override_settings(CACHES=LOC_MEM_CACHE, CATCHUP_LOOKBACK_TRADING_DAYS=10)
class DerivedLayerCatchUpTests(EtfSeedMixin, TestCase):
    """The acceptance criteria, exercised through ``run_catch_up`` end to end."""

    def setUp(self):
        cache.clear()
        open_days = set(OPEN_DAYS)
        day = calendar_scan_start(AS_OF)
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
        self.etf = self.seed_etf()
        self.commands = []

    def tearDown(self):
        cache.clear()

    def record_command(self, name, *args, **kwargs):
        self.commands.append((name, kwargs))
        return ''

    def run_catch_up(self, **kwargs):
        kwargs.setdefault('as_of', AS_OF)
        kwargs.setdefault('max_calls', 200)
        kwargs.setdefault('max_seconds', 600)
        with patch('apps.catchup.repairs.call_command', side_effect=self.record_command), \
                patch('apps.markets.tasks.sync_daily_a_shares', return_value='synced'), \
                patch('apps.etf_rotation.tasks.compute_etf_features_daily'), \
                patch('apps.prediction.tasks.reconcile_prediction_coverage'), \
                patch('apps.catchup.detectors.coverage_gaps', return_value=[]):
            # The predictions stub keeps this harness to the loop's budget
            # behaviour; its detector needs point-in-time membership fixtures
            # that have nothing to do with the derived-layer reach it tests.
            return service.run_catch_up(**kwargs)

    def seed_complete_ohlcv(self, days=OPEN_DAYS):
        OHLCV.objects.bulk_create([
            OHLCV(asset=asset, date=day, open=1, high=1, low=1, close=1,
                  adj_close=1, volume=1, amount=1)
            for asset in self.assets for day in days
        ])

    def seed_capital_flow(self, days):
        CapitalFlowSnapshot.objects.bulk_create([
            CapitalFlowSnapshot(asset=asset, date=day)
            for asset in self.assets for day in days
        ])

    def seed_fundamentals(self, days):
        FundamentalFactorSnapshot.objects.bulk_create([
            FundamentalFactorSnapshot(asset=asset, date=day)
            for asset in self.assets for day in days
        ])

    def seed_benchmark(self, days=OPEN_DAYS):
        for code in ('000905.SH', 'H00905.CSI'):
            BenchmarkIndexDaily.objects.bulk_create([
                BenchmarkIndexDaily(index_code=code, index_name=code,
                                    trade_date=day, close=1)
                for day in days
            ])

    def outcome_for(self, rows, name):
        return next((row for row in rows if row.series == name), None)

    # --- G2 -----------------------------------------------------------------

    def test_a_fresh_feature_watermark_no_longer_masks_a_stale_snapshot_table(self):
        seed_periodic_task('compute-etf-features-daily', watermark_at(AS_OF, 0))
        self.seed_bars()
        self.seed_features(OPEN_DAYS[:2])
        rows = self.run_catch_up(dry_run=True, series=['etf_features'])
        self.assertEqual(len(rows), 1)
        # SKIPPED (a dry run found work), never NO_GAP: the snapshots stop at
        # OPEN_DAYS[1] while the bars run to AS_OF.
        self.assertEqual(rows[0].outcome, CatchUpRun.Outcome.SKIPPED)
        self.assertEqual(rows[0].gap_start, OPEN_DAYS[2])
        self.assertEqual(rows[0].gap_end, AS_OF)

    # --- G1 -----------------------------------------------------------------

    def test_the_rotation_signal_surveys_as_a_one_unit_gap(self):
        self.seed_features(OPEN_DAYS[1:4])
        self.seed_signal(OPEN_DAYS[0])
        rows = self.run_catch_up(dry_run=True, series=['etf_rotation_signal'])
        self.assertEqual([row.series for row in rows], ['etf_rotation_signal'])
        self.assertEqual(rows[0].units_remaining, 1)
        self.assertEqual(rows[0].gap_start, OPEN_DAYS[3])
        self.assertEqual(rows[0].gap_end, OPEN_DAYS[3])

    def test_the_signal_repair_replays_the_beat_entry_once(self):
        self.seed_features(OPEN_DAYS[1:4])
        self.seed_signal(OPEN_DAYS[0])
        rows = self.run_catch_up(series=['etf_rotation_signal'])
        self.assertEqual(rows[0].outcome, CatchUpRun.Outcome.OK)
        calls = [kwargs for name, kwargs in self.commands
                 if name == 'generate_etf_rotation_signal']
        self.assertEqual(len(calls), 1)
        # Exactly the kwargs the beat entry uses: an as-of plan, replayed once.
        self.assertEqual(calls[0]['signal_type'], 'MONTHLY')
        self.assertEqual(calls[0]['model_type'], 'RULE')
        self.assertEqual(rows[0].estimated_calls, 0)

    # --- G4 -----------------------------------------------------------------

    def test_a_backlogged_run_reaches_every_derived_series(self):
        self.seed_complete_ohlcv()
        self.seed_capital_flow(OPEN_DAYS[:-1])
        self.seed_fundamentals(OPEN_DAYS[:-1])
        self.seed_benchmark()
        self.seed_features(OPEN_DAYS)
        self.seed_signal(OPEN_DAYS[0])
        seed_periodic_task(DAILY_DISPATCHER, watermark_at(AS_OF, 0))
        rows = self.run_catch_up()
        seen = {row.series for row in rows}
        expected = {descriptor.name for descriptor in registry.SERIES
                    if descriptor.priority >= DERIVED_PRIORITY}
        # Before the cap, capital_flow spent the whole 200-call budget, the loop
        # broke at fundamentals (priority 55) and none of these were visited.
        self.assertEqual(expected - seen, set())
        capital_flow = self.outcome_for(rows, 'capital_flow')
        fundamentals = self.outcome_for(rows, 'fundamentals')
        self.assertEqual(capital_flow.estimated_calls, 40)
        self.assertEqual(fundamentals.estimated_calls, 39)

    def test_capped_series_debit_the_parent_budget_exactly_once(self):
        # The wrapper's spend() is the only guarantee that a capped series cannot
        # hide its spend from the run total. Both integration assertions above
        # pass unchanged if the parent is never debited (or debited twice), so
        # pin the parent's accounting directly.
        self.seed_complete_ohlcv()
        self.seed_capital_flow(OPEN_DAYS[:-1])
        self.seed_fundamentals(OPEN_DAYS[:-1])
        captured = {}

        class RecordingBudget(service.Budget):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                captured['budget'] = self

        with patch('apps.catchup.service.Budget', RecordingBudget):
            rows = self.run_catch_up(series=['capital_flow', 'fundamentals'])
        capital_flow = self.outcome_for(rows, 'capital_flow')
        fundamentals = self.outcome_for(rows, 'fundamentals')
        # Under their own caps, not the run budget: 40 calls then 39.
        self.assertEqual(capital_flow.estimated_calls, 40)
        self.assertEqual(fundamentals.estimated_calls, 39)
        spent = capital_flow.estimated_calls + fundamentals.estimated_calls
        budget = captured['budget']
        self.assertEqual(budget.spent_calls, spent)
        self.assertEqual(budget.remaining_calls, 200 - spent)
