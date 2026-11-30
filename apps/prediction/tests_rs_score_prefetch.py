from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.analytics.models import TechnicalIndicator
from apps.analytics.technical_staleness import clear_ordered_trading_dates_cache
from apps.markets.models import Asset, ExchangeTradingCalendar, Market
from apps.prediction.historical_features import (
    INDICATOR_PREFETCH_STATS,
    latest_rs_score,
    prime_indicator_candidates,
)


class RsScorePrefetchTests(TestCase):
    def setUp(self):
        clear_ordered_trading_dates_cache()
        market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.asset = Asset.objects.create(
            market=market, symbol='600001', ts_code='600001.SH', name='Asset',
        )
        self.day = date(2024, 9, 30)
        ExchangeTradingCalendar.objects.create(
            exchange_code='SSE', trade_date=self.day, is_open=True,
        )
        TechnicalIndicator.objects.create(
            asset=self.asset,
            indicator_type='RS_SCORE',
            value=Decimal('0.70'),
            timestamp=timezone.make_aware(
                timezone.datetime.combine(self.day, timezone.datetime.min.time())
            ),
        )

    def test_prefetched_rs_score_hits_the_candidate_cache(self):
        INDICATOR_PREFETCH_STATS.update(installed=0, cache_hit=0, fallback=0)
        cache = {}
        prime_indicator_candidates(
            [self.asset.id], self.day, (('RS_SCORE', None, None, 1),), cache,
        )
        value = latest_rs_score(self.asset.id, self.day, cache=cache)
        self.assertAlmostEqual(value, Decimal('0.70'))
        self.assertGreaterEqual(INDICATOR_PREFETCH_STATS['cache_hit'], 1)
        self.assertEqual(INDICATOR_PREFETCH_STATS['fallback'], 0)

    def test_prefetched_value_matches_the_direct_read(self):
        direct = latest_rs_score(self.asset.id, self.day)
        cache = {}
        prime_indicator_candidates(
            [self.asset.id], self.day, (('RS_SCORE', None, None, 1),), cache,
        )
        cached = latest_rs_score(self.asset.id, self.day, cache=cache)
        self.assertEqual(cached, direct)

    def test_matching_rows_selects_the_same_pk_as_the_old_first_query(self):
        from apps.prediction.historical_features import (
            _matching_indicator_rows,
            _session_upper_bound,
        )

        direct = TechnicalIndicator.objects.filter(
            asset_id=self.asset.id,
            indicator_type='RS_SCORE',
            timestamp__lt=_session_upper_bound(self.day),
        ).order_by('-timestamp').first()
        rows = _matching_indicator_rows(
            self.asset.id, self.day, 'RS_SCORE', limit=1, cache={},
        )
        self.assertEqual(rows[0].pk, direct.pk)
