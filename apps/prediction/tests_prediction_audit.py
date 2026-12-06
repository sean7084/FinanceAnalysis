"""The prediction audit scores stored predictions against the trainer's own labels (#148).

The load-bearing test is the join: a label keyed under any other date must not reach a
prediction. A future-dated label is the look-ahead shape this audit exists to rule out,
and it is invisible to a metrics test — the numbers would simply be flattering.
"""
from datetime import date
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from apps.prediction.management.commands import audit_prediction_outcomes as audit

COMMAND = 'apps.prediction.management.commands.audit_prediction_outcomes'


class JoinTests(SimpleTestCase):
    def _prediction(self, day=date(2026, 1, 5), asset_id=1):
        return {
            'date': day, 'asset_id': asset_id,
            'up_probability': Decimal('0.6'), 'predicted_label': 'UP',
            'model_artifact__version': 'v',
        }

    def test_the_exact_key_is_required(self):
        joined, unmatched = audit.join_predictions_to_labels(
            [self._prediction()],
            {(date(2026, 1, 5), 1): ('UP', 0.05)},
        )
        self.assertEqual(len(joined), 1)
        self.assertEqual(unmatched, 0)
        self.assertEqual(joined[0]['label'], 'UP')

    def test_a_label_under_another_date_never_matches(self):
        # The look-ahead shape: the correct key is absent and a future-dated label exists.
        joined, unmatched = audit.join_predictions_to_labels(
            [self._prediction()],
            {(date(2026, 1, 6), 1): ('UP', 0.05)},
        )
        self.assertEqual(joined, [])
        self.assertEqual(unmatched, 1)

    def test_a_label_for_another_asset_never_matches(self):
        joined, unmatched = audit.join_predictions_to_labels(
            [self._prediction()],
            {(date(2026, 1, 5), 2): ('UP', 0.05)},
        )
        self.assertEqual(joined, [])
        self.assertEqual(unmatched, 1)


class SummariseTests(SimpleTestCase):
    def test_hit_rate_counts_directional_calls_only(self):
        rows = [
            {'predicted_label': 'UP', 'label': 'UP',
             'up_probability': Decimal('0.8'), 'fwd_return': 0.05},
            {'predicted_label': 'UP', 'label': 'DOWN',
             'up_probability': Decimal('0.7'), 'fwd_return': -0.04},
            {'predicted_label': 'FLAT', 'label': 'UP',
             'up_probability': Decimal('0.5'), 'fwd_return': 0.01},
        ]

        summary = audit.summarise(rows)

        self.assertEqual(summary['directional'], 2)
        self.assertEqual(summary['hits'], 1)
        self.assertAlmostEqual(summary['hit_rate'], 0.5)
        self.assertEqual(summary['predictions'], 3)

    def test_deciles_order_by_up_probability(self):
        rows = [
            {'predicted_label': 'UP', 'label': 'UP',
             'up_probability': Decimal(probability), 'fwd_return': realized}
            for probability, realized in [
                ('0.1', -0.05), ('0.2', -0.04), ('0.3', -0.03), ('0.4', -0.02), ('0.5', 0.0),
                ('0.6', 0.01), ('0.7', 0.02), ('0.8', 0.03), ('0.9', 0.04), ('0.95', 0.05),
            ]
        ]

        summary = audit.summarise(rows)

        self.assertEqual([bucket['n'] for bucket in summary['deciles']], [1] * 10)
        self.assertLess(summary['deciles'][0]['mean_return'],
                        summary['deciles'][-1]['mean_return'])
        self.assertEqual(len(summary['calibration']), 9)  # bins hit by 0.1..0.95


class CommandTests(TestCase):
    def test_the_report_is_keyed_to_the_model_version_and_uses_the_same_key(self):
        from apps.markets.models import Asset, Market
        from apps.prediction.models_lightgbm import LightGBMPrediction

        market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        asset = Asset.objects.create(
            market=market, symbol='600001', ts_code='600001.SH', name='Audit Asset')
        LightGBMPrediction.objects.create(
            asset=asset, date=date(2026, 1, 5), horizon_days=3,
            up_probability=Decimal('0.600000'), flat_probability=Decimal('0.200000'),
            down_probability=Decimal('0.200000'), predicted_label='UP',
            confidence=Decimal('0.600000'),
        )

        with patch(f'{COMMAND}.tl._label_records_for_training',
                   return_value={(date(2026, 1, 5), asset.id): ('UP', 0.05)}) as labels:
            out = StringIO()
            call_command(
                'audit_prediction_outcomes',
                horizons='3', start_date='2026-01-01', end_date='2026-01-31', stdout=out,
            )

        text = out.getvalue()
        self.assertIn('3d — 2026-01-01..2026-01-31', text)
        self.assertIn('hit rate: 1.0000', text)
        self.assertIn('none recorded', text)  # the prediction has no artifact version
        self.assertEqual(labels.call_count, 1)
