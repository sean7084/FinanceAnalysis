"""The client's macro release-lag table must equal the server setting.

The macro pages compute lag-aware reads in TypeScript because the client cannot
read Django settings. `frontend/src/lib/macroSeries.ts` mirrors
`settings.MACRO_RELEASE_LAG_DAYS`; this pins the two together and fails on a
regex miss rather than passing silently.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

FRONTEND = Path(__file__).resolve().parents[2] / 'frontend' / 'src' / 'lib' / 'macroSeries.ts'


class MacroReleaseLagContractTests(SimpleTestCase):
    def test_the_client_lag_table_matches_the_server_setting(self):
        source = FRONTEND.read_text(encoding='utf-8')
        match = re.search(r'MACRO_RELEASE_LAG_DAYS[^=]*=\s*\{(.*?)\}', source, re.DOTALL)
        self.assertIsNotNone(
            match, 'MACRO_RELEASE_LAG_DAYS not found in frontend/src/lib/macroSeries.ts'
        )
        pairs = dict(re.findall(r'(\w+):\s*(\d+)', match.group(1)))
        self.assertTrue(pairs, 'MACRO_RELEASE_LAG_DAYS parsed to an empty table')
        client = {key: int(value) for key, value in pairs.items()}
        server = {key: int(value) for key, value in settings.MACRO_RELEASE_LAG_DAYS.items()}
        self.assertEqual(client, server)
