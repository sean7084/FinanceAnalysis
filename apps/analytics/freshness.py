"""One computed report of how far every stored watermark trails the trading calendar.

The ETF chain learned to observe itself: ``check_etf_rotation_feed_health`` writes a
``FEED_STALE`` row when the benchmark or the feature cross-section lags the newest bar. The
stock chain never got that step. A prewarmed dashboard that finds no ``FactorScore`` logs
``critical`` and returns, so "the scheduler stopped writing" and "the market was quiet" look
identical from every page. A prediction sweep that hits its time budget is worse: it leaves a
handful of rows for the date, which reads as "almost nothing was tradeable today" rather than
"the job was truncated".

This module answers one question for every domain -- *how many sessions behind is the newest
stored row, and is that a defect yet?* -- as a value computed on read.

Deliberately not a model. A stored verdict needs an anchor row and a cleanup step (see
``ETFRotationSignalRun.latest_feed_stale``); a verdict computed here has neither, so when the
data catches up the report goes green by itself and nothing has to be deleted.

Two rules keep it from becoming noise:

* **A domain is not due until its beat entry has had time to run the morning after the
  session it writes.** Every writer for session D runs on D+1 (00:10-04:15), so the due
  instant is anchored to ``expected + 1 day``; until then the *previous* session is what
  should be on hand, and the comparison target is the session before the expected one.
  Anchoring to the expected session's own morning would put the due instant hours in the
  past by the time that session closes at 15:00, and every domain whose writer runs
  overnight would read stale from the close until the writer caught up. Without the gate
  every domain reports stale for the four hours the nightly chain takes, and an alert
  nobody can act on is an alert nobody reads.
* **Sessions come from the exchange calendar**, through ``apps.core.timez`` and
  ``apps.analytics.technical_staleness``. ``timezone.localdate()`` would name the in-progress
  session from 08:00 onward and roughly double the false-positive window.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from apps.core.timez import SESSION_TZ, session_date_of, session_has_closed
from apps.markets.calendar_utils import DEFAULT_EXCHANGE_CODE

from .technical_staleness import (
    latest_official_trade_date,
    ordered_trading_dates_for_exchange,
    trading_date_positions,
    trading_day_distance,
)

logger = logging.getLogger(__name__)

#: One key, one report. The 900 s default is measured against the ``*/5``
#: ``check_alert_rules`` poll: a shorter TTL re-runs the full scan set (including the
#: unindexed ``OHLCV.date`` sort) three times per poll cycle, a longer one delays a breach
#: past the next dispatch. Do not share ``DATA_LIMITS_CACHE_KEY`` -- that one is 60 s.
FRESHNESS_CACHE_KEY = 'stock_freshness_report'
DEFAULT_FRESHNESS_CACHE_SECONDS = 900
#: A sweep below this share of the newest date's universe is a truncated run, not a thin
#: market. The reference measurements in runbook-stale-data.md are 5/498 and 68/498, so the
#: gap between a truncated sweep and a full one is an order of magnitude, not a rounding error.
DEFAULT_PREDICTION_MIN_COVERAGE_RATIO = 0.90
#: Macro series publish monthly; 45 natural days is the window ``macro_freshness`` already
#: ships with, reused here so the page and the command cannot disagree.
MACRO_MAX_AGE_DAYS = 45


class ReasonCode:
    """The report's vocabulary, defined once.

    The first four literals predate this module: ``apps.etf_rotation.signal_runs`` wrote them
    into ``ETFRotationSignalRun.reason_code`` and the ledger tests match them verbatim, so
    their values are frozen. The rest name the stock chain and the report itself.
    """

    # ETF feed-health ledger codes (byte-identical to the pre-extraction literals).
    BENCHMARK_MISSING = 'benchmark_missing'
    FEATURE_MISSING = 'feature_missing'
    BENCHMARK_LAG = 'benchmark_lag'
    FEATURE_LAG = 'feature_lag'

    # One lag code per watermark, so a consumer can act without parsing the label.
    OHLCV_LAG = 'ohlcv_lag'
    INDICATOR_LAG = 'indicator_lag'
    SIGNAL_EVENT_LAG = 'signal_event_lag'
    FACTOR_SCORE_LAG = 'factor_score_lag'
    PREDICTION_LAG = 'prediction_lag'
    SIGNAL_LAG = 'signal_lag'
    MACRO_STALE = 'macro_stale'

    # Defects that are not a lag: no rows at all, or a date that exists but is half-written.
    MISSING_ROWS = 'missing_rows'
    PREDICTION_TRUNCATED = 'prediction_truncated'

    # The report could not reach a verdict. Never silently folded into ``ok``.
    CALENDAR_UNKNOWN = 'calendar_unknown'
    COVERAGE_UNAVAILABLE = 'coverage_unavailable'
    PROBE_FAILED = 'probe_failed'


#: Report order. Stable so a dashboard card does not reshuffle between polls.
DOMAIN_ORDER = (
    'stock_ohlcv',
    'stock_indicators',
    'stock_signal_events',
    'stock_factor_scores',
    'stock_predictions',
    'stock_lightgbm_predictions',
    'etf_bars',
    'etf_benchmark',
    'etf_features',
    'etf_signal',
    'stock_ledger',
    'macro',
)

DOMAIN_LABELS = {
    'stock_ohlcv': 'Stock daily bars',
    'stock_indicators': 'Technical indicators',
    'stock_signal_events': 'Signal events',
    'stock_factor_scores': 'Composite factor scores',
    'stock_predictions': 'Heuristic predictions',
    'stock_lightgbm_predictions': 'LightGBM predictions',
    'etf_bars': 'ETF daily bars',
    'etf_benchmark': 'ETF benchmark index',
    'etf_features': 'ETF feature snapshots',
    'etf_signal': 'ETF rotation signal',
    'stock_ledger': 'Stock ledger signal',
    'macro': 'Macro snapshots',
}

#: "Stale when the lag is at least this many sessions", not "this much lag is allowed".
#: ``1`` reproduces the ETF page's long-standing ``is_stale = lag_sessions >= 1``; ``2``
#: tolerates exactly one missing session because the derived layer may legitimately trail
#: the bars by the session it is computing from. Macro is in natural days and never ``not_due``.
DOMAIN_STALE_AFTER_SESSIONS = {
    'stock_ohlcv': 1,
    'stock_indicators': 2,
    'stock_signal_events': 2,
    'stock_factor_scores': 2,
    'stock_predictions': 1,
    'stock_lightgbm_predictions': 1,
    'etf_bars': 1,
    'etf_benchmark': 1,
    'etf_features': 1,
    'etf_signal': 1,
    'stock_ledger': 1,
    'macro': MACRO_MAX_AGE_DAYS,
}

#: Beijing wall-clock instant *on the morning after* the expected session by which the
#: domain must hold that session's rows. Every beat entry that writes a session runs between
#: 00:10 and 04:15 on that same morning; the entry is named beside each time so a schedule
#: change is checked against this table. ``None`` means age-based only (macro), which is why
#: macro never reports ``not_due``.
DOMAIN_DUE_TIMES = {
    # sync-a-shares-daily-from-tushare (00:10) -> 01:00
    'stock_ohlcv': time(1, 0),
    # the 00:10 dispatcher's indicator chain -> 02:00
    'stock_indicators': time(2, 0),
    # the 00:10 dispatcher's signal chain -> 02:00
    'stock_signal_events': time(2, 0),
    # the 00:10 dispatcher's factor chain -> 02:00
    'stock_factor_scores': time(2, 0),
    # generate-predictions-daily (02:00) -> 03:00
    'stock_predictions': time(3, 0),
    # generate-lightgbm-predictions-daily (02:30) -> 03:30
    'stock_lightgbm_predictions': time(3, 30),
    # sync-etf-daily-bars-daily (00:45) -> 01:30
    'etf_bars': time(1, 30),
    # sync-etf-benchmark-index-daily (01:05) -> 01:30
    'etf_benchmark': time(1, 30),
    # compute-etf-features-daily (01:20) -> 02:30
    'etf_features': time(2, 30),
    # generate-etf-rotation-signal-daily (03:45) -> 04:05
    'etf_signal': time(4, 5),
    # generate-stock-selection-signal-daily (03:00) -> 03:30
    'stock_ledger': time(3, 30),
    # sync-macro-data-monthly is monthly; age-based, no due instant.
    'macro': None,
}

#: The beat entry each due time is measured from. Read by the schedule-drift test; a job
#: moved earlier than its due-grace would otherwise produce nightly false alarms. Macro has
#: no clock entry to mirror.
DOMAIN_BEAT_ENTRIES = {
    'stock_ohlcv': 'sync-a-shares-daily-from-tushare',
    'stock_indicators': 'sync-a-shares-daily-from-tushare',
    'stock_signal_events': 'sync-a-shares-daily-from-tushare',
    'stock_factor_scores': 'sync-a-shares-daily-from-tushare',
    'stock_predictions': 'generate-predictions-daily',
    'stock_lightgbm_predictions': 'generate-lightgbm-predictions-daily',
    'etf_bars': 'sync-etf-daily-bars-daily',
    'etf_benchmark': 'sync-etf-benchmark-index-daily',
    'etf_features': 'compute-etf-features-daily',
    'etf_signal': 'generate-etf-rotation-signal-daily',
    'stock_ledger': 'generate-stock-selection-signal-daily',
}

#: The lag code a stale domain reports.
DOMAIN_LAG_REASON_CODES = {
    'stock_ohlcv': ReasonCode.OHLCV_LAG,
    'stock_indicators': ReasonCode.INDICATOR_LAG,
    'stock_signal_events': ReasonCode.SIGNAL_EVENT_LAG,
    'stock_factor_scores': ReasonCode.FACTOR_SCORE_LAG,
    'stock_predictions': ReasonCode.PREDICTION_LAG,
    'stock_lightgbm_predictions': ReasonCode.PREDICTION_LAG,
    'etf_bars': ReasonCode.OHLCV_LAG,
    # The ETF lag codes are the ones the feed-health ledger already writes, so a reader
    # moving between the page and the ledger sees one vocabulary.
    'etf_benchmark': ReasonCode.BENCHMARK_LAG,
    'etf_features': ReasonCode.FEATURE_LAG,
    'etf_signal': ReasonCode.SIGNAL_LAG,
    'stock_ledger': ReasonCode.SIGNAL_LAG,
    'macro': ReasonCode.MACRO_STALE,
}

#: Domains whose newest date must also be measured for coverage. A truncated sweep is
#: invisible to a lag check: the date the rows belong to is current, only most members of
#: the universe are missing from it.
PREDICTION_COVERAGE_SOURCES = {
    'stock_predictions': 'ensemble',
    'stock_lightgbm_predictions': 'lightgbm',
}

#: Domains the four-minute alert loop may page on. The ETF domains are excluded: they
#: already alert through the ``FEED_STALE`` ledger path, and paging twice for one defect is
#: how an operator learns to ignore the pager.
ETF_DOMAINS = ('etf_bars', 'etf_benchmark', 'etf_features', 'etf_signal')
ALERTED_DOMAINS = tuple(key for key in DOMAIN_ORDER if key not in ETF_DOMAINS)


def freshness_report(*, as_of=None, refresh=False) -> dict:
    """The current freshness verdict for every domain.

    ``as_of`` overrides the instant the report is computed at (an aware ``datetime``, or a
    ``date`` read as the end of that day). An injected instant is never cached: writing a
    report built for a simulated clock into the shared cache would hand production a verdict
    about a day that is not today. ``refresh`` bypasses the cache read but still writes, which
    is what a caller forcing a fresh look wants.

    The returned mapping is read-only; callers must not mutate the cached copy.
    """
    now = _resolve_as_of(as_of)
    if as_of is not None:
        return _build_report(now)

    if not refresh:
        cached = cache.get(FRESHNESS_CACHE_KEY)
        if cached is not None:
            return cached

    report = _build_report(now)
    ttl = _cache_seconds()
    if ttl > 0:
        cache.set(FRESHNESS_CACHE_KEY, report, ttl)
    return report


def _cache_seconds():
    return max(int(getattr(settings, 'STOCK_FRESHNESS_CACHE_SECONDS',
                           DEFAULT_FRESHNESS_CACHE_SECONDS) or 0), 0)


def _min_coverage_ratio():
    return float(getattr(settings, 'PREDICTION_MIN_COVERAGE_RATIO',
                         DEFAULT_PREDICTION_MIN_COVERAGE_RATIO))


def _resolve_as_of(as_of):
    if as_of is None:
        return timezone.now()
    if isinstance(as_of, datetime):
        if timezone.is_naive(as_of):
            raise ValueError('freshness_report(as_of=...) requires an aware datetime or a date')
        return as_of
    if isinstance(as_of, date):
        # The end of that Beijing day: after the close, before the next morning's due
        # instants. "As of Wednesday" therefore reads Wednesday's close state -- Wednesday's
        # rows are current, and the writers that fill them overnight are not late yet.
        return datetime.combine(as_of, time(23, 59), tzinfo=SESSION_TZ)
    raise TypeError('freshness_report(as_of=...) accepts an aware datetime or a date')


def _build_report(now):
    now = now.astimezone(SESSION_TZ)
    today = now.date()
    session = session_date_of(now)
    dates = ordered_trading_dates_for_exchange(DEFAULT_EXCHANGE_CODE, today)
    positions = trading_date_positions(dates)

    if not session_has_closed(session, now):
        # ``session_today()`` names the in-progress session from 08:00 onward, and an
        # in-progress session cannot have a complete bar. The reference is the most
        # recently *finished* session until 15:00.
        session = latest_official_trade_date(dates, session - timedelta(days=1))
    expected = latest_official_trade_date(dates, session) if session is not None else None

    universe = _UniverseOnce()
    domains = [
        _domain_entry(
            key, now=now, today=today, dates=dates, positions=positions, expected=expected,
            universe=universe,
        )
        for key in DOMAIN_ORDER
    ]
    return {
        'generated_at': now.isoformat(),
        'as_of': today.isoformat(),
        'domains': domains,
    }


def _domain_entry(key, *, now, today, dates, positions, expected, universe):
    due_time = DOMAIN_DUE_TIMES[key]
    # The writer for session D runs on the morning of D+1 (all due times are before 15:00,
    # so this never lands inside the expected session itself). Anchoring to the expected
    # session's own morning -- already in the past once that session closes at 15:00 -- made
    # every overnight writer's domain read stale from the close until it ran.
    if due_time is None or expected is None:
        due_at = None
    else:
        due_at = datetime.combine(expected + timedelta(days=1), due_time, tzinfo=SESSION_TZ)
    due = due_at is None or now >= due_at

    if key == 'macro':
        try:
            return _macro_entry(today=today)
        except Exception as exc:  # noqa: BLE001 - same containment as the probes below
            logger.warning('Freshness probe for macro failed: %s', exc)
            return _entry(
                key, latest=None, expected=today, lag=None,
                status='unknown', reason_code=ReasonCode.PROBE_FAILED,
                detail={'error': _error_text(exc)},
            )

    try:
        latest, detail = _PROBES[key]()
    except Exception as exc:  # noqa: BLE001 - one broken probe must not hide the other ten
        logger.warning('Freshness probe for %s failed: %s', key, exc)
        return _entry(
            key, latest=None, expected=expected, lag=None,
            status='unknown', reason_code=ReasonCode.PROBE_FAILED,
            detail={'error': _error_text(exc)}, due_at=due_at,
        )

    detail = dict(detail)
    target = expected
    if not due and expected is not None:
        target = latest_official_trade_date(dates, expected - timedelta(days=1))

    threshold = DOMAIN_STALE_AFTER_SESSIONS[key]
    lag = None
    if latest is None:
        status, reason_code = 'missing', ReasonCode.MISSING_ROWS
    elif target is None:
        status, reason_code = 'unknown', ReasonCode.CALENDAR_UNKNOWN
    else:
        lag = _sessions_behind(positions, latest, target)
        if lag is None:
            status, reason_code = 'unknown', ReasonCode.CALENDAR_UNKNOWN
        elif lag <= 0:
            # The due gate exists to avoid chasing a writer that has not run yet, not
            # to call stored data "pending". When ``latest >= expected`` the rows for
            # the expected session are already on hand, so there is nothing to wait
            # for and the verdict is ``ok`` whatever the clock says.
            arrived = latest >= expected
            status, reason_code = ('ok' if due or arrived else 'not_due'), ''
        elif lag >= threshold:
            status, reason_code = 'stale', DOMAIN_LAG_REASON_CODES[key]
        else:
            status, reason_code = 'ok', ''

    # Only a domain that is due *and* level has a date worth measuring: before the due
    # instant the hourly reconcile may legitimately be part-way through backfilling today's
    # rows, and measuring then would page at 15:45 on a normal evening repair. A missing
    # watermark has no coverage either, and the universe lookup is not free enough to run
    # blind.
    if key in PREDICTION_COVERAGE_SOURCES and status == 'ok':
        coverage, error = _prediction_coverage(
            PREDICTION_COVERAGE_SOURCES[key], latest, universe,
        )
        if error is None:
            detail.update(coverage)
            ratio = coverage.get('coverage_ratio')
            if ratio is not None and ratio < _min_coverage_ratio():
                status, reason_code = 'stale', ReasonCode.PREDICTION_TRUNCATED
        else:
            # The lag is fine but the sweep's completeness is unknowable; saying ``ok``
            # would assert a fact the report does not have.
            status, reason_code = 'unknown', ReasonCode.COVERAGE_UNAVAILABLE
            detail['error'] = error

    return _entry(
        key, latest=latest, expected=expected, lag=lag,
        status=status, reason_code=reason_code, detail=detail, due_at=due_at,
    )


def _macro_entry(*, today):
    from apps.macro.models import macro_column_outage, macro_freshness

    info = macro_freshness(as_of=today, max_age_days=MACRO_MAX_AGE_DAYS)
    latest = info['latest']
    if latest is None:
        status, reason_code = 'missing', ReasonCode.MISSING_ROWS
    elif info['stale']:
        status, reason_code = 'stale', ReasonCode.MACRO_STALE
    else:
        status, reason_code = 'ok', ''
    # The row can arrive every month while a column inside it has stopped. A critical column
    # NULL on every one of the newest snapshots is a stale feed even when ``latest`` is
    # yesterday -- that is exactly the 2026-09..11 yield outage, which the date check passed.
    from apps.macro.providers import CRITICAL_MACRO_FIELDS

    dark = sorted(macro_column_outage(CRITICAL_MACRO_FIELDS, consecutive=3))
    if dark and status == 'ok':
        status, reason_code = 'stale', ReasonCode.MACRO_STALE
    return {
        'key': 'macro',
        'label': DOMAIN_LABELS['macro'],
        'latest': latest,
        'expected': today.isoformat(),
        'lag_sessions': info['age_days'],
        'stale_after_sessions': MACRO_MAX_AGE_DAYS,
        'status': status,
        'reason_code': reason_code,
        # Hand-written rather than routed through ``_entry`` because macro is the one
        # age-based domain. The three schedule keys stay for a uniform payload: macro
        # has no clock slot and no beat entry to mirror, and filling ``beat_entry``
        # with ``sync-macro-data-monthly`` would break the schedule-drift set assertion.
        'due_time': None,
        'due_at': None,
        'beat_entry': None,
        'detail': {'basis': 'natural_days', 'max_age_days': MACRO_MAX_AGE_DAYS,
                   'dark_columns': dark},
    }


def _entry(key, *, latest, expected, lag, status, reason_code, detail, due_at=None):
    due_time = DOMAIN_DUE_TIMES[key]
    return {
        'key': key,
        'label': DOMAIN_LABELS[key],
        'latest': latest.isoformat() if latest is not None else None,
        'expected': expected.isoformat() if expected is not None else None,
        'lag_sessions': lag,
        'stale_after_sessions': DOMAIN_STALE_AFTER_SESSIONS[key],
        'status': status,
        'reason_code': reason_code,
        # The schedule contract, rendered for the card: the Beijing wall-clock slot the
        # domain is expected by, the instant this report measured against, and the beat
        # entry that owns it. ``beat_entry`` uses ``.get()`` because macro has no entry.
        'due_time': due_time.isoformat(timespec='minutes') if due_time is not None else None,
        'due_at': due_at.isoformat() if due_at is not None else None,
        'beat_entry': DOMAIN_BEAT_ENTRIES.get(key),
        'detail': detail,
    }


def _sessions_behind(positions, latest, target):
    """How many sessions ``latest`` trails ``target``; zero when it is level or ahead.

    ``trading_day_distance`` answers ``None`` for two unrelated situations: a date outside
    the loaded calendar, and ``latest`` newer than ``target``. The second is the normal state
    before a domain's due instant -- the target is then the *previous* session and a current
    watermark is ahead of it by design -- so it is a lag of zero, not an unknown.
    """
    if latest not in positions or target not in positions:
        return None
    distance = trading_day_distance(positions, latest, target)
    return 0 if distance is None else distance


class _UniverseOnce:
    """One report build's point-in-time universe, resolved at most once per date.

    ``gaps_for_date`` resolves the universe itself when it is not handed one, and that
    resolution scans ``OHLCV`` for the date without an index. The two prediction domains
    usually measure the same date, so the build resolves it once and passes it to both. A
    failed resolution is cached too: it becomes a per-domain verdict, not another scan.
    """

    def __init__(self):
        self._trade_date = None
        self._universe = None
        self._error = None

    def get(self, trade_date):
        if trade_date != self._trade_date:
            # Deferred: the reconciliation module pulls the whole PIT-universe stack, which
            # only the two prediction domains need -- and only after their lag check passed.
            from apps.markets.benchmarking import effective_universe_tradeable_assets

            self._trade_date = trade_date
            self._universe = None
            self._error = None
            try:
                self._universe = effective_universe_tradeable_assets(
                    trade_date,
                    context=f'Prediction reconciliation for {trade_date}',
                )
            except Exception as exc:  # noqa: BLE001 - the caller records the failure as a verdict
                self._error = exc
        if self._error is not None:
            raise self._error
        return self._universe


def _prediction_coverage(source, trade_date, universe):
    """Stored-versus-universe coverage of one prediction date, or why it is unknowable."""
    from apps.prediction.reconciliation import gaps_for_date

    try:
        gap = gaps_for_date(
            trade_date, sources=(source,), universe=universe.get(trade_date),
        )[0]
    except Exception as exc:  # noqa: BLE001 - an unresolvable universe is a verdict, not a crash
        logger.warning('Prediction coverage for %s on %s failed: %s', source, trade_date, exc)
        return None, _error_text(exc)

    if gap.universe_size <= 0:
        return {
            'source': source, 'coverage_ratio': None, 'stored_assets': gap.stored_asset_count,
            'universe_size': 0, 'missing_assets': 0,
        }, None
    return {
        'source': source,
        'coverage_ratio': round(gap.stored_asset_count / gap.universe_size, 4),
        'stored_assets': gap.stored_asset_count,
        'universe_size': gap.universe_size,
        'missing_assets': len(gap.missing_asset_ids),
    }, None


def _error_text(exc):
    return f'{type(exc).__name__}: {exc}'


def _local_date(value):
    if value is None:
        return None
    if timezone.is_naive(value):
        value = timezone.make_aware(value, SESSION_TZ)
    return timezone.localtime(value).date()


def _newest_timestamp_date(model):
    value = model.objects.order_by('-timestamp').values_list('timestamp', flat=True).first()
    return _local_date(value)


def _probe_stock_ohlcv():
    # The only unbounded read left: ``OHLCV.date`` has no index (only the ``(asset, date)``
    # uniqueness index), so this must sort the whole table. That is what the 900 s cache is
    # for; an index here is a separate change with its own write cost.
    from apps.markets.models import OHLCV

    return OHLCV.objects.order_by('-date').values_list('date', flat=True).first(), {}


def _probe_stock_indicators():
    from .models import TechnicalIndicator

    return _newest_timestamp_date(TechnicalIndicator), {}


def _probe_stock_signal_events():
    from .models import SignalEvent

    return _newest_timestamp_date(SignalEvent), {}


def _probe_stock_factor_scores():
    from django.db.models import Max

    from apps.factors.models import FactorScore

    newest = FactorScore.objects.filter(
        mode=FactorScore.FactorMode.COMPOSITE,
    ).aggregate(latest=Max('date'))['latest']
    return newest, {}


def _probe_stock_predictions():
    from django.db.models import Max

    from apps.prediction.models import PredictionResult

    return PredictionResult.objects.aggregate(latest=Max('date'))['latest'], {}


def _probe_stock_lightgbm_predictions():
    from django.db.models import Max

    from apps.prediction.models_lightgbm import LightGBMPrediction

    return LightGBMPrediction.objects.aggregate(latest=Max('date'))['latest'], {}


def _probe_etf_bars():
    # Deferred imports keep this module importable from ``apps.etf_rotation`` code (the
    # reason codes below are shared) without dragging the ETF app in at load time.
    from apps.etf_rotation.signal_runs import latest_bar_date

    return latest_bar_date(), {}


def _probe_etf_benchmark():
    from django.db.models import Max

    from apps.markets.models import BenchmarkIndexDaily

    code = str(getattr(settings, 'ETF_BENCHMARK_CODE', '') or '')
    if not code:
        # No configured benchmark is a missing feed, not a reason to scan every index.
        return None, {'benchmark_code': ''}
    newest = BenchmarkIndexDaily.objects.filter(index_code=code).aggregate(
        latest=Max('trade_date'))['latest']
    return newest, {'benchmark_code': code}


def _probe_etf_features():
    from apps.etf_rotation.signal_runs import latest_snapshot_date

    return latest_snapshot_date(), {}


def _probe_etf_signal():
    """The newest production signal, plus the last attempt so a page can name the failure.

    ``ETFRotationSignal.date`` says what the strategy saw; the run ledger says whether
    anything tried since. A card built on the date alone cannot distinguish "the market told
    us to hold" from "the job was refused", which is the defect the ledger was added for.
    """
    from apps.etf_rotation.models import ETFRotationSignal, ETFRotationSignalRun

    newest = (
        ETFRotationSignal.objects
        .exclude(signal_type=ETFRotationSignal.SignalType.SHADOW)
        .exclude(backfilled=True)
        .order_by('-date', '-created_at')
        .values('date', 'model_version')
        .first()
    )
    last_attempt = (
        ETFRotationSignalRun.objects
        .exclude(signal_type=ETFRotationSignalRun.SignalType.HEALTH)
        .order_by('-created_at')
        .first()
    )
    detail = {
        'model_version': None if newest is None else newest['model_version'],
        'last_attempt': None if last_attempt is None else {
            'date': last_attempt.date.isoformat(),
            'signal_type': last_attempt.signal_type,
            'outcome': last_attempt.outcome,
            'reason_code': last_attempt.reason_code,
            'message': last_attempt.message,
            'created_at': last_attempt.created_at.isoformat(),
        },
    }
    return (None if newest is None else newest['date']), detail


def _probe_stock_ledger():
    """The newest stock selection signal date; the ledger's daily selection job."""
    from apps.stock_ledger.models import StockSelectionSignal

    newest = (
        StockSelectionSignal.objects.order_by('-date', '-created_at')
        .values('date', 'driver', 'horizon_days')
        .first()
    )
    if newest is None:
        return None, {'driver': None, 'horizon_days': None}
    return newest['date'], {'driver': newest['driver'], 'horizon_days': newest['horizon_days']}


_PROBES = {
    'stock_ohlcv': _probe_stock_ohlcv,
    'stock_indicators': _probe_stock_indicators,
    'stock_signal_events': _probe_stock_signal_events,
    'stock_factor_scores': _probe_stock_factor_scores,
    'stock_predictions': _probe_stock_predictions,
    'stock_lightgbm_predictions': _probe_stock_lightgbm_predictions,
    'etf_bars': _probe_etf_bars,
    'etf_benchmark': _probe_etf_benchmark,
    'etf_features': _probe_etf_features,
    'etf_signal': _probe_etf_signal,
    'stock_ledger': _probe_stock_ledger,
}
