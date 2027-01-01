"""Tests for the by-date full-market sync primitives, task and backfill command.

The correctness gates worth reading first:

* ``FetchCrossSectionsTests``: a frame at the page cap is treated as truncated --
  loud for the four feeds that cannot be split, exchange-split for margin_detail
  -- and BSE / B-share rows never survive the fetch.
* ``BackfillFullMarketHistoryCommandTests.test_descending_backfill_matches_per_asset_full_window``:
  descending by-date writes reproduce ``sync_asset_history(force_floor_backfill=True)``
  row for row and as exact Decimals across multiple ex-dividend steps.
"""

import json
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from apps.factors import capital_flow_io
from apps.factors.models import (
    AssetMarginDetailSnapshot,
    AssetMoneyFlowSnapshot,
    CapitalFlowSnapshot,
)
from apps.markets.full_market_sync import (
    ALL_FAMILIES,
    DAILY_BASIC_FIELDS,
    FullMarketPageCapError,
    backfill_dates,
    fetch_cross_sections,
    filter_supported_rows,
    is_open_session,
    is_supported_ts_code,
    normalize_families,
    open_session_dates,
    sync_full_market_date,
    write_daily_basic_cross_section,
    write_margin_cross_section,
    write_moneyflow_cross_section,
    write_ohlcv_cross_section,
)
from apps.markets.models import (
    Asset,
    AssetDailyBasic,
    ExchangeTradingCalendar,
    Market,
    OHLCV,
)
from apps.markets.tasks import sync_asset_history, sync_full_market_by_date


def seed_calendar(dates, exchanges=('SSE', 'SZSE'), is_open=True):
    rows = [
        ExchangeTradingCalendar(exchange_code=exchange, trade_date=day, is_open=is_open)
        for day in dates
        for exchange in exchanges
    ]
    ExchangeTradingCalendar.objects.bulk_create(rows)


class StubProvider:
    """By-date TuShare stub. Each method returns a frame, raises, or calls a handler."""

    def __init__(self, **responses):
        self.responses = responses
        self.calls = []

    def _respond(self, name, **kwargs):
        self.calls.append((name, kwargs))
        response = self.responses.get(name, pd.DataFrame())
        if isinstance(response, Exception):
            raise response
        if callable(response):
            return response(**kwargs)
        if isinstance(response, pd.DataFrame):
            return response.copy()
        return response

    def daily(self, **kwargs):
        return self._respond('daily', **kwargs)

    def adj_factor(self, **kwargs):
        return self._respond('adj_factor', **kwargs)

    def daily_basic(self, **kwargs):
        return self._respond('daily_basic', **kwargs)

    def moneyflow(self, **kwargs):
        return self._respond('moneyflow', **kwargs)

    def margin_detail(self, **kwargs):
        return self._respond('margin_detail', **kwargs)


def token(trade_date):
    return trade_date.strftime('%Y%m%d')


def date_from_token(token_text):
    return date.fromisoformat(f'{token_text[:4]}-{token_text[4:6]}-{token_text[6:]}')


def daily_row(ts_code, trade_date, close, open_=None, high=None, low=None, vol=12.0, amount=345.0):
    return {
        'ts_code': ts_code,
        'trade_date': token(trade_date),
        'open': float(close if open_ is None else open_),
        'high': float(close if high is None else high),
        'low': float(close if low is None else low),
        'close': float(close),
        'vol': vol,
        'amount': amount,
    }


def adj_row(ts_code, trade_date, factor):
    return {'ts_code': ts_code, 'trade_date': token(trade_date), 'adj_factor': factor}


def moneyflow_row(ts_code, trade_date, **overrides):
    record = {
        'ts_code': ts_code,
        'trade_date': token(trade_date),
        'buy_sm_amount': 1.0, 'sell_sm_amount': 1.0,
        'buy_md_amount': 2.0, 'sell_md_amount': 2.0,
        'buy_lg_amount': 10.0, 'sell_lg_amount': 4.0,
        'buy_elg_amount': 1.0, 'sell_elg_amount': 0.0,
        'net_mf_amount': 6.0,
    }
    record.update(overrides)
    return record


def margin_row(ts_code, trade_date, **overrides):
    record = {
        'ts_code': ts_code,
        'trade_date': token(trade_date),
        'rzye': 100.0, 'rqye': 0.0, 'rzmre': 1.0, 'rzche': 1.0,
        'rqyl': 0.0, 'rqchl': 0.0, 'rqmcl': 0.0, 'rzrqye': 100.0,
    }
    record.update(overrides)
    return record


def full_provider(ts_code='600001.SH', trade_date=date(2024, 1, 3)):
    return StubProvider(
        daily=pd.DataFrame([daily_row(ts_code, trade_date, 10.2, high=10.5, low=9.8, vol=100.0, amount=500.0)]),
        adj_factor=pd.DataFrame([adj_row(ts_code, trade_date, 1.0)]),
        daily_basic=pd.DataFrame([{
            'ts_code': ts_code, 'trade_date': token(trade_date), 'close': 10.2,
            'turnover_rate': 0.5, 'turnover_rate_f': 0.7, 'volume_ratio': 1.1,
            'pe': 8.5, 'pe_ttm': 8.1, 'pb': 1.1, 'ps': 2.0, 'ps_ttm': 1.9,
            'dv_ratio': 3.0, 'dv_ttm': 2.8,
            'total_share': 100.0, 'float_share': 60.0, 'free_share': 55.0,
            'total_mv': 1020.0, 'circ_mv': 612.0,
        }]),
        moneyflow=pd.DataFrame([moneyflow_row(ts_code, trade_date)]),
        margin_detail=pd.DataFrame([margin_row(ts_code, trade_date)]),
    )


@override_settings(FULL_MARKET_REQUEST_SLEEP_SECONDS=0, FULL_MARKET_RETRY_SLEEP_SECONDS=0)
class FetchCrossSectionsTests(SimpleTestCase):
    def test_family_selection_is_validated_and_canonical(self):
        self.assertEqual(normalize_families('moneyflow,daily'), ('daily', 'moneyflow'))
        self.assertEqual(normalize_families(ALL_FAMILIES), ALL_FAMILIES)
        with self.assertRaises(ValueError):
            normalize_families('daily,bogus')
        with self.assertRaises(ValueError):
            normalize_families(' , ')

    def test_non_split_family_at_page_cap_raises_with_chunk_instruction(self):
        trade_date = date(2024, 1, 3)
        rows = pd.DataFrame([
            {'ts_code': f'{600000 + index:06d}.SH', 'trade_date': token(trade_date), 'close': 10.0}
            for index in range(6000)
        ])
        for family in ('daily', 'adj_factor', 'daily_basic', 'moneyflow'):
            with self.subTest(family=family):
                provider = StubProvider(**{family: rows})
                with self.assertRaises(FullMarketPageCapError) as raised:
                    fetch_cross_sections(provider, trade_date, (family,))
                message = str(raised.exception)
                self.assertIn('6000-row', message)
                self.assertIn('chunk by ts_code', message)

    def test_frame_below_cap_is_returned(self):
        trade_date = date(2024, 1, 3)
        provider = StubProvider(daily=pd.DataFrame([daily_row('600001.SH', trade_date, 10.0)]))
        fetched = fetch_cross_sections(provider, trade_date, ('daily',))
        self.assertEqual(list(fetched), ['daily'])
        self.assertEqual(len(fetched['daily']), 1)
        self.assertEqual(provider.calls, [('daily', {'trade_date': '20240103'})])

    def test_margin_at_cap_splits_by_exchange_id(self):
        trade_date = date(2024, 1, 3)
        sse_rows = pd.DataFrame([
            {'ts_code': f'{600000 + index:06d}.SH', 'trade_date': token(trade_date), 'rzrqye': 1.0}
            for index in range(2500)
        ])
        szse_rows = pd.DataFrame([
            {'ts_code': f'{index:06d}.SZ', 'trade_date': token(trade_date), 'rzrqye': 2.0}
            for index in range(2600)
        ])
        full = pd.concat([sse_rows, szse_rows], ignore_index=True)
        self.assertEqual(len(full), 5100)

        class MarginProvider(StubProvider):
            def margin_detail(self, **kwargs):
                self.calls.append(('margin_detail', kwargs))
                if kwargs.get('exchange_id') == 'SSE':
                    return sse_rows.copy()
                if kwargs.get('exchange_id') == 'SZSE':
                    return szse_rows.copy()
                # Calls without exchange_id see the whole market truncated at the cap.
                return pd.concat([full, full], ignore_index=True).iloc[:6000].copy()

        provider = MarginProvider()
        with override_settings(FULL_MARKET_PAGE_CAP=6000):
            fetched = fetch_cross_sections(provider, trade_date, ('margin',))
        self.assertEqual(len(fetched['margin']), 5100)
        self.assertEqual(
            [call[1].get('exchange_id') for call in provider.calls],
            [None, 'SSE', 'SZSE'],
        )
        self.assertTrue(fetched['margin']['ts_code'].str.endswith('.SH').any())
        self.assertTrue(fetched['margin']['ts_code'].str.endswith('.SZ').any())

    def test_margin_split_half_still_at_cap_raises(self):
        trade_date = date(2024, 1, 3)
        cap_rows = pd.DataFrame([
            {'ts_code': f'{600000 + index:06d}.SH', 'trade_date': token(trade_date), 'rzrqye': 1.0}
            for index in range(6000)
        ])

        class MarginProvider(StubProvider):
            def margin_detail(self, **kwargs):
                self.calls.append(('margin_detail', kwargs))
                return cap_rows.copy()

        with self.assertRaises(FullMarketPageCapError) as raised:
            fetch_cross_sections(MarginProvider(), trade_date, ('margin',))
        self.assertIn('exchange_id=SSE', str(raised.exception))

    def test_bse_and_b_share_rows_are_dropped(self):
        trade_date = date(2024, 1, 3)
        frame = pd.DataFrame([
            daily_row('600001.SH', trade_date, 10.0),
            daily_row('000001.SZ', trade_date, 11.0),
            daily_row('430047.BJ', trade_date, 12.0),
            daily_row('900901.SH', trade_date, 13.0),
            daily_row('200002.SZ', trade_date, 14.0),
            daily_row('920001.BJ', trade_date, 15.0),
        ])
        fetched = fetch_cross_sections(StubProvider(daily=frame), trade_date, ('daily',))
        self.assertEqual(
            sorted(fetched['daily']['ts_code']),
            ['000001.SZ', '600001.SH'],
        )
        self.assertTrue(is_supported_ts_code('600001.SH'))
        self.assertFalse(is_supported_ts_code('430047.BJ'))
        self.assertFalse(is_supported_ts_code('900901.SH'))
        self.assertFalse(is_supported_ts_code('200002.SZ'))
        self.assertEqual(filter_supported_rows(None).empty, True)

    def test_retry_waits_the_full_market_retry_window_then_paces(self):
        trade_date = date(2024, 1, 3)
        attempts = {'count': 0}

        def daily(**kwargs):
            attempts['count'] += 1
            if attempts['count'] == 1:
                raise RuntimeError('抱歉，您每分钟最多访问该接口100次')
            return pd.DataFrame([daily_row('600001.SH', trade_date, 10.0)])

        provider = StubProvider(daily=daily)
        with override_settings(
            FULL_MARKET_REQUEST_SLEEP_SECONDS=0.35,
            FULL_MARKET_RETRY_SLEEP_SECONDS=65.0,
            FULL_MARKET_MAX_RETRIES=5,
        ), patch('apps.core.tushare_client.time.sleep') as sleep:
            frames = fetch_cross_sections(provider, trade_date, ('daily',))
        self.assertEqual(len(frames['daily']), 1)
        self.assertEqual(attempts['count'], 2)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [65.0, 0.35])

    def test_retry_gives_up_after_full_market_max_retries(self):
        trade_date = date(2024, 1, 3)

        def daily(**kwargs):
            raise RuntimeError('频率超限')

        with override_settings(
            FULL_MARKET_REQUEST_SLEEP_SECONDS=0,
            FULL_MARKET_RETRY_SLEEP_SECONDS=65.0,
            FULL_MARKET_MAX_RETRIES=2,
        ), patch('apps.core.tushare_client.time.sleep') as sleep:
            with self.assertRaises(RuntimeError):
                fetch_cross_sections(StubProvider(daily=daily), trade_date, ('daily',))
        self.assertEqual(sleep.call_count, 1)
        self.assertEqual(sleep.call_args.args[0], 65.0)


class MarketFixtureMixin:
    def setUp(self):
        super().setUp()
        self.market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.szse = Market.objects.create(code='SZSE', name='Shenzhen Stock Exchange')


class WriteOhlcvCrossSectionTests(MarketFixtureMixin, TestCase):
    def test_writes_rows_and_is_idempotent(self):
        trade_date = date(2024, 1, 3)
        daily = pd.DataFrame([daily_row('600001.SH', trade_date, 10.0, open_=9.8, high=10.2, low=9.7, vol=12.5, amount=345.0)])
        adj = pd.DataFrame([adj_row('600001.SH', trade_date, 1.0)])

        first = write_ohlcv_cross_section(trade_date, daily, adj)
        self.assertEqual(first['written'], 1)
        self.assertEqual(first['assets'], 1)
        self.assertEqual(first['rebased'], 0)
        row = OHLCV.objects.get(asset__ts_code='600001.SH', date=trade_date)
        self.assertEqual(row.close, Decimal('10.0000'))
        self.assertEqual(row.raw_close, Decimal('10.0'))
        self.assertEqual(row.adj_factor, Decimal('1.000000'))
        self.assertEqual(row.volume, 1200)
        self.assertEqual(row.amount, Decimal('345.0'))
        self.assertEqual(row.open, Decimal('9.8000'))
        self.assertEqual(row.high, Decimal('10.2000'))
        self.assertEqual(row.low, Decimal('9.7000'))

        second = write_ohlcv_cross_section(trade_date, daily, adj)
        self.assertEqual(second['written'], 1)
        self.assertEqual(OHLCV.objects.filter(date=trade_date).count(), 1)
        refreshed = OHLCV.objects.get(asset__ts_code='600001.SH', date=trade_date)
        self.assertEqual(refreshed.close, row.close)
        self.assertEqual(refreshed.adj_factor, row.adj_factor)

    def test_unknown_bse_and_b_share_codes_are_skipped_without_asset_creation(self):
        trade_date = date(2024, 1, 3)
        daily = pd.DataFrame([
            daily_row('600001.SH', trade_date, 10.0),
            daily_row('430047.BJ', trade_date, 10.0),
            daily_row('900901.SH', trade_date, 10.0),
            daily_row('200002.SZ', trade_date, 10.0),
        ])
        adj = pd.DataFrame([
            adj_row('600001.SH', trade_date, 1.0),
            adj_row('430047.BJ', trade_date, 1.0),
            adj_row('900901.SH', trade_date, 1.0),
            adj_row('200002.SZ', trade_date, 1.0),
        ])
        summary = write_ohlcv_cross_section(trade_date, daily, adj)
        self.assertEqual(summary['written'], 1)
        self.assertEqual(
            set(Asset.objects.exclude(ts_code='000000.SZ').values_list('ts_code', flat=True)),
            {'600001.SH'},
        )

    def test_ex_dividend_on_a_new_session_rebases_the_prior_prefix(self):
        prior_date = date(2024, 1, 2)
        trade_date = date(2024, 1, 3)
        asset = Asset.objects.create(
            market=self.market, symbol='600001', ts_code='600001.SH', name='Active Asset',
        )
        OHLCV.objects.create(
            asset=asset, date=prior_date,
            open=Decimal('10'), high=Decimal('10'), low=Decimal('10'),
            close=Decimal('10'), adj_close=Decimal('10'),
            volume=1000, amount=Decimal('1000'),
            raw_close=Decimal('10'), adj_factor=Decimal('1.000000'),
        )
        daily = pd.DataFrame([daily_row('600001.SH', trade_date, 11.0)])
        adj = pd.DataFrame([adj_row('600001.SH', trade_date, 1.1)])

        summary = write_ohlcv_cross_section(trade_date, daily, adj)

        self.assertEqual(summary['rebased'], 1)
        self.assertEqual(summary['written'], 1)
        older = OHLCV.objects.get(asset=asset, date=prior_date)
        newer = OHLCV.objects.get(asset=asset, date=trade_date)
        self.assertEqual(older.close, Decimal('9.0909'))
        self.assertEqual(older.raw_close, Decimal('10.0000'))
        self.assertEqual(older.adj_factor, Decimal('1.000000'))
        self.assertEqual(newer.close, Decimal('11.0000'))
        self.assertEqual(newer.adj_factor, Decimal('1.100000'))

    def test_descending_writes_pin_the_basis_with_zero_rebases(self):
        dates = [date(2024, 1, 5), date(2024, 1, 4), date(2024, 1, 3), date(2024, 1, 2)]
        closes = {dates[0]: 11.0, dates[1]: 10.5, dates[2]: 10.2, dates[3]: 10.0}
        factors = {dates[0]: 1.4, dates[1]: 1.2, dates[2]: 1.2, dates[3]: 1.0}

        for trade_date in dates:  # newest first
            summary = write_ohlcv_cross_section(
                trade_date,
                pd.DataFrame([daily_row('600001.SH', trade_date, closes[trade_date])]),
                pd.DataFrame([adj_row('600001.SH', trade_date, factors[trade_date])]),
            )
            self.assertEqual(summary['rebased'], 0, trade_date)
            self.assertEqual(summary['stale_legacy'], 0, trade_date)

        rows = list(OHLCV.objects.filter(asset__ts_code='600001.SH').order_by('date'))
        self.assertEqual([row.date for row in rows], sorted(dates))
        basis = Decimal('1.4')
        for row in rows:
            expected_scale = Decimal(str(factors[row.date])) / basis
            self.assertEqual(
                row.close,
                (row.raw_close * expected_scale).quantize(Decimal('0.0001')),
            )

    def test_asset_without_any_factor_is_skipped(self):
        trade_date = date(2024, 1, 3)
        daily = pd.DataFrame([daily_row('600001.SH', trade_date, 10.0)])
        summary = write_ohlcv_cross_section(trade_date, daily, pd.DataFrame())
        self.assertEqual(summary['skipped_no_basis'], 1)
        self.assertEqual(summary['written'], 0)
        self.assertEqual(OHLCV.objects.count(), 0)

    def test_incomplete_ohlc_rows_are_dropped_and_counted(self):
        trade_date = date(2024, 1, 3)
        broken = daily_row('600001.SH', trade_date, 10.0)
        broken['high'] = None
        summary = write_ohlcv_cross_section(
            trade_date,
            pd.DataFrame([broken]),
            pd.DataFrame([adj_row('600001.SH', trade_date, 1.0)]),
        )
        self.assertEqual(summary['dropped_no_ohlc'], 1)
        self.assertEqual(summary['written'], 0)

    def test_rows_for_other_trade_dates_are_ignored(self):
        trade_date = date(2024, 1, 3)
        other_date = date(2024, 1, 4)
        summary = write_ohlcv_cross_section(
            trade_date,
            pd.DataFrame([daily_row('600001.SH', other_date, 10.0)]),
            pd.DataFrame([adj_row('600001.SH', other_date, 1.0)]),
        )
        self.assertEqual(summary['written'], 0)
        self.assertEqual(OHLCV.objects.count(), 0)


class WriteDailyBasicCrossSectionTests(MarketFixtureMixin, TestCase):
    def test_maps_every_daily_basic_field_and_upserts(self):
        trade_date = date(2024, 1, 3)
        asset = Asset.objects.create(
            market=self.market, symbol='600001', ts_code='600001.SH', name='Active Asset',
        )
        values = {
            'close': 10.2, 'turnover_rate': 0.5, 'turnover_rate_f': 0.7, 'volume_ratio': 1.1,
            'pe': 8.5, 'pe_ttm': 8.1, 'pb': 1.1, 'ps': 2.0, 'ps_ttm': 1.9,
            'dv_ratio': 3.0, 'dv_ttm': 2.8, 'total_share': 100.0, 'float_share': 60.0,
            'free_share': 55.0, 'total_mv': 1020.0, 'circ_mv': 612.0,
        }
        record = {'ts_code': '600001.SH', 'trade_date': token(trade_date), **values}
        summary = write_daily_basic_cross_section(trade_date, pd.DataFrame([record]))
        self.assertEqual(summary['written'], 1)
        self.assertEqual(summary['assets'], 1)

        row = AssetDailyBasic.objects.get(asset=asset, date=trade_date)
        self.assertEqual(tuple(DAILY_BASIC_FIELDS)[0], 'close')
        for field in DAILY_BASIC_FIELDS:
            self.assertEqual(getattr(row, field), Decimal(str(values[field])), field)
        self.assertEqual(row.metadata['source'], 'tushare_daily_basic')
        self.assertEqual(row.metadata['trade_date'], '2024-01-03')

        updated = dict(record)
        updated['pe'] = 9.9
        summary = write_daily_basic_cross_section(trade_date, pd.DataFrame([updated]))
        self.assertEqual(summary['written'], 1)
        self.assertEqual(AssetDailyBasic.objects.filter(asset=asset).count(), 1)
        self.assertEqual(AssetDailyBasic.objects.get(asset=asset).pe, Decimal('9.9'))

    def test_unsupported_codes_are_skipped_and_missing_fields_become_null(self):
        trade_date = date(2024, 1, 3)
        frame = pd.DataFrame([
            {'ts_code': '600001.SH', 'trade_date': token(trade_date),
             'pe': 8.5, 'pb': float('inf'), 'ps': float('nan')},
            {'ts_code': '430047.BJ', 'trade_date': token(trade_date), 'pe': 8.5},
        ])
        summary = write_daily_basic_cross_section(trade_date, frame)
        self.assertEqual(summary['written'], 1)
        self.assertEqual(summary['skipped_unsupported'], 1)
        self.assertFalse(Asset.objects.filter(ts_code='430047.BJ').exists())
        row = AssetDailyBasic.objects.get(asset__ts_code='600001.SH')
        self.assertEqual(row.pe, Decimal('8.5'))
        self.assertIsNone(row.pb)
        self.assertIsNone(row.ps)
        self.assertIsNone(row.circ_mv)

    def test_empty_frame_writes_nothing(self):
        summary = write_daily_basic_cross_section(date(2024, 1, 3), pd.DataFrame())
        self.assertEqual(summary['written'], 0)


class MoneyflowMarginWriterTests(MarketFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.asset = Asset.objects.create(
            market=self.market, symbol='600001', ts_code='600001.SH', name='Active Asset',
        )
        self.trade_date = date(2024, 1, 3)

    def test_moneyflow_writer_delegates_to_capital_flow_io_and_upserts(self):
        frame = pd.DataFrame([moneyflow_row('600001.SH', self.trade_date)])
        with patch(
            'apps.factors.capital_flow_io.bulk_upsert_moneyflow_rows',
            wraps=capital_flow_io.bulk_upsert_moneyflow_rows,
        ) as delegated:
            summary = write_moneyflow_cross_section(self.trade_date, frame)
        self.assertEqual(delegated.call_count, 1)
        self.assertEqual(summary['written'], 1)
        self.assertEqual(summary['assets'], 1)
        row = AssetMoneyFlowSnapshot.objects.get(asset=self.asset, date=self.trade_date)
        self.assertEqual(row.buy_lg_amount, Decimal('10.0'))
        self.assertEqual(row.net_mf_amount, Decimal('6.0'))
        self.assertEqual(row.metadata['source'], 'tushare_moneyflow')

        updated = pd.DataFrame([moneyflow_row('600001.SH', self.trade_date, buy_lg_amount=12.5)])
        write_moneyflow_cross_section(self.trade_date, updated)
        self.assertEqual(AssetMoneyFlowSnapshot.objects.filter(asset=self.asset).count(), 1)
        self.assertEqual(AssetMoneyFlowSnapshot.objects.get(asset=self.asset).buy_lg_amount, Decimal('12.5'))

    def test_margin_writer_delegates_to_capital_flow_io_and_upserts(self):
        frame = pd.DataFrame([margin_row('600001.SH', self.trade_date)])
        with patch(
            'apps.factors.capital_flow_io.bulk_upsert_margin_rows',
            wraps=capital_flow_io.bulk_upsert_margin_rows,
        ) as delegated:
            summary = write_margin_cross_section(self.trade_date, frame)
        self.assertEqual(delegated.call_count, 1)
        self.assertEqual(summary['written'], 1)
        row = AssetMarginDetailSnapshot.objects.get(asset=self.asset, date=self.trade_date)
        self.assertEqual(row.rzrqye, Decimal('100.0'))
        self.assertEqual(row.metadata['source'], 'tushare_margin_detail')

        updated = pd.DataFrame([margin_row('600001.SH', self.trade_date, rzrqye=120.0)])
        write_margin_cross_section(self.trade_date, updated)
        self.assertEqual(AssetMarginDetailSnapshot.objects.filter(asset=self.asset).count(), 1)
        self.assertEqual(AssetMarginDetailSnapshot.objects.get(asset=self.asset).rzrqye, Decimal('120.0'))

    def test_writers_skip_unsupported_codes(self):
        frame = pd.DataFrame([margin_row('430047.BJ', self.trade_date)])
        summary = write_margin_cross_section(self.trade_date, frame)
        self.assertEqual(summary['written'], 0)
        self.assertEqual(summary['skipped_unsupported'], 1)


@override_settings(FULL_MARKET_REQUEST_SLEEP_SECONDS=0, FULL_MARKET_RETRY_SLEEP_SECONDS=0)
class SyncFullMarketDateTests(MarketFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.trade_date = date(2024, 1, 3)
        seed_calendar([self.trade_date])

    def test_non_open_date_is_skipped_before_touching_the_provider(self):
        with override_settings(TUSHARE_TOKEN=None):
            result = sync_full_market_date(date(2024, 1, 4), families=ALL_FAMILIES)
        self.assertEqual(result['trade_date'], '2024-01-04')
        self.assertEqual(result['status'], 'skipped')
        self.assertIn('not an open session', result['reason'])
        self.assertEqual(result['capital_flow_rows'], 0)
        self.assertEqual(result['failures'], [])
        self.assertEqual(list(result['families']), list(ALL_FAMILIES))
        self.assertTrue(all(entry == {'status': 'skipped', 'rows': 0} for entry in result['families'].values()))
        self.assertEqual(OHLCV.objects.count(), 0)

    def test_pre_floor_date_is_skipped(self):
        early = date(2009, 1, 2)
        seed_calendar([early])
        result = sync_full_market_date(early, pro=StubProvider())
        self.assertEqual(result['status'], 'skipped')
        self.assertIn('HISTORICAL_DATA_FLOOR', result['reason'])

    def test_all_families_success_derives_capital_flow(self):
        provider = full_provider()
        result = sync_full_market_date(self.trade_date, pro=provider)
        self.assertEqual(result['trade_date'], '2024-01-03')
        self.assertEqual(result['failures'], [])
        for family in ALL_FAMILIES:
            self.assertEqual(result['families'][family], {'status': 'ok', 'rows': 1}, family)
        self.assertEqual(result['capital_flow_rows'], 1)
        snapshot = CapitalFlowSnapshot.objects.get(asset__ts_code='600001.SH', date=self.trade_date)
        self.assertEqual(snapshot.main_force_net_5d, Decimal('7.0000'))
        self.assertIsNone(snapshot.margin_balance_change_5d)
        self.assertEqual(snapshot.metadata['source'], 'tushare_moneyflow_margin_detail')
        asset = Asset.objects.get(ts_code='600001.SH')
        self.assertEqual(asset.name, '600001')
        self.assertEqual(asset.market, self.market)
        self.assertEqual(AssetDailyBasic.objects.count(), 1)
        self.assertEqual(AssetMoneyFlowSnapshot.objects.count(), 1)
        self.assertEqual(AssetMarginDetailSnapshot.objects.count(), 1)

    def test_family_failure_is_recorded_not_raised_and_other_families_persist(self):
        provider = full_provider()
        provider.responses['moneyflow'] = RuntimeError('boom')
        result = sync_full_market_date(self.trade_date, pro=provider)

        self.assertEqual(set(result), {'trade_date', 'families', 'capital_flow_rows', 'failures'})
        self.assertEqual(
            result['families']['moneyflow'],
            {'status': 'failed', 'rows': 0, 'error': 'RuntimeError: boom'},
        )
        self.assertEqual(
            result['failures'],
            [{'family': 'moneyflow', 'error': 'RuntimeError: boom'}],
        )
        for family in ('daily', 'adj_factor', 'daily_basic', 'margin'):
            self.assertEqual(result['families'][family]['status'], 'ok', family)
            self.assertEqual(result['families'][family]['rows'], 1, family)
        # Raw family failure skips derivation (an all-null row would be noise) and
        # never discards the families that succeeded.
        self.assertEqual(result['capital_flow_rows'], 0)
        self.assertEqual(CapitalFlowSnapshot.objects.count(), 0)
        self.assertEqual(OHLCV.objects.count(), 1)
        self.assertEqual(AssetDailyBasic.objects.count(), 1)
        self.assertEqual(AssetMarginDetailSnapshot.objects.count(), 1)

    def test_ohlcv_pair_failure_marks_both_families_failed(self):
        provider = full_provider()
        provider.responses['adj_factor'] = RuntimeError('adj down')
        result = sync_full_market_date(self.trade_date, pro=provider)

        self.assertEqual(
            result['families']['adj_factor'],
            {'status': 'failed', 'rows': 0, 'error': 'RuntimeError: adj down'},
        )
        self.assertEqual(result['families']['daily']['status'], 'failed')
        self.assertIn('adj_factor', result['families']['daily']['error'])
        self.assertEqual(
            sorted(failure['family'] for failure in result['failures']),
            ['adj_factor', 'daily'],
        )
        self.assertEqual(OHLCV.objects.count(), 0)
        self.assertEqual(result['families']['daily_basic']['status'], 'ok')
        self.assertEqual(result['families']['moneyflow']['status'], 'ok')
        self.assertEqual(result['families']['margin']['status'], 'ok')

    def test_daily_without_adj_factor_is_rejected_as_unpaired(self):
        result = sync_full_market_date(self.trade_date, families=('daily',), pro=full_provider())
        self.assertEqual(result['families']['daily']['status'], 'failed')
        self.assertIn('together', result['families']['daily']['error'])
        self.assertEqual(OHLCV.objects.count(), 0)
        self.assertEqual(result['capital_flow_rows'], 0)

    def test_derive_capital_flow_can_be_disabled(self):
        result = sync_full_market_date(self.trade_date, pro=full_provider(), derive_capital_flow=False)
        self.assertEqual(result['failures'], [])
        self.assertEqual(result['capital_flow_rows'], 0)
        self.assertEqual(CapitalFlowSnapshot.objects.count(), 0)

    def test_subset_of_families_only_fetches_and_reports_those(self):
        provider = full_provider()
        result = sync_full_market_date(
            self.trade_date, families=('daily', 'adj_factor'), pro=provider,
        )
        self.assertEqual(list(result['families']), ['daily', 'adj_factor'])
        self.assertEqual(
            [name for name, _ in provider.calls],
            ['daily', 'adj_factor'],
        )
        self.assertEqual(result['capital_flow_rows'], 0)
        self.assertEqual(OHLCV.objects.count(), 1)


@override_settings(FULL_MARKET_REQUEST_SLEEP_SECONDS=0, FULL_MARKET_RETRY_SLEEP_SECONDS=0)
class SyncFullMarketByDateTaskTests(MarketFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        seed_calendar([date(2024, 1, 2), date(2024, 1, 3)])

    def test_none_target_resolves_latest_open_session(self):
        provider = full_provider(trade_date=date(2024, 1, 3))
        with patch('apps.core.tushare_client.pro', return_value=provider):
            result = sync_full_market_by_date()
        self.assertEqual(result['trade_date'], '2024-01-03')
        self.assertEqual(result['families']['daily']['status'], 'ok')
        self.assertEqual(result['capital_flow_rows'], 1)
        self.assertEqual(
            OHLCV.objects.filter(date=date(2024, 1, 3)).count(),
            1,
        )

    def test_explicit_open_date_syncs_through_the_shared_pro(self):
        provider = full_provider(trade_date=date(2024, 1, 2))
        with patch('apps.core.tushare_client.pro', return_value=provider):
            result = sync_full_market_by_date('2024-01-02')
        self.assertEqual(result['trade_date'], '2024-01-02')
        self.assertEqual(result['failures'], [])
        self.assertEqual(OHLCV.objects.filter(date=date(2024, 1, 2)).count(), 1)

    def test_explicit_non_open_date_returns_skipped_without_building_provider(self):
        with patch(
            'apps.core.tushare_client.pro',
            side_effect=AssertionError('provider must not be built for a non-open date'),
        ):
            result = sync_full_market_by_date('2024-01-04')
        self.assertEqual(result['trade_date'], '2024-01-04')
        self.assertEqual(result['status'], 'skipped')
        self.assertIn('not an open session', result['reason'])
        self.assertEqual(OHLCV.objects.count(), 0)

    def test_empty_calendar_falls_back_to_today_and_skips(self):
        ExchangeTradingCalendar.objects.all().delete()
        with patch(
            'apps.core.tushare_client.pro',
            side_effect=AssertionError('provider must not be built for a non-open date'),
        ):
            result = sync_full_market_by_date()
        self.assertEqual(result['status'], 'skipped')
        self.assertIn('not an open session', result['reason'])


@override_settings(FULL_MARKET_REQUEST_SLEEP_SECONDS=0, FULL_MARKET_RETRY_SLEEP_SECONDS=0)
class BackfillDatesTests(MarketFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.dates = [date(2024, 1, 2), date(2024, 1, 3)]
        seed_calendar(self.dates)

    def test_checkpoint_complete_dates_are_skipped_and_ok_families_are_recorded(self):
        provider = full_provider(trade_date=date(2024, 1, 2))
        checkpoint = {'2024-01-03': {family: 'ok' for family in ALL_FAMILIES}}
        summary = backfill_dates(
            [date(2024, 1, 3), date(2024, 1, 2)],
            pro=provider, checkpoint=checkpoint,
        )
        self.assertEqual(summary['dates_skipped_checkpoint'], 1)
        self.assertEqual(summary['dates_processed'], 1)
        self.assertEqual(summary['dates_with_failures'], 0)
        self.assertEqual([call[1]['trade_date'] for call in provider.calls if call[0] == 'daily'], ['20240102'])
        self.assertEqual(checkpoint['2024-01-02'], {family: 'ok' for family in ALL_FAMILIES})
        self.assertEqual(summary['family_rows']['daily'], 1)
        self.assertEqual(summary['capital_flow_rows'], 1)

    def test_failures_are_recorded_per_date_and_not_marked_ok(self):
        provider = full_provider(trade_date=date(2024, 1, 2))
        provider.responses['margin_detail'] = RuntimeError('margin down')
        checkpoint = {}
        summary = backfill_dates([date(2024, 1, 2)], pro=provider, checkpoint=checkpoint)
        self.assertEqual(summary['dates_with_failures'], 1)
        self.assertEqual(checkpoint['2024-01-02'].get('margin'), None)
        self.assertEqual(checkpoint['2024-01-02']['daily'], 'ok')
        self.assertEqual(
            summary['failures'],
            [{'trade_date': '2024-01-02', 'family': 'margin', 'error': 'RuntimeError: margin down'}],
        )
        # margin failed -> derivation skipped
        self.assertEqual(summary['capital_flow_rows'], 0)

    def test_dry_run_plans_without_calls_writes_or_checkpoint_mutation(self):
        class ExplodingProvider:
            def __getattr__(self, name):
                raise AssertionError('dry run must not call the provider')

        checkpoint = {}
        summary = backfill_dates(
            [date(2024, 1, 3), date(2024, 1, 2)],
            pro=ExplodingProvider(),
            checkpoint=checkpoint,
            dry_run=True,
        )
        self.assertEqual(summary['dates_dry_run'], 2)
        self.assertEqual(summary['dates_processed'], 0)
        self.assertEqual(checkpoint, {})
        self.assertEqual(OHLCV.objects.count(), 0)
        self.assertEqual(
            [record['trade_date'] for record in summary['results']],
            ['2024-01-03', '2024-01-02'],
        )

    def test_max_dates_stops_after_n_processed_preserving_order(self):
        seed_calendar([date(2024, 1, 4)])
        provider = full_provider(trade_date=date(2024, 1, 2))
        summary = backfill_dates(
            [date(2024, 1, 4), date(2024, 1, 3), date(2024, 1, 2)],
            pro=provider,
            max_dates=2,
        )
        self.assertEqual(summary['dates_processed'], 2)
        self.assertEqual(
            [record['trade_date'] for record in summary['results']],
            ['2024-01-04', '2024-01-03'],
        )

    def test_on_date_callback_receives_each_record_after_checkpoint_update(self):
        provider = full_provider(trade_date=date(2024, 1, 2))
        checkpoint = {}
        seen = []

        def on_date(record):
            seen.append((record['trade_date'], dict(checkpoint.get(record['trade_date'], {}))))

        backfill_dates([date(2024, 1, 2)], pro=provider, checkpoint=checkpoint, on_date=on_date)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], '2024-01-02')
        self.assertEqual(seen[0][1], {family: 'ok' for family in ALL_FAMILIES})


class ByDateSeriesProvider:
    """Serves both by-date cross-sections and per-asset windows for the two writers."""

    def __init__(self, daily_by_code, factor_by_code, by_date_codes=None):
        self.daily_by_code = daily_by_code
        self.factor_by_code = factor_by_code
        self.by_date_codes = set(by_date_codes or daily_by_code)
        self.calls = []

    def _by_code(self, source, code, kwargs):
        rows = []
        start = kwargs.get('start_date') or ''
        end = kwargs.get('end_date') or '99999999'
        for record in source[code]:
            if start <= record['trade_date'] <= end:
                rows.append({'ts_code': code, **record})
        return pd.DataFrame(rows)

    def _by_date(self, source, kwargs):
        wanted = kwargs['trade_date']
        rows = []
        for code in sorted(self.by_date_codes):
            for record in source[code]:
                if record['trade_date'] == wanted:
                    rows.append({'ts_code': code, **record})
        return pd.DataFrame(rows)

    def daily(self, **kwargs):
        self.calls.append(('daily', kwargs))
        if 'trade_date' in kwargs:
            return self._by_date(self.daily_by_code, kwargs)
        return self._by_code(self.daily_by_code, kwargs['ts_code'], kwargs)

    def adj_factor(self, **kwargs):
        self.calls.append(('adj_factor', kwargs))
        if 'trade_date' in kwargs:
            return self._by_date(self.factor_by_code, kwargs)
        return self._by_code(self.factor_by_code, kwargs['ts_code'], kwargs)

    def daily_basic(self, **kwargs):
        self.calls.append(('daily_basic', kwargs))
        return pd.DataFrame()

    def moneyflow(self, **kwargs):
        self.calls.append(('moneyflow', kwargs))
        return pd.DataFrame()

    def margin_detail(self, **kwargs):
        self.calls.append(('margin_detail', kwargs))
        return pd.DataFrame()


def series_rows(dates, closes, factors):
    """Daily and factor records for one ts_code across ``dates``."""
    daily = []
    adj = []
    for trade_date, close, factor in zip(dates, closes, factors):
        record = daily_row('REPLACED', trade_date, close, vol=100.0 + close, amount=1000.0 + close)
        record.pop('ts_code')
        daily.append(record)
        adj.append({'trade_date': token(trade_date), 'adj_factor': factor})
    return daily, adj


@override_settings(TUSHARE_TOKEN='test-token', FULL_MARKET_REQUEST_SLEEP_SECONDS=0,
                   FULL_MARKET_RETRY_SLEEP_SECONDS=0)
class BackfillFullMarketHistoryCommandTests(MarketFixtureMixin, TestCase):
    def _command_provider(self):
        provider = StubProvider()
        provider.responses['daily'] = lambda **kwargs: pd.DataFrame([
            daily_row('600001.SH', date_from_token(kwargs['trade_date']), 10.0)
        ])
        provider.responses['adj_factor'] = lambda **kwargs: pd.DataFrame([
            adj_row('600001.SH', date_from_token(kwargs['trade_date']), 1.0)
        ])
        provider.responses['daily_basic'] = pd.DataFrame()
        provider.responses['moneyflow'] = pd.DataFrame()
        provider.responses['margin_detail'] = pd.DataFrame()
        return provider

    def test_command_iterates_descending_and_resumes_from_checkpoint(self):
        dates = [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)]
        seed_calendar(dates)
        provider = self._command_provider()
        with TemporaryDirectory() as tmpdir:
            checkpoint_path = Path(tmpdir) / 'checkpoint.json'

            out = StringIO()
            with patch('apps.markets.management.commands.backfill_full_market_history.tushare_pro',
                       return_value=provider):
                call_command(
                    'backfill_full_market_history',
                    start_date='2024-01-02', end_date='2024-01-04',
                    checkpoint_file=str(checkpoint_path), limit_dates=1, pause=0,
                    stdout=out, stderr=StringIO(),
                )
            # Newest open date first.
            daily_calls = [kwargs['trade_date'] for name, kwargs in provider.calls if name == 'daily']
            self.assertEqual(daily_calls, ['20240104'])
            self.assertEqual(
                sorted(OHLCV.objects.values_list('date', flat=True)),
                [date(2024, 1, 4)],
            )
            checkpoint = json.loads(checkpoint_path.read_text(encoding='utf-8'))
            self.assertEqual(set(checkpoint), {'2024-01-04'})
            self.assertEqual(checkpoint['2024-01-04'], {family: 'ok' for family in ALL_FAMILIES})
            self.assertIn('2024-01-04', out.getvalue())
            self.assertIn('daily=ok(1)', out.getvalue())

            resumed = StringIO()
            with patch('apps.markets.management.commands.backfill_full_market_history.tushare_pro',
                       return_value=provider):
                call_command(
                    'backfill_full_market_history',
                    start_date='2024-01-02', end_date='2024-01-04',
                    checkpoint_file=str(checkpoint_path), resume_from_checkpoint=True,
                    pause=0, stdout=resumed, stderr=StringIO(),
                )
            resumed_calls = [kwargs['trade_date'] for name, kwargs in provider.calls if name == 'daily']
            self.assertEqual(resumed_calls, ['20240104', '20240103', '20240102'])
            self.assertEqual(
                sorted(OHLCV.objects.values_list('date', flat=True)),
                [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)],
            )
            checkpoint = json.loads(checkpoint_path.read_text(encoding='utf-8'))
            self.assertEqual(set(checkpoint), {'2024-01-02', '2024-01-03', '2024-01-04'})
            for iso in ('2024-01-02', '2024-01-03', '2024-01-04'):
                self.assertEqual(checkpoint[iso], {family: 'ok' for family in ALL_FAMILIES})
            self.assertIn('2024-01-04: skipped (checkpoint)', resumed.getvalue())
            self.assertIn('2024-01-03', resumed.getvalue())
            self.assertIn('2024-01-02', resumed.getvalue())

    def test_descending_backfill_matches_per_asset_full_window(self):
        dates = [
            date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4),
            date(2024, 1, 5), date(2024, 1, 8),
        ]
        closes = [10.0, 10.4, 11.0, 10.8, 11.5]
        factors = [1.0, 1.0, 1.1, 1.1, 1.3]  # two ex-dividend steps
        seed_calendar(dates)
        reference_code = '600003.SH'
        by_date_code = '600004.SH'
        reference_daily, reference_adj = series_rows(dates, closes, factors)
        by_date_daily, by_date_adj = series_rows(dates, closes, factors)

        provider = ByDateSeriesProvider(
            daily_by_code={reference_code: reference_daily, by_date_code: by_date_daily},
            factor_by_code={reference_code: reference_adj, by_date_code: by_date_adj},
            by_date_codes={by_date_code},
        )

        # Reference: the per-asset full-window sync, forced back to the floor.
        with patch('apps.markets.tasks.ts.pro_api', return_value=provider), \
                patch('apps.markets.tasks.settings.TUSHARE_TOKEN', 'test-token'):
            reference_result = sync_asset_history('600003', 'Reference Asset', 'SSE', True)
        self.assertEqual(reference_result['status'], 'ok')
        self.assertEqual(reference_result['written'], len(dates))

        with patch('apps.markets.management.commands.backfill_full_market_history.tushare_pro',
                   return_value=provider):
            call_command(
                'backfill_full_market_history',
                start_date='2024-01-02', end_date='2024-01-08',
                families='daily,adj_factor', pause=0, stdout=StringIO(), stderr=StringIO(),
            )

        by_date_tokens = [
            kwargs['trade_date'] for name, kwargs in provider.calls
            if name == 'daily' and 'trade_date' in kwargs
        ]
        self.assertEqual(by_date_tokens, ['20240108', '20240105', '20240104', '20240103', '20240102'])

        reference_rows = list(
            OHLCV.objects.filter(asset__ts_code=reference_code).order_by('date')
        )
        by_date_rows = list(
            OHLCV.objects.filter(asset__ts_code=by_date_code).order_by('date')
        )
        self.assertEqual(len(reference_rows), len(dates))
        self.assertEqual(len(by_date_rows), len(dates))
        fields = (
            'date', 'open', 'high', 'low', 'close', 'adj_close',
            'volume', 'amount', 'raw_close', 'adj_factor',
        )
        for reference_row, by_date_row in zip(reference_rows, by_date_rows):
            for field in fields:
                self.assertEqual(
                    getattr(by_date_row, field), getattr(reference_row, field),
                    f'{field} differs on {reference_row.date}',
                )
        # The two-step factor ladder really is present, so the comparison is not trivial.
        self.assertEqual(reference_rows[-1].adj_factor, Decimal('1.300000'))
        self.assertEqual(reference_rows[0].adj_factor, Decimal('1.000000'))
        self.assertLess(reference_rows[0].close, reference_rows[-1].close)

    def test_floor_is_enforced_loudly(self):
        with self.assertRaises(CommandError) as raised:
            call_command(
                'backfill_full_market_history',
                start_date='2009-01-01', end_date='2009-12-31',
                stdout=StringIO(), stderr=StringIO(),
            )
        self.assertIn('HISTORICAL_DATA_FLOOR', str(raised.exception))

    def test_invalid_family_is_rejected(self):
        with self.assertRaises(CommandError):
            call_command(
                'backfill_full_market_history',
                start_date='2024-01-02', end_date='2024-01-08',
                families='daily,bogus', stdout=StringIO(), stderr=StringIO(),
            )

    def test_missing_calendar_rows_raise(self):
        with self.assertRaises(CommandError):
            call_command(
                'backfill_full_market_history',
                start_date='2024-01-02', end_date='2024-01-08',
                stdout=StringIO(), stderr=StringIO(),
            )

    def test_dry_run_makes_no_provider_calls_writes_or_checkpoint_changes(self):
        seed_calendar([date(2024, 1, 2), date(2024, 1, 3)])
        with TemporaryDirectory() as tmpdir:
            checkpoint_path = Path(tmpdir) / 'checkpoint.json'
            out = StringIO()
            with patch(
                'apps.markets.management.commands.backfill_full_market_history.tushare_pro',
                side_effect=AssertionError('dry run must not build the provider'),
            ):
                call_command(
                    'backfill_full_market_history',
                    start_date='2024-01-02', end_date='2024-01-03',
                    checkpoint_file=str(checkpoint_path), dry_run=True, pause=0,
                    stdout=out, stderr=StringIO(),
                )
            self.assertFalse(checkpoint_path.exists())
        self.assertEqual(OHLCV.objects.count(), 0)
        self.assertEqual(AssetDailyBasic.objects.count(), 0)
        self.assertEqual(AssetMoneyFlowSnapshot.objects.count(), 0)
        self.assertEqual(AssetMarginDetailSnapshot.objects.count(), 0)
        self.assertEqual(CapitalFlowSnapshot.objects.count(), 0)
        self.assertEqual(Asset.objects.exclude(ts_code='000000.SZ').count(), 0)
        text = out.getvalue()
        self.assertIn('Dry run', text)
        self.assertIn('2024-01-03', text)
        self.assertIn('2024-01-02', text)

    def test_capital_flow_derivation_follows_the_flag(self):
        dates = [date(2024, 1, 2), date(2024, 1, 3)]
        seed_calendar(dates)
        provider = self._command_provider()
        provider.responses['moneyflow'] = lambda **kwargs: pd.DataFrame([
            moneyflow_row('600001.SH', date_from_token(kwargs['trade_date']))
        ])
        with patch('apps.markets.management.commands.backfill_full_market_history.tushare_pro',
                   return_value=provider):
            call_command(
                'backfill_full_market_history',
                start_date='2024-01-02', end_date='2024-01-03',
                pause=0, stdout=StringIO(), stderr=StringIO(),
            )
        self.assertEqual(CapitalFlowSnapshot.objects.filter(date__in=dates).count(), 2)

        CapitalFlowSnapshot.objects.all().delete()
        provider_no_derive = self._command_provider()
        provider_no_derive.responses['moneyflow'] = lambda **kwargs: pd.DataFrame([
            moneyflow_row('600001.SH', date_from_token(kwargs['trade_date']))
        ])
        with patch('apps.markets.management.commands.backfill_full_market_history.tushare_pro',
                   return_value=provider_no_derive):
            call_command(
                'backfill_full_market_history',
                start_date='2024-01-02', end_date='2024-01-03',
                families='daily,adj_factor,moneyflow,margin',
                derive_capital_flow=False, pause=0,
                stdout=StringIO(), stderr=StringIO(),
            )
        self.assertEqual(CapitalFlowSnapshot.objects.count(), 0)
        self.assertEqual(AssetMoneyFlowSnapshot.objects.filter(date__in=dates).count(), 2)
