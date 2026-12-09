"""#139 follow-up: the candidate-day reads are primed in bulk and stay equivalent.

Each primed class is compared against the exact single-asset read it replaces, and a
source-wiring pin makes the call sites themselves fail a test when a prime is dropped --
the helper unit tests alone stayed green when a call site was removed once before.
"""
import inspect
from datetime import date, datetime, time
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.analytics.models import TechnicalIndicator
from apps.analytics.technical_staleness import clear_ordered_trading_dates_cache
from apps.backtest import tasks as bt
from apps.factors.models import FactorScore
from apps.markets.models import Asset, ExchangeTradingCalendar, Market, OHLCV
from apps.prediction import historical_features as hf
from apps.prediction import odds
from apps.prediction import tasks_lightgbm as tl

DEC = lambda value: Decimal(str(value))  # noqa: E731


class _Base(TestCase):
    def setUp(self):
        clear_ordered_trading_dates_cache()
        market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.a1 = Asset.objects.create(
            market=market, symbol='600001', ts_code='600001.SH', name='A1')
        self.a2 = Asset.objects.create(
            market=market, symbol='600002', ts_code='600002.SH', name='A2')
        self.prev = date(2024, 9, 27)
        self.day = date(2024, 9, 30)
        for trading_day in (self.prev, self.day):
            ExchangeTradingCalendar.objects.create(
                exchange_code='SSE', trade_date=trading_day, is_open=True)
        for asset, base in ((self.a1, 10), (self.a2, 20)):
            for offset, trading_day in enumerate((self.prev, self.day)):
                OHLCV.objects.create(
                    asset=asset, date=trading_day,
                    open=DEC(base + offset), high=DEC(base + offset + 1),
                    low=DEC(base + offset - 1), close=DEC(base + offset),
                    adj_close=DEC(base + offset),
                    volume=DEC(1000 + offset), amount=DEC(10000 + offset),
                )
        hf.INDICATOR_PREFETCH_STATS.update(installed=0, cache_hit=0, fallback=0)


class OddsHighLowPrimeTests(_Base):
    def test_primed_rows_equal_the_odds_single_asset_read(self):
        cache = {}
        primed = bt._prime_decision_ohlcv_cache([self.a1.id, self.a2.id], self.day, cache)
        self.assertEqual(primed, 2)
        for asset in (self.a1, self.a2):
            direct = list(
                OHLCV.objects.filter(asset_id=asset.id, date__lte=self.day)
                .order_by('-date').values('high', 'low')[:60]
            )
            self.assertEqual(
                cache[odds._cache_key('recent_rows', asset.id, str(self.day))], direct
            )


class ExtractorPrimeTests(_Base):
    def test_primed_recent_rows_equal_the_cache_keyed_read(self):
        cache = {}
        bt._prime_extractor_feature_cache([self.a1.id, self.a2.id], self.day, cache)
        for asset in (self.a1, self.a2):
            primed = tl._get_recent_ohlcv_rows(asset.id, self.day, limit=25, cache=cache)
            direct = tl._get_recent_ohlcv_rows(asset.id, self.day, limit=25)
            self.assertEqual(primed, direct)
            self.assertEqual(len(primed), 2)

    def test_primed_factor_matches_the_first_row_and_installs_none(self):
        FactorScore.objects.create(
            asset=self.a1, date=self.prev, mode=FactorScore.FactorMode.COMPOSITE,
            pe_ttm_percentile_score=DEC('0.4'))
        FactorScore.objects.create(
            asset=self.a1, date=self.day, mode=FactorScore.FactorMode.COMPOSITE,
            pe_ttm_percentile_score=DEC('0.6'))
        cache = {}
        bt._prime_extractor_feature_cache([self.a1.id, self.a2.id], self.day, cache)
        primed = tl._latest_factor_score(self.a1.id, self.day, cache=cache)
        direct = tl._latest_factor_score(self.a1.id, self.day)
        self.assertEqual(primed.pk, direct.pk)
        self.assertEqual(primed.date, self.day)
        self.assertIsNone(tl._latest_factor_score(self.a2.id, self.day, cache=cache))


class DecisionIndicatorPrimeTests(_Base):
    def _seed(self, asset):
        params = {
            'BBANDS': {'timeperiod': 20, 'upper': '11.5', 'middle': '10.5', 'lower': '9.5'},
            'SMA': {'timeperiod': 60},
            'RETURN_3D': {'n_days': 3},
        }
        for indicator_type, parameters in params.items():
            value = {'BBANDS': '10.5', 'SMA': '10.2', 'RETURN_3D': '0.02'}[indicator_type]
            TechnicalIndicator.objects.create(
                asset=asset, indicator_type=indicator_type,
                parameters=parameters, value=DEC(value),
                timestamp=timezone.make_aware(
                    datetime.combine(self.day, time(15, 0))),
            )
        TechnicalIndicator.objects.create(
            asset=asset, indicator_type='SMA', parameters={'timeperiod': 50},
            value=DEC('10.1'),
            timestamp=timezone.make_aware(datetime.combine(self.day, time(15, 0))),
        )

    def test_primed_signatures_serve_every_decision_read_without_fallback(self):
        self._seed(self.a1)
        direct = {
            'bbands': hf.latest_bbands(self.a1.id, self.day),
            'sma60': hf.latest_sma(self.a1.id, self.day, timeperiod=60),
            'sma50': hf.latest_sma(self.a1.id, self.day, timeperiod=50),
            'return3': hf.latest_return(self.a1.id, self.day, n_days=3),
        }
        cache = {}
        hf.prime_indicator_candidates(
            [self.a1.id], self.day, bt.LIGHTGBM_DECISION_INDICATOR_SIGNATURES, cache)
        hf.INDICATOR_PREFETCH_STATS.update(installed=0, cache_hit=0, fallback=0)

        primed = {
            'bbands': hf.latest_bbands(self.a1.id, self.day, cache=cache),
            'sma60': hf.latest_sma(self.a1.id, self.day, timeperiod=60, cache=cache),
            'sma50': hf.latest_sma(self.a1.id, self.day, timeperiod=50, cache=cache),
            'return3': hf.latest_return(self.a1.id, self.day, n_days=3, cache=cache),
        }
        self.assertEqual(primed, direct)
        self.assertEqual(hf.INDICATOR_PREFETCH_STATS['fallback'], 0)
        self.assertGreaterEqual(hf.INDICATOR_PREFETCH_STATS['cache_hit'], 4)

    def test_signature_list_is_the_nine_decision_reads(self):
        self.assertEqual(
            bt.LIGHTGBM_DECISION_INDICATOR_SIGNATURES,
            (
                ('BBANDS', 'timeperiod', 20, 1),
                ('SMA', 'timeperiod', 60, 1),
                ('SMA', 'timeperiod', 50, 1),
                ('RETURN_3D', 'n_days', 3, 1),
                ('RETURN_5D', 'n_days', 5, 1),
                ('RETURN_10D', 'n_days', 10, 1),
                ('RELATIVE_VOLUME_5D', 'n_days', 5, 1),
                ('RELATIVE_VOLUME_20D', 'n_days', 20, 1),
                ('REALIZED_VOLATILITY_5D', 'window', 5, 1),
            ),
        )


class PrimeCallSiteWiringTests(TestCase):
    def test_lightgbm_map_primes_all_three_classes_at_the_candidate_date(self):
        src = inspect.getsource(bt._build_lightgbm_prediction_map)
        for needle in (
            'prime_indicator_candidates(asset_ids, dt, LIGHTGBM_DECISION_INDICATOR_SIGNATURES, cache)',
            '_prime_decision_ohlcv_cache(asset_ids, dt, cache)',
            '_prime_extractor_feature_cache(asset_ids, dt, cache)',
        ):
            self.assertIn(needle, src)

    def test_heuristic_map_primes_the_odds_high_low_read(self):
        src = inspect.getsource(bt._build_heuristic_prediction_map)
        self.assertIn('_prime_decision_ohlcv_cache(eligible_asset_ids, dt, cache)', src)
