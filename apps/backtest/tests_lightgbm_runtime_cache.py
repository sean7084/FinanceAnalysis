from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.backtest.models import BacktestRun
from apps.backtest.tasks import _get_lightgbm_runtime


class LightGBMRuntimeArtifactCacheTests(SimpleTestCase):
    def _artifact(self):
        return SimpleNamespace(id=47, version='lgb-7d-2026-11-09')

    def test_repeated_runtime_lookup_selects_the_artifact_once(self):
        run = BacktestRun(parameters={
            'lightgbm_model_artifact_id': 47,
            'lightgbm_model_artifact_version': 'lgb-7d-2026-11-09',
        })
        cache = {}
        with patch('apps.backtest.tasks._get_selected_lightgbm_artifact', return_value=self._artifact()) as select, \
                patch('apps.backtest.tasks._load_model_artifacts', return_value={'metadata': {'feature_names': ['f']}}), \
                patch('apps.backtest.tasks._resolve_missing_value_strategy', return_value='native_nan'):
            first = _get_lightgbm_runtime(run, 7, cache)
            second = _get_lightgbm_runtime(run, 7, cache)
        self.assertIs(first, second)
        self.assertEqual(select.call_count, 1)
