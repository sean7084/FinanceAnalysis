"""Lag-0 alignment checkpoint for MacroSnapshot.

Owner ruling: a row's ``date`` is the month the data belongs to, and the publication
delay lives in ``release_lag_days``. The live sync records ``metadata['month']`` and
``metadata['field_months']``; these tests pin ``macro_month_alignment`` to those two keys
using the production shapes that exposed the 2026 drift (March CPI on the May row,
September CPI on the November row with no month recorded, an overdue NULL on the October
row while December is still inside its lag), plus the lag-aware column outage window.
"""
from datetime import date

from django.test import SimpleTestCase, TestCase, override_settings

from apps.macro.models import MacroSnapshot, macro_column_outage, macro_month_alignment

LAG_DAYS = {
    'pmi_manufacturing': 1,
    'pmi_non_manufacturing': 1,
    'cn10y_yield': 2,
    'cn3y_yield': 2,
    'cpi_yoy': 9,
    'ppi_yoy': 9,
}


def _row(day, *, month=None, field_months=None, **values):
    metadata = {}
    if month is not None:
        metadata['month'] = month
    if field_months is not None:
        metadata['field_months'] = field_months
    return {'date': day, 'metadata': metadata, **values}


def _aligned(day, **values):
    """A row exactly how the A2 live sync writes it: the month key plus ``field_months``
    for every populated value."""
    month = day.strftime('%Y%m')
    return _row(day, month=month,
                field_months={field: month for field in values}, **values)


@override_settings(MACRO_RELEASE_LAG_DAYS=LAG_DAYS)
class MacroMonthAlignmentTests(SimpleTestCase):

    def test_a_fully_aligned_lag_zero_dataset_is_clean(self):
        rows = [
            _aligned(date(2026, 4, 1), pmi_manufacturing=50.1, pmi_non_manufacturing=50.4,
                     cpi_yoy=0.9, ppi_yoy=-1.2, cn10y_yield=1.81, cn3y_yield=1.44,
                     fxcm_usdollar=99.1, cny_usd=7.1),
            _aligned(date(2026, 5, 1), pmi_manufacturing=50.4, pmi_non_manufacturing=50.2,
                     cpi_yoy=0.7, ppi_yoy=-1.5, cn10y_yield=1.79, cn3y_yield=1.41),
        ]
        # Order is deliberately reversed: the function sorts by date itself.
        self.assertEqual(
            macro_month_alignment(list(reversed(rows)), today=date(2026, 6, 20)), {})

    def test_a_row_without_field_months_is_a_field_month_mismatch_by_construction(self):
        # Production shape 2026-03: correct values and month key, but no field_months.
        # An unnormalised row is a violation by definition -- that is the point: nothing
        # records which month each value belongs to, so the alignment cannot be proven.
        rows = [_row(date(2026, 3, 1), month='202603',
                     pmi_manufacturing=50.2, pmi_non_manufacturing=50.6,
                     cpi_yoy=1.0, ppi_yoy=-0.8, cn10y_yield=1.9, cn3y_yield=1.5)]
        self.assertEqual(macro_month_alignment(rows, today=date(2026, 4, 20)), {
            'field_month_mismatch': {
                '2026-03-01:pmi_manufacturing': {'expected': '202603', 'recorded': None},
                '2026-03-01:pmi_non_manufacturing': {'expected': '202603', 'recorded': None},
                '2026-03-01:cpi_yoy': {'expected': '202603', 'recorded': None},
                '2026-03-01:ppi_yoy': {'expected': '202603', 'recorded': None},
            },
        })

    def test_the_2026_05_row_shelling_march_values_is_a_month_key_mismatch(self):
        # Production shape 2026-05: the row carries 202603 CPI/PPI/PMI and no metadata.
        rows = [_row(date(2026, 5, 1),
                     pmi_manufacturing=50.5, pmi_non_manufacturing=50.9,
                     cpi_yoy=0.7, ppi_yoy=-1.5, cn10y_yield=1.8, cn3y_yield=1.4)]
        self.assertEqual(macro_month_alignment(rows, today=date(2026, 6, 20)), {
            'month_key_mismatch': {'2026-05-01': {'expected': '202605', 'recorded': None}},
        })

    def test_the_2026_11_row_with_unrecorded_september_cpi_is_a_month_key_mismatch(self):
        # Production shape 2026-11: 202609 CPI/PPI on the November row, nothing recorded.
        rows = [_row(date(2026, 11, 1),
                     pmi_manufacturing=49.8, pmi_non_manufacturing=50.1,
                     cpi_yoy=0.4, ppi_yoy=-2.1, cn10y_yield=1.9, cn3y_yield=1.5)]
        self.assertEqual(macro_month_alignment(rows, today=date(2026, 12, 20)), {
            'month_key_mismatch': {'2026-11-01': {'expected': '202611', 'recorded': None}},
        })

    def test_a_recorded_field_month_behind_the_row_month_is_reported(self):
        # Same 2026-11 row, now self-declared: month says 202611, field_months says 202609.
        rows = [_row(
            date(2026, 11, 1), month='202611',
            field_months={
                'pmi_manufacturing': '202611', 'pmi_non_manufacturing': '202611',
                'cpi_yoy': '202609', 'ppi_yoy': '202611',
            },
            pmi_manufacturing=49.8, pmi_non_manufacturing=50.1,
            cpi_yoy=0.4, ppi_yoy=-2.1, cn10y_yield=1.9, cn3y_yield=1.5,
        )]
        self.assertEqual(macro_month_alignment(rows, today=date(2026, 12, 20)), {
            'field_month_mismatch': {
                '2026-11-01:cpi_yoy': {'expected': '202611', 'recorded': '202609'},
            },
        })

    def test_a_yield_month_recorded_in_field_months_is_checked_too(self):
        # Yields are intra-month series outside the field_months contract; when one does
        # appear, a wrong value is still caught instead of being silently ignored.
        rows = [_row(
            date(2026, 9, 1), month='202609',
            field_months={
                'pmi_manufacturing': '202609', 'pmi_non_manufacturing': '202609',
                'cpi_yoy': '202609', 'ppi_yoy': '202609', 'cn10y_yield': '202608',
            },
            pmi_manufacturing=50.0, pmi_non_manufacturing=50.3,
            cpi_yoy=0.5, ppi_yoy=-1.8, cn10y_yield=1.9, cn3y_yield=1.5,
        )]
        self.assertEqual(macro_month_alignment(rows, today=date(2026, 10, 20)), {
            'field_month_mismatch': {
                '2026-09-01:cn10y_yield': {'expected': '202609', 'recorded': '202608'},
            },
        })

    def test_an_overdue_null_is_reported_but_a_month_inside_its_lag_is_not(self):
        # 2026-10 CPI is NULL past its 9-day lag (a real hole: 0.7 was available);
        # 2026-12 CPI is NULL but not due until 2026-12-10.
        rows = [
            _row(date(2026, 10, 1), month='202610',
                 field_months={
                     'pmi_manufacturing': '202610', 'pmi_non_manufacturing': '202610',
                     'ppi_yoy': '202610', 'cn10y_yield': '202610', 'cn3y_yield': '202610',
                 },
                 pmi_manufacturing=50.3, pmi_non_manufacturing=50.6, ppi_yoy=-2.2,
                 cn10y_yield=1.85, cn3y_yield=1.5),
            _row(date(2026, 12, 1), month='202612',
                 field_months={
                     'pmi_manufacturing': '202612', 'pmi_non_manufacturing': '202612',
                     'ppi_yoy': '202612', 'cn10y_yield': '202612', 'cn3y_yield': '202612',
                 },
                 pmi_manufacturing=50.0, pmi_non_manufacturing=50.2, ppi_yoy=-2.0,
                 cn10y_yield=1.9, cn3y_yield=1.6),
        ]
        self.assertEqual(macro_month_alignment(rows, today=date(2026, 12, 8)), {
            'release_overdue': {'2026-10-01:cpi_yoy': {'lag_days': 9}},
        })


@override_settings(MACRO_RELEASE_LAG_DAYS=LAG_DAYS)
class MacroColumnOutageDueWindowTests(TestCase):

    def test_newest_due_rows_all_null_is_dark_even_when_the_newest_row_is_not_due(self):
        # 2026-12 is inside CPI's 9-day lag; the three newest *due* rows are all NULL,
        # which is the outage the lag-aware window must still report.
        for day in (date(2026, 9, 1), date(2026, 10, 1),
                    date(2026, 11, 1), date(2026, 12, 1)):
            MacroSnapshot.objects.create(date=day, cpi_yoy=None)
        dark = macro_column_outage(['cpi_yoy'], consecutive=3, as_of=date(2026, 12, 8))
        self.assertIn('cpi_yoy', dark)

    def test_rows_inside_their_lag_cannot_establish_an_outage(self):
        # Under lag-0 the newest three rows are legally NULL until 2027-02-10; the old
        # unconditional three-row window would have called this an outage already.
        for day in (date(2026, 12, 1), date(2027, 1, 1), date(2027, 2, 1)):
            MacroSnapshot.objects.create(date=day, cpi_yoy=None)
        self.assertEqual(
            macro_column_outage(['cpi_yoy'], consecutive=3, as_of=date(2026, 12, 8)), {})


class ReleaseLagDefaultsTests(SimpleTestCase):
    """The default lags are counted from the data month's start (issue #281)."""

    def test_defaults_match_the_publication_calendar(self):
        from apps.macro.models import release_lag_days

        self.assertEqual(release_lag_days('cpi_yoy'), 39)
        self.assertEqual(release_lag_days('ppi_yoy'), 39)
        self.assertEqual(release_lag_days('pmi_manufacturing'), 31)
        self.assertEqual(release_lag_days('pmi_non_manufacturing'), 31)
        # Yields and FX are intra-month series and keep their own short lags.
        self.assertEqual(release_lag_days('cn10y_yield'), 2)
        self.assertEqual(release_lag_days('fxcm_usdollar'), 1)


class AlignmentScopeTests(SimpleTestCase):
    """Rows before ``start`` predate the convention and are not judged by it."""

    def test_rows_before_start_are_skipped(self):
        rows = [_row(date(2026, 3, 1), pmi_manufacturing=50.0)]
        self.assertEqual(
            macro_month_alignment(rows, today=date(2026, 6, 1), start=date(2026, 4, 1)), {})

    def test_the_same_row_without_start_is_reported(self):
        # Positive control: the row is genuinely misaligned, so the scope is what hides it.
        rows = [_row(date(2026, 3, 1), pmi_manufacturing=50.0)]
        self.assertIn(
            'month_key_mismatch',
            macro_month_alignment(rows, today=date(2026, 6, 1)))
