"""Test runner that seeds the database sentinels once per test database.

See ``apps.markets.test_sentinels`` for why the ST coverage guard needs one.
"""
from django.test.runner import DiscoverRunner


class SentinelDiscoverRunner(DiscoverRunner):
    def setup_databases(self, **kwargs):
        result = super().setup_databases(**kwargs)
        from apps.markets.test_sentinels import seed_st_layer_sentinel

        seed_st_layer_sentinel()
        return result
