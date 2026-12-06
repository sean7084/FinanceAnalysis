"""The three indicator ranking endpoints rank the newest session, not all history.

They used to order the whole table (~179M rows) by value with no lower bound, so an ADX
of 60 from 2019 outranked today's 26 and the query had nothing to push down (#270).
Each action now reads only the newest timestamp for its indicator type, which is what
"trending strong" and "overbought" mean on the dashboards.

Mutation: removing the ``timestamp=latest`` filter makes the first two tests fail,
because the 2019 extremes come back.
"""
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.markets.models import Asset, Market

from .models import TechnicalIndicator


class IndicatorEndpointBoundTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.asset_old = Asset.objects.create(
            market=self.market, symbol='600001', ts_code='600001.SH', name='Old Extreme')
        self.asset_new = Asset.objects.create(
            market=self.market, symbol='600002', ts_code='600002.SH', name='New Moderate')
        self.old_session = timezone.make_aware(timezone.datetime(2019, 1, 2, 0, 0))
        self.new_session = timezone.make_aware(timezone.datetime(2026, 12, 5, 0, 0))

    def _indicator(self, asset, session, indicator_type, value):
        TechnicalIndicator.objects.create(
            asset=asset, indicator_type=indicator_type, value=value,
            parameters={}, timestamp=session,
        )

    def test_trending_strong_ranks_only_the_newest_session(self):
        self._indicator(self.asset_old, self.old_session, 'ADX', Decimal('60'))
        self._indicator(self.asset_new, self.new_session, 'ADX', Decimal('26'))

        response = self.client.get('/api/v1/indicators/trending_strong/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['asset'] for row in response.json()], [self.asset_new.id])

    def test_overbought_and_oversold_rank_only_the_newest_session(self):
        # One asset cannot hold two STOCH rows at the same timestamp with the same
        # parameters: ``ti_session_variant_uniq`` treats that as the same variant.
        old_under = Asset.objects.create(
            market=self.market, symbol='600003', ts_code='600003.SH', name='Old Oversold')
        new_under = Asset.objects.create(
            market=self.market, symbol='600004', ts_code='600004.SH', name='New Oversold')
        self._indicator(self.asset_old, self.old_session, 'STOCH', Decimal('99'))
        self._indicator(old_under, self.old_session, 'STOCH', Decimal('1'))
        self._indicator(self.asset_new, self.new_session, 'STOCH', Decimal('85'))
        self._indicator(new_under, self.new_session, 'STOCH', Decimal('15'))

        overbought = self.client.get('/api/v1/indicators/overbought_stoch/')
        oversold = self.client.get('/api/v1/indicators/oversold_stoch/')

        self.assertEqual(overbought.status_code, 200)
        self.assertEqual(oversold.status_code, 200)
        self.assertEqual({row['asset'] for row in overbought.json()}, {self.asset_new.id})
        self.assertEqual({row['asset'] for row in oversold.json()}, {new_under.id})

    def test_an_empty_table_returns_an_empty_list(self):
        for action in ('trending_strong', 'overbought_stoch', 'oversold_stoch'):
            with self.subTest(action=action):
                response = self.client.get(f'/api/v1/indicators/{action}/')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), [])
