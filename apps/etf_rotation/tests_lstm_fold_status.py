"""A capture-mode run must never report 'ok' while a fold has no predictor (#189 follow-up).

The rev2 grid died with ``fold 0: could not train a LSTM model on its training dates
(ok).`` — the trainer's capture mode returned ``status='ok'`` even though the first
fold's validation range sat entirely before ``ETF_TRAINING_START`` and produced no
payload, so the engine's error message showed the status instead of the reason.
"""
import inspect
from unittest.mock import patch

from django.core.management.base import CommandError
from django.test import SimpleTestCase

from apps.etf_rotation import train_lstm
from apps.etf_rotation.management.commands.run_etf_rotation_backtest import Command


def _fold(index=0):
    return type('Fold', (), {'fold_index': index})()


BASE = {'panel_start': '2016-01-29', 'panel_end': '2023-12-29'}


class CaptureFoldResultTests(SimpleTestCase):
    def test_missing_predictor_is_incomplete_and_names_the_reason_and_the_floor(self):
        result = train_lstm._capture_fold_result(
            folds=[_fold(0), _fold(1)],
            reports=[
                {'fold_index': 0, 'status': 'skipped', 'reason': 'empty fold date range after purge'},
                {'fold_index': 1, 'status': 'trained'},
            ],
            predictors={1: object()},
            base=BASE,
        )
        self.assertEqual(result['status'], 'incomplete_folds')
        self.assertIn('empty fold date range after purge', result['reason'])
        self.assertIn('ETF_TRAINING_START', result['reason'])
        self.assertIn('fold 0', result['reason'])

    def test_all_predictors_present_stays_ok(self):
        result = train_lstm._capture_fold_result(
            folds=[_fold(0)],
            reports=[{'fold_index': 0, 'status': 'trained'}],
            predictors={0: object()},
            base=BASE,
        )
        self.assertEqual(result['status'], 'ok')
        self.assertNotIn('reason', result)

    def test_capture_mode_is_wired_to_the_strict_helper(self):
        # The behaviour tests below cover the helper and the consumer; this pins the one
        # line that connects them, because a revert of the capture branch would otherwise
        # leave every behavioural test green (the exact failure this fix exists for).
        source = inspect.getsource(train_lstm.train_walk_forward)
        self.assertIn('_capture_fold_result(', source)

    def test_a_non_floor_reason_does_not_claim_the_floor(self):
        result = train_lstm._capture_fold_result(
            folds=[_fold(0)],
            reports=[{'fold_index': 0, 'status': 'skipped', 'reason': 'non-finite validation loss'}],
            predictors={},
            base=BASE,
        )
        self.assertEqual(result['status'], 'incomplete_folds')
        self.assertIn('non-finite validation loss', result['reason'])
        self.assertNotIn('ETF_TRAINING_START', result['reason'])


class FoldPredictorErrorMessageTests(SimpleTestCase):
    def test_error_carries_the_fold_reason_not_a_bare_ok(self):
        stub = {
            'status': 'ok',
            'folds': [{'fold_index': 0, 'status': 'skipped',
                       'reason': 'empty fold date range after purge'}],
            'fold_predictors': {},
        }
        with patch('apps.etf_rotation.train_lstm.train_walk_forward', return_value=stub):
            with self.assertRaises(CommandError) as raised:
                Command._fold_predictor(
                    _fold(0), model_type='LSTM', options={},
                    panel_start='2016-01-29', panel_end='2023-12-29',
                )
        message = str(raised.exception)
        self.assertIn('empty fold date range after purge', message)
        self.assertNotIn('(ok)', message)

    def test_a_bare_ok_status_is_never_echoed_as_the_detail(self):
        stub = {'status': 'ok', 'folds': [], 'fold_predictors': {}}
        with patch('apps.etf_rotation.train_lstm.train_walk_forward', return_value=stub):
            with self.assertRaises(CommandError) as raised:
                Command._fold_predictor(
                    _fold(0), model_type='LSTM', options={},
                    panel_start='2016-01-29', panel_end='2023-12-29',
                )
        self.assertNotIn('(ok)', str(raised.exception))
