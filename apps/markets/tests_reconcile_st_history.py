"""``reconcile_st_history``: the diff must be resolvable by explicit explanations.

The command's contract is "diff=0 or every diff explained". Until this test existed the
second half was unimplementable — any diff raised, so the archive's 113 explained rows
could not be re-run over. ``--explain`` records investigated diffs (with their reasons)
and only unexplained ones fail.
"""
from datetime import date, timedelta
from io import StringIO
from tempfile import TemporaryDirectory
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from apps.markets.models import Asset, AssetSTInterval, IndexMembership, Market


class ReconcileStHistoryTests(TestCase):
    def setUp(self):
        as_of = timezone.localdate()
        self.market = Market.objects.create(code='SSE', name='Shanghai Stock Exchange')
        self.st_both = Asset.objects.create(
            market=self.market, symbol='600001', ts_code='600001.SH', name='ST甲')
        self.extra = Asset.objects.create(
            market=self.market, symbol='600002', ts_code='600002.SH', name='正常乙')
        self.missing = Asset.objects.create(
            market=self.market, symbol='600003', ts_code='600003.SH', name='ST丙')
        for asset in (self.st_both, self.extra, self.missing):
            IndexMembership.objects.create(
                asset=asset, index_code='000905.SH', index_name='CSI500', trade_date=as_of)
        start = as_of - timedelta(days=30)
        AssetSTInterval.objects.create(asset=self.st_both, start_date=start, end_date=None)
        AssetSTInterval.objects.create(asset=self.extra, start_date=start, end_date=None)
        # ``self.missing`` has no interval: it is the blind-spot shape.
        self.output_dir = TemporaryDirectory()
        self.addCleanup(self.output_dir.cleanup)

    def _run(self, explain_text=None):
        options = {
            'as_of': timezone.localdate().isoformat(),
            'report_dir': self.output_dir.name,
            'stdout': StringIO(),
            'stderr': StringIO(),
        }
        if explain_text is not None:
            explain_path = Path(self.output_dir.name) / 'explain.txt'
            explain_path.write_text(explain_text, encoding='utf-8')
            options['explain'] = str(explain_path)
        call_command('reconcile_st_history', **options)
        report = next(Path(self.output_dir.name).glob('st-reconciliation-*.md'))
        return report.read_text(encoding='utf-8')

    def test_unexplained_diff_fails(self):
        with self.assertRaises(CommandError) as raised:
            self._run()

        message = str(raised.exception)
        self.assertIn('1 missing', message)
        self.assertIn('1 extra', message)

    def test_fully_explained_diff_passes_and_records_reasons(self):
        report = self._run(
            '# investigated 2026-12\n'
            '600002.SH renamed away from ST after the as-of date\n'
            '600003.SH ST before its first namechange record (bounded blind spot)\n'
        )

        self.assertIn('## Explained', report)
        self.assertIn('600002.SH', report)
        self.assertIn('renamed away from ST', report)
        self.assertIn('600003.SH', report)
        self.assertIn('bounded blind spot', report)
        self.assertIn('Explained: 2 of 2', report)

    def test_partially_explained_diff_still_fails_and_lists_the_rest(self):
        with self.assertRaises(CommandError) as raised:
            self._run('600002.SH renamed away from ST\n')

        message = str(raised.exception)
        self.assertIn('1 missing', message)
        self.assertIn('0 extra', message)
        report = next(Path(self.output_dir.name).glob('st-reconciliation-*.md')).read_text(encoding='utf-8')
        self.assertIn('Explained: 1 of 2', report)
        # The unexplained blind-spot candidate stays visible in its own section.
        self.assertIn('600003.SH', report.split('## Missing (blind-spot candidates, unexplained)')[1])
