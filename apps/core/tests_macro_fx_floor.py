"""#171: the 2010 ``fxcm_usdollar`` NULLs are excused; nothing from 2011 on is.

The 2010 block is an external-source gap (no integrated source returns that year —
probed 2026-12-08), declared in the column's ``help_text``. The per-date DQ scan must
start at the declared history floor for this one field, not merely downgrade it.
"""
from collections import Counter
from datetime import date

from django.test import TestCase

from apps.core.management.commands.validate_data_quality import Command
from apps.macro.models import MacroSnapshot


class MacroFxHistoryFloorTests(TestCase):
    def setUp(self):
        # Both rows carry NULL fxcm_usdollar; only the 2010 one is expected to be silent.
        MacroSnapshot.objects.create(date=date(2010, 6, 1))
        MacroSnapshot.objects.create(date=date(2011, 6, 1))

    def _scan(self):
        command = Command()
        calls = []

        def record(*args, **kwargs):
            calls.append(kwargs)

        command._record_date_issue = record  # type: ignore[method-assign]
        command._validate_macro_null_fields(
            date(2010, 1, 1), date(2011, 12, 31), object(),
            Counter(), Counter(), Counter(), Counter(),
        )
        return [
            kwargs for kwargs in calls
            if kwargs.get('field') == 'fxcm_usdollar'
            and kwargs.get('issue_type') == 'missing_macro_field'
        ]

    def test_2010_nulls_are_excused_and_2011_nulls_still_reported(self):
        rows = self._scan()
        self.assertEqual([str(row['trading_date']) for row in rows], ['2011-06-01'])
