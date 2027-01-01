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
* The stock derived layer -- indicators, RS_SCORE, factor scores -- shared the
  feature job's blind spot: they run inside the dispatcher's post-sync chord, so
  the dispatcher watermark stayed fresh while the 2026-11 backlog kept their
  steps from running at all. They are detected from their stored rows now.
"""

import time
from datetime import date, timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings

from apps.analytics.models import SignalEvent, TechnicalIndicator
from apps.catchup import detectors, registry, repairs, service
from apps.catchup.detectors import CatchUpContext, calendar_scan_start
from apps.catchup.models import CatchUpRun
from apps.catchup.tests_detectors import (
    DAILY_DISPATCHER,
    seed_periodic_task,
    watermark_at,
)
from apps.catchup.tests_service import LOC_MEM_CACHE
from apps.core.date_floor import session_key_timestamp
from apps.etf_rotation.models import (
    ETFDaily,
    ETFFeatureSnapshot,
    ETFRotationSignal,
    ETFUniverse,
)
from apps.factors.models import CapitalFlowSnapshot, FactorScore, FundamentalFactorSnapshot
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
                patch('apps.markets.full_market_sync.backfill_dates',
                      return_value={'failures': [], 'family_rows': {}, 'capital_flow_rows': 0}), \
                patch('apps.etf_rotation.tasks.compute_etf_features_daily'), \
                patch('apps.prediction.tasks.reconcile_prediction_coverage'), \
                patch('apps.factors.tasks.calculate_factor_scores_for_date'), \
                patch('apps.catchup.detectors.coverage_gaps', return_value=[]):
            # The predictions stub keeps this harness to the loop's budget
            # behaviour; its detector needs point-in-time membership fixtures
            # that have nothing to do with the derived-layer reach it tests. The
            # factor-score stub is the same idea: a data-level detector makes that
            # repair run for real, and it would raise PITMembershipCoverageError
            # on this membership-less fixture.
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
        # Before the caps, capital_flow spent the whole 200-call budget, the loop
        # broke at fundamentals (priority 55) and none of these were visited.
        self.assertEqual(expected - seen, set())
        capital_flow = self.outcome_for(rows, 'capital_flow')
        fundamentals = self.outcome_for(rows, 'fundamentals')
        # By-date now: one missing session costs 2 calls, not a 40-call per-asset cap.
        self.assertEqual(capital_flow.estimated_calls, 2)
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
        # capital_flow is per-date now (1 missing date × 2 calls); fundamentals
        # keeps its 40-call per-asset cap (40 // 3 = 13 assets × 3 = 39 calls).
        self.assertEqual(capital_flow.estimated_calls, 2)
        self.assertEqual(fundamentals.estimated_calls, 39)
        spent = capital_flow.estimated_calls + fundamentals.estimated_calls
        budget = captured['budget']
        self.assertEqual(budget.spent_calls, spent)
        self.assertEqual(budget.remaining_calls, 200 - spent)


class StockDerivedSeedMixin:
    """Fixture rows for the three data-level stock derived detectors."""

    def setUp(self):
        self.market = Market.objects.create(code='CN', name='China')
        self.asset = Asset.objects.create(
            market=self.market, symbol='600000', ts_code='600000.SH', name='A0',
            list_date=date(2015, 1, 1),
        )
        self.ctx = CatchUpContext(as_of=AS_OF, open_dates=tuple(OPEN_DAYS),
                                  window_start=OPEN_DAYS[0])

    def seed_indicator(self, day, indicator_type='SMA'):
        # ``create`` on purpose: it routes through ``save()``, which fills
        # ``param_key``; ``bulk_create`` would leave the uniqueness key NULL.
        return TechnicalIndicator.objects.create(
            asset=self.asset, timestamp=session_key_timestamp(day),
            indicator_type=indicator_type, value=1,
        )

    def seed_factor_score(self, day, mode=FactorScore.FactorMode.COMPOSITE):
        return FactorScore.objects.create(asset=self.asset, date=day, mode=mode)

    def seed_signal_event(self, day, signal_type='GOLDEN_CROSS'):
        return SignalEvent.objects.create(
            asset=self.asset, timestamp=session_key_timestamp(day),
            signal_type=signal_type,
        )

    def ctx_ending_at(self, as_of):
        """The full window, but the session under test is not the newest open day."""
        return CatchUpContext(as_of=as_of, open_dates=tuple(OPEN_DAYS),
                              window_start=OPEN_DAYS[0])


class SignalEventGapTests(StockDerivedSeedMixin, TestCase):
    """The non-RS signal rows' own newest timestamp, not the dispatcher watermark."""

    def test_a_watermark_level_with_the_calendar_is_empty(self):
        self.seed_signal_event(AS_OF)
        self.assertTrue(detectors.detect_signal_event_gap(self.ctx).is_empty)

    def test_a_stale_non_rs_set_reports_exactly_those_dates(self):
        self.seed_signal_event(OPEN_DAYS[1])
        gap = detectors.detect_signal_event_gap(self.ctx)
        self.assertEqual(gap.kind, detectors.KIND_REPLAY)
        self.assertEqual(gap.missing_dates, tuple(OPEN_DAYS[2:]))
        self.assertEqual(gap.estimated_calls, 0)

    def test_an_empty_table_is_an_empty_gap(self):
        self.assertTrue(detectors.detect_signal_event_gap(self.ctx).is_empty)

    def test_a_fresh_high_rs_row_does_not_mask_a_stale_non_rs_set(self):
        # HIGH_RS_SCORE is written by backfill_model_data and belongs to
        # model_data_rs_score. Without the exclusion this reads the fresh RS row and
        # reports NO_GAP over a non-RS set that is several sessions stale.
        self.seed_signal_event(OPEN_DAYS[0])
        self.seed_signal_event(AS_OF, signal_type='HIGH_RS_SCORE')
        gap = detectors.detect_signal_event_gap(self.ctx)
        self.assertEqual(gap.missing_dates, tuple(OPEN_DAYS[1:]))


class TechnicalIndicatorGapTests(StockDerivedSeedMixin, TestCase):
    """The indicator table's own newest non-RS row, not the dispatcher watermark."""

    def test_a_watermark_level_with_the_calendar_is_empty(self):
        self.seed_indicator(AS_OF)
        self.assertTrue(detectors.detect_technical_indicator_gap(self.ctx).is_empty)

    def test_three_sessions_behind_reports_exactly_those_dates(self):
        self.seed_indicator(OPEN_DAYS[1])
        gap = detectors.detect_technical_indicator_gap(self.ctx)
        self.assertEqual(gap.kind, detectors.KIND_REPLAY)
        self.assertEqual(gap.missing_dates, tuple(OPEN_DAYS[2:]))
        self.assertEqual(gap.estimated_calls, 0)

    def test_an_empty_table_is_an_empty_gap(self):
        # A repair bounded to ctx.open_dates cannot bootstrap an empty table, and
        # an unrepairable gap would block every dependent series forever.
        self.assertTrue(detectors.detect_technical_indicator_gap(self.ctx).is_empty)

    def test_open_dates_after_the_as_of_are_never_reported(self):
        self.seed_indicator(OPEN_DAYS[0])
        gap = detectors.detect_technical_indicator_gap(self.ctx_ending_at(OPEN_DAYS[2]))
        self.assertEqual(gap.missing_dates, tuple(OPEN_DAYS[1:3]))

    def test_a_fresh_rs_score_row_does_not_mask_a_stale_indicator_set(self):
        # RS_SCORE is written and repaired by model_data_rs_score. Without the
        # exclusion this reads the fresh RS timestamp and reports NO_GAP over a
        # non-RS set that is four sessions stale -- the original blind spot.
        self.seed_indicator(OPEN_DAYS[0])
        self.seed_indicator(AS_OF, indicator_type='RS_SCORE')
        gap = detectors.detect_technical_indicator_gap(self.ctx)
        self.assertEqual(gap.missing_dates, tuple(OPEN_DAYS[1:]))


class RsScoreGapTests(StockDerivedSeedMixin, TestCase):
    """RS_SCORE only: the slice replay_model_data rewrites."""

    def test_a_watermark_level_with_the_calendar_is_empty(self):
        self.seed_indicator(AS_OF, indicator_type='RS_SCORE')
        self.assertTrue(detectors.detect_rs_score_gap(self.ctx).is_empty)

    def test_three_sessions_behind_reports_exactly_those_dates(self):
        self.seed_indicator(OPEN_DAYS[1], indicator_type='RS_SCORE')
        gap = detectors.detect_rs_score_gap(self.ctx)
        self.assertEqual(gap.kind, detectors.KIND_REPLAY)
        self.assertEqual(gap.missing_dates, tuple(OPEN_DAYS[2:]))
        self.assertEqual(gap.estimated_calls, 0)

    def test_an_empty_table_is_an_empty_gap(self):
        self.assertTrue(detectors.detect_rs_score_gap(self.ctx).is_empty)

    def test_open_dates_after_the_as_of_are_never_reported(self):
        self.seed_indicator(OPEN_DAYS[0], indicator_type='RS_SCORE')
        gap = detectors.detect_rs_score_gap(self.ctx_ending_at(OPEN_DAYS[2]))
        self.assertEqual(gap.missing_dates, tuple(OPEN_DAYS[1:3]))

    def test_a_fresh_non_rs_row_does_not_mask_a_stale_rs_score(self):
        # Attributing a non-RS indicator's freshness to this series would report
        # NO_GAP over a hole backfill_model_data is the only repair for.
        self.seed_indicator(OPEN_DAYS[0], indicator_type='RS_SCORE')
        self.seed_indicator(AS_OF)
        gap = detectors.detect_rs_score_gap(self.ctx)
        self.assertEqual(gap.missing_dates, tuple(OPEN_DAYS[1:]))


class FactorScoreGapTests(StockDerivedSeedMixin, TestCase):
    """COMPOSITE only: the same slice the freshness panel reads."""

    def test_a_watermark_level_with_the_calendar_is_empty(self):
        self.seed_factor_score(AS_OF)
        self.assertTrue(detectors.detect_factor_score_gap(self.ctx).is_empty)

    def test_three_sessions_behind_reports_exactly_those_dates(self):
        self.seed_factor_score(OPEN_DAYS[1])
        gap = detectors.detect_factor_score_gap(self.ctx)
        self.assertEqual(gap.kind, detectors.KIND_REPLAY)
        self.assertEqual(gap.missing_dates, tuple(OPEN_DAYS[2:]))
        self.assertEqual(gap.estimated_calls, 0)

    def test_an_empty_table_is_an_empty_gap(self):
        self.assertTrue(detectors.detect_factor_score_gap(self.ctx).is_empty)

    def test_open_dates_after_the_as_of_are_never_reported(self):
        self.seed_factor_score(OPEN_DAYS[0])
        gap = detectors.detect_factor_score_gap(self.ctx_ending_at(OPEN_DAYS[2]))
        self.assertEqual(gap.missing_dates, tuple(OPEN_DAYS[1:3]))

    def test_a_fresh_non_composite_score_does_not_mask_a_stale_composite_set(self):
        # ``_probe_stock_factor_scores`` filters COMPOSITE only; a detector that
        # counted every mode would report NO_GAP while the panel stayed red.
        self.seed_factor_score(OPEN_DAYS[0])
        self.seed_factor_score(AS_OF, mode=FactorScore.FactorMode.TECHNICAL)
        gap = detectors.detect_factor_score_gap(self.ctx)
        self.assertEqual(gap.missing_dates, tuple(OPEN_DAYS[1:]))


class ReplayFactorScoresTests(TestCase):
    """The date bound is wall clock, and it must not spend the run's call quota."""

    def setUp(self):
        self.ctx = CatchUpContext(as_of=AS_OF, open_dates=tuple(OPEN_DAYS),
                                  window_start=OPEN_DAYS[0])
        self.budget = service.Budget(max_calls=100, deadline=time.monotonic() + 60,
                                     lock_ttl=600, holder='manual')

    def gap(self, days):
        return detectors.SeriesGap('factor_scores', detectors.KIND_REPLAY,
                                   missing_dates=tuple(days))

    def test_a_seven_date_backlog_recomputes_five_oldest_first(self):
        days = [AS_OF - timedelta(days=6 - index) for index in range(7)]
        with patch('apps.factors.tasks.calculate_factor_scores_for_date') as recalc:
            result = repairs.replay_factor_scores(self.ctx, self.gap(days), self.budget)

        self.assertEqual([call.kwargs['target_date'] for call in recalc.call_args_list],
                         [day.isoformat() for day in days[:5]])
        self.assertEqual(result.units_done, 5)
        self.assertEqual(result.units_remaining, 2)
        self.assertEqual(result.outcome, CatchUpRun.Outcome.PARTIAL)
        self.assertEqual(result.estimated_calls_spent, 0)
        self.assertEqual(result.repaired_dates, tuple(days[:5]))

    def test_a_short_backlog_finishes_ok(self):
        days = [AS_OF - timedelta(days=2 - index) for index in range(3)]
        with patch('apps.factors.tasks.calculate_factor_scores_for_date') as recalc:
            result = repairs.replay_factor_scores(self.ctx, self.gap(days), self.budget)

        self.assertEqual(recalc.call_count, 3)
        self.assertEqual(result.units_done, 3)
        self.assertEqual(result.units_remaining, 0)
        self.assertEqual(result.outcome, CatchUpRun.Outcome.OK)
        self.assertEqual(result.estimated_calls_spent, 0)

    def test_the_run_budget_is_untouched(self):
        # The bound is wall clock, never max_calls_per_run: this series spends no
        # TuShare calls, so debiting the parent's quota here would steal it from
        # capital_flow.
        with patch('apps.factors.tasks.calculate_factor_scores_for_date'):
            repairs.replay_factor_scores(self.ctx, self.gap([AS_OF]), self.budget)

        self.assertEqual(self.budget.spent_calls, 0)
        self.assertEqual(self.budget.remaining_calls, 100)


class DerivedRepairPitUnionTests(TestCase):
    """The derived-layer repairs are scoped to the serving (CSI 500 PIT) union.

    After full-market onboarding there are 6,500+ Asset rows; an unscoped repair
    walks every one of them and spends the run's 900 s budget on non-serving
    assets. Each repair passes ``pit_union=True`` for that.
    """

    def setUp(self):
        self.ctx = CatchUpContext(as_of=AS_OF, open_dates=tuple(OPEN_DAYS),
                                  window_start=OPEN_DAYS[0])
        self.gap = detectors.SeriesGap('derived', detectors.KIND_REPLAY,
                                       missing_dates=tuple(OPEN_DAYS[-2:]))

    def budget(self, calls=100):
        return service.Budget(max_calls=calls, deadline=time.monotonic() + 60,
                              lock_ttl=600, holder='manual')

    def run_repair(self, repair, budget):
        with patch('apps.catchup.repairs.call_command', return_value='') as command:
            repair(self.ctx, self.gap, budget)
        self.assertEqual(command.call_count, 1)
        return command.call_args

    def test_replay_technical_indicators_passes_pit_union(self):
        call = self.run_repair(repairs.replay_technical_indicators, self.budget())
        self.assertEqual(call.args[0], 'backfill_technical_indicators')
        self.assertTrue(call.kwargs['pit_union'])

    def test_replay_signal_events_passes_pit_union(self):
        call = self.run_repair(repairs.replay_signal_events, self.budget())
        self.assertEqual(call.args[0], 'backfill_signal_events')
        self.assertTrue(call.kwargs['pit_union'])

    def test_repair_fundamentals_passes_pit_union_and_keeps_its_call_cap(self):
        budget = self.budget()
        call = self.run_repair(repairs.repair_fundamentals, budget)
        self.assertEqual(call.args[0], 'backfill_fundamental_snapshots')
        self.assertTrue(call.kwargs['pit_union'])
        # PR3 owns the cap itself; this change only adds the scope flag.
        self.assertEqual(call.kwargs['limit_assets'], 33)
        self.assertEqual(budget.spent_calls, 99)
