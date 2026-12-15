"""File the #157 re-baseline evidence: valuation rules against the registered working set.

This is the archivable version of the block that ``validate_data_quality`` writes to a
timestamped, untracked directory. It reads ``IndexValuationDaily``, runs the same pure rules
against the registered 20-code working set (pre-registration
``docs/reports/preregistration/etf-valuation-working-set-2026-12-15.md``), appends one ledger
row carrying the pre-registration digest and writes a markdown report under ``docs/reports``.
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.etf_rotation import evidence, valuation_qc
from apps.etf_rotation.models import (
    ETFDaily, ETFIndexMapping, ETFUniverse, IndexValuationDaily,
)


class Command(BaseCommand):
    help = 'Report IndexValuationDaily quality against the registered working set (#157).'

    def add_arguments(self, parser):
        parser.add_argument('--start', default=None, help='Panel start (ISO). Default: earliest row.')
        parser.add_argument('--end', default=None, help='Panel end (ISO). Default: latest row.')
        parser.add_argument('--as-of', default=None, help='Staleness reference date (ISO).')
        parser.add_argument('--out', default=None,
                            help='Markdown path. Default: '
                                 'docs/reports/etf-index-valuation-quality-<date>.md')
        parser.add_argument('--preregistration', default=None,
                            help='Pre-registration file; its sha256[:12] digest is recorded in '
                                 'the ledger row and the report.')

    def handle(self, *args, **options):
        rows = list(
            IndexValuationDaily.objects.order_by('index_code', 'date').values(
                'index_code', 'date', 'pe_ttm', 'pb', 'turnover_rate',
            )
        )
        start = date.fromisoformat(options['start']) if options['start'] else (
            min(row['date'] for row in rows) if rows else None
        )
        end = date.fromisoformat(options['end']) if options['end'] else (
            max(row['date'] for row in rows) if rows else None
        )
        if start and end:
            rows = [row for row in rows if start <= row['date'] <= end]
        expected_dates = sorted(set(
            ETFDaily.objects.filter(date__gte=start, date__lte=end)
            .values_list('date', flat=True)
        )) if start and end else []
        working_set = set(valuation_qc.VALUATION_WORKING_SET)
        as_of = date.fromisoformat(options['as_of']) if options['as_of'] else timezone.localdate()

        report = valuation_qc.quality_report(
            rows, working_set=working_set,
            expected_dates_by_index={code: expected_dates for code in working_set},
            as_of=as_of,
        )
        mapped_codes = set(ETFIndexMapping.objects.values_list('index_code', flat=True))
        pool = {
            'mapped_indices': len(mapped_codes),
            'working_set_in_mapped': len(working_set & mapped_codes),
            'etfs_in_working_set': (
                ETFIndexMapping.objects.filter(index_code__in=working_set)
                .values_list('etf_id', flat=True).distinct().count()
            ),
            'etf_universe': ETFUniverse.objects.count(),
        }
        prereg_path = options['preregistration'] or ''
        digest = evidence.preregistration_file_digest(prereg_path)
        critical = [issue for issue in report['issues'] if issue['severity'] == 'critical']
        spot_ok = all(row['plausible'] for row in report['spot_check'])
        verdict = 'pass' if not critical and spot_ok else (
            'fail: ' + '; '.join(sorted({issue['issue_type'] for issue in critical}))
        )
        record = evidence.record_measurement(
            context={
                'measurement': 'index_valuation_quality',
                'working_set': list(valuation_qc.VALUATION_WORKING_SET),
                'panel_start': str(start), 'panel_end': str(end), 'as_of': str(as_of),
            },
            results={
                'coverage': report['coverage'], 'pool': pool,
                'history_depth': report['history_depth'], 'null_rates': report['null_rates'],
                'staleness': report['staleness'],
                'critical_issues': len(critical),
                'issue_types': [issue['issue_type'] for issue in report['issues']],
            },
            verdict=verdict,
            preregistration=digest,
        )
        text = _render(report, start=start, end=end, as_of=as_of, pool=pool,
                       prereg_path=prereg_path, digest=digest, verdict=verdict)
        out = options['out'] or os.path.join(
            str(settings.BASE_DIR), 'docs/reports',
            f'etf-index-valuation-quality-{timezone.localdate().isoformat()}.md',
        )
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(text, encoding='utf-8')
        self.stdout.write(text)
        self.stdout.write(f'written: {out}')
        self.stdout.write(f'ledger: {record["id"]} ({verdict})')


def _render(report, *, start, end, as_of, pool, prereg_path, digest, verdict) -> str:
    coverage = report['coverage']
    null_rates = report['null_rates']
    depth = report['history_depth']
    depth_ok = not any(issue['rule'] == 'history_depth' for issue in report['issues'])
    stale_codes = [
        issue for issue in report['issues']
        if issue['issue_type'] == 'etf_index_valuation_index_stale'
    ]
    min_depth = min((cell['pe_pb_sessions'] for cell in depth.values()), default=None)
    min_turnover = min((cell['turnover_sessions'] for cell in depth.values()), default=None)
    lines = [
        '# IndexValuationDaily quality (#157 re-baseline)',
        '',
        f'Panel: {start}..{end}. Staleness reference: {as_of}. Rows: {report["total"]}.',
        '',
        '## Rules (gate denominator: the registered working set)',
        '',
        '| rule | reading | verdict |',
        '| :--- | :--- | :--- |',
        f'| PE null rate | {null_rates["pe_ttm"]["null"]}/{null_rates["pe_ttm"]["total"]} '
        f'({_pct(null_rates["pe_ttm"]["rate"])}) | '
        f'{"fail" if any(i["rule"] == "null_rate" and i.get("field") == "pe_ttm" for i in report["issues"]) else "pass"} |',
        f'| PB null rate | {null_rates["pb"]["null"]}/{null_rates["pb"]["total"]} '
        f'({_pct(null_rates["pb"]["rate"])}) | '
        f'{"fail" if any(i["rule"] == "null_rate" and i.get("field") == "pb" for i in report["issues"]) else "pass"} |',
        f'| date gaps | {len(report["missing_dates"])} index(es) with gaps | '
        f'{"fail" if report["missing_dates"] else "pass"} |',
        f'| working-set coverage | {coverage["covered"]}/{coverage["expected"]} '
        f'({_pct(coverage["ratio"])}) | '
        f'{"fail" if any(i["rule"] == "coverage" for i in report["issues"]) else "pass"} |',
        f'| history depth | min {min_depth} pe/pb sessions, {min_turnover} turnover sessions | '
        f'{"pass" if depth_ok else "fail"} |',
        f'| staleness | latest {report["staleness"]["latest"]}, '
        f'{report["staleness"]["age_days"]} day(s) | '
        f'{"fail" if report["staleness"]["stale"] else "pass"} |',
        f'| per-code staleness | {len(stale_codes)} code(s) stale | '
        f'{"warn" if stale_codes else "pass"} |',
        '',
        '## Issues',
        '',
    ]
    if not report['issues']:
        lines.append('- none')
    for issue in report['issues']:
        lines.append(
            f'- **{issue["severity"]}** `{issue["issue_type"]}`: {issue["details"]}'
        )
    lines.extend([
        '',
        '## Re-baseline (registered working set)',
        '',
        f'Pre-registration: `{prereg_path or "n/a"}` (digest `{digest or "n/a"}`). The gate '
        f'denominator is the {coverage["expected"]}-code registered working set; the old '
        'denominators (299 mapped indices → 2.01%, ADV-eligible pool → 12.1%) are invalid '
        'readings for this family and are superseded by citation, not edited.',
        '',
        f'**Verdict:** {verdict}',
        '',
        '## Declared limitations',
        '',
        f'- Pool coverage: {pool["working_set_in_mapped"]}/{pool["mapped_indices"]} mapped indices '
        f'({_pct(_ratio(pool["working_set_in_mapped"], pool["mapped_indices"]))}), '
        f'{pool["etfs_in_working_set"]}/{pool["etf_universe"]} ETFs '
        f'({_pct(_ratio(pool["etfs_in_working_set"], pool["etf_universe"]))}).',
        '- Codes outside the working set with rows: '
        + (', '.join(coverage['out_of_set']) if coverage['out_of_set'] else 'none') + '.',
        '- Stored snapshot has_index_valuation flags are 6-code-era; nightly refresh covers new dates.',
        '',
        '## Spot check',
        '',
        'The reference column is a published plausibility range, not a second feed: '
        'TuShare publishes no second valuation quote on this entitlement.',
        '',
        '| index | date | PE TTM | PB | turnover | plausible | reference |',
        '| :--- | :--- | ---: | ---: | ---: | :--- | :--- |',
    ])
    for row in report['spot_check']:
        lines.append(
            f'| {row["index_code"]} | {row["date"]} | {_num(row["pe_ttm"])} | '
            f'{_num(row["pb"])} | {_num(row["turnover_rate"])} | '
            f'{"yes" if row["plausible"] else "no"} | {row["reference"]} |'
        )
    lines.append('')
    return '\n'.join(lines)


def _ratio(numerator, denominator):
    return (numerator / denominator) if denominator else None


def _pct(value):
    return 'n/a' if value is None else f'{value:.2%}'


def _num(value):
    return 'n/a' if value is None else f'{float(value):.4f}'
