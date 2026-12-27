"""Tests for the 模拟持仓 ledger endpoints and their pure metric helpers.

Covers: the calendar-year YoY helpers in ``apps.core.finance_metrics``; both
``yearly_returns`` run actions; both read-only ``live equity`` reconstructions (cash
conservation, no future-price leak, SHADOW exclusion, read-only, empty state); both
``replay_config`` actions (preset cloning and provenance stripping); and the
``seed_sim_replay_runs`` command guards.
"""
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from apps.backtest.models import BacktestRun
from apps.core import finance_metrics
from apps.etf_rotation.models import (
    ETFCategory,
    ETFDaily,
    ETFRotationBacktest,
    ETFRotationPosition,
    ETFRotationSignal,
    ETFUniverse,
)
from apps.markets.models import Asset, BenchmarkIndexDaily, Market, OHLCV
from apps.prediction.models_lightgbm import LightGBMModelArtifact
from apps.stock_ledger.models import StockLedgerConfig, StockPosition


def _make_etf(ts_code):
    return ETFUniverse.objects.create(
        ts_code=ts_code,
        symbol=ts_code.split('.')[0],
        name=ts_code,
        category=ETFCategory.SECTOR_TECH,
        is_rankable=True,
        list_date=date(2020, 1, 1),
    )


def _etf_bar(etf, day, close):
    price = Decimal(str(close))
    return ETFDaily.objects.create(
        etf=etf, date=day, open=price, high=price, low=price, close=price,
        adj_close=price, volume=1000, amount=Decimal('100000'), adj_factor=Decimal('1'),
    )


def _benchmark(day, close, code='H00905.CSI'):
    return BenchmarkIndexDaily.objects.create(
        index_code=code, index_name='idx', trade_date=day, close=Decimal(str(close)),
    )


class CalendarYearReturnsTests(SimpleTestCase):
    def test_chains_years_and_first_year_uses_its_own_first_point(self):
        rows = finance_metrics.calendar_year_returns(
            [date(2024, 12, 30), date(2024, 12, 31), date(2025, 1, 2)],
            [100.0, 110.0, 121.0],
        )
        self.assertEqual([row['year'] for row in rows], [2024, 2025])
        self.assertAlmostEqual(rows[0]['book_return'], 0.10)
        self.assertAlmostEqual(rows[1]['book_return'], 121.0 / 110.0 - 1.0)
        self.assertEqual(rows[0]['start_date'], '2024-12-30')
        self.assertEqual(rows[1]['start_date'], '2025-01-02')

    def test_nonpositive_baseline_is_none_not_a_fabricated_zero(self):
        rows = finance_metrics.calendar_year_returns(
            [date(2024, 12, 31), date(2025, 1, 2)], [0.0, 50.0],
        )
        self.assertIsNone(rows[0]['book_return'])
        self.assertIsNone(rows[1]['book_return'])

    def test_empty_input_yields_empty_list(self):
        self.assertEqual(finance_metrics.calendar_year_returns([], []), [])
        self.assertEqual(finance_metrics.calendar_year_returns(None, None), [])

    def test_forward_fill_skips_unobserved_sessions_and_carries_holes(self):
        sessions = [date(2026, 1, 2), date(2026, 1, 3), date(2026, 1, 5)]
        dates, values = finance_metrics.forward_fill_to_sessions(
            sessions, [date(2026, 1, 3)], [10.0],
        )
        self.assertEqual(dates, [date(2026, 1, 3), date(2026, 1, 5)])
        self.assertEqual(values, [10.0, 10.0])

    def test_yearly_comparison_rows_flag_partial_against_year_bounds(self):
        rows = finance_metrics.yearly_comparison_rows(
            [date(2025, 3, 3), date(2025, 12, 31)],
            [100.0, 120.0],
            [date(2025, 3, 3), date(2025, 12, 31)],
            [100.0, 110.0],
            year_bounds={2025: (date(2025, 1, 2), date(2025, 12, 31))},
        )
        self.assertTrue(rows[0]['partial'])
        self.assertAlmostEqual(rows[0]['benchmark_return'], 0.10)
        self.assertAlmostEqual(rows[0]['excess'], 0.20 - 0.10)

    def test_current_year_is_partial_even_when_bounds_match(self):
        # The benchmark's own latest date is the year's last observed bound; the
        # calendar year is still running as of as_of, so the row is a YTD fragment.
        rows = finance_metrics.yearly_comparison_rows(
            [date(2026, 1, 5), date(2026, 12, 22)],
            [100.0, 110.0],
            [date(2026, 1, 5), date(2026, 12, 22)],
            [100.0, 105.0],
            year_bounds={2026: (date(2026, 1, 5), date(2026, 12, 22))},
            as_of=date(2026, 12, 23),
        )
        self.assertTrue(rows[0]['partial'])

    def test_past_fully_spanned_year_is_not_partial(self):
        rows = finance_metrics.yearly_comparison_rows(
            [date(2025, 1, 2), date(2025, 12, 31)],
            [100.0, 110.0],
            [date(2025, 1, 2), date(2025, 12, 31)],
            [100.0, 105.0],
            year_bounds={2025: (date(2025, 1, 2), date(2025, 12, 31))},
            as_of=date(2026, 12, 23),
        )
        self.assertFalse(rows[0]['partial'])

    def test_no_bounds_is_conservatively_partial(self):
        rows = finance_metrics.yearly_comparison_rows(
            [date(2025, 1, 2), date(2025, 12, 31)],
            [100.0, 110.0],
            [date(2025, 1, 2), date(2025, 12, 31)],
            [100.0, 105.0],
        )
        self.assertTrue(rows[0]['partial'])

    def test_calendar_year_bounds(self):
        bounds = finance_metrics.calendar_year_bounds(
            [date(2025, 1, 2), date(2025, 6, 1), date(2025, 12, 31), date(2026, 1, 5)],
        )
        self.assertEqual(bounds[2025], (date(2025, 1, 2), date(2025, 12, 31)))
        self.assertEqual(bounds[2026], (date(2026, 1, 5), date(2026, 1, 5)))


@override_settings(BACKTEST_PAYLOAD_CACHE_SECONDS=60)
class EtfYearlyReturnsEndpointTests(TestCase):
    def setUp(self):
        # Years 2024/2025 (already over, so the current-year partial rule does not
        # apply). The benchmark starts the day BEFORE the run's first session so the
        # first year is flagged partial against the index's own calendar.
        _benchmark(date(2024, 12, 27), 100)
        _benchmark(date(2024, 12, 30), 105)
        _benchmark(date(2024, 12, 31), 110)
        _benchmark(date(2025, 1, 2), 121)
        self.run = ETFRotationBacktest.objects.create(
            name='yearly-fixture',
            status=ETFRotationBacktest.Status.COMPLETED,
            start_date=date(2024, 12, 30),
            end_date=date(2025, 1, 2),
            rebalance_frequency=ETFRotationBacktest.RebalanceFrequency.MONTHLY,
            model_type=ETFRotationBacktest.ModelType.RULE,
            benchmark_code='H00905.CSI',
            equity_curve=[
                {'date': '2024-12-30', 'equity': 100.0},
                {'date': '2024-12-31', 'equity': 110.0},
                {'date': '2025-01-02', 'equity': 121.0},
            ],
        )

    def test_yearly_rows_chain_and_flag_partial_years(self):
        response = self.client.get(f'/api/v1/etf/backtests/{self.run.id}/yearly_returns/')
        self.assertEqual(response.status_code, 200)
        rows = response.json()['yearly']
        self.assertEqual([row['year'] for row in rows], [2024, 2025])
        self.assertAlmostEqual(rows[0]['book_return'], 0.10)
        self.assertAlmostEqual(rows[0]['benchmark_return'], 110.0 / 105.0 - 1.0)
        self.assertTrue(rows[0]['partial'])
        self.assertAlmostEqual(rows[1]['book_return'], 0.10)
        self.assertAlmostEqual(rows[1]['benchmark_return'], 0.10)
        self.assertFalse(rows[1]['partial'])

    def test_non_completed_run_reports_a_message_not_rows(self):
        pending = ETFRotationBacktest.objects.create(
            name='pending-fixture',
            status=ETFRotationBacktest.Status.PENDING,
            start_date=date(2025, 12, 30),
            end_date=date(2026, 1, 2),
        )
        response = self.client.get(f'/api/v1/etf/backtests/{pending.id}/yearly_returns/')
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['yearly'], [])
        self.assertTrue(payload['message'])

    def test_terminal_payload_is_cached(self):
        url = f'/api/v1/etf/backtests/{self.run.id}/yearly_returns/'
        first = self.client.get(url)
        self.assertEqual(first.status_code, 200)
        with mock.patch(
            'apps.etf_rotation.views.build_etf_yearly_returns',
            side_effect=AssertionError('builder should not run on a cache hit'),
        ):
            second = self.client.get(url)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json(), first.json())


@override_settings(BACKTEST_PAYLOAD_CACHE_SECONDS=60)
class StockYearlyReturnsEndpointTests(TestCase):
    def setUp(self):
        self.market = Market.objects.create(code='SSE', name='Shanghai')
        self.asset = Asset.objects.create(
            market=self.market, symbol='600519', ts_code='600519.SH', name='Asset One',
        )
        self.days = [date(2025, 12, 30), date(2025, 12, 31), date(2026, 1, 2)]
        for day in self.days:
            OHLCV.objects.create(
                asset=self.asset, date=day, open=1, high=1, low=1, close=1,
                adj_close=1, volume=1, amount=1,
            )
        for day, close in zip(self.days, [100, 105, 110]):
            _benchmark(day, close, code='000905.SH')

    def _run(self, curve):
        return BacktestRun.objects.create(
            name='stock-yearly-fixture',
            strategy_type=BacktestRun.StrategyType.PREDICTION_THRESHOLD,
            status=BacktestRun.Status.COMPLETED,
            start_date=self.days[0],
            end_date=self.days[-1],
            initial_capital=Decimal('100000'),
            report={'equity_curve': curve},
        )

    def test_yearly_rows_use_the_stored_curve_and_csi500(self):
        run = self._run([100.0, 105.0, 110.0])
        response = self.client.get(f'/api/v1/backtest/{run.id}/yearly_returns/')
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['benchmark_code'], '000905.SH')
        rows = payload['yearly']
        self.assertEqual([row['year'] for row in rows], [2025, 2026])
        self.assertAlmostEqual(rows[0]['book_return'], 0.05)
        self.assertAlmostEqual(rows[0]['benchmark_return'], 0.05)
        self.assertAlmostEqual(rows[0]['excess'], 0.0)
        self.assertAlmostEqual(rows[1]['book_return'], 110.0 / 105.0 - 1.0)

    def test_curve_date_length_mismatch_is_refused_not_truncated(self):
        run = self._run([100.0, 105.0])
        response = self.client.get(f'/api/v1/backtest/{run.id}/yearly_returns/')
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['yearly'], [])
        self.assertIn('mismatch', payload['message'])

    def test_non_completed_run_reports_a_message(self):
        run = BacktestRun.objects.create(
            name='pending-stock',
            strategy_type=BacktestRun.StrategyType.PREDICTION_THRESHOLD,
            status=BacktestRun.Status.PENDING,
            start_date=self.days[0],
            end_date=self.days[-1],
        )
        response = self.client.get(f'/api/v1/backtest/{run.id}/yearly_returns/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['yearly'], [])
        self.assertTrue(response.json()['message'])


@override_settings(
    ETF_SIM_CAPITAL_BASE=1_000_000,
    ETF_COMMISSION_RATE=0.0003,
    ETF_MIN_COMMISSION=5,
    ETF_BENCHMARK_CODE='H00905.CSI',
    ETF_SECONDARY_BENCHMARK_CODES=[],
)
class EtfLiveEquityTests(TestCase):
    def setUp(self):
        self.etf_a = _make_etf('510300.SH')
        self.etf_b = _make_etf('510500.SH')
        self.days = [date(2026, 10, 23), date(2026, 10, 26), date(2026, 10, 27)]

    def _seed(self):
        _etf_bar(self.etf_a, self.days[0], 10)
        _etf_bar(self.etf_a, self.days[1], 11)
        _etf_bar(self.etf_b, self.days[1], 20)
        _etf_bar(self.etf_b, self.days[2], 21)
        for day, close in zip(self.days, [5000, 5050, 5100]):
            _benchmark(day, close)
        # An earlier-in-the-year index row: the benchmark calendar spans from January,
        # so a book that only starts in October is a partial (YTD) year.
        _benchmark(date(2026, 1, 5), 4800)

    def _legs(self):
        closed = ETFRotationPosition.objects.create(
            etf=self.etf_a, entry_date=self.days[0], exit_date=self.days[1],
            entry_price=Decimal('10'), exit_price=Decimal('11'), weight=0.5, shares=100,
            status=ETFRotationPosition.Status.CLOSED, exit_reason='DISPLACED_BY_SIGNAL',
            pnl=90.0, return_pct=90.0 / 1005.0, metadata={},
        )
        opened = ETFRotationPosition.objects.create(
            etf=self.etf_b, entry_date=self.days[1], entry_price=Decimal('20'),
            weight=0.5, shares=200, status=ETFRotationPosition.Status.OPEN, metadata={},
        )
        return closed, opened

    def test_reconstructs_cash_holdings_and_conserves_cash(self):
        self._seed()
        self._legs()
        response = self.client.get('/api/v1/etf/positions/equity_curve/')
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        points = payload['series'][0]['points']
        values = [point['value'] for point in points]
        # day0: 1,000,000 - 1005 + 10*100 = 999,995
        # day1: closed at 11 (+1095) then open leg bought (-4005/+4000) -> 1,000,085
        # day2: open leg marked at 21 -> 1,000,285
        self.assertAlmostEqual(values[0], 999_995.0, places=2)
        self.assertAlmostEqual(values[1], 1_000_085.0, places=2)
        self.assertAlmostEqual(values[2], 1_000_285.0, places=2)

        stats = payload['stats']
        self.assertEqual(stats['closed_count'], 1)
        self.assertEqual(stats['open_count'], 1)
        self.assertAlmostEqual(stats['win_rate'], 1.0)
        self.assertAlmostEqual(stats['realised_pnl'], 90.0)
        # Cash conservation: equity_end == C + realised + open unrealised.
        open_unrealised = (21.0 - 20.0) * 200 - 5.0
        self.assertAlmostEqual(values[-1], 1_000_000.0 + 90.0 + open_unrealised, places=2)
        self.assertAlmostEqual(stats['open_unrealised_pnl'], open_unrealised, places=2)

        keys = [series['key'] for series in payload['series']]
        self.assertEqual(keys[0], 'selected_run')
        self.assertIn('h00905_csi', keys)
        yearly = payload['yearly']
        self.assertEqual([row['year'] for row in yearly], [2026])
        self.assertTrue(yearly[0]['partial'])
        # The first year's baseline is its own first observed point (day-0 equity).
        self.assertAlmostEqual(yearly[0]['book_return'], 1_000_285.0 / 999_995.0 - 1.0)

    def test_no_future_bar_changes_an_earlier_point(self):
        self._seed()
        self._legs()
        before = self.client.get('/api/v1/etf/positions/equity_curve/').json()['series'][0]['points']
        day3 = self.days[2] + timedelta(days=1)
        _etf_bar(self.etf_b, day3, 999)
        _benchmark(day3, 9999)
        after = self.client.get('/api/v1/etf/positions/equity_curve/').json()['series'][0]['points']
        self.assertEqual(after[:len(before)], before)

    def test_shadow_positions_are_not_part_of_the_production_book(self):
        self._seed()
        self._legs()
        ETFRotationPosition.objects.create(
            etf=self.etf_b, entry_date=self.days[1], entry_price=Decimal('20'),
            weight=0.5, shares=300, status=ETFRotationPosition.Status.OPEN,
            metadata={'signal_type': 'SHADOW'},
        )
        payload = self.client.get('/api/v1/etf/positions/equity_curve/').json()
        self.assertEqual(payload['stats']['open_count'], 1)
        self.assertEqual(len(payload['open_positions']), 1)
        self.assertEqual(payload['open_positions'][0]['shares'], 200)

    def test_unpriced_legs_are_counted_not_invented(self):
        self._seed()
        self._legs()
        ETFRotationPosition.objects.create(
            etf=self.etf_b, entry_date=self.days[1], entry_price=Decimal('20'),
            weight=0.5, shares=None, status=ETFRotationPosition.Status.OPEN, metadata={},
        )
        payload = self.client.get('/api/v1/etf/positions/equity_curve/').json()
        self.assertEqual(payload['book']['unpriced_legs'], 1)
        self.assertEqual(payload['stats']['unpriced_legs'], 1)

    def test_reconstruction_is_read_only(self):
        self._seed()
        self._legs()
        counts = (
            ETFRotationPosition.objects.count(), ETFDaily.objects.count(),
            BenchmarkIndexDaily.objects.count(), ETFRotationBacktest.objects.count(),
        )
        with (
            mock.patch.object(ETFRotationPosition, 'save', side_effect=AssertionError('write')),
            mock.patch.object(ETFDaily, 'save', side_effect=AssertionError('write')),
            mock.patch.object(BenchmarkIndexDaily, 'save', side_effect=AssertionError('write')),
        ):
            response = self.client.get('/api/v1/etf/positions/equity_curve/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(counts, (
            ETFRotationPosition.objects.count(), ETFDaily.objects.count(),
            BenchmarkIndexDaily.objects.count(), ETFRotationBacktest.objects.count(),
        ))

    def test_empty_book_is_an_honest_empty_payload(self):
        payload = self.client.get('/api/v1/etf/positions/equity_curve/').json()
        self.assertEqual(payload['series'], [])
        self.assertEqual(payload['yearly'], [])
        self.assertTrue(payload['message'])
        self.assertIsNone(payload['book']['inception'])


class StockLiveEquityTests(TestCase):
    def setUp(self):
        self.market = Market.objects.create(code='SSE', name='Shanghai')
        self.asset = Asset.objects.create(
            market=self.market, symbol='600519', ts_code='600519.SH', name='Asset One',
        )
        self.days = [date(2026, 9, 1), date(2026, 9, 2), date(2026, 9, 3)]
        for day, close in zip(self.days, [10, 11, 12]):
            self._bar(day, close)

    def _bar(self, day, close):
        return OHLCV.objects.create(
            asset=self.asset, date=day, open=close, high=close, low=close,
            close=close, adj_close=close, volume=1, amount=1,
        )

    def test_empty_book_is_an_honest_empty_payload(self):
        response = self.client.get('/api/v1/stock/positions/equity_curve/')
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['series'], [])
        self.assertEqual(payload['yearly'], [])
        self.assertTrue(payload['message'])
        self.assertEqual(StockLedgerConfig.objects.count(), 0)

    def test_rebuilds_cash_and_holdings_and_never_inserts_config(self):
        from apps.stock_ledger.position_ledger import _buy_fees

        StockPosition.objects.create(
            asset=self.asset, entry_date=self.days[0], entry_price=Decimal('10'),
            weight=1.0, shares=100, status=StockPosition.Status.OPEN, metadata={},
        )
        response = self.client.get('/api/v1/stock/positions/equity_curve/')
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        values = [point['value'] for point in payload['series'][0]['points']]
        buy_fee = float(_buy_fees(1000.0, StockLedgerConfig()))
        # 100,000 capital base (model default; the config row is absent and not created).
        self.assertAlmostEqual(values[0], 100_000.0 - 1000.0 - buy_fee + 1000.0, places=2)
        self.assertAlmostEqual(values[1], 100_000.0 - 1000.0 - buy_fee + 1100.0, places=2)
        self.assertAlmostEqual(values[2], 100_000.0 - 1000.0 - buy_fee + 1200.0, places=2)
        self.assertEqual(StockLedgerConfig.objects.count(), 0)

    def test_no_future_bar_changes_an_earlier_point(self):
        StockPosition.objects.create(
            asset=self.asset, entry_date=self.days[0], entry_price=Decimal('10'),
            weight=1.0, shares=100, status=StockPosition.Status.OPEN, metadata={},
        )
        before = self.client.get('/api/v1/stock/positions/equity_curve/').json()['series'][0]['points']
        self._bar(self.days[2] + timedelta(days=1), 999)
        after = self.client.get('/api/v1/stock/positions/equity_curve/').json()['series'][0]['points']
        self.assertEqual(after[:len(before)], before)


class ReplayConfigEndpointTests(TestCase):
    def test_etf_replay_config_reads_the_live_signal_preset(self):
        ETFRotationSignal.objects.create(
            date=date(2026, 12, 18), signal_type='MONTHLY', model_type='RULE',
            metadata={'config': {
                'max_positions': 3, 'momentum_lookback': 60,
                'absolute_momentum_filter': True, 'weighting': 'score',
                'defensive_asset': '511880.SH', 'dedup_track_index': True,
                'max_per_category': 2,
            }},
        )
        payload = self.client.get('/api/v1/etf/backtests/replay_config/').json()
        preset = payload['preset_parameters']
        self.assertEqual(preset['rebalance_frequency'], 'MONTHLY')
        self.assertEqual(preset['max_positions'], 3)
        self.assertEqual(preset['momentum_lookback'], 60)
        self.assertEqual(preset['defensive_asset'], '511880.SH')
        self.assertEqual(payload['preset_source']['kind'], 'live_signal')
        self.assertEqual(payload['defaults'], {
            'initial_capital': 400_000, 'start_date': '2026-01-01', 'end_date': '2026-10-23',
        })
        self.assertEqual(payload['date_contract_floor'], '2021-01-13')
        self.assertEqual(payload['live_capital_base'], 1_000_000)
        self.assertIsNone(payload['default_run_id'])

    def test_stock_replay_config_strips_provenance_keys(self):
        artifact = LightGBMModelArtifact.objects.create(
            horizon_days=7, version='lgb-7d-test',
            status=LightGBMModelArtifact.Status.READY, artifact_path='/tmp/model.bin',
        )
        anchor = BacktestRun.objects.create(
            name='stk10-anchor',
            strategy_type=BacktestRun.StrategyType.PREDICTION_THRESHOLD,
            status=BacktestRun.Status.COMPLETED,
            start_date=date(2018, 1, 2), end_date=date(2026, 11, 20),
            parameters={
                'top_n': 5, 'horizon_days': 7, 'up_threshold': 0.45,
                'preregistration_digest': '504688d8bfb1',
                'matrix_signal_cache_key': 'stk10-504688d8bfb1:2018-01-02:2026-11-20',
                'compare_backtest_run_id': 9,
                'allow_pre_contract_history': True,
                'model_provenance': {'code_version': 'old'},
                'lightgbm_model_artifact_id': artifact.id,
            },
        )
        payload = self.client.get('/api/v1/backtest/replay_config/').json()
        preset = payload['preset_parameters']
        for key in ('preregistration_digest', 'matrix_signal_cache_key',
                    'compare_backtest_run_id', 'allow_pre_contract_history',
                    'model_provenance'):
            self.assertNotIn(key, preset)
        self.assertEqual(preset['lightgbm_model_artifact_id'], artifact.id)
        self.assertEqual(payload['preset_source']['run_id'], anchor.id)
        self.assertEqual(payload['date_contract_floor'], '2018-01-02')
        self.assertEqual(payload['benchmark_code'], '000905.SH')

    @override_settings(ETF_SIM_REPLAY_BACKTEST_ID=777)
    def test_default_run_id_comes_from_settings(self):
        payload = self.client.get('/api/v1/etf/backtests/replay_config/').json()
        self.assertEqual(payload['default_run_id'], 777)


class SeedSimReplayRunsCommandTests(TestCase):
    def _etf_signal(self):
        return ETFRotationSignal.objects.create(
            date=date(2026, 12, 18), signal_type='MONTHLY', model_type='RULE',
            metadata={'config': {
                'max_positions': 3, 'momentum_lookback': 60,
                'absolute_momentum_filter': True, 'weighting': 'score',
                'defensive_asset': '511880.SH', 'dedup_track_index': True,
                'max_per_category': 2,
            }},
        )

    def _etf_defensive_bars(self):
        defensive = _make_etf('511880.SH')
        _etf_bar(defensive, date(2026, 6, 1), 100)
        return defensive

    def test_etf_dry_run_validates_without_creating(self):
        self._etf_signal()
        self._etf_defensive_bars()
        out = StringIO()
        call_command('seed_sim_replay_runs', '--asset', 'etf', '--dry-run', stdout=out)
        self.assertIn('[dry-run]', out.getvalue())
        self.assertEqual(ETFRotationBacktest.objects.count(), 0)

    @override_settings(ETF_MAX_CONCURRENT_BACKTESTS=2)
    def test_etf_creates_and_queues_one_run_then_reuses_it(self):
        self._etf_signal()
        self._etf_defensive_bars()
        with mock.patch('apps.etf_rotation.views._queue_etf_rotation_run') as queue:
            call_command('seed_sim_replay_runs', '--asset', 'etf', stdout=StringIO())
            self.assertEqual(ETFRotationBacktest.objects.count(), 1)
            run = ETFRotationBacktest.objects.get()
            self.assertEqual(run.name, 'sim-replay-etf-2026-01-01-2026-10-23')
            self.assertAlmostEqual(float(run.initial_capital), 400_000.0)
            self.assertEqual(run.max_positions, 3)
            queue.assert_called_once()

            out = StringIO()
            call_command('seed_sim_replay_runs', '--asset', 'etf', stdout=out)
            self.assertEqual(ETFRotationBacktest.objects.count(), 1)
            self.assertEqual(queue.call_count, 1)
            self.assertIn('ETF_SIM_REPLAY_BACKTEST_ID=', out.getvalue())

    def test_rejects_future_end(self):
        with self.assertRaises(CommandError):
            call_command(
                'seed_sim_replay_runs', '--asset', 'etf', '--end', '2999-01-01',
                stdout=StringIO(),
            )

    @override_settings(ETF_MAX_CONCURRENT_BACKTESTS=1)
    def test_etf_concurrency_cap_is_a_command_error_not_a_throttled_loop(self):
        self._etf_signal()
        self._etf_defensive_bars()
        ETFRotationBacktest.objects.create(
            name='in-flight-other',
            status=ETFRotationBacktest.Status.RUNNING,
            start_date=date(2026, 1, 1), end_date=date(2026, 10, 23),
        )
        with self.assertRaises(CommandError):
            call_command('seed_sim_replay_runs', '--asset', 'etf', stdout=StringIO())

    def test_stock_seed_requires_a_ready_artifact_and_queues(self):
        artifact = LightGBMModelArtifact.objects.create(
            horizon_days=7, version='lgb-7d-test',
            status=LightGBMModelArtifact.Status.READY, artifact_path='/tmp/model.bin',
        )
        anchor = BacktestRun.objects.create(
            name='stk10-anchor',
            strategy_type=BacktestRun.StrategyType.PREDICTION_THRESHOLD,
            status=BacktestRun.Status.COMPLETED,
            start_date=date(2018, 1, 2), end_date=date(2026, 11, 20),
            parameters={
                'top_n': 5, 'horizon_days': 7, 'up_threshold': 0.45,
                'preregistration_digest': '504688d8bfb1',
                'lightgbm_model_artifact_id': artifact.id,
            },
        )
        with mock.patch('apps.backtest.views.queue_backtest_run') as queue:
            call_command('seed_sim_replay_runs', '--asset', 'stock', stdout=StringIO())
            created = BacktestRun.objects.exclude(pk=anchor.pk).get()
            self.assertEqual(created.name, 'sim-replay-stock-2026-01-01-2026-10-23')
            self.assertAlmostEqual(float(created.initial_capital), 400_000.0)
            self.assertNotIn('preregistration_digest', created.parameters)
            self.assertEqual(created.parameters['lightgbm_model_artifact_id'], artifact.id)
            queue.assert_called_once()

    def test_stock_seed_refuses_a_non_ready_artifact(self):
        artifact = LightGBMModelArtifact.objects.create(
            horizon_days=7, version='lgb-7d-test',
            status=LightGBMModelArtifact.Status.ARCHIVED, artifact_path='/tmp/model.bin',
        )
        BacktestRun.objects.create(
            name='stk10-anchor',
            strategy_type=BacktestRun.StrategyType.PREDICTION_THRESHOLD,
            status=BacktestRun.Status.COMPLETED,
            start_date=date(2018, 1, 2), end_date=date(2026, 11, 20),
            parameters={
                'top_n': 5, 'horizon_days': 7, 'up_threshold': 0.45,
                'preregistration_digest': '504688d8bfb1',
                'lightgbm_model_artifact_id': artifact.id,
            },
        )
        with self.assertRaises(CommandError):
            call_command('seed_sim_replay_runs', '--asset', 'stock', stdout=StringIO())


class PersistProgressTimezoneTests(TestCase):
    def test_persist_progress_writes_updated_at_without_a_name_error(self):
        """Regression: _persist_progress used ``timezone.now()`` without an import.

        Commit 839e5cf moved the UPDATE into a function whose module only imports
        ``timezone`` inside ``_now()``; every queued (persist_to) ETF backtest then
        died with NameError at its first chunk boundary.
        """
        from apps.etf_rotation import backtest_engine

        run = ETFRotationBacktest.objects.create(
            name='persist-progress-fixture',
            status=ETFRotationBacktest.Status.RUNNING,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 10, 23),
        )
        # Mutate in memory only: _persist_progress writes run.status back through the
        # guarded UPDATE, so the DB value proves the write ran.
        run.status = ETFRotationBacktest.Status.PAUSED

        def fake_stage(target, ctx, cursor, total_sessions):
            target.status = ETFRotationBacktest.Status.RUNNING

        with mock.patch.object(backtest_engine, '_stage_progress', side_effect=fake_stage):
            backtest_engine._persist_progress(run, None, 1, 2)
        run.refresh_from_db()
        self.assertEqual(run.status, ETFRotationBacktest.Status.RUNNING)
        self.assertIsNotNone(run.updated_at)
