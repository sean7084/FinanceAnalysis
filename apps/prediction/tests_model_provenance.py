"""#145: the provenance block recorded on artifacts, ModelVersions and backtest runs.

The acceptance is that two artifacts trained on different windows (or feature sets)
are distinguishable from their stored rows alone, and that a row never claims a code
version it could not read.
"""
from datetime import date
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.prediction.tasks_lightgbm import (
    LABEL_DEFINITION_VERSION,
    _feature_schema_version,
    _model_provenance,
)

PROVENANCE_KEYS = {
    'label_definition',
    'data_snapshot_version',
    'code_version',
    'git_commit',
    'schema_version',
}


class ModelProvenanceTests(SimpleTestCase):
    def test_windows_and_schemas_are_distinguishable_from_the_block_alone(self):
        first = _model_provenance(date(2020, 1, 1), date(2021, 1, 1), ['alpha', 'beta'])
        later = _model_provenance(date(2021, 1, 1), date(2022, 1, 1), ['alpha', 'beta'])
        other_schema = _model_provenance(date(2020, 1, 1), date(2021, 1, 1), ['alpha', 'gamma'])

        self.assertEqual(set(first), PROVENANCE_KEYS)
        self.assertEqual(first['data_snapshot_version'], '2020-01-01..2021-01-01')
        self.assertNotEqual(first['data_snapshot_version'], later['data_snapshot_version'])
        self.assertNotEqual(first['schema_version'], other_schema['schema_version'])
        self.assertEqual(first['label_definition'], LABEL_DEFINITION_VERSION)

    def test_schema_version_tracks_the_ordered_column_list(self):
        self.assertEqual(_feature_schema_version(['a', 'b']), _feature_schema_version(['a', 'b']))
        self.assertNotEqual(_feature_schema_version(['a', 'b']), _feature_schema_version(['b', 'a']))

    def test_commit_fields_are_null_when_git_cannot_be_read(self):
        with patch('apps.prediction.tasks_lightgbm.subprocess.run', side_effect=OSError('no git')):
            block = _model_provenance(date(2020, 1, 1), date(2021, 1, 1), ['alpha'])
        self.assertIsNone(block['git_commit'])
        self.assertIsNone(block['code_version'])

    def test_commit_fields_are_null_when_git_exits_nonzero(self):
        class Failed:
            returncode = 128
            stdout = ''

        with patch('apps.prediction.tasks_lightgbm.subprocess.run', return_value=Failed()):
            block = _model_provenance(date(2020, 1, 1), date(2021, 1, 1), ['alpha'])
        self.assertIsNone(block['git_commit'])
        self.assertIsNone(block['code_version'])
