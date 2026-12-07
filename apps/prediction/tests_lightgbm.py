import ctypes
from decimal import Decimal
from unittest.mock import patch, MagicMock

import numpy as np
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.analytics.models import TechnicalIndicator
from apps.factors.models import FactorScore
from apps.macro.models import MacroSnapshot
from apps.markets.models import Asset, ExchangeTradingCalendar, IndexMembership, Market, OHLCV
from .models_lightgbm import LightGBMModelArtifact, LightGBMPrediction, EnsembleWeightSnapshot, FeatureImportanceSnapshot
from .models import ModelVersion
from .tasks_lightgbm import (
    LABEL_DEFINITION_VERSION,
    MISSING_VALUE_STRATEGY_LEGACY,
    MISSING_VALUE_STRATEGY_NATIVE_NAN,
    _build_lightgbm_model_version,
    _register_lightgbm_model_version,
    _build_snapshot_feature_pruning_plan,
    _create_feature_matrix,
    _extract_features_for_asset,
    _lightgbm_gpu_predict_cache_key,
    _resolve_prediction_feature_value,
    generate_lightgbm_predictions_for_date,
    train_lightgbm_models,
)


def _seed_trading_calendar_dates(exchange_code, trade_dates):
    resolved_exchange_code = str(exchange_code or '').upper()
    existing_dates = set(
        ExchangeTradingCalendar.objects.filter(exchange_code=resolved_exchange_code)
        .values_list('trade_date', flat=True)
    )
    for trade_date in sorted(existing_dates | set(trade_dates)):
        ExchangeTradingCalendar.objects.get_or_create(
            exchange_code=resolved_exchange_code,
            trade_date=trade_date,
        )


class LightGBMPredictionTests(TestCase):
    """
    Tests for LightGBM parallel prediction API.
    Separate from heuristic baseline to ensure both work independently.
    """

    def setUp(self):
        self.client = APIClient()
        self.market = Market.objects.create(code='LGB', name='LightGBM Market')
        self.asset = Asset.objects.create(
            market=self.market,
            symbol='606001',
            ts_code='606001.SH',
            name='LightGBM Asset',
        )

    def _seed_pit_membership(self, asset, trade_dates):
        memberships = []
        for trade_date in trade_dates:
            memberships.append(IndexMembership(
                asset=asset,
                index_code='000905.SH',
                index_name='CSI 500',
                trade_date=trade_date,
                weight=Decimal('4.2'),
            ))
        IndexMembership.objects.bulk_create(memberships)

    def test_lightgbm_gpu_predict_cache_key_normalizes_ctypes_handles(self):
        class StubHandleModel:
            def __init__(self):
                self._handle = ctypes.c_void_p(1234)

        cache_key = _lightgbm_gpu_predict_cache_key(StubHandleModel())

        self.assertEqual(cache_key[2], 1234)
        self.assertIsInstance(hash(cache_key), int)

    def _seed_features(self):
        """Create factor and sentiment data for inference."""
        d = timezone.now().date()
        trade_dates = [d - timezone.timedelta(days=offset) for offset in range(12)]
        _seed_trading_calendar_dates('SSE', trade_dates)
        self._seed_pit_membership(self.asset, trade_dates)
        FactorScore.objects.create(
            asset=self.asset,
            date=d,
            mode=FactorScore.FactorMode.COMPOSITE,
            pe_ttm_percentile_score=Decimal('0.3'),
            pb_percentile_score=Decimal('0.4'),
            roe_trend_score=Decimal('0.6'),
            main_force_flow_score=Decimal('0.55'),
            margin_flow_score=Decimal('0.45'),
            technical_reversal_score=Decimal('0.7'),
            fundamental_score=Decimal('0.4'),
            capital_flow_score=Decimal('0.5'),
            technical_score=Decimal('0.65'),
            composite_score=Decimal('0.52'),
            bottom_probability_score=Decimal('0.52'),
        )
        for offset, as_of in enumerate(trade_dates):
            OHLCV.objects.create(
                asset=self.asset,
                date=as_of,
                open=Decimal('10') + Decimal(offset) / Decimal('10'),
                high=Decimal('11') + Decimal(offset) / Decimal('10'),
                low=Decimal('9') + Decimal(offset) / Decimal('10'),
                close=Decimal('10.5') + Decimal(offset) / Decimal('10'),
                adj_close=Decimal('10.5') + Decimal(offset) / Decimal('10'),
                volume=Decimal('100000') + Decimal(offset * 5000),
                amount=Decimal('2500000') + Decimal(offset * 10000),
            )
            TechnicalIndicator.objects.create(
                asset=self.asset,
                indicator_type='RSI',
                value=Decimal('45') + Decimal(offset),
                timestamp=timezone.make_aware(timezone.datetime.combine(as_of, timezone.datetime.min.time())),
            )
            TechnicalIndicator.objects.create(
                asset=self.asset,
                indicator_type='MOM_5D',
                value=Decimal('0.02') + Decimal(offset) / Decimal('1000'),
                timestamp=timezone.make_aware(timezone.datetime.combine(as_of, timezone.datetime.min.time())),
            )
            TechnicalIndicator.objects.create(
                asset=self.asset,
                indicator_type='RS_SCORE',
                value=Decimal('0.50') + Decimal(offset) / Decimal('100'),
                timestamp=timezone.make_aware(timezone.datetime.combine(as_of, timezone.datetime.min.time())),
            )
        return d

    def _seed_training_fleet(self, d, asset_count=120, session_count=35):
        """Seed a training-sized asset fleet (default 120 assets x 35 sessions)."""
        _seed_trading_calendar_dates('SSE', [d - timezone.timedelta(days=offset) for offset in range(session_count)])
        for index in range(asset_count):
            asset = Asset.objects.create(
                market=self.market,
                symbol=f'70{index:04d}',
                ts_code=f'70{index:04d}.SH',
                name=f'LightGBM Asset {index}',
            )
            self._seed_pit_membership(asset, [d - timezone.timedelta(days=offset) for offset in range(11)])
            FactorScore.objects.create(
                asset=asset,
                date=d,
                mode=FactorScore.FactorMode.COMPOSITE,
                pe_ttm_percentile_score=Decimal('0.3'),
                pb_percentile_score=Decimal('0.4'),
                roe_trend_score=Decimal('0.6'),
                main_force_flow_score=Decimal('0.55'),
                margin_flow_score=Decimal('0.45'),
                technical_reversal_score=Decimal('0.7'),
                fundamental_score=Decimal('0.4'),
                capital_flow_score=Decimal('0.5'),
                technical_score=Decimal('0.65'),
                composite_score=Decimal('0.52'),
                bottom_probability_score=Decimal('0.52'),
            )
            for offset in range(session_count):
                as_of = d - timezone.timedelta(days=offset)
                OHLCV.objects.create(
                    asset=asset,
                    date=as_of,
                    open=Decimal('10') + Decimal(offset) / Decimal('10'),
                    high=Decimal('11') + Decimal(offset) / Decimal('10'),
                    low=Decimal('9') + Decimal(offset) / Decimal('10'),
                    close=Decimal('10.5') + Decimal(offset) / Decimal('10'),
                    adj_close=Decimal('10.5') + Decimal(offset) / Decimal('10'),
                    volume=Decimal('100000') + Decimal(offset * 5000),
                    amount=Decimal('2500000') + Decimal(offset * 10000),
                )
            for indicator_type, base_value in [('RSI', Decimal('45')), ('MOM_5D', Decimal('0.02')), ('RS_SCORE', Decimal('0.50'))]:
                TechnicalIndicator.objects.create(
                    asset=asset,
                    indicator_type=indicator_type,
                    value=base_value,
                    timestamp=timezone.make_aware(timezone.datetime.combine(d, timezone.datetime.min.time())),
                )

    def test_extract_features_for_asset_includes_engineered_features(self):
        d = self._seed_features()

        features = _extract_features_for_asset(self.asset.id, d)

        self.assertIn('rsi_delta_3d', features)
        self.assertIn('return_5d', features)
        self.assertIn('relative_volume_5d', features)
        self.assertNotIn('sentiment_7d', features)
        self.assertNotIn('sentiment_7d_avg_20d', features)
        self.assertIn('pe_ttm_percentile', features)
        self.assertIn('pe_ttm_percentile_x_macro_phase', features)
        self.assertEqual(features['northbound_flow'], 0.5)

    # Pins the mechanism with the pre-lag-0 lags; the defaults are calibrated separately.
    @override_settings(MACRO_RELEASE_LAG_DAYS={
        'pmi_manufacturing': 1, 'pmi_non_manufacturing': 1,
        'cpi_yoy': 9, 'ppi_yoy': 9, 'fxcm_usdollar': 1, 'cny_usd': 1,
        'cn10y_yield': 2, 'cn3y_yield': 2,
    })
    def test_extract_features_for_asset_uses_10y_minus_3y_yield_curve(self):
        d = self._seed_features()
        # Published before as_of minus the PMI release lag (A5 / STK-08).
        MacroSnapshot.objects.create(
            date=d - timezone.timedelta(days=2),
            pmi_manufacturing=Decimal('50.2'),
            pmi_non_manufacturing=Decimal('51.0'),
            cn10y_yield=Decimal('2.80'),
            cn3y_yield=Decimal('2.30'),
        )
        # A same-day snapshot is not yet published at as_of and must not be read.
        MacroSnapshot.objects.create(
            date=d,
            pmi_manufacturing=Decimal('55.0'),
            pmi_non_manufacturing=Decimal('56.0'),
            cn10y_yield=Decimal('3.50'),
            cn3y_yield=Decimal('2.00'),
        )

        features = _extract_features_for_asset(self.asset.id, d)

        self.assertAlmostEqual(features['yield_curve'], 0.5)

    def test_create_feature_matrix_adds_interaction_columns(self):
        d = self._seed_features()

        feature_df = _create_feature_matrix(d, d, asset_ids=[self.asset.id])

        self.assertIn('rsi_x_relative_volume_5d', feature_df.columns)
        self.assertIn('rsi_x_macro_phase', feature_df.columns)
        self.assertNotIn('factor_composite_x_sentiment', feature_df.columns)

    def test_engineered_features_survive_for_every_asset_not_only_the_first(self):
        # The 2026-12-07 bug: masks were reindexed by label after merge_asof reset the
        # index, so only the first asset in the concat kept its six engineered features.
        d = self._seed_features()
        self._seed_training_fleet(d, asset_count=2, session_count=35)
        fleet_assets = list(Asset.objects.filter(symbol__startswith='70'))
        fleet_ids = [asset.id for asset in fleet_assets]
        # The six engineered columns read TechnicalIndicator rows of these types; the fleet
        # helper seeds only RSI/MOM_5D/RS_SCORE, so seed the sources across the window.
        engineered_sources = {
            'RETURN_3D': Decimal('0.01000000'),
            'RETURN_5D': Decimal('0.02000000'),
            'RETURN_10D': Decimal('0.03000000'),
            'RELATIVE_VOLUME_5D': Decimal('1.10000000'),
            'RELATIVE_VOLUME_20D': Decimal('1.20000000'),
            'REALIZED_VOLATILITY_5D': Decimal('0.03000000'),
        }
        for asset in fleet_assets:
            for offset in range(35):
                as_of = d - timezone.timedelta(days=offset)
                for indicator_type, value in engineered_sources.items():
                    TechnicalIndicator.objects.create(
                        asset=asset, indicator_type=indicator_type, value=value,
                        timestamp=timezone.make_aware(
                            timezone.datetime.combine(as_of, timezone.datetime.min.time())),
                    )
        matrix = _create_feature_matrix(
            d - timezone.timedelta(days=10), d,
            asset_ids=fleet_ids,
            missing_value_strategy=MISSING_VALUE_STRATEGY_NATIVE_NAN,
        ).reset_index()
        # Only features whose window fits the 11-session fixture: a 20d window cannot
        # produce a value there, and that absence is legitimate, not the bug.
        engineered = (
            'return_3d', 'return_5d', 'return_10d',
            'relative_volume_5d', 'realized_volatility_5d',
        )
        counts = matrix.groupby('asset_id')[list(engineered)].apply(
            lambda frame: frame.notna().sum()
        )
        self.assertGreaterEqual(len(counts), 2)
        self.assertTrue((counts > 0).all().all(), f'per-asset non-null counts: {counts.to_dict()}')

    def test_create_feature_matrix_uses_stored_technical_indicator_values(self):
        d = timezone.datetime(2024, 2, 2).date()
        trade_dates = []
        current_date = d
        while len(trade_dates) < 30:
            if current_date.weekday() < 5:
                trade_dates.append(current_date)
            current_date -= timezone.timedelta(days=1)

        _seed_trading_calendar_dates('SSE', trade_dates)
        self._seed_pit_membership(self.asset, trade_dates)

        for offset, as_of in enumerate(trade_dates):
            OHLCV.objects.create(
                asset=self.asset,
                date=as_of,
                open=Decimal('10') + Decimal(offset) / Decimal('10'),
                high=Decimal('11') + Decimal(offset) / Decimal('10'),
                low=Decimal('9') + Decimal(offset) / Decimal('10'),
                close=Decimal('10.5') + Decimal(offset) / Decimal('10'),
                adj_close=Decimal('10.5') + Decimal(offset) / Decimal('10'),
                volume=Decimal('100000') + Decimal(offset * 5000),
                amount=Decimal('2500000') + Decimal(offset * 10000),
            )
            TechnicalIndicator.objects.create(
                asset=self.asset,
                indicator_type='RSI',
                value=Decimal('45') + Decimal(offset),
                timestamp=timezone.make_aware(timezone.datetime.combine(as_of, timezone.datetime.min.time())),
            )
            TechnicalIndicator.objects.create(
                asset=self.asset,
                indicator_type='MOM_5D',
                value=Decimal('0.02') + Decimal(offset) / Decimal('1000'),
                timestamp=timezone.make_aware(timezone.datetime.combine(as_of, timezone.datetime.min.time())),
            )
            TechnicalIndicator.objects.create(
                asset=self.asset,
                indicator_type='RS_SCORE',
                value=Decimal('0.50') + Decimal(offset) / Decimal('100'),
                timestamp=timezone.make_aware(timezone.datetime.combine(as_of, timezone.datetime.min.time())),
            )

        feature_df = _create_feature_matrix(d, d, asset_ids=[self.asset.id])

        self.assertEqual(float(feature_df.iloc[0]['rsi']), 45.0)
        self.assertEqual(float(feature_df.iloc[0]['mom_5d']), 0.02)
        self.assertEqual(float(feature_df.iloc[0]['rs_score']), 0.5)

    def test_extract_features_for_asset_matches_training_matrix_for_stored_lagged_features(self):
        d = timezone.datetime(2024, 2, 5).date()
        trade_dates = []
        current_date = d
        while len(trade_dates) < 30:
            if current_date.weekday() < 5:
                trade_dates.append(current_date)
            current_date -= timezone.timedelta(days=1)

        _seed_trading_calendar_dates('SSE', trade_dates)
        self._seed_pit_membership(self.asset, trade_dates)

        for offset, as_of in enumerate(trade_dates):
            OHLCV.objects.create(
                asset=self.asset,
                date=as_of,
                open=Decimal('10') + Decimal(offset) / Decimal('10'),
                high=Decimal('11') + Decimal(offset) / Decimal('10'),
                low=Decimal('9') + Decimal(offset) / Decimal('10'),
                close=Decimal('10.5') + Decimal(offset) / Decimal('10'),
                adj_close=Decimal('10.5') + Decimal(offset) / Decimal('10'),
                volume=Decimal('100000') + Decimal(offset * 5000),
                amount=Decimal('2500000') + Decimal(offset * 10000),
            )
            TechnicalIndicator.objects.create(
                asset=self.asset,
                indicator_type='RSI',
                value=Decimal('45') + Decimal(offset),
                timestamp=timezone.make_aware(timezone.datetime.combine(as_of, timezone.datetime.min.time())),
            )
            TechnicalIndicator.objects.create(
                asset=self.asset,
                indicator_type='MOM_5D',
                value=Decimal('0.02') + Decimal(offset) / Decimal('1000'),
                timestamp=timezone.make_aware(timezone.datetime.combine(as_of, timezone.datetime.min.time())),
            )
            TechnicalIndicator.objects.create(
                asset=self.asset,
                indicator_type='RS_SCORE',
                value=Decimal('0.50') + Decimal(offset) / Decimal('100'),
                timestamp=timezone.make_aware(timezone.datetime.combine(as_of, timezone.datetime.min.time())),
            )

        runtime_features = _extract_features_for_asset(self.asset.id, d)
        training_row = _create_feature_matrix(d, d, asset_ids=[self.asset.id]).iloc[0]

        for feature_name in (
            'rsi',
            'mom_5d',
            'rs_score',
            'rsi_lag_3d',
            'rsi_delta_3d',
            'mom_5d_delta_3d',
            'rs_score_delta_3d',
            'rsi_lag_5d',
            'rsi_delta_5d',
            'mom_5d_delta_5d',
            'rs_score_delta_5d',
            'rsi_lag_10d',
            'rsi_delta_10d',
            'mom_5d_delta_10d',
            'rs_score_delta_10d',
        ):
            self.assertAlmostEqual(runtime_features[feature_name], float(training_row[feature_name]))

    def test_extract_features_for_asset_and_training_matrix_use_stored_metric_values(self):
        d = timezone.datetime(2024, 2, 5).date()
        trade_dates = []
        current_date = d
        while len(trade_dates) < 30:
            if current_date.weekday() < 5:
                trade_dates.append(current_date)
            current_date -= timezone.timedelta(days=1)

        _seed_trading_calendar_dates('SSE', trade_dates)
        self._seed_pit_membership(self.asset, trade_dates)

        for offset, as_of in enumerate(trade_dates):
            OHLCV.objects.create(
                asset=self.asset,
                date=as_of,
                open=Decimal('10') + Decimal(offset) / Decimal('10'),
                high=Decimal('11') + Decimal(offset) / Decimal('10'),
                low=Decimal('9') + Decimal(offset) / Decimal('10'),
                close=Decimal('10.5') + Decimal(offset) / Decimal('10'),
                adj_close=Decimal('10.5') + Decimal(offset) / Decimal('10'),
                volume=Decimal('100000') + Decimal(offset * 5000),
                amount=Decimal('2500000') + Decimal(offset * 10000),
            )
            TechnicalIndicator.objects.create(
                asset=self.asset,
                indicator_type='RSI',
                value=Decimal('45') + Decimal(offset),
                timestamp=timezone.make_aware(timezone.datetime.combine(as_of, timezone.datetime.min.time())),
            )
            TechnicalIndicator.objects.create(
                asset=self.asset,
                indicator_type='MOM_5D',
                value=Decimal('0.02') + Decimal(offset) / Decimal('1000'),
                timestamp=timezone.make_aware(timezone.datetime.combine(as_of, timezone.datetime.min.time())),
                parameters={'n_days': 5},
            )
            TechnicalIndicator.objects.create(
                asset=self.asset,
                indicator_type='RS_SCORE',
                value=Decimal('0.50') + Decimal(offset) / Decimal('100'),
                timestamp=timezone.make_aware(timezone.datetime.combine(as_of, timezone.datetime.min.time())),
            )

        indicator_timestamp = timezone.make_aware(timezone.datetime.combine(d, timezone.datetime.min.time()))
        stored_metric_values = {
            'return_3d': Decimal('0.33333333'),
            'return_5d': Decimal('0.44444444'),
            'return_10d': Decimal('0.55555555'),
            'relative_volume_5d': Decimal('1.23456789'),
            'relative_volume_20d': Decimal('2.34567890'),
            'realized_volatility_5d': Decimal('0.11111111'),
        }
        TechnicalIndicator.objects.create(
            asset=self.asset,
            indicator_type='RETURN_3D',
            value=stored_metric_values['return_3d'],
            timestamp=indicator_timestamp,
            parameters={'n_days': 3},
        )
        TechnicalIndicator.objects.create(
            asset=self.asset,
            indicator_type='RETURN_5D',
            value=stored_metric_values['return_5d'],
            timestamp=indicator_timestamp,
            parameters={'n_days': 5},
        )
        TechnicalIndicator.objects.create(
            asset=self.asset,
            indicator_type='RETURN_10D',
            value=stored_metric_values['return_10d'],
            timestamp=indicator_timestamp,
            parameters={'n_days': 10},
        )
        TechnicalIndicator.objects.create(
            asset=self.asset,
            indicator_type='RELATIVE_VOLUME_5D',
            value=stored_metric_values['relative_volume_5d'],
            timestamp=indicator_timestamp,
            parameters={'n_days': 5},
        )
        TechnicalIndicator.objects.create(
            asset=self.asset,
            indicator_type='RELATIVE_VOLUME_20D',
            value=stored_metric_values['relative_volume_20d'],
            timestamp=indicator_timestamp,
            parameters={'n_days': 20},
        )
        TechnicalIndicator.objects.create(
            asset=self.asset,
            indicator_type='REALIZED_VOLATILITY_5D',
            value=stored_metric_values['realized_volatility_5d'],
            timestamp=indicator_timestamp,
            parameters={'window': 5},
        )

        runtime_features = _extract_features_for_asset(self.asset.id, d)
        training_row = _create_feature_matrix(d, d, asset_ids=[self.asset.id]).iloc[0]

        for feature_name, expected_value in stored_metric_values.items():
            self.assertAlmostEqual(runtime_features[feature_name], float(expected_value))
            self.assertAlmostEqual(float(training_row[feature_name]), float(expected_value))

    def test_extract_features_for_asset_defaults_engineered_features_for_gappy_recent_history(self):
        d = self._seed_features()
        OHLCV.objects.filter(
            asset=self.asset,
            date__in=[d - timezone.timedelta(days=2), d - timezone.timedelta(days=3)],
        ).delete()

        features = _extract_features_for_asset(self.asset.id, d)

        self.assertEqual(features['return_3d'], 0.0)
        self.assertEqual(features['relative_volume_5d'], 1.0)
        self.assertEqual(features['realized_volatility_5d'], 0.0)

    def test_extract_features_for_asset_preserves_nan_for_gappy_recent_history_under_native_nan_strategy(self):
        d = self._seed_features()
        OHLCV.objects.filter(
            asset=self.asset,
            date__in=[d - timezone.timedelta(days=2), d - timezone.timedelta(days=3)],
        ).delete()

        features = _extract_features_for_asset(
            self.asset.id,
            d,
            missing_value_strategy=MISSING_VALUE_STRATEGY_NATIVE_NAN,
        )

        self.assertTrue(np.isnan(features['return_3d']))
        self.assertTrue(np.isnan(features['relative_volume_5d']))
        self.assertTrue(np.isnan(features['realized_volatility_5d']))

    def test_create_feature_matrix_defaults_engineered_features_for_gappy_recent_history(self):
        d = self._seed_features()
        OHLCV.objects.filter(
            asset=self.asset,
            date__in=[d - timezone.timedelta(days=2), d - timezone.timedelta(days=3)],
        ).delete()

        feature_df = _create_feature_matrix(d, d, asset_ids=[self.asset.id])

        self.assertEqual(float(feature_df.iloc[0]['return_3d']), 0.0)
        self.assertEqual(float(feature_df.iloc[0]['relative_volume_5d']), 1.0)
        self.assertEqual(float(feature_df.iloc[0]['realized_volatility_5d']), 0.0)

    def test_create_feature_matrix_preserves_nan_for_gappy_recent_history_under_native_nan_strategy(self):
        d = self._seed_features()
        OHLCV.objects.filter(
            asset=self.asset,
            date__in=[d - timezone.timedelta(days=2), d - timezone.timedelta(days=3)],
        ).delete()

        feature_df = _create_feature_matrix(
            d,
            d,
            asset_ids=[self.asset.id],
            missing_value_strategy=MISSING_VALUE_STRATEGY_NATIVE_NAN,
        )

        self.assertTrue(np.isnan(float(feature_df.iloc[0]['return_3d'])))
        self.assertTrue(np.isnan(float(feature_df.iloc[0]['relative_volume_5d'])))
        self.assertTrue(np.isnan(float(feature_df.iloc[0]['realized_volatility_5d'])))

    def test_resolve_prediction_feature_value_raises_for_missing_column_under_native_nan(self):
        # #146 / A3: a column the extractor does not produce is a schema mismatch,
        # not a missing value — it must raise naming the column, not neutral-fill.
        with self.assertRaises(ValueError) as ctx:
            _resolve_prediction_feature_value(
                {},
                'totally_missing_feature',
                missing_value_strategy=MISSING_VALUE_STRATEGY_NATIVE_NAN,
            )
        self.assertIn('totally_missing_feature', str(ctx.exception))

    def test_resolve_prediction_feature_value_keeps_nan_for_present_keys(self):
        resolved = _resolve_prediction_feature_value(
            {'rsi': float('nan')},
            'rsi',
            missing_value_strategy=MISSING_VALUE_STRATEGY_NATIVE_NAN,
        )
        self.assertTrue(np.isnan(resolved))

    def test_resolve_prediction_feature_value_legacy_still_zero_fills(self):
        resolved = _resolve_prediction_feature_value(
            {},
            'totally_missing_feature',
            missing_value_strategy=MISSING_VALUE_STRATEGY_LEGACY,
        )
        self.assertEqual(resolved, 0.0)

    def test_build_lightgbm_model_version_appends_normalized_tag(self):
        d = timezone.datetime(2024, 12, 31).date()

        self.assertEqual(_build_lightgbm_model_version(7, d), 'lgb-7d-2024-12-31')
        self.assertEqual(
            _build_lightgbm_model_version(7, d, 'reg strong v1'),
            'lgb-7d-2024-12-31-reg-strong-v1',
        )

    def test_register_lightgbm_model_version_keeps_other_horizons_active(self):
        d = timezone.datetime(2024, 12, 31).date()
        training_start = d - timezone.timedelta(days=30)

        first_3d = _register_lightgbm_model_version(
            3,
            'lgb-3d-2024-12-31-first',
            training_start,
            d,
            metrics={'accuracy': 0.51},
            feature_names=['rsi'],
            metadata={'artifact_id': 1},
        )
        first_7d = _register_lightgbm_model_version(
            7,
            'lgb-7d-2024-12-31-first',
            training_start,
            d,
            metrics={'accuracy': 0.52},
            feature_names=['rsi'],
            metadata={'artifact_id': 2},
        )

        active_versions = set(
            ModelVersion.objects.filter(
                model_type=ModelVersion.ModelType.LIGHTGBM,
                is_active=True,
            ).values_list('version', flat=True)
        )
        self.assertSetEqual(
            active_versions,
            {'lgb-3d-2024-12-31-first', 'lgb-7d-2024-12-31-first'},
        )

        replacement_3d = _register_lightgbm_model_version(
            3,
            'lgb-3d-2024-12-31-second',
            training_start,
            d,
            metrics={'accuracy': 0.53},
            feature_names=['rsi'],
            metadata={'artifact_id': 3},
        )

        active_versions = set(
            ModelVersion.objects.filter(
                model_type=ModelVersion.ModelType.LIGHTGBM,
                is_active=True,
            ).values_list('version', flat=True)
        )
        self.assertSetEqual(
            active_versions,
            {'lgb-3d-2024-12-31-second', 'lgb-7d-2024-12-31-first'},
        )
        self.assertFalse(ModelVersion.objects.get(id=first_3d.id).is_active)
        self.assertTrue(ModelVersion.objects.get(id=first_7d.id).is_active)
        self.assertTrue(ModelVersion.objects.get(id=replacement_3d.id).is_active)

    def _create_importance_source_artifact(self, horizon_days, feature_names, importance_scores):
        artifact = LightGBMModelArtifact.objects.create(
            horizon_days=horizon_days,
            version=f'lgb-{horizon_days}d-source',
            status=LightGBMModelArtifact.Status.READY,
            artifact_path=f'/models/lightgbm/{horizon_days}d-source/',
            metrics_json={'accuracy': 0.5},
            feature_names=feature_names,
            training_window_start=timezone.now().date(),
            training_window_end=timezone.now().date(),
            trained_at=timezone.now(),
            is_active=True,
        )
        FeatureImportanceSnapshot.objects.bulk_create([
            FeatureImportanceSnapshot(
                model_artifact=artifact,
                horizon_days=horizon_days,
                feature_name=feature_name,
                importance_score=importance_score,
                importance_rank=index + 1,
            )
            for index, (feature_name, importance_score) in enumerate(zip(feature_names, importance_scores))
        ])
        return artifact

    def test_snapshot_pruning_extends_to_minimum_core_features(self):
        feature_names = [f'feature_{index:02d}' for index in range(1, 31)]
        self._create_importance_source_artifact(7, feature_names, [60, 25, 15] + [0.1] * 27)

        plan = _build_snapshot_feature_pruning_plan(7, feature_names)

        self.assertEqual(plan['audit']['target_keep_count'], 2)
        self.assertEqual(plan['audit']['final_keep_count'], 20)
        self.assertEqual(plan['kept_features'], feature_names[:20])
        self.assertEqual(plan['pruned_features'], feature_names[20:])
        self.assertGreater(plan['audit']['retained_cumulative_importance'], 0.8)

    def test_snapshot_pruning_caps_large_cumulative_prefix(self):
        feature_names = [f'feature_{index:02d}' for index in range(1, 41)]
        self._create_importance_source_artifact(30, feature_names, [1] * 40)

        plan = _build_snapshot_feature_pruning_plan(30, feature_names)

        self.assertEqual(plan['audit']['target_keep_count'], 32)
        self.assertEqual(plan['audit']['final_keep_count'], 25)
        self.assertEqual(plan['kept_features'], feature_names[:25])
        self.assertEqual(plan['pruned_features'], feature_names[25:])
        self.assertEqual(plan['audit']['threshold_keep_counts']['80'], 32)
        self.assertLess(plan['audit']['retained_cumulative_importance'], 0.8)

    @patch('apps.prediction.tasks_lightgbm._save_model_artifacts')
    @patch('apps.prediction.tasks_lightgbm.CalibratedClassifierCV')
    @patch('apps.prediction.tasks_lightgbm.lgb.train')
    def test_train_lightgbm_models_records_metadata_and_snapshots(self, mock_train, mock_calibrator_cls, mock_save_artifacts):
        d = self._seed_features()
        self._seed_training_fleet(d)

        class StubModel:
            def feature_importance(self, importance_type):
                self.importance_type = importance_type
                return np.array([0.8, 0.4, 0.2, 0.1, 0.05] + [0.01] * 26)

            def predict(self, matrix):
                return np.tile(np.array([[0.2, 0.3, 0.5]]), (matrix.shape[0], 1))

        class StubCalibrator:
            def fit(self, matrix, labels):
                self.matrix = matrix
                self.labels = labels
                return self

            def predict_proba(self, matrix):
                return np.tile(np.array([[0.2, 0.3, 0.5]]), (matrix.shape[0], 1))

        mock_train.return_value = StubModel()
        mock_calibrator_cls.return_value = StubCalibrator()

        results = train_lightgbm_models(
            training_start_date=str(d - timezone.timedelta(days=10)),
            training_end_date=str(d),
            version_tag='regstrong-v1',
        )

        self.assertIn(3, results)
        self.assertIn(7, results)
        self.assertIn(30, results)
        self.assertEqual(results[3]['status'], 'success')
        self.assertEqual(results[7]['status'], 'success')
        self.assertEqual(results[30]['status'], 'insufficient_data')

        expected_params = {
            'num_leaves': 15,
            'min_data_in_leaf': 50,
            'lambda_l1': 1.0,
            'lambda_l2': 1.0,
            'feature_fraction': 0.6,
        }
        for train_call in mock_train.call_args_list:
            params = train_call.args[0]
            for key, value in expected_params.items():
                self.assertEqual(params[key], value)

        artifact = LightGBMModelArtifact.objects.filter(horizon_days=3).latest('created_at')
        self.assertEqual(artifact.version, f'lgb-3d-{d.isoformat()}-regstrong-v1')
        self.assertEqual(artifact.metadata['engineered_feature_version'], 'v3')
        self.assertEqual(artifact.metadata['feature_schema']['names'], artifact.feature_names)
        self.assertEqual(artifact.metadata['feature_schema']['dtype'], 'float64')
        self.assertEqual(artifact.metadata['feature_schema']['schema_version'], 1)
        self.assertEqual(artifact.metadata['effective_universe_policy'], 'default')
        self.assertEqual(artifact.metadata['pit_index_codes'], ['000905.SH'])
        self.assertEqual(artifact.metadata['universe_version'], 'v1')
        self.assertEqual(artifact.metadata['pit_benchmark_code'], 'CSI500_PIT_EXBOARD_ST')
        self.assertEqual(artifact.metadata['missing_value_strategy'], MISSING_VALUE_STRATEGY_NATIVE_NAN)
        self.assertEqual(artifact.metadata['pruning']['rule'], 'none')
        self.assertEqual(artifact.metadata['version_tag'], 'regstrong-v1')
        self.assertEqual(artifact.metadata['lgb_params']['num_leaves'], 15)
        self.assertEqual(artifact.metadata['lgb_params']['min_data_in_leaf'], 50)
        self.assertEqual(artifact.metadata['lgb_params']['lambda_l1'], 1.0)
        self.assertEqual(artifact.metadata['lgb_params']['lambda_l2'], 1.0)
        self.assertEqual(artifact.metadata['lgb_params']['feature_fraction'], 0.6)
        self.assertEqual(artifact.metadata['label_definition'], LABEL_DEFINITION_VERSION)
        self.assertEqual(
            artifact.metadata['data_snapshot_version'],
            f'{(d - timezone.timedelta(days=10)).isoformat()}..{d.isoformat()}',
        )
        self.assertRegex(artifact.metadata['schema_version'], r'^[0-9a-f]{12}$')
        self.assertIn('git_commit', artifact.metadata)
        self.assertIn('code_version', artifact.metadata)
        self.assertTrue(any(name.endswith('_x_macro_phase') for name in artifact.feature_names))
        self.assertTrue(FeatureImportanceSnapshot.objects.filter(model_artifact=artifact).exists())
        self.assertTrue(ModelVersion.objects.filter(model_type=ModelVersion.ModelType.LIGHTGBM, version=artifact.version).exists())
        self.assertTrue(EnsembleWeightSnapshot.objects.filter(date=d).exists())
        first_save_kwargs = mock_save_artifacts.call_args_list[0].kwargs
        self.assertEqual(first_save_kwargs['version'], f'lgb-3d-{d.isoformat()}-regstrong-v1')
        self.assertEqual(first_save_kwargs['extra_metadata']['missing_value_strategy'], MISSING_VALUE_STRATEGY_NATIVE_NAN)
        self.assertEqual(first_save_kwargs['extra_metadata']['version_tag'], 'regstrong-v1')
        self.assertEqual(first_save_kwargs['extra_metadata']['lgb_params']['num_leaves'], 15)

    @patch('apps.prediction.tasks_lightgbm._refresh_ensemble_weights')
    @patch('apps.prediction.tasks_lightgbm._save_model_artifacts')
    @patch('apps.prediction.tasks_lightgbm.CalibratedClassifierCV')
    @patch('apps.prediction.tasks_lightgbm.lgb.train')
    def test_no_activate_leaves_the_serving_fleet_untouched(
            self, mock_train, mock_calibrator_cls, mock_save_artifacts, mock_refresh_ensemble):
        d = self._seed_features()
        self._seed_training_fleet(d)

        serving_version_name = f'lgb-3d-{(d - timezone.timedelta(days=1)).isoformat()}-serving'
        serving_artifact = LightGBMModelArtifact.objects.create(
            horizon_days=3,
            version=serving_version_name,
            status=LightGBMModelArtifact.Status.READY,
            artifact_path='/models/lightgbm/serving/',
            metrics_json={'accuracy': 0.55, 'test_accuracy': 0.55},
            feature_names=['rsi'],
            training_window_start=d - timezone.timedelta(days=10),
            training_window_end=d - timezone.timedelta(days=1),
            trained_at=timezone.now(),
            is_active=True,
        )
        serving_model_version = ModelVersion.objects.create(
            model_type=ModelVersion.ModelType.LIGHTGBM,
            version=serving_version_name,
            status=ModelVersion.Status.READY,
            artifact_path='/models/lightgbm/serving/',
            metrics={'accuracy': 0.55, 'test_accuracy': 0.55},
            training_window_start=d - timezone.timedelta(days=10),
            training_window_end=d - timezone.timedelta(days=1),
            trained_at=timezone.now(),
            is_active=True,
        )

        class StubModel:
            def feature_importance(self, importance_type):
                self.importance_type = importance_type
                return np.array([0.8, 0.4, 0.2, 0.1, 0.05] + [0.01] * 26)

            def predict(self, matrix):
                return np.tile(np.array([[0.2, 0.3, 0.5]]), (matrix.shape[0], 1))

        class StubCalibrator:
            def fit(self, matrix, labels):
                self.matrix = matrix
                self.labels = labels
                return self

            def predict_proba(self, matrix):
                return np.tile(np.array([[0.2, 0.3, 0.5]]), (matrix.shape[0], 1))

        mock_train.return_value = StubModel()
        mock_calibrator_cls.return_value = StubCalibrator()

        results = train_lightgbm_models(
            training_start_date=str(d - timezone.timedelta(days=10)),
            training_end_date=str(d),
            version_tag='no-act-v1',
            horizons=[3],
            activate=False,
        )

        self.assertEqual(results[3]['status'], 'success')

        trained_artifact = LightGBMModelArtifact.objects.get(
            horizon_days=3,
            version=f'lgb-3d-{d.isoformat()}-no-act-v1',
        )
        self.assertFalse(trained_artifact.is_active)

        serving_artifact.refresh_from_db()
        self.assertTrue(serving_artifact.is_active)

        trained_version = ModelVersion.objects.get(
            model_type=ModelVersion.ModelType.LIGHTGBM,
            version=trained_artifact.version,
        )
        self.assertFalse(trained_version.is_active)
        serving_model_version.refresh_from_db()
        self.assertTrue(serving_model_version.is_active)

        mock_refresh_ensemble.assert_not_called()

    def test_lightgbm_history_list_route_is_not_exposed(self):
        response = self.client.get('/api/v1/lightgbm-predictions/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_lightgbm_model_artifact_storage(self):
        """LightGBM model artifacts should be correctly stored and retrieved."""
        d = timezone.now().date()

        artifact = LightGBMModelArtifact.objects.create(
            horizon_days=3,
            version='lgb-3d-2026-04-12',
            status=LightGBMModelArtifact.Status.READY,
            artifact_path='/models/lightgbm/3d_lgb-3d-2026-04-12/',
            metrics_json={'accuracy': 0.68, 'f1_macro': 0.65},
            feature_names=['rsi', 'pe_ttm_percentile', 'sentiment_7d'],
            training_window_start=d.replace(year=d.year - 5),
            training_window_end=d,
            trained_at=timezone.now(),
            is_active=True,
        )

        response = self.client.get('/api/v1/lightgbm-models/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['version'], 'lgb-3d-2026-04-12')

    def test_lightgbm_prediction_creation(self):
        """LightGBM predictions should be created and persisted."""
        d = timezone.now().date()
        artifact = LightGBMModelArtifact.objects.create(
            horizon_days=3,
            version='test-lgb-3d',
            status=LightGBMModelArtifact.Status.READY,
            is_active=True,
        )

        pred = LightGBMPrediction.objects.create(
            asset=self.asset,
            date=d,
            horizon_days=3,
            up_probability=Decimal('0.45'),
            flat_probability=Decimal('0.30'),
            down_probability=Decimal('0.25'),
            predicted_label='UP',
            confidence=Decimal('0.45'),
            target_price=Decimal('12.3000'),
            stop_loss_price=Decimal('9.8000'),
            risk_reward_ratio=Decimal('2.500000'),
            trade_score=Decimal('1.450000'),
            suggested=True,
            model_artifact=artifact,
            feature_snapshot={'rsi': 60, 'pe_ttm_percentile': 0.3},
            raw_scores={'down': 0.2, 'flat': 0.35, 'up': 0.45},
            calibrated_scores={'down': 0.24, 'flat': 0.28, 'up': 0.48},
        )

        self.assertTrue(LightGBMPrediction.objects.filter(asset=self.asset, date=d).exists())
        retrieved = LightGBMPrediction.objects.get(id=pred.id)
        self.assertEqual(retrieved.predicted_label, 'UP')
        self.assertEqual(float(retrieved.confidence), 0.45)
        self.assertEqual(float(retrieved.trade_score), 1.45)
        self.assertTrue(retrieved.suggested)

    @patch('apps.prediction.tasks_lightgbm._predict_with_lightgbm')
    def test_generate_lightgbm_predictions_task_filters_to_point_in_time_effective_universe(self, mock_predict):
        included_asset = self.asset
        excluded_asset = Asset.objects.create(
            market=self.market,
            symbol='606002',
            ts_code='606002.SH',
            name='Excluded LightGBM Asset',
        )

        d = self._seed_features()
        for offset, as_of in enumerate([d - timezone.timedelta(days=value) for value in range(12)]):
            OHLCV.objects.create(
                asset=excluded_asset,
                date=as_of,
                open=Decimal('10') + Decimal(offset) / Decimal('10'),
                high=Decimal('11') + Decimal(offset) / Decimal('10'),
                low=Decimal('9') + Decimal(offset) / Decimal('10'),
                close=Decimal('10.5') + Decimal(offset) / Decimal('10'),
                adj_close=Decimal('10.5') + Decimal(offset) / Decimal('10'),
                volume=Decimal('100000') + Decimal(offset * 5000),
                amount=Decimal('2500000') + Decimal(offset * 10000),
            )

        artifact = LightGBMModelArtifact.objects.create(
            horizon_days=7,
            version='lgb-universe-test',
            status=LightGBMModelArtifact.Status.READY,
            artifact_path='models/lightgbm/test',
            metrics_json={'accuracy': 0.5},
            feature_names=['rsi'],
            training_window_start=d,
            training_window_end=d,
            trained_at=timezone.now(),
            is_active=True,
        )
        mock_predict.return_value = {
            'model_artifact': artifact,
            'up_probability': Decimal('0.55'),
            'flat_probability': Decimal('0.25'),
            'down_probability': Decimal('0.20'),
            'confidence': Decimal('0.55'),
            'predicted_label': 'UP',
            'target_price': Decimal('11.3000'),
            'stop_loss_price': Decimal('9.7000'),
            'risk_reward_ratio': Decimal('1.500000'),
            'trade_score': Decimal('1.100000'),
            'suggested': True,
            'feature_snapshot': {'rsi': 55.0},
            'raw_scores': {'up': 0.55, 'flat': 0.25, 'down': 0.20},
            'calibrated_scores': {'up': 0.55, 'flat': 0.25, 'down': 0.20},
            'metadata': {'source': 'unit_test'},
        }

        generate_lightgbm_predictions_for_date(target_date=str(d), horizons=[7])

        self.assertTrue(LightGBMPrediction.objects.filter(asset=included_asset, date=d, horizon_days=7).exists())
        self.assertFalse(LightGBMPrediction.objects.filter(asset=excluded_asset, date=d, horizon_days=7).exists())
        mock_predict.assert_called_once()

    def test_lightgbm_batch_endpoint(self):
        """Batch endpoint should handle multiple stock_codes."""
        self._seed_features()

        artifact = LightGBMModelArtifact.objects.create(
            horizon_days=3,
            version='batch-test',
            status=LightGBMModelArtifact.Status.READY,
            is_active=True,
        )

        d = timezone.now().date()
        LightGBMPrediction.objects.create(
            asset=self.asset,
            date=d,
            horizon_days=3,
            up_probability=Decimal('0.50'),
            flat_probability=Decimal('0.30'),
            down_probability=Decimal('0.20'),
            predicted_label='UP',
            confidence=Decimal('0.50'),
            model_artifact=artifact,
        )

        response = self.client.post(
            '/api/v1/lightgbm-predictions/batch/',
            {'date': str(d), 'stock_codes': [self.asset.symbol], 'horizons': [3]},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn(self.asset.symbol, response.data['results'])

    def test_lightgbm_stock_endpoint_returns_symbol_predictions(self):
        d = timezone.now().date()
        artifact = LightGBMModelArtifact.objects.create(
            horizon_days=3,
            version='stock-endpoint-test',
            status=LightGBMModelArtifact.Status.READY,
            is_active=True,
        )
        LightGBMPrediction.objects.create(
            asset=self.asset,
            date=d,
            horizon_days=3,
            up_probability=Decimal('0.61'),
            flat_probability=Decimal('0.24'),
            down_probability=Decimal('0.15'),
            predicted_label='UP',
            confidence=Decimal('0.61'),
            target_price=Decimal('12.3000'),
            stop_loss_price=Decimal('10.9000'),
            risk_reward_ratio=Decimal('1.800000'),
            trade_score=Decimal('1.120000'),
            suggested=True,
            model_artifact=artifact,
        )

        response = self.client.get(f'/api/v1/lightgbm-predictions/{self.asset.symbol}/?date={d.isoformat()}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['stock_code'], self.asset.symbol)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['horizon_days'], 3)
        self.assertEqual(response.data['results'][0]['model_version'], artifact.version)
        self.assertEqual(response.data['results'][0]['target_price'], '12.3000')
        self.assertEqual(response.data['results'][0]['stop_loss_price'], '10.9000')
        self.assertEqual(response.data['results'][0]['risk_reward_ratio'], '1.800000')
        self.assertEqual(response.data['results'][0]['trade_score'], '1.120000')
        self.assertTrue(response.data['results'][0]['suggested'])

    def test_feature_importance_trends_endpoint_groups_recent_history(self):
        d = timezone.now()
        artifact_latest = LightGBMModelArtifact.objects.create(
            horizon_days=3,
            version='trend-latest',
            status=LightGBMModelArtifact.Status.READY,
            trained_at=d,
            is_active=True,
        )
        artifact_prior = LightGBMModelArtifact.objects.create(
            horizon_days=3,
            version='trend-prior',
            status=LightGBMModelArtifact.Status.READY,
            trained_at=d - timezone.timedelta(days=7),
            is_active=False,
        )
        artifact_other_horizon = LightGBMModelArtifact.objects.create(
            horizon_days=7,
            version='trend-7d',
            status=LightGBMModelArtifact.Status.READY,
            trained_at=d - timezone.timedelta(days=3),
            is_active=False,
        )

        FeatureImportanceSnapshot.objects.create(
            model_artifact=artifact_prior,
            horizon_days=3,
            feature_name='rsi_x_relative_volume_5d',
            importance_score=0.5,
            importance_rank=1,
        )
        FeatureImportanceSnapshot.objects.create(
            model_artifact=artifact_latest,
            horizon_days=3,
            feature_name='rsi_x_relative_volume_5d',
            importance_score=0.8,
            importance_rank=1,
        )
        FeatureImportanceSnapshot.objects.create(
            model_artifact=artifact_other_horizon,
            horizon_days=7,
            feature_name='factor_composite_x_sentiment',
            importance_score=0.7,
            importance_rank=1,
        )

        response = self.client.get('/api/v1/lightgbm-models/feature-importance-trends/?horizon_days=3&limit_models=5&top_n=5')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['horizon_days'], 3)
        self.assertEqual(response.data['results'][0]['feature_trends'][0]['feature_name'], 'rsi_x_relative_volume_5d')
        self.assertEqual(len(response.data['results'][0]['feature_trends'][0]['snapshots']), 2)

    @patch('apps.prediction.views_lightgbm.generate_lightgbm_predictions_for_date.delay')
    def test_lightgbm_recalculate_queues_task(self, mock_delay):
        """Recalculate endpoint should queue prediction task."""
        response = self.client.post(
            '/api/v1/lightgbm-predictions/recalculate/',
            {'target_date': str(timezone.now().date()), 'horizons': [3, 7]},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        mock_delay.assert_called_once()

    @patch('apps.prediction.views_lightgbm.train_lightgbm_models.delay')
    def test_lightgbm_train_queues_task(self, mock_delay):
        """Train endpoint should queue training task."""
        response = self.client.post(
            '/api/v1/lightgbm-predictions/train/',
            {'training_start_date': '2021-04-12', 'training_end_date': '2026-04-11'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        mock_delay.assert_called_once()

    def test_lightgbm_vs_heuristic_coexist(self):
        """
        LightGBM and heuristic predictions should coexist independently.
        This verifies the parallel API pattern.
        """
        from .models import PredictionResult

        d = timezone.now().date()

        # Create LightGBM prediction
        lgb_artifact = LightGBMModelArtifact.objects.create(
            horizon_days=3,
            version='lgb-v1',
            status=LightGBMModelArtifact.Status.READY,
            is_active=True,
        )
        lgb_pred = LightGBMPrediction.objects.create(
            asset=self.asset,
            date=d,
            horizon_days=3,
            up_probability=Decimal('0.60'),
            flat_probability=Decimal('0.25'),
            down_probability=Decimal('0.15'),
            predicted_label='UP',
            confidence=Decimal('0.60'),
            model_artifact=lgb_artifact,
        )

        # Create heuristic prediction
        from .models import ModelVersion
        heuristic_version = ModelVersion.objects.create(
            model_type=ModelVersion.ModelType.ENSEMBLE,
            version='heuristic-v1',
            status=ModelVersion.Status.READY,
            is_active=True,
        )
        heuristic_pred = PredictionResult.objects.create(
            asset=self.asset,
            date=d,
            horizon_days=3,
            up_probability=Decimal('0.45'),
            flat_probability=Decimal('0.30'),
            down_probability=Decimal('0.25'),
            predicted_label='UP',
            confidence=Decimal('0.45'),
            model_version=heuristic_version,
        )

        # Both should exist independently
        self.assertTrue(LightGBMPrediction.objects.filter(asset=self.asset, date=d).exists())
        self.assertTrue(PredictionResult.objects.filter(asset=self.asset, date=d).exists())

        # Retrieve both
        lgb = LightGBMPrediction.objects.get(asset=self.asset, date=d)
        heuristic = PredictionResult.objects.get(asset=self.asset, date=d)

        # Verify they're different
        self.assertNotEqual(float(lgb.confidence), float(heuristic.confidence))
        self.assertEqual(float(lgb.up_probability), 0.60)
        self.assertEqual(float(heuristic.up_probability), 0.45)
