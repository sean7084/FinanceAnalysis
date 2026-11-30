from datetime import date

from django.test import TestCase


class MacroFeatureContextCacheTests(TestCase):
    def test_same_date_queries_macro_tables_once(self):
        from apps.prediction.tasks_lightgbm import _macro_feature_context

        cache = {}
        day = date(2024, 9, 30)
        with self.assertNumQueries(2):
            first = _macro_feature_context(day, cache)
            second = _macro_feature_context(day, cache)
        self.assertEqual(first, second)

    def test_different_dates_do_not_share_the_cache_entry(self):
        from apps.prediction.tasks_lightgbm import _macro_feature_context

        cache = {}
        with self.assertNumQueries(4):
            _macro_feature_context(date(2024, 9, 30), cache)
            _macro_feature_context(date(2024, 10, 8), cache)
