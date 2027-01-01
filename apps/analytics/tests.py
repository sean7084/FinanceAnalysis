from decimal import Decimal
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.cache import cache
from django.core import mail
from django.core.management import call_command, CommandError
from django.conf import settings
from django.db.utils import OperationalError
from django.http import QueryDict
from django.test import TestCase, override_settings
from django.utils import timezone
from kombu.exceptions import OperationalError as BrokerOperationalError
from rest_framework import status
from rest_framework.test import APIClient

import json
import tempfile
import datetime
from pathlib import Path
from apps.markets.benchmarking import PITMembershipCoverageError
from apps.markets.models import ExchangeTradingCalendar, Market, Asset, IndexMembership, OHLCV
from apps.markets.test_sentinels import remove_st_sentinel
from .consumers import ALERTS_GROUP
from .models import AlertRule, AlertEvent, TechnicalIndicator, SignalEvent
from .tasks import prewarm_dashboard_stocks_cache
from .views import (
    DashboardStockViewSet,
    _build_dashboard_candidate_rows,
    _dashboard_stocks_cache_key,
    _normalize_dashboard_candidate_config,
    _parse_dashboard_list_params,
    _queue_candidate_reconciliation,
)
from .technical_staleness import asset_exchange_code
from .serializers import DashboardStockRowSerializer
from .management.commands.backfill_technical_indicators import Command as TechnicalIndicatorBackfillCommand, DEFAULT_TECHNICAL_INDICATORS
from apps.factors.models import FactorScore
from apps.prediction.models import ModelVersion, PredictionResult
from apps.prediction.models_lightgbm import LightGBMModelArtifact, LightGBMPrediction
from .tasks import (
    check_alert_rules,
    send_alert_notifications,
    calculate_fibonacci_retracement_for_asset,
    calculate_indicators_for_all_assets,
    calculate_ma_signals_for_asset,
    calculate_bollinger_signals_for_asset,
    calculate_rsi_for_asset,
    calculate_rs_scores_for_all_assets,
    calculate_signals_for_all_assets,
    calculate_volume_signals_for_asset,
    calculate_momentum_signals_for_asset,
)


class Phase9AlertTaskTests(TestCase):
    def setUp(self):
        self.market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.asset = Asset.objects.create(
            market=self.market,
            symbol='600000',
            ts_code='600000.SH',
            name='PF Bank',
        )
        OHLCV.objects.create(
            asset=self.asset,
            date=timezone.now().date(),
            open=Decimal('10.00'),
            high=Decimal('10.50'),
            low=Decimal('9.80'),
            close=Decimal('10.20'),
            adj_close=Decimal('10.20'),
            volume=1000000,
            amount=Decimal('10200000.00'),
        )

    # DATA_STALE seeding is stubbed in these two tests: on this nearly empty database
    # every freshness domain reads ``missing`` and pages, drowning out the price branch
    # under test. The DATA_STALE branch has its own tests in ``tests_freshness``.
    @patch('apps.analytics.tasks.send_alert_notifications.delay')
    @patch('apps.analytics.tasks._ensure_data_stale_rules')
    def test_check_alert_rules_triggers_price_above(self, mock_data_rules, mock_delay):
        rule = AlertRule.objects.create(
            asset=self.asset,
            name='Price breakout',
            condition_type=AlertRule.ConditionType.PRICE_ABOVE,
            threshold=Decimal('10.00'),
            channels=['websocket'],
            is_active=True,
        )

        result = check_alert_rules()

        self.assertIn('Triggered 1 alert events', result)
        self.assertEqual(AlertEvent.objects.count(), 1)
        event = AlertEvent.objects.get()
        self.assertEqual(event.alert_rule, rule)
        self.assertEqual(event.asset, self.asset)
        self.assertEqual(event.status, AlertEvent.Status.TRIGGERED)
        mock_delay.assert_called_once_with(event.id)

    @patch('apps.analytics.tasks.send_alert_notifications.delay')
    @patch('apps.analytics.tasks._ensure_data_stale_rules')
    def test_check_alert_rules_respects_cooldown(self, mock_data_rules, mock_delay):
        AlertRule.objects.create(
            asset=self.asset,
            name='Recent alert',
            condition_type=AlertRule.ConditionType.PRICE_ABOVE,
            threshold=Decimal('9.00'),
            channels=['websocket'],
            cooldown_minutes=60,
            last_triggered_at=timezone.now(),
            is_active=True,
        )

        result = check_alert_rules()

        self.assertIn('Triggered 0 alert events', result)
        self.assertEqual(AlertEvent.objects.count(), 0)
        mock_delay.assert_not_called()


class FeedStaleAlertTests(TestCase):
    """FEED_STALE rules have no asset; the existing email/websocket path must still carry them."""

    def _seed_stale_feed(self):
        from apps.etf_rotation.models import ETFDaily, ETFRotationSignalRun, ETFUniverse

        today = timezone.now().date()
        fund = ETFUniverse.objects.create(
            ts_code='512760.SH', symbol='512760', name='Semiconductor ETF',
        )
        ETFDaily.objects.create(
            etf=fund, date=today,
            open=Decimal('10'), high=Decimal('10'), low=Decimal('10'),
            close=Decimal('10'), adj_close=Decimal('10'),
            volume=1, amount=Decimal('10'),
        )
        return ETFRotationSignalRun.objects.create(
            date=today,
            signal_type='HEALTH',
            outcome='FEED_STALE',
            reason_code='benchmark_lag',
            message='The benchmark H00905.CSI is 1 session behind the newest ETF bar.',
        )

    def _rule(self):
        return AlertRule.objects.create(
            asset=None,
            name='ETF data feed health',
            condition_type=AlertRule.ConditionType.FEED_STALE,
            threshold=Decimal('0'),
            channels=['websocket'],
            cooldown_minutes=60,
        )

    # Same stub as the price tests: only the FEED_STALE branch is under test here, and
    # the empty stock tables would otherwise page one DATA_STALE event per domain.
    @patch('apps.analytics.tasks.send_alert_notifications.delay')
    @patch('apps.analytics.tasks._ensure_data_stale_rules')
    def test_a_feed_stale_rule_without_an_asset_still_dispatches(self, mock_data_rules, mock_delay):
        run = self._seed_stale_feed()
        rule = self._rule()

        result = check_alert_rules()

        self.assertIn('Triggered 1 alert events', result)
        event = AlertEvent.objects.get()
        self.assertIsNone(event.asset)
        self.assertEqual(event.alert_rule, rule)
        self.assertIn('benchmark', event.message)
        self.assertEqual(event.metadata['reason_code'], 'benchmark_lag')
        self.assertEqual(event.metadata['signal_run_id'], run.pk)
        mock_delay.assert_called_once_with(event.id)

    @patch('apps.analytics.tasks.send_alert_notifications.delay')
    @patch('apps.analytics.tasks._ensure_data_stale_rules')
    def test_the_cooldown_prevents_a_second_dispatch_inside_the_window(
        self, mock_data_rules, mock_delay,
    ):
        self._seed_stale_feed()
        self._rule()

        check_alert_rules()
        result = check_alert_rules()

        self.assertIn('Triggered 0 alert events', result)
        self.assertEqual(AlertEvent.objects.count(), 1)
        mock_delay.assert_called_once()

    def test_asset_symbol_serialises_to_null_rather_than_raising(self):
        from apps.analytics.serializers import AlertEventSerializer, AlertRuleSerializer

        rule = self._rule()
        event = AlertEvent.objects.create(alert_rule=rule, asset=None, message='feed down')

        self.assertIsNone(AlertRuleSerializer(rule).data['asset_symbol'])
        self.assertIsNone(AlertRuleSerializer(rule).data['asset_name'])
        self.assertIsNone(AlertEventSerializer(event).data['asset_symbol'])


class Phase9AlertNotificationDispatchTests(TestCase):
    """send_alert_notifications dispatches to configured targets, not a rule owner."""

    def setUp(self):
        self.market = Market.objects.create(code='NOTIF', name='Notification Test Market')
        self.asset = Asset.objects.create(
            market=self.market,
            symbol='600500',
            ts_code='600500.SH',
            name='Notify Bank',
        )

    def _rule(self, channels):
        # Created without an owner to prove ownerless dispatch works.
        return AlertRule.objects.create(
            asset=self.asset,
            name='Dispatch alert',
            condition_type=AlertRule.ConditionType.PRICE_ABOVE,
            threshold=Decimal('10.00'),
            channels=channels,
        )

    def _event(self, rule):
        return AlertEvent.objects.create(
            alert_rule=rule,
            asset=self.asset,
            message='Price crossed threshold',
            trigger_value=Decimal('10.20'),
        )

    @override_settings(
        EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
        ALERT_NOTIFY_EMAILS=['ops@example.com'],
    )
    def test_email_channel_notifies_configured_recipients(self):
        rule = self._rule(['email'])
        event = self._event(rule)

        send_alert_notifications(event.id)

        event.refresh_from_db()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['ops@example.com'])
        self.assertEqual(event.dispatched_channels, ['email'])
        self.assertEqual(event.status, AlertEvent.Status.SENT)

    @override_settings(
        EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
        ALERT_NOTIFY_EMAILS=[],
    )
    def test_email_channel_without_recipients_records_failed_dispatch(self):
        # With the owner gone there is no fallback address, so an email-only rule
        # on an unconfigured deployment dispatches nothing and the event lands
        # FAILED rather than quietly succeeding.
        rule = self._rule(['email'])
        event = self._event(rule)

        send_alert_notifications(event.id)

        event.refresh_from_db()
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(event.dispatched_channels, [])
        self.assertEqual(event.status, AlertEvent.Status.FAILED)

    def test_websocket_channel_group_sends_to_alerts_group(self):
        rule = self._rule(['websocket'])
        event = self._event(rule)

        sent = {}

        async def fake_group_send(group, message):
            sent['group'] = group
            sent['message'] = message

        with patch('apps.analytics.tasks.get_channel_layer') as mock_get_layer:
            mock_get_layer.return_value.group_send = fake_group_send
            send_alert_notifications(event.id)

        event.refresh_from_db()
        self.assertEqual(sent['group'], ALERTS_GROUP)
        self.assertEqual(sent['message']['alert_name'], 'Dispatch alert')
        self.assertEqual(sent['message']['event_id'], event.id)
        self.assertEqual(event.dispatched_channels, ['websocket'])
        self.assertEqual(event.status, AlertEvent.Status.SENT)


class Phase9ApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.market = Market.objects.create(code='SZSE', name='Shenzhen Stock Exchange')
        self.asset = Asset.objects.create(
            market=self.market,
            symbol='000001',
            ts_code='000001.SZ',
            name='PF Asset',
        )

    def test_alert_rule_create_persists_without_owner(self):
        payload = {
            'asset': self.asset.id,
            'name': 'API price alert',
            'condition_type': AlertRule.ConditionType.PRICE_ABOVE,
            'threshold': '10.50',
            'channels': ['websocket'],
            'cooldown_minutes': 30,
            'is_active': True,
        }
        response = self.client.post('/api/v1/alerts/', payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        alert = AlertRule.objects.get(id=response.data['id'])
        self.assertEqual(alert.name, 'API price alert')
        self.assertEqual(alert.condition_type, AlertRule.ConditionType.PRICE_ABOVE)

    def test_screener_prebuilt_lists_catalog_without_credential(self):
        response = self.client.get('/api/v1/screeners/prebuilt/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data['screeners'],
            ['breakout_candidates', 'high_volume', 'overbought_oversold', 'trend_reversal'],
        )


class DashboardStockFixtures:
    """Shared seed data for the dashboard stocks endpoint.

    A mixin rather than a TestCase so subclasses do not re-run each other's
    tests the way inheriting from a TestCase would.
    """

    def setUp(self):
        self.client = APIClient()
        self.market = Market.objects.create(code='DASH', name='Dashboard Market')
        self.asset1 = Asset.objects.create(market=self.market, symbol='600111', ts_code='600111.SH', name='Alpha Corp')
        self.asset2 = Asset.objects.create(market=self.market, symbol='600222', ts_code='600222.SH', name='Beta Corp')
        self.as_of = timezone.now().date()
        IndexMembership.objects.bulk_create([
            IndexMembership(
                asset=self.asset1,
                index_code='000905.SH',
                index_name='CSI 500',
                trade_date=self.as_of,
                weight=Decimal('4.2'),
            ),
            IndexMembership(
                asset=self.asset2,
                index_code='000905.SH',
                index_name='CSI 500',
                trade_date=self.as_of,
                weight=Decimal('4.2'),
            ),
        ])

        for asset, base_price, composite_score, bottom_prob in [
            (self.asset1, Decimal('10.2'), Decimal('0.810000'), Decimal('0.760000')),
            (self.asset2, Decimal('20.4'), Decimal('0.610000'), Decimal('0.520000')),
        ]:
            FactorScore.objects.create(
                asset=asset,
                date=self.as_of,
                mode=FactorScore.FactorMode.COMPOSITE,
                pe_ttm_percentile_score=Decimal('0.300000'),
                pb_percentile_score=Decimal('0.400000'),
                roe_trend_score=Decimal('0.600000'),
                main_force_flow_score=Decimal('0.550000'),
                margin_flow_score=Decimal('0.450000'),
                technical_reversal_score=Decimal('0.700000'),
                fundamental_score=Decimal('0.400000'),
                capital_flow_score=Decimal('0.500000'),
                technical_score=Decimal('0.650000'),
                composite_score=composite_score,
                bottom_probability_score=bottom_prob,
            )
            OHLCV.objects.create(
                asset=asset,
                date=self.as_of,
                open=base_price,
                high=base_price + Decimal('0.5'),
                low=base_price - Decimal('0.4'),
                close=base_price,
                adj_close=base_price,
                volume=1000000,
                amount=base_price * Decimal('1000000'),
            )
            for indicator_type, value, parameters in [
                ('RSI', Decimal('62.50000000'), {}),
                ('MACD', Decimal('0.82000000'), {}),
                ('BBANDS', Decimal('10.20000000'), {'upper': 11.0, 'lower': 9.4, 'timeperiod': 20}),
                ('SMA', Decimal('9.90000000'), {'timeperiod': 60}),
            ]:
                TechnicalIndicator.objects.create(
                    asset=asset,
                    indicator_type=indicator_type,
                    value=value,
                    parameters=parameters,
                    timestamp=timezone.make_aware(timezone.datetime.combine(self.as_of, timezone.datetime.min.time())),
                )

        heuristic_version = ModelVersion.objects.create(
            model_type=ModelVersion.ModelType.ENSEMBLE,
            version='dashboard-heuristic-v1',
            status=ModelVersion.Status.READY,
            is_active=True,
        )
        self.lstm_version = ModelVersion.objects.create(
            model_type=ModelVersion.ModelType.LSTM,
            version='dashboard-lstm-v1',
            status=ModelVersion.Status.READY,
            is_active=True,
        )
        lightgbm_artifact = LightGBMModelArtifact.objects.create(
            horizon_days=7,
            version='dashboard-lgbm-v1',
            status=LightGBMModelArtifact.Status.READY,
            is_active=True,
        )

        PredictionResult.objects.create(
            asset=self.asset1,
            date=self.as_of,
            horizon_days=7,
            up_probability=Decimal('0.610000'),
            flat_probability=Decimal('0.210000'),
            down_probability=Decimal('0.180000'),
            confidence=Decimal('0.610000'),
            predicted_label=PredictionResult.Label.UP,
            risk_reward_ratio=Decimal('2.400000'),
            trade_score=Decimal('1.850000'),
            suggested=True,
            model_version=heuristic_version,
        )
        PredictionResult.objects.create(
            asset=self.asset2,
            date=self.as_of,
            horizon_days=7,
            up_probability=Decimal('0.410000'),
            flat_probability=Decimal('0.290000'),
            down_probability=Decimal('0.300000'),
            confidence=Decimal('0.410000'),
            predicted_label=PredictionResult.Label.FLAT,
            risk_reward_ratio=Decimal('1.100000'),
            trade_score=Decimal('0.720000'),
            suggested=False,
            model_version=heuristic_version,
        )
        PredictionResult.objects.create(
            asset=self.asset1,
            date=self.as_of,
            horizon_days=7,
            up_probability=Decimal('0.690000'),
            flat_probability=Decimal('0.180000'),
            down_probability=Decimal('0.130000'),
            confidence=Decimal('0.690000'),
            predicted_label=PredictionResult.Label.UP,
            risk_reward_ratio=Decimal('3.050000'),
            trade_score=Decimal('2.450000'),
            suggested=True,
            model_version=self.lstm_version,
        )
        PredictionResult.objects.create(
            asset=self.asset2,
            date=self.as_of,
            horizon_days=7,
            up_probability=Decimal('0.330000'),
            flat_probability=Decimal('0.420000'),
            down_probability=Decimal('0.250000'),
            confidence=Decimal('0.420000'),
            predicted_label=PredictionResult.Label.FLAT,
            risk_reward_ratio=Decimal('0.950000'),
            trade_score=Decimal('0.380000'),
            suggested=False,
            model_version=self.lstm_version,
        )
        LightGBMPrediction.objects.create(
            asset=self.asset1,
            date=self.as_of,
            horizon_days=7,
            up_probability=Decimal('0.650000'),
            flat_probability=Decimal('0.180000'),
            down_probability=Decimal('0.170000'),
            confidence=Decimal('0.650000'),
            predicted_label=LightGBMPrediction.Label.UP,
            risk_reward_ratio=Decimal('2.800000'),
            trade_score=Decimal('2.120000'),
            suggested=True,
            model_artifact=lightgbm_artifact,
        )
        LightGBMPrediction.objects.create(
            asset=self.asset2,
            date=self.as_of,
            horizon_days=7,
            up_probability=Decimal('0.380000'),
            flat_probability=Decimal('0.330000'),
            down_probability=Decimal('0.290000'),
            confidence=Decimal('0.380000'),
            predicted_label=LightGBMPrediction.Label.FLAT,
            risk_reward_ratio=Decimal('1.050000'),
            trade_score=Decimal('0.540000'),
            suggested=False,
            model_artifact=lightgbm_artifact,
        )

class Phase17DashboardStockApiTests(DashboardStockFixtures, TestCase):
    def setUp(self):
        super().setUp()
        # Only `config.settings.test` swaps in locmem. Under the development
        # settings these tests share the Redis payload cache with the running
        # server, and a warm entry answers the request before the query under
        # test is ever reached -- which reads as "the payload build stopped
        # querying TechnicalIndicator at all" rather than as a stale cache.
        cache.clear()

    def test_dashboard_stocks_returns_composite_rows(self):
        response = self.client.get('/api/v1/dashboard/stocks/?prediction_horizon=7')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 2)
        first = response.data['results'][0]
        self.assertEqual(first['asset_symbol'], '600111')
        self.assertEqual(first['heuristic_label'], 'UP')
        self.assertEqual(first['lightgbm_label'], 'UP')
        self.assertEqual(first['lstm_label'], 'UP')
        self.assertEqual(first['rsi'], '62.50000000')
        self.assertEqual(first['bb_upper'], '11.00000000')

    def test_dashboard_prefers_sma_60_over_lower_variants_in_the_same_session(self):
        # The fixtures store SMA timeperiod=60 at 9.9. Add the sibling variants the
        # indicator backfill also stores for that session: distinct('asset_id',
        # 'indicator_type') used to keep ONE arbitrary variant, and whenever it was not
        # 50 or 60 the gate below discarded it, so the board showed no SMA at all.
        session = timezone.make_aware(
            timezone.datetime.combine(self.as_of, timezone.datetime.min.time())
        )
        for period in (5, 10, 20, 50, 100, 200):
            TechnicalIndicator.objects.create(
                asset=self.asset1,
                indicator_type='SMA',
                value=Decimal('123.45678900'),
                parameters={'timeperiod': period},
                timestamp=session,
            )

        response = self.client.get('/api/v1/dashboard/stocks/?prediction_horizon=7')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        first = response.data['results'][0]
        self.assertEqual(first['asset_symbol'], '600111')
        self.assertEqual(first['sma_60'], '9.90000000')

    def test_dashboard_stocks_filters_and_orders_rows(self):
        response = self.client.get('/api/v1/dashboard/stocks/?prediction_horizon=7&model_family=lightgbm&suggested_only=true&ordering=-lightgbm_trade_score&search=alpha')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['asset_symbol'], '600111')

    def test_dashboard_stocks_filters_lstm_without_mixing_heuristic_rows(self):
        response = self.client.get('/api/v1/dashboard/stocks/?prediction_horizon=7&model_family=lstm&suggested_only=true')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        result = response.data['results'][0]
        self.assertEqual(result['asset_symbol'], '600111')
        self.assertEqual(result['heuristic_label'], 'UP')
        self.assertEqual(result['heuristic_up_probability'], '0.610000')
        self.assertEqual(result['lstm_label'], 'UP')
        self.assertEqual(result['lstm_up_probability'], '0.690000')

    def test_dashboard_stocks_candidate_filter_honors_exact_small_page_size(self):
        response = self.client.get(
            '/api/v1/dashboard/stocks/'
            '?prediction_source=heuristic&candidate_mode=top_n&top_n=1&top_n_metric=up_prob_7d'
            '&up_threshold=0&page_size=1'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['page_size'], 1)
        result = response.data['results'][0]
        self.assertEqual(result['candidate_rank'], 1)
        self.assertIsNotNone(result['candidate_rank_value'])

    def test_dashboard_indicator_lookup_is_windowed(self):
        """The per-asset indicator lookup must stay inside its index.

        ``timestamp__date__lte`` is a function-wrapped predicate, so Postgres could
        not use the (asset, timestamp, indicator_type) index and had to sort every
        historical indicator row for every asset on the page: 151.7s measured for a
        500-asset universe, which is the whole cold Indicator Board timeout.
        """
        captured = []
        original = TechnicalIndicator.objects.filter

        def spy(*args, **kwargs):
            captured.append(kwargs)
            return original(*args, **kwargs)

        with patch.object(TechnicalIndicator.objects, 'filter', side_effect=spy):
            response = self.client.get('/api/v1/dashboard/stocks/?prediction_horizon=7&page_size=120')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(captured, 'the payload build stopped querying TechnicalIndicator at all')
        for kwargs in captured:
            self.assertNotIn('timestamp__date__lte', kwargs)
            self.assertIn('timestamp__gte', kwargs)
            self.assertIn('timestamp__lte', kwargs)

        rsi = response.data['results'][0]['rsi']
        self.assertEqual(rsi, '62.50000000')

    def test_dashboard_stocks_pages_the_universe_in_sql(self):
        """The unfiltered board must assemble one page, not the whole universe.

        Every per-asset lookup in the payload is a DISTINCT ON keyed on asset_id,
        so its cost is the number of ids handed to it. Materializing the universe
        before truncating made the Indicator Board's unfiltered request scan 500
        assets to return 120 -- 2.5s cold, which leaves nothing for the browser.
        """
        captured = []
        original = TechnicalIndicator.objects.filter

        def spy(*args, **kwargs):
            captured.append(list(kwargs.get('asset_id__in') or []))
            return original(*args, **kwargs)

        with patch.object(TechnicalIndicator.objects, 'filter', side_effect=spy):
            first_page = self.client.get('/api/v1/dashboard/stocks/?prediction_horizon=7&page_size=1')
            second_page = self.client.get('/api/v1/dashboard/stocks/?prediction_horizon=7&page_size=1&page=2')

        self.assertEqual(first_page.data['count'], 2)
        self.assertEqual(second_page.data['count'], 2)
        self.assertEqual([row['asset_symbol'] for row in first_page.data['results']], ['600111'])
        self.assertEqual([row['asset_symbol'] for row in second_page.data['results']], ['600222'])
        self.assertEqual(len(captured), 2)
        for asset_ids in captured:
            self.assertEqual(len(asset_ids), 1, 'the page slice never reached the per-asset lookups')

    @patch('apps.backtest.tasks._predict_with_lstm')
    def test_dashboard_stocks_lstm_candidates_read_stored_rows_without_inferring(self, mock_predict_with_lstm):
        mock_predict_with_lstm.side_effect = AssertionError('a dashboard request must not run model inference')
        response = self.client.get(
            '/api/v1/dashboard/stocks/'
            '?prediction_source=lstm&candidate_mode=top_n&top_n=1&top_n_metric=up_prob_7d'
            '&up_threshold=0&page_size=1'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        result = response.data['results'][0]
        self.assertEqual(result['asset_symbol'], '600111')
        self.assertEqual(result['candidate_rank'], 1)
        self.assertEqual(result['candidate_rank_value'], '0.69000000')
        self.assertEqual(result['lstm_up_probability'], '0.690000')
        self.assertEqual(result['lstm_trade_score'], '2.450000')
        self.assertEqual(result['lstm_risk_reward_ratio'], '3.050000')
        mock_predict_with_lstm.assert_not_called()


class Phase8IndicatorTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.market = Market.objects.create(code='BSE', name='Beijing Stock Exchange')
        self.asset = Asset.objects.create(
            market=self.market,
            symbol='830001',
            ts_code='830001.BJ',
            name='Phase8 Asset',
        )
        today = timezone.now().date()
        fixture_dates = []
        for i, close in enumerate([10.0, 10.8, 11.2, 10.6, 11.5, 11.0], start=1):
            day = today - timedelta(days=i)
            fixture_dates.append(day)
            OHLCV.objects.create(
                asset=self.asset,
                date=day,
                open=Decimal(str(close - 0.2)),
                high=Decimal(str(close + 0.4)),
                low=Decimal(str(close - 0.5)),
                close=Decimal(str(close)),
                adj_close=Decimal(str(close)),
                volume=900000 + i * 1000,
                amount=Decimal(str((900000 + i * 1000) * close)),
            )
        # FIB_RET needs its lookback window resolvable against the official calendar;
        # without these rows the guard skips the indicator and nothing is written.
        _seed_trading_calendar(self.asset, fixture_dates)

    def test_calculate_fibonacci_retracement_creates_indicator(self):
        calculate_fibonacci_retracement_for_asset(self.asset.id, lookback_days=5)

        fib = TechnicalIndicator.objects.filter(asset=self.asset, indicator_type='FIB_RET').first()
        self.assertIsNotNone(fib)
        self.assertIn('levels', fib.parameters)
        self.assertIn('0.618', fib.parameters['levels'])

    def test_fibonacci_retracement_is_idempotent(self):
        """Re-running must update, not insert.

        The payload carries high/low/range/levels/close, so the old payload-keyed
        get_or_create never matched the row it wrote and every run added another one.
        """
        calculate_fibonacci_retracement_for_asset(self.asset.id, lookback_days=5)
        calculate_fibonacci_retracement_for_asset(self.asset.id, lookback_days=5)

        rows = TechnicalIndicator.objects.filter(asset=self.asset, indicator_type='FIB_RET')
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.first().param_key, 'lookback_days=5')
        self.assertIn('levels', rows.first().parameters)

    def test_bollinger_bands_is_idempotent(self):
        from apps.analytics.tasks import calculate_bollinger_bands_for_asset

        # The class fixture seeds six bars, so use a period it can actually resolve.
        calculate_bollinger_bands_for_asset(self.asset.id, timeperiod=3)
        calculate_bollinger_bands_for_asset(self.asset.id, timeperiod=3)

        rows = TechnicalIndicator.objects.filter(asset=self.asset, indicator_type='BBANDS')
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.first().param_key, 'nbdevdn=2,nbdevup=2,timeperiod=3')
        # The payload still carries the bands consumers read.
        self.assertIn('upper', rows.first().parameters)
        self.assertIn('lower', rows.first().parameters)

    def test_stochastic_is_idempotent(self):
        from apps.analytics.tasks import calculate_stochastic_for_asset

        # The class fixture seeds six bars; the task needs
        # max(fastk_period, slowk_period) + slowd_period of them.
        calculate_stochastic_for_asset(
            self.asset.id, fastk_period=3, slowk_period=1, slowd_period=1
        )
        calculate_stochastic_for_asset(
            self.asset.id, fastk_period=3, slowk_period=1, slowd_period=1
        )

        rows = TechnicalIndicator.objects.filter(asset=self.asset, indicator_type='STOCH')
        self.assertEqual(rows.count(), 1)
        self.assertEqual(
            rows.first().param_key, 'fastk_period=3,slowd_period=1,slowk_period=1'
        )
        # Computed outputs live in .value; the payload stays inputs-only so the
        # canonical key can never embed the row's own result.
        self.assertEqual(
            set(rows.first().parameters), {'fastk_period', 'slowk_period', 'slowd_period'}
        )

    def test_adx_is_idempotent(self):
        from apps.analytics.tasks import calculate_adx_for_asset

        # ADX needs len(df) >= 2 * timeperiod.
        calculate_adx_for_asset(self.asset.id, timeperiod=2)
        calculate_adx_for_asset(self.asset.id, timeperiod=2)

        rows = TechnicalIndicator.objects.filter(asset=self.asset, indicator_type='ADX')
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.first().param_key, 'timeperiod=2')
        self.assertEqual(set(rows.first().parameters), {'timeperiod'})

    @patch('apps.analytics.views.calculate_fibonacci_retracement_for_asset.delay')
    def test_recalculate_endpoint_queues_with_custom_params(self, mock_delay):
        payload = {
            'asset_id': self.asset.id,
            'indicator_type': 'FIB_RET',
            'params': {'lookback_days': 30},
        }

        response = self.client.post('/api/v1/indicators/recalculate/', payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        mock_delay.assert_called_once_with(asset_id=self.asset.id, lookback_days=30)


def _seed_trading_calendar(asset, dates):
    """Seed open ``ExchangeTradingCalendar`` rows for ``dates`` on the asset's exchange.

    The freshness guards in ``technical_staleness`` resolve trading dates from the
    official calendar and never infer them from OHLCV row counts. A fixture that
    creates OHLCV without matching calendar rows therefore produces no indicator or
    signal at all -- ``latest_official_trade_date`` returns ``None`` and the guard
    skips the row silently.

    Any test building OHLCV inline rather than through ``_make_ohlcv_sequence`` must
    call this. The exchange code comes from the production ``asset_exchange_code``
    helper so the seeded rows cannot diverge from what the guard queries.
    """
    exchange_code = asset_exchange_code(asset)
    for day in dates:
        ExchangeTradingCalendar.objects.get_or_create(
            exchange_code=exchange_code,
            trade_date=day,
            defaults=dict(is_open=True),
        )


def _make_ohlcv_sequence(asset, prices, base_date=None, volume=1000000):
    """Helper: create OHLCV rows from a list of (close) prices, most-recent last.

    Dates are business days ending at or before ``base_date``, and a matching open
    ``ExchangeTradingCalendar`` row is seeded for each one. Both halves are required:

    The freshness guards in ``technical_staleness`` resolve trading dates from the
    official calendar, never from OHLCV. With no calendar rows,
    ``latest_official_trade_date`` returns ``None``, the guard cannot establish a
    current trading date, and no indicator or signal row is written at all.

    Consecutive *calendar* dates would still breach the tight interior-gap budgets
    once weekends count as gaps -- ``SMA(5)`` allows a maximum gap of 2 trading
    days -- so the sequence skips Saturdays and Sundays.

    The exchange code is derived with the production helper rather than hardcoded,
    so the seeded calendar always matches what the guard looks up.
    """
    if base_date is None:
        base_date = timezone.now().date()
    count = len(prices)

    trading_days = []
    cursor = base_date
    while len(trading_days) < count:
        if cursor.weekday() < 5:
            trading_days.append(cursor)
        cursor -= datetime.timedelta(days=1)
    trading_days.reverse()

    _seed_trading_calendar(asset, trading_days)

    for day, close in zip(trading_days, prices):
        OHLCV.objects.get_or_create(
            asset=asset,
            date=day,
            defaults=dict(
                open=Decimal(str(close)),
                high=Decimal(str(close * 1.01)),
                low=Decimal(str(close * 0.99)),
                close=Decimal(str(close)),
                adj_close=Decimal(str(close)),
                volume=volume,
                amount=Decimal(str(close * volume)),
            ),
        )

    return trading_days


class Phase10SignalTests(TestCase):
    """Tests for Phase 10 technical signal detection tasks and the signals API."""

    def setUp(self):
        self.client = APIClient()
        self.market = Market.objects.create(code='P10MKT', name='Phase10 Market')
        self.asset = Asset.objects.create(
            market=self.market, symbol='P10001', ts_code='P10001.SH', name='Phase10 Asset',
        )

    def test_calculate_rsi_for_asset_ignores_future_dated_ohlcv_rows(self):
        as_of = datetime.date(2024, 4, 30)
        prices = [10.0 + (index * 0.1) for index in range(30)]
        _make_ohlcv_sequence(self.asset, prices, base_date=as_of)
        OHLCV.objects.create(
            asset=self.asset,
            date=as_of + datetime.timedelta(days=1),
            open=Decimal('99.0'),
            high=Decimal('101.0'),
            low=Decimal('98.0'),
            close=Decimal('100.0'),
            adj_close=Decimal('100.0'),
            volume=1000000,
            amount=Decimal('100000000.0'),
        )

        with patch(
            'apps.analytics.tasks.timezone.now',
            return_value=timezone.make_aware(datetime.datetime(2024, 4, 30, 16, 0, 0)),
        ):
            calculate_rsi_for_asset(self.asset.id)

        indicator = TechnicalIndicator.objects.get(asset=self.asset, indicator_type='RSI')
        self.assertEqual(timezone.localtime(indicator.timestamp).date(), as_of)
        self.assertFalse(
            TechnicalIndicator.objects.filter(
                asset=self.asset,
                indicator_type='RSI',
                timestamp__date=as_of + datetime.timedelta(days=1),
            ).exists()
        )

    # ------------------------------------------------------------------
    # MA signals
    # ------------------------------------------------------------------
    def test_golden_cross_creates_signal(self):
        """65 days of flat price then a spike on the last day triggers a golden cross."""
        prices = [10.0] * 64 + [15.0]
        _make_ohlcv_sequence(self.asset, prices)
        calculate_ma_signals_for_asset(self.asset.id)
        self.assertTrue(
            SignalEvent.objects.filter(asset=self.asset, signal_type='GOLDEN_CROSS').exists()
        )

    def test_death_cross_creates_signal(self):
        """65 days of high price then a sharp drop on the last day triggers a death cross."""
        prices = [15.0] * 64 + [10.0]
        _make_ohlcv_sequence(self.asset, prices)
        calculate_ma_signals_for_asset(self.asset.id)
        self.assertTrue(
            SignalEvent.objects.filter(asset=self.asset, signal_type='DEATH_CROSS').exists()
        )

    # ------------------------------------------------------------------
    # Bollinger Band signals
    # ------------------------------------------------------------------
    def test_bb_squeeze_creates_signal(self):
        """Very narrow price range → bandwidth < 5% → BB_SQUEEZE."""
        # 40 days of price ≈ 10.0 with tiny variation (std dev ≈ 0)
        prices = [10.0 + (i % 2) * 0.001 for i in range(40)]
        _make_ohlcv_sequence(self.asset, prices)
        calculate_bollinger_signals_for_asset(self.asset.id)
        self.assertTrue(
            SignalEvent.objects.filter(asset=self.asset, signal_type='BB_SQUEEZE').exists()
        )

    def test_bb_breakout_up_creates_signal(self):
        """Close above upper Bollinger Band → BB_BREAKOUT_UP."""
        # 35 days near 10, then a spike to 20 (far above upper band)
        prices = [10.0] * 34 + [20.0]
        _make_ohlcv_sequence(self.asset, prices)
        calculate_bollinger_signals_for_asset(self.asset.id)
        self.assertTrue(
            SignalEvent.objects.filter(asset=self.asset, signal_type='BB_BREAKOUT_UP').exists()
        )

    # ------------------------------------------------------------------
    # Volume signals
    # ------------------------------------------------------------------
    def test_volume_spike_creates_signal(self):
        """Last-day volume 3x the 20-day average → VOLUME_SPIKE."""
        prices = [10.0] * 25
        _make_ohlcv_sequence(self.asset, prices, volume=1000)
        # Override the last row's volume to create a spike
        latest = OHLCV.objects.filter(asset=self.asset).order_by('-date').first()
        latest.volume = 3000
        latest.save()
        calculate_volume_signals_for_asset(self.asset.id)
        self.assertTrue(
            SignalEvent.objects.filter(asset=self.asset, signal_type='VOLUME_SPIKE').exists()
        )

    # ------------------------------------------------------------------
    # Momentum signals
    # ------------------------------------------------------------------
    def test_momentum_up_5d_creates_signal(self):
        """Price rises > 5% in 5 days → MOMENTUM_UP_5D."""
        # 21 days at 10, then 5 days at 11 (10% rise)
        prices = [10.0] * 21 + [11.0] * 5
        _make_ohlcv_sequence(self.asset, prices)
        calculate_momentum_signals_for_asset(self.asset.id)
        self.assertTrue(
            SignalEvent.objects.filter(asset=self.asset, signal_type='MOMENTUM_UP_5D').exists()
        )
        # MOM_5D TechnicalIndicator should also be stored
        self.assertTrue(
            TechnicalIndicator.objects.filter(asset=self.asset, indicator_type='MOM_5D').exists()
        )

    def test_momentum_down_5d_creates_signal(self):
        """Price falls > 5% in 5 days → MOMENTUM_DOWN_5D."""
        prices = [11.0] * 21 + [10.0] * 5
        _make_ohlcv_sequence(self.asset, prices)
        calculate_momentum_signals_for_asset(self.asset.id)
        self.assertTrue(
            SignalEvent.objects.filter(asset=self.asset, signal_type='MOMENTUM_DOWN_5D').exists()
        )

    def test_calculate_rs_scores_for_all_assets_creates_high_rs_score_for_top_bucket(self):
        assets = [self.asset]
        for asset_index in range(1, 5):
            assets.append(
                Asset.objects.create(
                    market=self.market,
                    symbol=f'P11{asset_index:03d}',
                    ts_code=f'P11{asset_index:03d}.SH',
                    name=f'Phase10 RS Asset {asset_index}',
                )
            )

        # RS_SCORE requires an exact 20-trading-day anchor, i.e. 21 window points,
        # resolved from the official exchange calendar -- assets missing the current
        # date, the anchor date, or any interior session are excluded from the day's
        # ranking. The helper generates business days and seeds matching open
        # calendar rows; 21 consecutive calendar days would not work, since
        # 2024-02-01..02-21 contains only 15 weekdays. The generated dates are
        # identical for every asset, so the last binding is the shared window.
        as_of = timezone.datetime(2024, 2, 21).date()
        for asset_index, asset in enumerate(assets, start=1):
            prices = [10.0 + (asset_index * 0.05 * offset) for offset in range(21)]
            trade_dates = _make_ohlcv_sequence(asset, prices, base_date=as_of, volume=1000)

        IndexMembership.objects.bulk_create([
            IndexMembership(
                asset=asset,
                index_code='000905.SH',
                index_name='CSI 500',
                trade_date=trade_dates[-1],
                weight=Decimal('4.2'),
            )
            for asset in assets
        ])

        with patch('apps.analytics.tasks.timezone.now', return_value=timezone.make_aware(datetime.datetime(2024, 2, 21, 16, 0, 0))):
            calculate_rs_scores_for_all_assets()

        self.assertEqual(
            TechnicalIndicator.objects.filter(
                timestamp__date=trade_dates[-1],
                indicator_type='RS_SCORE',
            ).count(),
            5,
        )
        self.assertEqual(
            SignalEvent.objects.filter(
                timestamp__date=trade_dates[-1],
                signal_type='HIGH_RS_SCORE',
            ).count(),
            1,
        )

    def test_calculate_rs_scores_for_all_assets_ignores_future_dated_ohlcv_rows(self):
        peer_asset = Asset.objects.create(
            market=self.market,
            symbol='P10200',
            ts_code='P10200.SH',
            name='Phase10 Peer Asset',
        )

        as_of = datetime.date(2024, 2, 21)
        # Same 21-trading-day requirement as the other RS_SCORE tests. The peer's
        # steeper trajectory is what the ranking assertion below checks.
        self_prices = [10.0 + (0.01 * offset) for offset in range(21)]
        peer_prices = [10.0 + (0.10 * offset) for offset in range(21)]
        _make_ohlcv_sequence(self.asset, self_prices, base_date=as_of, volume=1000)
        _make_ohlcv_sequence(peer_asset, peer_prices, base_date=as_of, volume=1000)

        # Deliberately outside the seeded calendar window: this row must be ignored.
        OHLCV.objects.create(
            asset=self.asset,
            date=as_of + datetime.timedelta(days=1),
            open=Decimal('49.5'),
            high=Decimal('50.5'),
            low=Decimal('49.0'),
            close=Decimal('50.0'),
            adj_close=Decimal('50.0'),
            volume=1000,
            amount=Decimal('50000.0'),
        )

        IndexMembership.objects.bulk_create([
            IndexMembership(
                asset=self.asset,
                index_code='000905.SH',
                index_name='CSI 500',
                trade_date=as_of,
                weight=Decimal('4.2'),
            ),
            IndexMembership(
                asset=peer_asset,
                index_code='000905.SH',
                index_name='CSI 500',
                trade_date=as_of,
                weight=Decimal('4.2'),
            ),
        ])

        with patch(
            'apps.analytics.tasks.timezone.now',
            return_value=timezone.make_aware(datetime.datetime(2024, 2, 21, 16, 0, 0)),
        ):
            calculate_rs_scores_for_all_assets()

        ranked_rows = list(
            TechnicalIndicator.objects.filter(
                timestamp__date=as_of,
                indicator_type='RS_SCORE',
            ).select_related('asset').order_by('-value', 'asset__ts_code')
        )
        self.assertEqual(len(ranked_rows), 2)
        self.assertEqual(ranked_rows[0].asset, peer_asset)
        self.assertTrue(
            SignalEvent.objects.filter(
                asset=peer_asset,
                timestamp__date=as_of,
                signal_type='HIGH_RS_SCORE',
            ).exists()
        )

    def test_calculate_rs_scores_for_all_assets_filters_to_point_in_time_union_when_membership_exists(self):
        assets = [self.asset]
        for asset_index in range(1, 5):
            assets.append(
                Asset.objects.create(
                    market=self.market,
                    symbol=f'P12{asset_index:03d}',
                    ts_code=f'P12{asset_index:03d}.SH',
                    name=f'Phase10 PIT RS Asset {asset_index}',
                )
            )

        # As above: 21 trading days ending at as_of, with the official calendar
        # seeded, so the point-in-time union filter is what limits the result to the
        # two assets holding membership rather than the window being unsatisfiable.
        as_of = timezone.datetime(2024, 2, 21).date()
        for asset_index, asset in enumerate(assets, start=1):
            prices = [10.0 + (asset_index * 0.05 * offset) for offset in range(21)]
            trade_dates = _make_ohlcv_sequence(asset, prices, base_date=as_of, volume=1000)

        IndexMembership.objects.create(
            asset=assets[-1],
            index_code='000905.SH',
            index_name='CSI 500',
            trade_date=trade_dates[-1],
            weight=Decimal('4.2'),
        )
        IndexMembership.objects.create(
            asset=assets[-2],
            index_code='000905.SH',
            index_name='CSI 500',
            trade_date=trade_dates[-1],
            weight=Decimal('2.1'),
        )

        with patch('apps.analytics.tasks.timezone.now', return_value=timezone.make_aware(datetime.datetime(2024, 2, 21, 16, 0, 0))):
            calculate_rs_scores_for_all_assets()

        self.assertEqual(
            TechnicalIndicator.objects.filter(
                timestamp__date=trade_dates[-1],
                indicator_type='RS_SCORE',
            ).count(),
            2,
        )
        self.assertEqual(
            SignalEvent.objects.filter(
                timestamp__date=trade_dates[-1],
                signal_type='HIGH_RS_SCORE',
            ).count(),
            1,
        )
        self.assertTrue(
            TechnicalIndicator.objects.filter(
                asset=assets[-1],
                timestamp__date=trade_dates[-1],
                indicator_type='RS_SCORE',
            ).exists()
        )
        self.assertFalse(
            TechnicalIndicator.objects.filter(
                asset=assets[0],
                timestamp__date=trade_dates[-1],
                indicator_type='RS_SCORE',
            ).exists()
        )

    def test_calculate_rs_scores_for_all_assets_raises_when_required_pit_membership_is_missing(self):
        trade_date = timezone.datetime(2024, 2, 21).date()
        for offset in range(21):
            current_date = trade_date - datetime.timedelta(days=20 - offset)
            OHLCV.objects.create(
                asset=self.asset,
                date=current_date,
                open=Decimal('10.0'),
                high=Decimal('10.1'),
                low=Decimal('9.9'),
                close=Decimal('10.0'),
                adj_close=Decimal('10.0'),
                volume=1000,
                amount=Decimal('10000'),
            )

        with patch('apps.analytics.tasks.timezone.now', return_value=timezone.make_aware(datetime.datetime(2024, 2, 21, 16, 0, 0))):
            with self.assertRaisesMessage(
                PITMembershipCoverageError,
                'missing point-in-time membership coverage for 000905.SH on 2024-02-21',
            ):
                calculate_rs_scores_for_all_assets()

    # ------------------------------------------------------------------
    # API endpoint tests
    # ------------------------------------------------------------------
    def test_signals_list_returns_results(self):
        ts = timezone.now()
        SignalEvent.objects.create(
            asset=self.asset,
            signal_type='GOLDEN_CROSS',
            timestamp=ts,
            description='Test signal',
        )
        response = self.client.get('/api/v1/signals/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(response.data['count'], 1)

    def test_signals_recent_endpoint(self):
        ts = timezone.now() - timedelta(days=2)
        old_ts = timezone.now() - timedelta(days=30)
        SignalEvent.objects.create(
            asset=self.asset, signal_type='GOLDEN_CROSS', timestamp=ts, description='Recent',
        )
        SignalEvent.objects.create(
            asset=self.asset, signal_type='DEATH_CROSS', timestamp=old_ts, description='Old',
        )
        response = self.client.get('/api/v1/signals/recent/?days=7')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        symbols = [r['signal_type'] for r in response.data['results']]
        self.assertIn('GOLDEN_CROSS', symbols)
        self.assertNotIn('DEATH_CROSS', symbols)

    def test_signals_filter_by_signal_type(self):
        ts = timezone.now()
        SignalEvent.objects.create(
            asset=self.asset, signal_type='GOLDEN_CROSS', timestamp=ts,
        )
        SignalEvent.objects.create(
            asset=self.asset, signal_type='BB_SQUEEZE',
            timestamp=ts - timedelta(minutes=1),
        )
        response = self.client.get('/api/v1/signals/?signal_type=GOLDEN_CROSS')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        for item in response.data['results']:
            self.assertEqual(item['signal_type'], 'GOLDEN_CROSS')

    @patch('apps.analytics.views.calculate_signals_for_all_assets.delay')
    def test_signals_recalculate_endpoint(self, mock_delay):
        response = self.client.post('/api/v1/signals/recalculate/')
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        mock_delay.assert_called_once()


class FanOutNarrowingTests(TestCase):
    """``ts_codes`` narrows the two fan-outs; ``None`` keeps them universe-wide.

    The same function serves the manual recalculate endpoints (which pass nothing and
    must stay complete) and the daily post-sync chain (which passes the dispatcher's
    current union so a night stops paying ~17,000 publications). Getting the ``None``
    branch wrong is the expensive direction: the UI button would quietly refresh a
    subset, and nothing in the result would say so.
    """

    INDICATOR_FAN_OUT_TASKS = (
        'calculate_rsi_for_asset',
        'calculate_macd_for_asset',
        'calculate_bollinger_bands_for_asset',
        'calculate_sma_for_asset',
        'calculate_ema_for_asset',
        'calculate_stochastic_for_asset',
        'calculate_adx_for_asset',
        'calculate_obv_for_asset',
        'calculate_fibonacci_retracement_for_asset',
    )
    SIGNAL_FAN_OUT_TASKS = (
        'calculate_ma_signals_for_asset',
        'calculate_bollinger_signals_for_asset',
        'calculate_volume_signals_for_asset',
        'calculate_momentum_signals_for_asset',
        'calculate_reversal_signals_for_asset',
    )

    @classmethod
    def setUpTestData(cls):
        cls.market = Market.objects.create(code='NAR', name='Narrowing Market')
        cls.kept = Asset.objects.create(
            market=cls.market, symbol='600001', ts_code='600001.SH', name='Kept Asset',
        )
        cls.dropped = Asset.objects.create(
            market=cls.market, symbol='600002', ts_code='600002.SH', name='Dropped Asset',
        )
        # The fan-out with no ts_codes enumerates every asset; drop the suite sentinel
        # so the expected set is exactly this fixture (rolled back with the class).
        remove_st_sentinel()

    def _capture_delays(self, names):
        mocks = {}
        for name in names:
            patcher = patch(f'apps.analytics.tasks.{name}.delay')
            mocks[name] = patcher.start()
            self.addCleanup(patcher.stop)
        return mocks

    def _capture_rs_delay(self):
        patcher = patch('apps.analytics.tasks.calculate_rs_scores_for_all_assets.delay')
        mock = patcher.start()
        self.addCleanup(patcher.stop)
        return mock

    def test_indicator_fan_out_narrows_to_the_single_matching_asset(self):
        fan_out = self._capture_delays(self.INDICATOR_FAN_OUT_TASKS)

        calculate_indicators_for_all_assets(ts_codes=['600001.SH'], target_date='2026-04-25')

        for name, mock in fan_out.items():
            self.assertEqual(
                [call.kwargs['asset_id'] for call in mock.call_args_list], [self.kept.id], name,
            )

    def test_indicator_fan_out_without_ts_codes_covers_the_whole_table(self):
        fan_out = self._capture_delays(self.INDICATOR_FAN_OUT_TASKS)

        calculate_indicators_for_all_assets()

        for name, mock in fan_out.items():
            self.assertEqual(
                sorted(call.kwargs['asset_id'] for call in mock.call_args_list),
                sorted([self.kept.id, self.dropped.id]),
                name,
            )

    def test_signal_fan_out_narrows_to_the_single_matching_asset(self):
        fan_out = self._capture_delays(self.SIGNAL_FAN_OUT_TASKS)
        self._capture_rs_delay()

        calculate_signals_for_all_assets(ts_codes=['600001.SH'], target_date='2026-04-25')

        for name, mock in fan_out.items():
            self.assertEqual(
                [call.args for call in mock.call_args_list], [(self.kept.id,)], name,
            )

    def test_signal_fan_out_without_ts_codes_covers_the_whole_table(self):
        fan_out = self._capture_delays(self.SIGNAL_FAN_OUT_TASKS)
        self._capture_rs_delay()

        calculate_signals_for_all_assets()

        for name, mock in fan_out.items():
            self.assertEqual(
                sorted(call.args[0] for call in mock.call_args_list),
                sorted([self.kept.id, self.dropped.id]),
                name,
            )

    def test_signal_fan_out_forwards_the_target_date_to_the_rs_step(self):
        self._capture_delays(self.SIGNAL_FAN_OUT_TASKS)
        rs_delay = self._capture_rs_delay()

        calculate_signals_for_all_assets(target_date='2026-04-25')

        # RS is the one signal that has to be told which day it is ranking: it is
        # cross-asset, so it cannot read the as-of off the bars. Dropping the date at
        # this hop is how a historical replay ends up ranking today's cross-section.
        rs_delay.assert_called_once_with(target_date='2026-04-25')

    def test_signal_fan_out_without_a_date_leaves_rs_to_resolve_the_session_itself(self):
        self._capture_delays(self.SIGNAL_FAN_OUT_TASKS)
        rs_delay = self._capture_rs_delay()

        calculate_signals_for_all_assets()

        rs_delay.assert_called_once_with(target_date=None)


class TechnicalIndicatorBackfillCommandTests(TestCase):
    def setUp(self):
        self.market = Market.objects.create(code='BTI', name='Backfill Test Market')
        self.asset = Asset.objects.create(
            market=self.market,
            symbol='600123',
            ts_code='600123.SH',
            name='Backfill Test Asset',
        )
        self.base_date = timezone.datetime(2024, 4, 30).date()
        prices = [10.0 + (index * 0.1) for index in range(80)]
        trading_days = _make_ohlcv_sequence(
            self.asset, prices, base_date=self.base_date, volume=100000,
        )
        # Window spans the last five *trading* days. Because 2024-04-30 is a
        # Tuesday, those five sessions run Wed 04-24 through Tue 04-30 -- seven
        # calendar days, straddling a weekend. Deriving the bounds from the
        # generated dates keeps every expectation below deterministic and stops
        # them silently assuming one row per calendar day.
        self.trading_days = trading_days
        self.start_date = trading_days[-5]
        self.end_date = trading_days[-1]

    def test_backfill_technical_indicators_persists_default_non_rs_history(self):
        output = StringIO()
        call_command(
            'backfill_technical_indicators',
            start_date=self.start_date.isoformat(),
            end_date=self.end_date.isoformat(),
            symbols=self.asset.symbol,
            stdout=output,
        )

        self.assertIn('processed_assets=1', output.getvalue())
        self.assertFalse(
            TechnicalIndicator.objects.filter(
                asset=self.asset,
                timestamp__date__gte=self.start_date,
                timestamp__date__lte=self.end_date,
                indicator_type='RS_SCORE',
            ).exists()
        )

        expected_indicator_types = {
            'ADX', 'BBANDS', 'EMA', 'FIB_RET', 'MACD', 'MOM_10D',
            'MOM_20D', 'MOM_5D', 'OBV', 'REALIZED_VOLATILITY_5D',
            'RELATIVE_VOLUME_20D', 'RELATIVE_VOLUME_5D', 'RETURN_10D',
            'RETURN_3D', 'RETURN_5D', 'RSI', 'SMA', 'STOCH',
        }
        self.assertEqual(
            set(
                TechnicalIndicator.objects.filter(
                    asset=self.asset,
                    timestamp__date__gte=self.start_date,
                    timestamp__date__lte=self.end_date,
                ).values_list('indicator_type', flat=True)
            ),
            expected_indicator_types,
        )
        self.assertEqual(
            set(
                TechnicalIndicator.objects.filter(
                    asset=self.asset,
                    indicator_type='RSI',
                    timestamp__date__gte=self.start_date,
                    timestamp__date__lte=self.end_date,
                ).values_list('timestamp__date', flat=True)
            ),
            # The window holds five *trading* days, which straddle a weekend, so the
            # expected dates come from the generated sequence rather than from five
            # consecutive calendar days.
            set(self.trading_days[-5:]),
        )
        self.assertEqual(
            set(
                TechnicalIndicator.objects.filter(
                    asset=self.asset,
                    indicator_type='FIB_RET',
                    timestamp__date__gte=self.start_date,
                    timestamp__date__lte=self.end_date,
                ).values_list('timestamp__date', flat=True)
            ),
            # The window holds five *trading* days, which straddle a weekend, so the
            # expected dates come from the generated sequence rather than from five
            # consecutive calendar days.
            set(self.trading_days[-5:]),
        )

    def test_backfill_technical_indicators_persists_precomputed_metric_rows(self):
        call_command(
            'backfill_technical_indicators',
            start_date=self.start_date.isoformat(),
            end_date=self.end_date.isoformat(),
            symbols=self.asset.symbol,
        )

        closes = [
            float(value)
            for value in OHLCV.objects.filter(asset=self.asset).order_by('date').values_list('close', flat=True)
        ]
        returns = [((closes[index] / closes[index - 1]) - 1.0) for index in range(1, len(closes))]
        expected_return_3d = (closes[-1] / closes[-4]) - 1.0
        expected_return_5d = (closes[-1] / closes[-6]) - 1.0
        expected_return_10d = (closes[-1] / closes[-11]) - 1.0
        expected_realized_volatility_5d = (
            sum((value - (sum(returns[-5:]) / 5.0)) ** 2 for value in returns[-5:]) / 5.0
        ) ** 0.5

        self.assertAlmostEqual(
            float(TechnicalIndicator.objects.get(asset=self.asset, indicator_type='RETURN_3D', timestamp__date=self.end_date).value),
            expected_return_3d,
        )
        self.assertAlmostEqual(
            float(TechnicalIndicator.objects.get(asset=self.asset, indicator_type='RETURN_5D', timestamp__date=self.end_date).value),
            expected_return_5d,
        )
        self.assertAlmostEqual(
            float(TechnicalIndicator.objects.get(asset=self.asset, indicator_type='RETURN_10D', timestamp__date=self.end_date).value),
            expected_return_10d,
        )
        self.assertAlmostEqual(
            float(TechnicalIndicator.objects.get(asset=self.asset, indicator_type='RELATIVE_VOLUME_5D', timestamp__date=self.end_date).value),
            1.0,
        )
        self.assertAlmostEqual(
            float(TechnicalIndicator.objects.get(asset=self.asset, indicator_type='RELATIVE_VOLUME_20D', timestamp__date=self.end_date).value),
            1.0,
        )
        self.assertAlmostEqual(
            float(TechnicalIndicator.objects.get(asset=self.asset, indicator_type='REALIZED_VOLATILITY_5D', timestamp__date=self.end_date).value),
            expected_realized_volatility_5d,
        )

        bbands = TechnicalIndicator.objects.filter(
            asset=self.asset,
            indicator_type='BBANDS',
            timestamp__date=self.end_date,
        ).first()
        self.assertIsNotNone(bbands)
        self.assertIn('upper', bbands.parameters)
        self.assertIn('middle', bbands.parameters)
        self.assertIn('lower', bbands.parameters)
        self.assertEqual(Decimal(str(bbands.parameters['middle'])), bbands.value)

    def test_backfill_technical_indicators_supports_large_obv_values(self):
        large_volume_asset = Asset.objects.create(
            market=self.market,
            symbol='600456',
            ts_code='600456.SH',
            name='Large Volume Asset',
        )
        prices = [10.0 + (index * 0.1) for index in range(80)]
        _make_ohlcv_sequence(large_volume_asset, prices, base_date=self.base_date, volume=1_000_000_000)

        call_command(
            'backfill_technical_indicators',
            start_date=self.start_date.isoformat(),
            end_date=self.end_date.isoformat(),
            symbols=large_volume_asset.symbol,
        )

        obv_values = list(
            TechnicalIndicator.objects.filter(
                asset=large_volume_asset,
                indicator_type='OBV',
                timestamp__date__gte=self.start_date,
                timestamp__date__lte=self.end_date,
            ).values_list('value', flat=True)
        )
        self.assertTrue(obv_values)
        self.assertGreater(max(abs(value) for value in obv_values), Decimal('10000000000'))

    def test_backfill_technical_indicators_is_idempotent_for_same_slice(self):
        call_command(
            'backfill_technical_indicators',
            start_date=self.start_date.isoformat(),
            end_date=self.end_date.isoformat(),
            symbols=self.asset.symbol,
        )
        first_count = TechnicalIndicator.objects.filter(
            asset=self.asset,
            timestamp__date__gte=self.start_date,
            timestamp__date__lte=self.end_date,
        ).count()

        call_command(
            'backfill_technical_indicators',
            start_date=self.start_date.isoformat(),
            end_date=self.end_date.isoformat(),
            symbols=self.asset.symbol,
        )
        second_count = TechnicalIndicator.objects.filter(
            asset=self.asset,
            timestamp__date__gte=self.start_date,
            timestamp__date__lte=self.end_date,
        ).count()

        self.assertEqual(first_count, second_count)

    def test_backfill_technical_indicators_processes_large_windows_in_chunks(self):
        output = StringIO()

        call_command(
            'backfill_technical_indicators',
            start_date=self.start_date.isoformat(),
            end_date=self.end_date.isoformat(),
            symbols=self.asset.symbol,
            chunk_size_days=2,
            stdout=output,
        )

        # chunk_size_days counts calendar days, so the seven-calendar-day window
        # splits into [04-24,04-25] [04-26,04-27] [04-28,04-29] [04-30] = 4 chunks.
        self.assertIn('processed_chunks=4', output.getvalue())
        self.assertEqual(
            TechnicalIndicator.objects.filter(
                asset=self.asset,
                indicator_type='RSI',
                timestamp__date__gte=self.start_date,
                timestamp__date__lte=self.end_date,
            ).count(),
            5,
        )

    def test_backfill_technical_indicators_resume_from_checkpoint_skips_completed_chunks(self):
        first_chunk_end = self.start_date + datetime.timedelta(days=1)
        call_command(
            'backfill_technical_indicators',
            start_date=self.start_date.isoformat(),
            end_date=first_chunk_end.isoformat(),
            symbols=self.asset.symbol,
            chunk_size_days=2,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            checkpoint_path = Path(temp_dir) / 'technical_indicator_backfill_checkpoint.json'
            checkpoint_path.write_text(json.dumps({
                'command': 'backfill_technical_indicators',
                'version': 1,
                'window': {
                    'start_date': self.start_date.isoformat(),
                    'end_date': self.end_date.isoformat(),
                },
                'options': {
                    'technical_indicators': list(DEFAULT_TECHNICAL_INDICATORS),
                    'chunk_size_days': 2,
                    'symbols': [self.asset.symbol],
                    'limit_assets': 0,
                },
                'asset_selection': {
                    'count': 1,
                    'ts_codes': [self.asset.ts_code],
                },
                'assets': {
                    self.asset.ts_code: {
                        'status': 'running',
                        'last_completed_chunk_end': first_chunk_end.isoformat(),
                        'completed_chunks': 1,
                    },
                },
            }), encoding='utf-8')

            output = StringIO()
            call_command(
                'backfill_technical_indicators',
                start_date=self.start_date.isoformat(),
                end_date=self.end_date.isoformat(),
                symbols=self.asset.symbol,
                chunk_size_days=2,
                checkpoint_file=str(checkpoint_path),
                resume_from_checkpoint=True,
                stdout=output,
            )

            self.assertIn(f'checkpoint resume skips through {first_chunk_end}', output.getvalue())
            # Four chunks in total, one already completed per the checkpoint, so the
            # resumed run processes the remaining three.
            self.assertIn('processed_chunks=3', output.getvalue())

            checkpoint = json.loads(checkpoint_path.read_text(encoding='utf-8'))
            self.assertEqual(checkpoint['assets'][self.asset.ts_code]['status'], 'completed')
            self.assertEqual(
                checkpoint['assets'][self.asset.ts_code]['last_completed_chunk_end'],
                self.end_date.isoformat(),
            )
            self.assertEqual(
                TechnicalIndicator.objects.filter(
                    asset=self.asset,
                    indicator_type='RSI',
                    timestamp__date__gte=self.start_date,
                    timestamp__date__lte=self.end_date,
                ).count(),
                5,
            )

    def test_backfill_technical_indicators_checkpoint_write_retries_transient_permission_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            checkpoint_path = Path(temp_dir) / 'technical_indicator_backfill_checkpoint.json'
            command = TechnicalIndicatorBackfillCommand()
            command._checkpoint_path = checkpoint_path
            command._checkpoint = {
                'command': 'backfill_technical_indicators',
                'version': 1,
                'assets': {},
            }

            replace_call_count = {'value': 0}
            original_replace = Path.replace

            def flaky_replace(path_obj, target):
                if path_obj.name.startswith(checkpoint_path.name) and replace_call_count['value'] == 0:
                    replace_call_count['value'] += 1
                    raise PermissionError('checkpoint temporarily locked')
                return original_replace(path_obj, target)

            with patch('apps.analytics.management.commands.backfill_technical_indicators.time.sleep') as mock_sleep:
                with patch('pathlib.Path.replace', new=flaky_replace):
                    command._write_checkpoint()

            checkpoint = json.loads(checkpoint_path.read_text(encoding='utf-8'))
            self.assertEqual(checkpoint['command'], 'backfill_technical_indicators')
            self.assertEqual(replace_call_count['value'], 1)
            mock_sleep.assert_called_once()

    def test_backfill_technical_indicators_retries_transient_database_operational_error(self):
        command = TechnicalIndicatorBackfillCommand()
        error_output = StringIO()
        command.stderr = error_output
        operation_call_count = {'value': 0}

        def flaky_operation():
            if operation_call_count['value'] == 0:
                operation_call_count['value'] += 1
                raise OperationalError('SSL connection has been closed unexpectedly')
            return 'ok'

        with patch('apps.analytics.management.commands.backfill_technical_indicators.connections.close_all') as mock_close_all:
            with patch('apps.analytics.management.commands.backfill_technical_indicators.time.sleep') as mock_sleep:
                result = command._run_with_database_retry(
                    flaky_operation,
                    action='writing indicator chunk for 600123.SH 2024-04-26..2024-04-27',
                )

        self.assertEqual(result, 'ok')
        self.assertIn('Database operation failed during writing indicator chunk', error_output.getvalue())
        self.assertEqual(operation_call_count['value'], 1)
        mock_close_all.assert_called_once()
        mock_sleep.assert_called_once()

    def test_backfill_technical_indicators_rejects_rs_score(self):
        with self.assertRaises(CommandError):
            call_command(
                'backfill_technical_indicators',
                start_date=self.start_date.isoformat(),
                end_date=self.end_date.isoformat(),
                symbols=self.asset.symbol,
                technical_indicators='RS_SCORE',
            )

    def test_backfill_technical_indicators_pit_union_restricts_assets_to_window_union(self):
        newcomer = Asset.objects.create(
            market=self.market, symbol='600654', ts_code='600654.SH', name='PIT Newcomer',
        )
        outsider = Asset.objects.create(
            market=self.market, symbol='600987', ts_code='600987.SH', name='PIT Outsider',
        )
        for asset in (newcomer, outsider):
            _make_ohlcv_sequence(
                asset, [10.0 + (index * 0.1) for index in range(80)],
                base_date=self.base_date, volume=100000,
            )
        # Two snapshots inside the window: self.asset leaves the index at the
        # second one while newcomer joins. The window's PIT union holds both;
        # the never-member outsider is the only asset scoped out.
        IndexMembership.objects.bulk_create([
            IndexMembership(
                asset=self.asset, index_code='000905.SH', index_name='CSI 500',
                trade_date=self.start_date, weight=Decimal('4.2'),
            ),
            IndexMembership(
                asset=newcomer, index_code='000905.SH', index_name='CSI 500',
                trade_date=self.end_date, weight=Decimal('4.2'),
            ),
        ])

        output = StringIO()
        stderr = StringIO()
        with patch(
            'apps.analytics.management.commands.backfill_technical_indicators.PIT_UNION_WARN_ASSET_THRESHOLD',
            0,
        ):
            call_command(
                'backfill_technical_indicators',
                start_date=self.start_date.isoformat(),
                end_date=self.end_date.isoformat(),
                pit_union=True,
                stdout=output,
                stderr=stderr,
            )

        self.assertIn('processed_assets=2', output.getvalue())
        # Scoped runs never emit the unscoped warning, even above the threshold.
        self.assertEqual(stderr.getvalue(), '')
        for asset in (self.asset, newcomer):
            self.assertTrue(
                TechnicalIndicator.objects.filter(
                    asset=asset,
                    indicator_type='RSI',
                    timestamp__date__gte=self.start_date,
                    timestamp__date__lte=self.end_date,
                ).exists()
            )
        self.assertFalse(TechnicalIndicator.objects.filter(asset=outsider).exists())

    def test_backfill_technical_indicators_warns_when_unscoped_over_threshold(self):
        stderr = StringIO()
        with patch(
            'apps.analytics.management.commands.backfill_technical_indicators.PIT_UNION_WARN_ASSET_THRESHOLD',
            0,
        ):
            call_command(
                'backfill_technical_indicators',
                start_date=self.start_date.isoformat(),
                end_date=self.end_date.isoformat(),
                symbols=self.asset.symbol,
                stdout=StringIO(),
                stderr=stderr,
            )

        self.assertIn('WARNING', stderr.getvalue())
        self.assertIn('--pit-union', stderr.getvalue())

    def test_backfill_technical_indicators_is_quiet_unscoped_under_threshold(self):
        stderr = StringIO()
        call_command(
            'backfill_technical_indicators',
            start_date=self.start_date.isoformat(),
            end_date=self.end_date.isoformat(),
            symbols=self.asset.symbol,
            stdout=StringIO(),
            stderr=stderr,
        )

        self.assertEqual(stderr.getvalue(), '')


class SignalEventBackfillCommandTests(TestCase):
    """The non-RS signal backfill's ``--pit-union`` scope and unscoped warning."""

    def setUp(self):
        self.market = Market.objects.create(code='SEB', name='Signal Backfill Market')
        base_date = timezone.datetime(2024, 4, 30).date()
        prices = [10.0 + (index * 0.1) for index in range(80)]
        self.member = Asset.objects.create(
            market=self.market, symbol='600188', ts_code='600188.SH', name='Signal Member',
        )
        self.outsider = Asset.objects.create(
            market=self.market, symbol='600199', ts_code='600199.SH', name='Signal Outsider',
        )
        self.trading_days = _make_ohlcv_sequence(
            self.member, prices, base_date=base_date, volume=100000,
        )
        _make_ohlcv_sequence(self.outsider, prices, base_date=base_date, volume=100000)
        self.start_date = self.trading_days[-5]
        self.end_date = self.trading_days[-1]

    def test_backfill_signal_events_pit_union_restricts_assets_to_window_union(self):
        IndexMembership.objects.create(
            asset=self.member, index_code='000905.SH', index_name='CSI 500',
            trade_date=self.end_date, weight=Decimal('4.2'),
        )

        output = StringIO()
        stderr = StringIO()
        with patch(
            'apps.analytics.management.commands.backfill_signal_events.PIT_UNION_WARN_ASSET_THRESHOLD',
            0,
        ):
            call_command(
                'backfill_signal_events',
                start_date=self.start_date.isoformat(),
                end_date=self.end_date.isoformat(),
                signal_types='MOMENTUM_UP_5D',
                pit_union=True,
                stdout=output,
                stderr=stderr,
            )

        self.assertIn('processed_assets=1', output.getvalue())
        self.assertEqual(stderr.getvalue(), '')

    def test_backfill_signal_events_warns_when_unscoped_over_threshold(self):
        stderr = StringIO()
        with patch(
            'apps.analytics.management.commands.backfill_signal_events.PIT_UNION_WARN_ASSET_THRESHOLD',
            0,
        ):
            call_command(
                'backfill_signal_events',
                start_date=self.start_date.isoformat(),
                end_date=self.end_date.isoformat(),
                signal_types='MOMENTUM_UP_5D',
                symbols=self.member.symbol,
                stdout=StringIO(),
                stderr=stderr,
            )

        self.assertIn('WARNING', stderr.getvalue())
        self.assertIn('--pit-union', stderr.getvalue())


class DashboardStocksCacheTests(DashboardStockFixtures, TestCase):
    """The view cache must be consulted before the inference-bearing build.

    Runs on the locmem cache that config.settings.test installs, so nothing here
    can reach the Redis instance a development server is using.
    """

    PATH = '/api/v1/dashboard/stocks/'
    QUERY = 'prediction_horizon=7&page_size=120'

    def setUp(self):
        super().setUp()
        cache.clear()

    def _spy_on_payload_build(self):
        original = DashboardStockViewSet.build_stocks_payload
        patcher = patch.object(DashboardStockViewSet, 'build_stocks_payload', autospec=True)
        spy = patcher.start()
        self.addCleanup(patcher.stop)
        spy.side_effect = lambda self_, latest_date, params: original(self_, latest_date, params)
        return spy

    def test_repeat_request_is_served_from_cache_without_rebuilding(self):
        spy = self._spy_on_payload_build()

        first = self.client.get(f'{self.PATH}?{self.QUERY}')
        second = self.client.get(f'{self.PATH}?{self.QUERY}')

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(first.data['results'], second.data['results'])

    def test_distinct_params_do_not_share_a_cache_entry(self):
        spy = self._spy_on_payload_build()

        self.client.get(f'{self.PATH}?{self.QUERY}')
        self.client.get(f'{self.PATH}?{self.QUERY}&page_size=50')

        self.assertEqual(spy.call_count, 2)

    def test_refresh_action_invalidates_the_cached_payload(self):
        spy = self._spy_on_payload_build()

        self.client.get(f'{self.PATH}?{self.QUERY}')
        self.assertEqual(spy.call_count, 1)

        refreshed = self.client.post(f'{self.PATH}refresh/?{self.QUERY}')

        self.assertEqual(refreshed.status_code, status.HTTP_200_OK)
        self.assertEqual(refreshed.data['status'], 'invalidated')
        self.assertEqual(refreshed.data['date'], self.as_of)

        self.client.get(f'{self.PATH}?{self.QUERY}')
        self.assertEqual(spy.call_count, 2)

    def test_prewarm_task_makes_the_first_request_a_cache_hit(self):
        result = prewarm_dashboard_stocks_cache(query_strings=[self.QUERY])

        self.assertEqual(result['status'], 'warmed')
        self.assertEqual(result['date'], self.as_of.isoformat())
        self.assertEqual(result['entries'][0]['count'], 2)

        spy = self._spy_on_payload_build()
        response = self.client.get(f'{self.PATH}?{self.QUERY}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 2)
        self.assertEqual(spy.call_count, 0)

    def test_prewarm_skips_when_no_factor_scores_exist(self):
        FactorScore.objects.all().delete()

        result = prewarm_dashboard_stocks_cache(query_strings=[self.QUERY])

        self.assertEqual(result['status'], 'skipped')
        self.assertEqual(result['reason'], 'no_composite_factor_score')

    @patch('apps.backtest.tasks._pick_candidates')
    def test_candidate_build_never_reaches_the_inference_path(self, pick):
        """The dashboard candidate list is a read, not a computation.

        Ranking through ``_pick_candidates`` re-ran model inference across the
        universe on the request thread whenever the process-local matrix-signal
        cache was cold -- 45 seconds for a cold dashboard.
        """
        rows, coverage = _build_dashboard_candidate_rows(self.as_of, {
            'prediction_source': 'lightgbm',
            'horizon_days': 7,
            'candidate_mode': 'top_n',
            'top_n_metric': 'up_prob_7d',
            'up_threshold': Decimal('0.45'),
            'top_n': 8,
            'trade_score_scope': 'independent',
            'trade_score_threshold': Decimal('1.0'),
            'max_positions': 5,
            'use_macro_context': False,
        })

        pick.assert_not_called()
        # asset1 stores 0.65 and asset2 stores 0.38, so only asset1 clears 0.45.
        self.assertEqual([row['asset_id'] for row in rows], [self.asset1.id])
        self.assertFalse(coverage['prediction_coverage_incomplete'])
        self.assertEqual(coverage['missing'], 0)

    def test_candidate_build_ranks_stored_rows_by_the_selected_metric(self):
        LightGBMPrediction.objects.create(
            asset=self.asset1,
            date=self.as_of,
            horizon_days=7,
            up_probability=Decimal('0.500000'),
            flat_probability=Decimal('0.300000'),
            down_probability=Decimal('0.200000'),
            confidence=Decimal('0.500000'),
            predicted_label=LightGBMPrediction.Label.UP,
            trade_score=Decimal('3.000000'),
            suggested=True,
        )
        config = {
            'prediction_source': 'lightgbm',
            'horizon_days': 7,
            'candidate_mode': 'top_n',
            'top_n_metric': 'trade_score',
            'up_threshold': Decimal('0.30'),
            'top_n': 2,
            'trade_score_scope': 'independent',
            'trade_score_threshold': Decimal('1.0'),
            'max_positions': 2,
            'use_macro_context': False,
        }

        by_trade_score, _ = _build_dashboard_candidate_rows(self.as_of, config)
        by_probability, _ = _build_dashboard_candidate_rows(self.as_of, {**config, 'top_n_metric': 'up_prob_7d'})

        # The newest row per asset wins, so asset1 ranks 0.50 / 3.00 against asset2's 0.38 / 0.54.
        self.assertEqual([row['asset_id'] for row in by_trade_score], [self.asset1.id, self.asset2.id])
        self.assertEqual([row['asset_id'] for row in by_probability], [self.asset1.id, self.asset2.id])
        self.assertEqual(by_trade_score[0]['candidate_rank_value'], Decimal('3.000000'))
        self.assertEqual(by_probability[0]['candidate_rank_value'], Decimal('0.500000'))

    def test_candidate_build_gates_on_thresholds_and_caps_positions(self):
        rows, _ = _build_dashboard_candidate_rows(self.as_of, {
            'prediction_source': 'lightgbm',
            'horizon_days': 7,
            'candidate_mode': 'trade_score',
            'top_n_metric': 'up_prob_7d',
            'up_threshold': Decimal('0.60'),
            'top_n': 8,
            'trade_score_scope': 'independent',
            'trade_score_threshold': Decimal('2.00'),
            'max_positions': 1,
            'use_macro_context': False,
        })

        self.assertEqual([row['asset_id'] for row in rows], [self.asset1.id])
        self.assertEqual(rows[0]['signal_payload']['trade_score_scope'], 'independent')

    def test_combined_scope_averages_the_two_model_families(self):
        rows, _ = _build_dashboard_candidate_rows(self.as_of, {
            'prediction_source': 'lightgbm',
            'horizon_days': 7,
            'candidate_mode': 'trade_score',
            'top_n_metric': 'up_prob_7d',
            'up_threshold': Decimal('0.45'),
            'top_n': 8,
            'trade_score_scope': 'combined',
            'trade_score_threshold': Decimal('1.00'),
            'max_positions': 5,
            'use_macro_context': False,
        })

        self.assertEqual(len(rows), 1)
        # heuristic 1.85 and lightgbm 2.12 average to 1.985; asset2 averages 0.63 and misses the gate.
        self.assertEqual(rows[0]['signal_payload']['combined_trade_score'], Decimal('1.985000'))
        # A combined payload carries no single-source columns, so the row keeps the
        # heuristic/lightgbm values the table itself read.
        self.assertNotIn('up_probability', rows[0]['signal_payload'])

    def test_gap_in_stored_predictions_queues_one_reconcile_pass(self):
        LightGBMPrediction.objects.all().delete()
        config = _normalize_dashboard_candidate_config(QueryDict('prediction_source=lightgbm'))

        with patch('apps.analytics.views.reconcile_prediction_coverage') as reconcile:
            self.assertTrue(_queue_candidate_reconciliation(_build_dashboard_candidate_rows(self.as_of, config)[1]))
            # The lock makes a dashboard left open refresh without queueing a
            # universe-sized job behind the one already running.
            self.assertFalse(_queue_candidate_reconciliation(_build_dashboard_candidate_rows(self.as_of, config)[1]))

        reconcile.delay.assert_called_once_with()

    def test_broker_outage_does_not_fail_the_page(self):
        LightGBMPrediction.objects.all().delete()
        config = _normalize_dashboard_candidate_config(QueryDict('prediction_source=lightgbm'))
        coverage = _build_dashboard_candidate_rows(self.as_of, config)[1]

        with patch('apps.analytics.views.reconcile_prediction_coverage') as reconcile:
            reconcile.delay.side_effect = BrokerOperationalError('broker unreachable')
            self.assertFalse(_queue_candidate_reconciliation(coverage))

    def test_cache_key_is_stable_and_param_sensitive(self):
        def key_for(query):
            return _dashboard_stocks_cache_key(self.as_of, _parse_dashboard_list_params(QueryDict(query)))

        key = key_for(self.QUERY)

        self.assertTrue(key.startswith(f'dashboard_stocks:{self.as_of}:'))
        self.assertIn(':all:', key)
        self.assertEqual(key, key_for(self.QUERY))
        self.assertNotEqual(key, key_for(f'{self.QUERY}&page_size=50'))
        self.assertNotEqual(key, key_for(f'{self.QUERY}&search=alpha'))


class DashboardSummaryApiTests(DashboardStockFixtures, TestCase):
    """The single call that replaces the SPA's seven dashboard requests."""

    URL = '/api/v1/dashboard/stocks/summary/'
    EXPECTED_KEYS = {
        'macro_phase', 'prediction_signals', 'alert_triggers',
        'completed_backtests', 'avg_bottom_probability', 'generated_at',
    }

    def setUp(self):
        super().setUp()
        cache.clear()

    def _rule_for(self, name):
        return AlertRule.objects.create(
            asset=self.asset1,
            name=name,
            condition_type=AlertRule.ConditionType.PRICE_ABOVE,
            threshold=Decimal('10.00'),
            channels=['websocket'],
            is_active=True,
        )

    def _event(self, rule, message, **kwargs):
        return AlertEvent.objects.create(
            alert_rule=rule,
            asset=self.asset1,
            message=message,
            trigger_value=Decimal('10.20'),
            **kwargs,
        )

    def test_summary_returns_every_key_the_spa_consumes(self):
        response = self.client.get(self.URL)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.data), self.EXPECTED_KEYS)

    def test_avg_bottom_probability_averages_the_top_twenty(self):
        seeded = FactorScore.objects.filter(mode=FactorScore.FactorMode.COMPOSITE).count()
        self.assertEqual(seeded, 2, 'fixture assumption for the hardcoded mean below')

        response = self.client.get(self.URL)

        # Fixtures seed 0.760000 and 0.520000.
        self.assertAlmostEqual(response.data['avg_bottom_probability'], 0.64, places=6)

    def test_alert_triggers_counts_the_last_day_and_the_payload_is_cached(self):
        rule = self._rule_for('recent-check')
        self._event(rule, 'triggered')
        # Delivery status must not matter: a delivered alert is also an alert that fired.
        self._event(rule, 'sent', status=AlertEvent.Status.SENT)
        old = self._event(rule, 'old')
        AlertEvent.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=2),
        )

        first = self.client.get(self.URL)
        self.assertEqual(first.data['alert_triggers'], 2)

        self._event(rule, 'third')
        second = self.client.get(self.URL)

        # Still 2: the second call was served from cache, not recounted.
        self.assertEqual(second.data['alert_triggers'], 2)
        # Identical timestamp proves the second call was served from cache.
        self.assertEqual(first.data['generated_at'], second.data['generated_at'])


class DashboardRowAssemblyConformanceTests(DashboardStockFixtures, TestCase):
    """The keys the view assembles against the fields the serializer declares.

    This is the check that can see issue #120's drift class, and a response-key assertion
    cannot. ``DashboardStockRowSerializer`` is a plain ``Serializer``, and DRF's
    ``to_representation`` iterates ``self.fields`` — so any assembled key it does not declare is
    dropped on the way out. The response is therefore a whitelist *of the declaration*, never a
    view of the assembly: compare it to the declared fields and it agrees by construction,
    however badly the two have diverged underneath.

    So the rows are intercepted before that whitelist runs. ``Recording`` subclasses the real
    serializer, remembers what it was handed, and behaves identically afterwards; production
    code is untouched and the assertion reads the dicts the endpoint's data layer actually
    built.
    """

    CANDIDATE_ONLY_KEYS = {'candidate_rank', 'candidate_rank_value'}
    # Carried by the candidate merge for the payload-field helper, and dropped by the
    # serializer. Named here so it cannot quietly grow: a second internal key is a signal that
    # rows are being assembled with more than the endpoint means to expose.
    INTERNAL_CANDIDATE_KEYS = {'signal_payload'}

    def setUp(self):
        super().setUp()
        cache.clear()

    def _assembled_row_keys(self, query):
        from django.db.models import Max

        from .serializers import DashboardStockRowSerializer

        recorded = {}
        real = DashboardStockRowSerializer

        class Recording(real):
            def __init__(self, instance=(), *args, **kwargs):
                recorded['rows'] = list(instance)
                super().__init__(instance, *args, **kwargs)

        params = _parse_dashboard_list_params(QueryDict(query))
        latest = FactorScore.objects.filter(
            mode=FactorScore.FactorMode.COMPOSITE
        ).aggregate(latest=Max('date'))['latest']

        with patch('apps.analytics.views.DashboardStockRowSerializer', Recording):
            payload = DashboardStockViewSet().build_stocks_payload(latest, params)

        self.assertTrue(recorded['rows'], 'the serializer was handed no rows to whitelist')
        self.assertEqual(len(payload['results']), len(recorded['rows']))
        return set(recorded['rows'][0])

    def test_non_candidate_rows_are_the_declared_fields_minus_the_optional_pair(self):
        assembled = self._assembled_row_keys('prediction_horizon=7')
        declared = set(DashboardStockRowSerializer().fields)
        self.assertEqual(
            assembled, declared - self.CANDIDATE_ONLY_KEYS,
            f'assembled-only={sorted(assembled - declared)} '
            f'declared-only={sorted(declared - assembled - self.CANDIDATE_ONLY_KEYS)}',
        )

    def test_candidate_rows_add_the_rank_pair_plus_the_declared_internal_key(self):
        assembled = self._assembled_row_keys(
            'prediction_source=heuristic&candidate_mode=top_n&top_n=1'
            '&top_n_metric=up_prob_7d&up_threshold=0'
        )
        declared = set(DashboardStockRowSerializer().fields)

        self.assertEqual(assembled - declared, self.INTERNAL_CANDIDATE_KEYS)
        self.assertTrue(self.CANDIDATE_ONLY_KEYS.issubset(assembled))
