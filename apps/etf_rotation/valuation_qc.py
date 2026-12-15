"""Quality rules for ``IndexValuationDaily`` after the 2026-12-15 re-baseline (#157).

The family's gate denominator is the registered working set — the 20 mapped indices TuShare's
``index_dailybasic`` actually serves valuation for (pre-registration:
``docs/reports/preregistration/etf-valuation-working-set-2026-12-15.md``, digest
``daf76ae70db4``). The 70% coverage floor is measured against that working set; pool-wide
coverage (20/299 mapped indices, 580/3009 ETFs) is a declared limitation, not a gate.

Rules: PE/PB null rate, per-index date gaps, working-set coverage, history depth (every covered
working-set code has enough sessions for the 250-session percentile), staleness (global and per
code) and a spot-check table. Pure functions only: the caller supplies rows and expected dates,
so the rules can be tested without a database and reused by both the data-quality command and
the filed report.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

VALUATION_FIELDS = ('pe_ttm', 'pb')
NULL_RATE_LIMIT = 0.05
MIN_INDEX_COVERAGE = 0.7
MIN_PE_PB_SESSIONS = 250
MIN_TURNOVER_SESSIONS = 120
MAX_STALENESS_DAYS = 7
SPOT_CHECK_PER_INDEX = 10
SPOT_CHECK_INDICES = 3

#: Frozen in the pre-registration (``etf-valuation-working-set-2026-12-15.md``, digest
#: ``daf76ae70db4``); a change needs a NEW pre-registration quoting that digest. Pinned against
#: the file's fenced block by ``ValuationWorkingSetTests``.
VALUATION_WORKING_SET = (
    '000001.SH', '000016.SH', '000510.SH', '000922.CSI', '000941.CSI', '000985.CSI',
    '000986.SH', '000989.SH', '000991.SH', '000993.SH', '399001.SZ', '399300.SZ',
    '399303.SZ', '399673.SZ', '399905.SZ', '399967.SZ', '399975.SZ', '399986.SZ',
    '399998.SZ', '932000.CSI',
)


def null_rates(rows, fields=VALUATION_FIELDS) -> dict:
    total = len(rows)
    rates = {}
    for field in fields:
        nulls = sum(1 for row in rows if row.get(field) is None)
        rates[field] = {
            'total': total, 'null': nulls, 'rate': (nulls / total) if total else None,
        }
    return rates


def missing_dates(observed, expected) -> list:
    """Expected dates in the observed range that have no row."""
    observed = sorted(observed)
    if not observed:
        return sorted(expected)
    first, last = observed[0], observed[-1]
    have = set(observed)
    return sorted(day for day in expected if first <= day <= last and day not in have)


def index_coverage(covered_indices, working_set) -> dict:
    """How much of the registered working set has rows; codes outside it are listed, not counted."""
    covered = set(covered_indices)
    work = set(working_set)
    in_set = covered & work
    return {
        'covered': len(in_set),
        'expected': len(work),
        'ratio': (len(in_set) / len(work)) if work else None,
        'missing': sorted(work - covered),
        'out_of_set': sorted(covered - work),
    }


def history_depth(rows) -> dict:
    """Per code: non-null PE+PB sessions, non-null turnover sessions, latest date."""
    depth = {}
    for row in rows:
        code = row['index_code']
        cell = depth.setdefault(
            code, {'pe_pb_sessions': 0, 'turnover_sessions': 0, 'latest': None},
        )
        if row.get('pe_ttm') is not None and row.get('pb') is not None:
            cell['pe_pb_sessions'] += 1
        if row.get('turnover_rate') is not None:
            cell['turnover_sessions'] += 1
        day = row['date']
        if cell['latest'] is None or day > cell['latest']:
            cell['latest'] = day
    return depth


def staleness(latest, as_of, max_age_days: int = MAX_STALENESS_DAYS) -> dict:
    if latest is None:
        return {'latest': None, 'age_days': None, 'stale': True, 'max_age_days': max_age_days}
    age = (as_of - latest).days
    return {
        'latest': latest.isoformat(), 'age_days': age,
        'stale': age > max_age_days, 'max_age_days': max_age_days,
    }


def spot_check(rows, *, per_index: int = SPOT_CHECK_PER_INDEX,
               indices: int = SPOT_CHECK_INDICES) -> list:
    """The most-covered indices' latest rows, with a public plausibility column.

    TuShare publishes no second valuation feed on the entitlement we hold, so the reference
    column is a published *range* (PE 0-200, PB 0-50), not a second quote. It is enough to catch
    a unit or scale error; it is explicitly not a reconciliation against another source.
    """
    by_index = defaultdict(list)
    for row in rows:
        by_index[row['index_code']].append(row)
    ranked = sorted(by_index.items(), key=lambda item: (-len(item[1]), item[0]))[:indices]
    table = []
    for index_code, index_rows in ranked:
        ordered = sorted(index_rows, key=lambda row: row['date'])[-per_index:]
        for row in ordered:
            pe = row.get('pe_ttm')
            pb = row.get('pb')
            plausible = (
                pe is not None and pb is not None and 0 < float(pe) <= 200 and 0 < float(pb) <= 50
            )
            table.append({
                'index_code': index_code, 'date': row['date'].isoformat(),
                'pe_ttm': pe, 'pb': pb, 'turnover_rate': row.get('turnover_rate'),
                'reference': 'tushare.index_dailybasic; public range pe 0-200, pb 0-50',
                'plausible': plausible,
            })
    return table


def quality_report(rows, *, working_set, expected_dates_by_index, as_of,
                   max_null_rate: float = NULL_RATE_LIMIT,
                   min_index_coverage: float = MIN_INDEX_COVERAGE,
                   min_pe_pb_sessions: int = MIN_PE_PB_SESSIONS,
                   min_turnover_sessions: int = MIN_TURNOVER_SESSIONS,
                   max_age_days: int = MAX_STALENESS_DAYS,
                   per_index: int = SPOT_CHECK_PER_INDEX,
                   indices: int = SPOT_CHECK_INDICES) -> dict:
    """All rules and the spot check in one dict; no database access.

    Codes outside the working set are listed in ``coverage['out_of_set']`` and excluded from
    every rule (null rates, gaps, depth, staleness, spot check): the gate is the registered set.
    """
    work = set(working_set)
    coverage = index_coverage({row['index_code'] for row in rows}, work)
    issues = []
    if not rows:
        issues.append({
            'rule': 'coverage', 'issue_type': 'etf_index_valuation_empty',
            'severity': 'critical',
            'details': 'IndexValuationDaily has no rows: the family is absent, not sparse.',
        })
        return {
            'total': 0, 'empty': True, 'null_rates': null_rates([]),
            'coverage': coverage, 'history_depth': {},
            'staleness': staleness(None, as_of, max_age_days),
            'missing_dates': {}, 'issues': issues, 'spot_check': [],
        }

    rows = [row for row in rows if row['index_code'] in work]
    total = len(rows)
    rates = null_rates(rows)
    for field, cell in rates.items():
        if cell['rate'] is not None and cell['rate'] > max_null_rate:
            issues.append({
                'rule': 'null_rate', 'issue_type': 'etf_index_valuation_null_rate',
                'severity': 'warning', 'field': field,
                'details': f'{field} is null in {cell["null"]}/{cell["total"]} rows '
                           f'({cell["rate"]:.2%}) > {max_null_rate:.0%}.',
            })

    observed = defaultdict(list)
    for row in rows:
        observed[row['index_code']].append(row['date'])
    missing = {
        code: missing_dates(dates, expected_dates_by_index.get(code, ()))
        for code, dates in observed.items()
    }
    missing = {code: gaps for code, gaps in missing.items() if gaps}
    for code, gaps in sorted(missing.items()):
        issues.append({
            'rule': 'date_gaps', 'issue_type': 'etf_index_valuation_date_gaps',
            'severity': 'warning', 'index_code': code,
            'details': f'{len(gaps)} expected trading date(s) missing '
                       f'({gaps[0]}..{gaps[-1]}).',
        })

    if coverage['ratio'] is not None and coverage['ratio'] < min_index_coverage:
        issues.append({
            'rule': 'coverage', 'issue_type': 'etf_index_valuation_index_coverage',
            'severity': 'critical',
            'details': f'{coverage["covered"]}/{coverage["expected"]} working-set indices have '
                       f'valuation rows ({coverage["ratio"]:.2%}) < {min_index_coverage:.0%}.',
        })

    depth = history_depth(rows)
    for code in sorted(depth):
        cell = depth[code]
        if (cell['pe_pb_sessions'] < min_pe_pb_sessions
                or cell['turnover_sessions'] < min_turnover_sessions):
            issues.append({
                'rule': 'history_depth', 'issue_type': 'etf_index_valuation_history_depth',
                'severity': 'critical', 'index_code': code,
                'details': f'{code} has {cell["pe_pb_sessions"]} pe/pb session(s) and '
                           f'{cell["turnover_sessions"]} turnover session(s) '
                           f'(need {min_pe_pb_sessions}/{min_turnover_sessions}).',
            })

    latest = max((row['date'] for row in rows), default=None)
    stale = staleness(latest, as_of, max_age_days)
    if latest is not None and stale['stale']:
        issues.append({
            'rule': 'staleness', 'issue_type': 'etf_index_valuation_stale',
            'severity': 'warning',
            'details': f'Latest row is {stale["latest"]}, {stale["age_days"]} day(s) old '
                       f'(limit {max_age_days}).',
        })
    for code in sorted(depth):
        code_latest = depth[code]['latest']
        if code_latest is None:
            continue
        age = (as_of - code_latest).days
        if age > max_age_days:
            issues.append({
                'rule': 'staleness', 'issue_type': 'etf_index_valuation_index_stale',
                'severity': 'warning', 'index_code': code,
                'details': f'{code} latest row is {code_latest}, {age} day(s) old '
                           f'(limit {max_age_days}).',
            })

    return {
        'total': total, 'empty': False, 'null_rates': rates, 'coverage': coverage,
        'history_depth': depth, 'staleness': stale, 'missing_dates': missing,
        'issues': issues,
        'spot_check': spot_check(rows, per_index=per_index, indices=indices),
    }
