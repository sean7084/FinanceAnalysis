"""The per-asset adjustment transform, pinned as a pure function.

``build_ohlcv_rows`` was lifted out of ``sync_asset_history`` so batch primitives
can reuse the same forward-adjustment math. These tests protect two things:

* the transform itself: an ex-dividend mid-window, a suspension gap, a factor
  feed that starts late, and the exact quantization/unit conventions; and
* the refactor: the rows ``sync_asset_history`` writes to the database equal, field
  for field and as exact Decimals, an inline reference implementation of the old
  inline block.
"""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pandas as pd
from django.test import SimpleTestCase, TestCase

from apps.markets.models import Asset, Market, OHLCV
from apps.markets.tasks import (
    ADJ_FACTOR_QUANT,
    PRICE_QUANT,
    VOL_HAND_TO_SHARES,
    _adj_factor_by_date,
    _carry_forward_factors,
    _parse_tushare_date,
    _resolve_adj_basis,
    _safe_decimal,
    _safe_int,
    build_ohlcv_rows,
    latest_bars_by_asset,
    sync_asset_history,
)


def bar(trade_date, close, open_=None, high=None, low=None, vol=12.0, amount=345.0):
    return {
        'trade_date': trade_date,
        'open': close if open_ is None else open_,
        'high': close if high is None else high,
        'low': close if low is None else low,
        'close': close,
        'vol': vol,
        'amount': amount,
    }


def window_dates_for(raw_df):
    return sorted({
        parsed for parsed in (_parse_tushare_date(value) for value in raw_df['trade_date'])
        if parsed is not None
    })


def run_build(asset, daily_rows, factor_rows, latest_bar=None):
    raw_df = pd.DataFrame(daily_rows)
    factor_df = pd.DataFrame(factor_rows)
    return build_ohlcv_rows(
        asset=asset,
        raw_df=raw_df,
        factor_df=factor_df,
        latest_bar=latest_bar,
        window_dates=window_dates_for(raw_df),
    )


def reference_ohlcv_rows(asset, raw_df, factor_df, latest, window_dates):
    """The pre-refactor inline block, kept literal to pin the extraction.

    Deliberately reimplements the old control flow instead of calling
    ``build_ohlcv_rows``: this is the oracle the refactored path is compared
    against.
    """
    adj_factors = _carry_forward_factors(
        window_dates,
        _adj_factor_by_date(factor_df),
        latest.adj_factor if latest is not None else None,
    )
    basis = _resolve_adj_basis(window_dates, adj_factors, latest)
    if basis is None:
        return [], None, latest.adj_factor if latest is not None else None, 0, 0
    prior_basis = latest.adj_factor if latest is not None else None

    rows = []
    dropped_incomplete_ohlc = 0
    dropped_no_factor = 0
    for _, ohlcv_row in raw_df.iterrows():
        open_value = _safe_decimal(ohlcv_row.get('open'))
        high_value = _safe_decimal(ohlcv_row.get('high'))
        low_value = _safe_decimal(ohlcv_row.get('low'))
        close_value = _safe_decimal(ohlcv_row.get('close'))
        amount_value = _safe_decimal(ohlcv_row.get('amount'), Decimal('0'))
        if None in (open_value, high_value, low_value, close_value):
            dropped_incomplete_ohlc += 1
            continue

        trade_date = _parse_tushare_date(ohlcv_row['trade_date'])
        factor = adj_factors.get(trade_date)
        if trade_date is None or factor is None:
            dropped_no_factor += 1
            continue

        scale = factor / basis
        adjusted_close = (close_value * scale).quantize(PRICE_QUANT)
        rows.append(
            OHLCV(
                asset=asset,
                date=trade_date,
                open=(open_value * scale).quantize(PRICE_QUANT),
                high=(high_value * scale).quantize(PRICE_QUANT),
                low=(low_value * scale).quantize(PRICE_QUANT),
                close=adjusted_close,
                volume=_safe_int(ohlcv_row.get('vol'), default=0) * VOL_HAND_TO_SHARES,
                adj_close=adjusted_close,
                amount=amount_value,
                raw_close=close_value,
                adj_factor=factor.quantize(ADJ_FACTOR_QUANT),
            )
        )
    return rows, basis, prior_basis, dropped_incomplete_ohlc, dropped_no_factor


class BuildOhlcvRowsTests(SimpleTestCase):
    def setUp(self):
        self.asset = Asset(
            market=Market(code='SSE', name='Shanghai Stock Exchange'),
            symbol='600001', ts_code='600001.SH', name='Synthetic Asset',
        )

    def test_ex_dividend_mid_window_scales_earlier_bars_onto_the_newest_basis(self):
        built = run_build(
            self.asset,
            [bar('20240103', 10.00, open_=9.80, high=10.20, low=9.70),
             bar('20240104', 11.00, open_=10.80, high=11.20, low=10.70)],
            [{'trade_date': '20240103', 'adj_factor': 1.0},
             {'trade_date': '20240104', 'adj_factor': 1.1}],
        )

        self.assertEqual(built.basis, Decimal('1.1'))
        self.assertIsNone(built.prior_basis)
        self.assertEqual(built.dropped_ohlc, 0)
        self.assertEqual(built.dropped_nofactor, 0)
        self.assertEqual([row.date for row in built.rows],
                         [date(2024, 1, 3), date(2024, 1, 4)])

        before, after = built.rows
        self.assertEqual(before.close, Decimal('9.0909'))
        self.assertEqual(before.open, Decimal('8.9091'))
        self.assertEqual(before.high, Decimal('9.2727'))
        self.assertEqual(before.low, Decimal('8.8182'))
        self.assertEqual(before.raw_close, Decimal('10.0'))
        self.assertEqual(before.adj_factor, Decimal('1.000000'))
        self.assertEqual(before.adj_close, before.close)

        self.assertEqual(after.close, Decimal('11.0000'))
        self.assertEqual(after.raw_close, Decimal('11.0'))
        self.assertEqual(after.adj_factor, Decimal('1.100000'))
        # Whole-row quantization contract: prices at 4dp, factors at 6dp.
        for row in built.rows:
            for field in ('open', 'high', 'low', 'close', 'adj_close'):
                self.assertEqual(getattr(row, field).as_tuple().exponent, -4, field)
            self.assertEqual(row.adj_factor.as_tuple().exponent, -6)

    def test_suspension_gap_writes_no_phantom_session(self):
        # 2024-01-04 is suspended: the provider returns no bar for it even though the
        # factor feed still lists the date. Only fetched sessions produce rows.
        built = run_build(
            self.asset,
            [bar('20240103', 10.00), bar('20240105', 10.50)],
            [{'trade_date': '20240103', 'adj_factor': 1.0},
             {'trade_date': '20240104', 'adj_factor': 1.0},
             {'trade_date': '20240105', 'adj_factor': 1.0}],
        )

        self.assertEqual([row.date for row in built.rows],
                         [date(2024, 1, 3), date(2024, 1, 5)])
        self.assertNotIn(date(2024, 1, 4), [row.date for row in built.rows])
        self.assertEqual(built.dropped_ohlc, 0)
        self.assertEqual(built.dropped_nofactor, 0)

    def test_factor_feed_late_start_drops_early_sessions_and_counts_them(self):
        built = run_build(
            self.asset,
            [bar('20240103', 10.00), bar('20240104', 10.50), bar('20240105', 11.00)],
            [{'trade_date': '20240105', 'adj_factor': 1.0}],
        )

        self.assertEqual(built.dropped_nofactor, 2)
        self.assertEqual(built.dropped_ohlc, 0)
        self.assertEqual(built.basis, Decimal('1.0'))
        self.assertEqual([row.date for row in built.rows], [date(2024, 1, 5)])

    def test_missing_factor_within_the_window_is_carried_forward_after_the_first_factor(self):
        built = run_build(
            self.asset,
            [bar('20240103', 10.00), bar('20240104', 10.50), bar('20240105', 11.00)],
            [{'trade_date': '20240103', 'adj_factor': 1.1},
             {'trade_date': '20240105', 'adj_factor': 1.1}],
        )

        self.assertEqual(built.dropped_nofactor, 0)
        self.assertEqual([row.date for row in built.rows],
                         [date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)])
        self.assertEqual(built.rows[1].adj_factor, Decimal('1.100000'))

    def test_no_factor_coverage_refuses_a_basis_and_yields_no_rows(self):
        built = run_build(
            self.asset,
            [bar('20240103', 10.00)],
            [],
        )

        self.assertIsNone(built.basis)
        self.assertIsNone(built.prior_basis)
        self.assertEqual(built.rows, [])

    def test_carry_forward_is_seeded_from_the_latest_stored_bar(self):
        # A repair window with no factor rows at all inherits the stored basis rather
        # than inventing a new one.
        latest = OHLCV(
            asset=self.asset, date=date(2024, 1, 2),
            open=Decimal('9'), high=Decimal('9'), low=Decimal('9'),
            close=Decimal('9'), adj_close=Decimal('9'), volume=100,
            amount=Decimal('1000'), raw_close=Decimal('10'), adj_factor=Decimal('1.100000'),
        )
        built = run_build(self.asset, [bar('20240103', 10.00)], [], latest_bar=latest)

        self.assertEqual(built.basis, Decimal('1.100000'))
        self.assertEqual(built.prior_basis, Decimal('1.100000'))
        self.assertEqual(built.rows[0].adj_factor, Decimal('1.100000'))
        self.assertEqual(built.rows[0].close, Decimal('10.0000'))

    def test_a_stored_newest_bar_after_the_window_sets_the_repair_basis(self):
        # A repair window reaching back to 2010 must still write on the current basis;
        # otherwise the repaired prefix and the untouched suffix land on different scales.
        latest = OHLCV(
            asset=self.asset, date=date(2024, 2, 1),
            open=Decimal('12'), high=Decimal('12'), low=Decimal('12'),
            close=Decimal('12'), adj_close=Decimal('12'), volume=100,
            amount=Decimal('1000'), raw_close=Decimal('10'), adj_factor=Decimal('1.200000'),
        )
        built = run_build(
            self.asset,
            [bar('20240103', 10.00)],
            [{'trade_date': '20240103', 'adj_factor': 1.0}],
            latest_bar=latest,
        )

        self.assertEqual(built.basis, Decimal('1.200000'))
        self.assertEqual(built.prior_basis, Decimal('1.200000'))
        self.assertEqual(built.rows[0].close, Decimal('8.3333'))
        self.assertEqual(built.rows[0].raw_close, Decimal('10.0'))
        self.assertEqual(built.rows[0].adj_factor, Decimal('1.000000'))

    def test_incomplete_ohlc_rows_are_dropped_and_counted(self):
        broken = bar('20240104', 10.0)
        broken['high'] = None
        built = run_build(
            self.asset,
            [bar('20240103', 10.00), broken],
            [{'trade_date': '20240103', 'adj_factor': 1.0},
             {'trade_date': '20240104', 'adj_factor': 1.0}],
        )

        self.assertEqual(built.dropped_ohlc, 1)
        self.assertEqual([row.date for row in built.rows], [date(2024, 1, 3)])

    def test_volume_is_hands_to_shares_and_amount_stays_in_thousands(self):
        built = run_build(
            self.asset,
            [bar('20240103', 10.00, vol=12.5, amount=345.0)],
            [{'trade_date': '20240103', 'adj_factor': 1.0}],
        )

        row = built.rows[0]
        self.assertEqual(row.volume, 12 * VOL_HAND_TO_SHARES)
        self.assertEqual(row.amount, Decimal('345.0'))

    def test_matches_the_reference_implementation_field_for_field(self):
        daily_rows = [
            bar('20240103', 10.00, open_=9.80, high=10.20, low=9.70, vol=120.0, amount=1200.0),
            bar('20240104', 10.10, open_=10.05, high=10.30, low=10.00, vol=150.0, amount=1505.0),
            bar('20240108', 10.80, open_=10.60, high=11.00, low=10.50, vol=200.0, amount=2150.0),
        ]
        factor_rows = [
            {'trade_date': '20240103', 'adj_factor': 1.0},
            {'trade_date': '20240104', 'adj_factor': 1.0},
            {'trade_date': '20240108', 'adj_factor': 1.1},
        ]
        raw_df = pd.DataFrame(daily_rows)
        factor_df = pd.DataFrame(factor_rows)
        expected_rows, expected_basis, expected_prior, _, _ = reference_ohlcv_rows(
            self.asset, raw_df, factor_df, None, window_dates_for(raw_df),
        )

        built = run_build(self.asset, daily_rows, factor_rows)

        self.assertEqual(built.basis, expected_basis)
        self.assertEqual(built.prior_basis, expected_prior)
        self.assertEqual(len(built.rows), len(expected_rows))
        for produced, expected in zip(built.rows, expected_rows):
            for field in ('date', 'open', 'high', 'low', 'close', 'adj_close',
                          'volume', 'amount', 'raw_close', 'adj_factor'):
                self.assertEqual(getattr(produced, field), getattr(expected, field), field)


class SyncAssetHistoryReferenceEquivalenceTests(TestCase):
    def setUp(self):
        self.market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.asset = Asset.objects.create(
            market=self.market, symbol='600001', ts_code='600001.SH', name='Active Asset',
        )

    def _stub_provider(self, daily_rows, factor_rows):
        class StubPro:
            def __init__(self):
                self.daily_calls = []
                self.adj_factor_calls = []

            def daily(self, **call_kwargs):
                self.daily_calls.append(call_kwargs)
                return pd.DataFrame(daily_rows)

            def adj_factor(self, **call_kwargs):
                self.adj_factor_calls.append(call_kwargs)
                return pd.DataFrame(factor_rows)

        return StubPro()

    def sync(self, daily_rows, factor_rows, **kwargs):
        stub = self._stub_provider(daily_rows, factor_rows)
        with patch('apps.markets.tasks.ts.pro_api', return_value=stub), \
                patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'):
            result = sync_asset_history('600001', 'Active Asset', 'SSE', False, **kwargs)
        return result, stub

    def assert_rows_equal(self, stored_rows, expected_rows):
        self.assertEqual(len(stored_rows), len(expected_rows))
        for stored_row, expected_row in zip(stored_rows, expected_rows):
            for field in ('date', 'open', 'high', 'low', 'close', 'adj_close',
                          'volume', 'amount', 'raw_close', 'adj_factor'):
                self.assertEqual(
                    getattr(stored_row, field), getattr(expected_row, field),
                    f'{field} differs on {expected_row.date}',
                )

    def test_db_rows_equal_the_pre_refactor_reference_block(self):
        daily_rows = [
            bar('20240103', 10.00, open_=9.80, high=10.20, low=9.70, vol=120.0, amount=1200.0),
            bar('20240104', 10.10, open_=10.05, high=10.30, low=10.00, vol=150.0, amount=1505.0),
            # 2024-01-05 is a suspension gap: no provider bar for that session.
            bar('20240108', 10.80, open_=10.60, high=11.00, low=10.50, vol=200.0, amount=2150.0),
            bar('20240109', 10.70, open_=10.75, high=10.90, low=10.60, vol=180.0, amount=1920.0),
        ]
        factor_rows = [
            {'trade_date': '20240103', 'adj_factor': 1.0},
            {'trade_date': '20240104', 'adj_factor': 1.0},
            {'trade_date': '20240108', 'adj_factor': 1.1},
            {'trade_date': '20240109', 'adj_factor': 1.1},
        ]
        result, _ = self.sync(
            daily_rows, factor_rows,
            repair_start_date='2024-01-02', repair_end_date='2024-01-10',
        )
        self.assertEqual(result['status'], 'ok')

        raw_df = pd.DataFrame(daily_rows)
        expected_rows, expected_basis, expected_prior, expected_ohlc_drops, expected_factor_drops = (
            reference_ohlcv_rows(
                self.asset, raw_df, pd.DataFrame(factor_rows), None, window_dates_for(raw_df),
            )
        )
        self.assertEqual(expected_basis, Decimal('1.1'))
        self.assertIsNone(expected_prior)

        stored_rows = list(OHLCV.objects.filter(asset=self.asset).order_by('date'))
        self.assert_rows_equal(stored_rows, expected_rows)
        self.assertEqual(result['written'], len(expected_rows))
        self.assertEqual(result['dropped_ohlc'], expected_ohlc_drops)
        self.assertEqual(result['dropped_nofactor'], expected_factor_drops)

    def test_late_factor_start_matches_reference_and_reports_the_same_drops(self):
        daily_rows = [
            bar('20240103', 10.00),
            bar('20240104', 10.50),
            bar('20240105', 11.00),
        ]
        factor_rows = [{'trade_date': '20240105', 'adj_factor': 1.0}]
        result, _ = self.sync(
            daily_rows, factor_rows,
            repair_start_date='2024-01-02', repair_end_date='2024-01-06',
        )
        self.assertEqual(result['status'], 'ok')

        raw_df = pd.DataFrame(daily_rows)
        expected_rows, _, _, expected_ohlc_drops, expected_factor_drops = reference_ohlcv_rows(
            self.asset, raw_df, pd.DataFrame(factor_rows), None, window_dates_for(raw_df),
        )
        stored_rows = list(OHLCV.objects.filter(asset=self.asset).order_by('date'))
        self.assert_rows_equal(stored_rows, expected_rows)
        self.assertEqual(result['dropped_ohlc'], expected_ohlc_drops)
        self.assertEqual(result['dropped_nofactor'], expected_factor_drops)
        self.assertEqual(result['dropped_nofactor'], 2)

    def test_append_with_stored_history_matches_reference_and_rebases_prefix(self):
        for on_date, close in [('2024-01-02', '10.00'), ('2024-01-03', '10.50')]:
            OHLCV.objects.create(
                asset=self.asset, date=on_date,
                open=Decimal(close), high=Decimal(close), low=Decimal(close),
                close=Decimal(close), adj_close=Decimal(close),
                volume=1000, amount=Decimal('1000'),
                raw_close=Decimal(close), adj_factor=Decimal('1.000000'),
            )
        latest = OHLCV.objects.filter(asset=self.asset).order_by('-date').first()

        daily_rows = [bar('20240104', 11.00, open_=10.90, high=11.10, low=10.80)]
        factor_rows = [{'trade_date': '20240104', 'adj_factor': 1.1}]
        result, stub = self.sync(daily_rows, factor_rows)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(stub.daily_calls[0]['start_date'], '20240104')

        raw_df = pd.DataFrame(daily_rows)
        expected_rows, expected_basis, expected_prior, _, _ = reference_ohlcv_rows(
            self.asset, raw_df, pd.DataFrame(factor_rows), latest, window_dates_for(raw_df),
        )
        self.assertEqual(expected_basis, Decimal('1.1'))
        self.assertEqual(expected_prior, Decimal('1.000000'))

        written = list(OHLCV.objects.filter(asset=self.asset, date__gte='2024-01-04').order_by('date'))
        self.assert_rows_equal(written, expected_rows)
        self.assertEqual(result['rebased'], 2)
        self.assertEqual(result['stale_legacy'], 0)
        self.assertEqual(OHLCV.objects.get(asset=self.asset, date='2024-01-02').close,
                         Decimal('9.0909'))
        self.assertEqual(OHLCV.objects.get(asset=self.asset, date='2024-01-03').close,
                         Decimal('9.5455'))
        # The traded price and factor describe the session and never move on a rebase.
        self.assertEqual(OHLCV.objects.get(asset=self.asset, date='2024-01-02').raw_close,
                         Decimal('10.0000'))
        self.assertEqual(OHLCV.objects.get(asset=self.asset, date='2024-01-02').adj_factor,
                         Decimal('1.000000'))

    def test_legacy_raw_close_null_blocks_the_rebase_entirely(self):
        for on_date, close in [('2024-01-02', '10.00'), ('2024-01-03', '10.50')]:
            OHLCV.objects.create(
                asset=self.asset, date=on_date,
                open=Decimal(close), high=Decimal(close), low=Decimal(close),
                close=Decimal(close), adj_close=Decimal(close),
                volume=1000, amount=Decimal('1000'),
                raw_close=Decimal(close), adj_factor=Decimal('1.000000'),
            )
        OHLCV.objects.filter(asset=self.asset, date='2024-01-02').update(raw_close=None)
        latest = OHLCV.objects.filter(asset=self.asset).order_by('-date').first()

        daily_rows = [bar('20240104', 11.00)]
        factor_rows = [{'trade_date': '20240104', 'adj_factor': 1.1}]
        result, _ = self.sync(daily_rows, factor_rows)

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['stale_legacy'], 1)
        self.assertEqual(result['rebased'], 0)
        # Untouched, not half-migrated: a partial re-base would add a second seam.
        self.assertEqual(OHLCV.objects.get(asset=self.asset, date='2024-01-02').close,
                         Decimal('10.0000'))
        self.assertEqual(OHLCV.objects.get(asset=self.asset, date='2024-01-03').close,
                         Decimal('10.5000'))
        # The new row is still written on the reference basis.
        raw_df = pd.DataFrame(daily_rows)
        expected_rows, _, _, _, _ = reference_ohlcv_rows(
            self.asset, raw_df, pd.DataFrame(factor_rows), latest, window_dates_for(raw_df),
        )
        written = list(OHLCV.objects.filter(asset=self.asset, date__gte='2024-01-04').order_by('date'))
        self.assert_rows_equal(written, expected_rows)

    def test_delisted_asset_window_ends_on_its_delist_date(self):
        daily_rows = [
            bar('20240103', 10.00),
            bar('20240104', 10.20),
        ]
        factor_rows = [
            {'trade_date': '20240103', 'adj_factor': 1.0},
            {'trade_date': '20240104', 'adj_factor': 1.0},
        ]
        result, stub = self.sync(
            daily_rows, factor_rows,
            list_date='2024-01-01', listing_status='D', delist_date='2024-01-04',
            repair_start_date='2024-01-02', repair_end_date='2024-01-10',
        )

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(stub.daily_calls[0]['end_date'], '20240104')
        self.assertEqual(stub.adj_factor_calls[0]['end_date'], '20240104')
        self.assertEqual(
            list(OHLCV.objects.filter(asset=self.asset).order_by('date')
                 .values_list('date', flat=True)),
            [date(2024, 1, 3), date(2024, 1, 4)],
        )
        self.assertEqual(
            Asset.objects.get(ts_code='600001.SH').listing_status, Asset.ListingStatus.DELISTED,
        )

    def test_delisted_asset_with_no_remaining_window_is_skipped_without_a_provider_call(self):
        result, stub = self.sync(
            [bar('20240103', 10.00)],
            [{'trade_date': '20240103', 'adj_factor': 1.0}],
            list_date='2024-01-01', listing_status='D', delist_date='2024-01-04',
            repair_start_date='2024-01-10', repair_end_date='2024-01-12',
        )

        self.assertEqual(result['status'], 'skipped')
        self.assertIn('no sync window', result['reason'])
        self.assertEqual(stub.daily_calls, [])
        self.assertEqual(OHLCV.objects.filter(asset=self.asset).count(), 0)


class LatestBarsByAssetTests(TestCase):
    def setUp(self):
        self.market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.assets = [
            Asset.objects.create(market=self.market, symbol=f'60000{index}',
                                 ts_code=f'60000{index}.SH', name=f'Asset {index}')
            for index in range(1, 4)
        ]

    def _bar(self, asset, on_date, close):
        return OHLCV.objects.create(
            asset=asset, date=on_date,
            open=Decimal(close), high=Decimal(close), low=Decimal(close),
            close=Decimal(close), adj_close=Decimal(close),
            volume=100, amount=Decimal('1000'),
        )

    def test_returns_the_newest_bar_per_asset_in_one_query(self):
        first = self.assets[0]
        second = self.assets[1]
        no_rows = self.assets[2]
        self._bar(first, date(2024, 1, 2), '10')
        latest_first = self._bar(first, date(2024, 1, 3), '11')
        self._bar(second, date(2024, 1, 2), '20')

        with self.assertNumQueries(1):
            bars = latest_bars_by_asset([first.id, second.id, no_rows.id])

        self.assertEqual(set(bars), {first.id, second.id})
        self.assertEqual(bars[first.id].pk, latest_first.pk)
        # Matches the per-asset loop it replaces, for every asset.
        for asset in (first, second):
            expected = OHLCV.objects.filter(asset=asset).order_by('-date').first()
            self.assertEqual(bars[asset.id].pk, expected.pk)

    def test_before_date_is_exclusive(self):
        first = self.assets[0]
        self._bar(first, date(2024, 1, 2), '10')
        self._bar(first, date(2024, 1, 3), '11')

        bars = latest_bars_by_asset([first.id], before_date=date(2024, 1, 3))
        self.assertEqual(bars[first.id].date, date(2024, 1, 2))

        bars_none = latest_bars_by_asset([first.id], before_date=date(2024, 1, 2))
        self.assertEqual(bars_none, {})

    def test_empty_input_issues_no_query(self):
        with self.assertNumQueries(0):
            self.assertEqual(latest_bars_by_asset([]), {})
        with self.assertNumQueries(0):
            self.assertEqual(latest_bars_by_asset(None), {})

    def test_ignores_assets_outside_the_requested_cross_section(self):
        first, second = self.assets[0], self.assets[1]
        self._bar(first, date(2024, 1, 2), '10')
        self._bar(second, date(2024, 1, 2), '20')

        bars = latest_bars_by_asset([first.id])
        self.assertEqual(set(bars), {first.id})
