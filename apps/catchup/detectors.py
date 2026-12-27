"""Per-series gap detection. Pure database queries -- no provider calls.

Detectors receive a ``CatchUpContext`` and never query the trading calendar
themselves. ``service.run_catch_up`` repairs the calendar first and then rebuilds
``ctx.open_dates``, which is what makes "calendar before everything that scans the
calendar" a structural property rather than a convention someone has to remember.

Because nothing here touches TuShare, ``--dry-run`` is genuinely zero-quota.

Three detection classes, and picking the wrong one is the expensive mistake:

``A`` row-presence
    An open trading day is *supposed* to have a row, so absence is a gap.

``B`` watermark only
    Absence is NOT evidence. ``AssetSuspension`` only holds rows for stocks that
    were actually suspended, so a day with no suspensions legitimately has no rows;
    ``IndexMembership`` comes from ``index_weight``, which publishes on its own
    cadence rather than daily. Scanning these for row presence produces permanent
    false positives and a catch-up that never converges. They are driven instead by
    ``PeriodicTask.last_run_at`` via :mod:`apps.catchup.replay`.

``C`` cross-sectional count
    Per-asset series, where a per-asset x per-day scan would both be slow and collide
    with the structural blackouts documented in runbook-provider-blackout.md §4
    (``margin_detail`` history starts later, ``main_force_net_5d`` starts later,
    some assets have null ``pe_ttm``). Those are permanent and must not be retried.
    A structural blackout removes rows for *some assets on all dates*; a fetch
    failure removes rows for *all assets on some dates*. Aggregating by date and
    comparing against the window's median separates the two.
"""

import statistics
from dataclasses import dataclass
from datetime import date, timedelta

from django.conf import settings
from django.db.models import Count, Max
from django.utils import timezone

from apps.analytics.models import SignalEvent, TechnicalIndicator
from apps.core.timez import SESSION_TZ
from apps.etf_rotation.models import ETFDaily, ETFFeatureSnapshot, ETFRotationSignal
from apps.factors.models import CapitalFlowSnapshot, FactorScore, FundamentalFactorSnapshot
from apps.macro.models import MacroSnapshot
from apps.markets.models import BenchmarkIndexDaily, ExchangeTradingCalendar, OHLCV
from apps.markets.tasks import DEFAULT_INDEX_CODES
from apps.prediction.reconciliation import coverage_gaps

from .replay import missed_window

KIND_DATES = 'dates'
KIND_RANGE = 'range'
KIND_REPLAY = 'replay'

# The calendar detector runs before open_dates is known, so it needs a calendar-day
# window wide enough to contain CATCHUP_LOOKBACK_TRADING_DAYS trading days. Two
# calendar days per trading day covers the longest holiday stretch with room left.
CALENDAR_DAY_PADDING = 2

# Beat entry that owns the daily dispatcher and its post-sync chain. Indicators,
# factor scores and RS_SCORE have no beat entry of their own -- they run as links of
# the post-sync chain, which the dispatcher starts as a chord body -- so the
# dispatcher's watermark is the only evidence available for them.
DAILY_DISPATCHER_ENTRY = 'sync-a-shares-daily-from-tushare'


@dataclass(frozen=True)
class CatchUpContext:
    as_of: date
    open_dates: tuple
    window_start: date
    exchange_code: str = 'SSE'
    dry_run: bool = False
    trigger: str = 'manual'


@dataclass(frozen=True)
class SeriesGap:
    series: str
    kind: str
    missing_dates: tuple = ()
    window_start: date | None = None
    window_end: date | None = None
    estimated_calls: int = 0
    detail: str = ''

    @property
    def is_empty(self):
        if self.kind == KIND_RANGE:
            return self.window_start is None
        return not self.missing_dates

    @property
    def unit_count(self):
        if self.kind == KIND_RANGE:
            return 0 if self.window_start is None else 1
        return len(self.missing_dates)

    @property
    def span(self):
        """``(first, last)`` of whatever this gap covers, for the run record."""
        if self.kind == KIND_RANGE:
            return (self.window_start, self.window_end)
        if not self.missing_dates:
            return (None, None)
        return (self.missing_dates[0], self.missing_dates[-1])


def calendar_scan_start(as_of):
    """Calendar-day floor for the pre-open_dates calendar scan."""
    lookback = int(getattr(settings, 'CATCHUP_LOOKBACK_TRADING_DAYS', 60))
    return as_of - timedelta(days=lookback * CALENDAR_DAY_PADDING)


def _every_calendar_day(start, end):
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def _month_starts_in(start, end):
    """First-of-month stamps in ``[start, end]``, oldest first.

    Macro snapshots are stored on the first day of the month and populated from the
    first available trade date in that month, so month-start is the expected stamp
    -- not the first open trading day.
    """
    months = []
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        if cursor >= start:
            months.append(cursor)
        cursor = date(cursor.year + (cursor.month == 12), (cursor.month % 12) + 1, 1)
    return months


NEIGHBOUR_WINDOW = 3


def cross_sectional_gap_dates(model, ctx, *, date_field='date', min_ratio=None):
    """Open dates whose row count collapsed against the dates on either side.

    The reference is deliberately local. A per-asset series drifts its whole
    universe across a 60-day window -- delistings, ST filtering, a redefined
    effective universe -- and a single window median then reads *every* date after
    the shift as broken. That failure mode is unrecoverable and permanent: no repair
    can restore assets that no longer exist, so the gap never clears and every
    dependent series blocks upstream forever.

    Comparing against both sides separates the two cases. A one-day fetch failure is
    low against its neighbours on each side; a regime shift is low against the past
    but in step with the future. A date with no rows at all is an unambiguous gap
    either way, so it never depends on the reference.
    """
    ratio = (
        float(getattr(settings, 'CATCHUP_CROSS_SECTION_MIN_RATIO', 0.5))
        if min_ratio is None else float(min_ratio)
    )
    if not ctx.open_dates:
        return []
    rows = (
        model.objects.filter(**{
            f'{date_field}__gte': ctx.window_start,
            f'{date_field}__lte': ctx.as_of,
        })
        .values(date_field)
        .annotate(n=Count('id'))
        .values_list(date_field, 'n')
    )
    counts = dict(rows)
    sizes = [counts.get(day, 0) for day in ctx.open_dates]

    def reference(index, step):
        """Median count of the NEIGHBOUR_WINDOW dates on one side.

        Zero counts stay in the median: a date ringed by an outage has no usable
        reference on that side, and a lowered median is safer than a missing one.
        """
        span = range(index + step, index + step * (NEIGHBOUR_WINDOW + 1), step)
        present = [sizes[i] for i in span if 0 <= i < len(sizes)]
        return statistics.median(present) if present else None

    gaps = []
    for index, count in enumerate(sizes):
        if count == 0:
            gaps.append(ctx.open_dates[index])
            continue
        sides = [ref for ref in (reference(index, -1), reference(index, 1)) if ref]
        if not sides:
            continue
        # Requiring *every* side to be higher is what makes a step change safe: at
        # the boundary the forward side is already in the new regime.
        if all(count < ref * ratio for ref in sides):
            gaps.append(ctx.open_dates[index])
    return gaps


# --- Class A: row presence -----------------------------------------------------

def detect_calendar_gap(ctx):
    """Whether the calendar itself has holes. Both exchanges are fetched together,
    so checking SSE alone is enough -- and everything downstream depends on this."""
    start = ctx.window_start
    expected = list(_every_calendar_day(start, ctx.as_of))
    stored = set(ExchangeTradingCalendar.objects.filter(
        exchange_code=ctx.exchange_code,
        trade_date__gte=start,
        trade_date__lte=ctx.as_of,
    ).values_list('trade_date', flat=True))
    missing = tuple(d for d in expected if d not in stored)
    return SeriesGap(
        'trading_calendar', KIND_DATES, missing_dates=missing, estimated_calls=2,
        detail=f'{len(missing)} of {len(expected)} calendar days absent for {ctx.exchange_code}',
    )


def detect_benchmark_gap(ctx):
    """Both benchmark codes, including the H00905.CSI total-return series.

    That series fails silently: TuShare returns an empty frame rather than raising,
    so a one-session lag nulls ``rs_vs_benchmark_*`` for the whole ETF pool and the
    RULE scorer reports a 100%-defensive book as though it were a market call. See
    runbook-sync-failure.md §5.1 for the 2026-10-22 incident.
    """
    missing = []
    for code in DEFAULT_INDEX_CODES:
        stored = set(BenchmarkIndexDaily.objects.filter(
            index_code=code,
            trade_date__gte=ctx.window_start,
            trade_date__lte=ctx.as_of,
        ).values_list('trade_date', flat=True))
        missing.extend((code, day) for day in ctx.open_dates if day not in stored)
    dates = tuple(sorted({day for _, day in missing}))
    detail = '; '.join(f'{code} missing {day}' for code, day in missing[:5])
    return SeriesGap(
        'benchmark_index', KIND_DATES, missing_dates=dates,
        estimated_calls=len(DEFAULT_INDEX_CODES),
        detail=detail or 'complete',
    )


def detect_etf_daily_gap(ctx):
    """Reuses the existing calendar-vs-rows scan rather than reimplementing it.

    ``missing_etf_daily_dates`` is already correct; the only thing wrong with the
    daily path is that ``sync_etf_daily_recent`` bounds it to a trailing 10 calendar
    days. Widening the window here leaves that beat entry alone.
    """
    from apps.etf_rotation.tasks import missing_etf_daily_dates

    dates = tuple(missing_etf_daily_dates(ctx.window_start, ctx.as_of, ctx.exchange_code))
    return SeriesGap(
        'etf_daily', KIND_DATES, missing_dates=dates,
        estimated_calls=2 * len(dates),   # fund_daily + fund_adj per date
        detail=f'{len(dates)} ETF trading dates absent',
    )


def detect_macro_gap(ctx):
    """Month-start stamps with no ``MacroSnapshot`` row."""
    months = tuple(_month_starts_in(ctx.window_start, ctx.as_of))
    stored = set(MacroSnapshot.objects.filter(
        date__gte=ctx.window_start, date__lte=ctx.as_of,
    ).values_list('date', flat=True))
    missing = tuple(m for m in months if m not in stored)
    return SeriesGap(
        'macro_core', KIND_DATES, missing_dates=missing, estimated_calls=5,
        detail=f'missing month-starts: {[m.isoformat() for m in missing]}' if missing else 'complete',
    )


# --- Class B: watermark --------------------------------------------------------

def watermark_detector(series_name, beat_entry, grace_days, estimated_calls=0, kind=KIND_RANGE):
    """Build a detector driven by ``PeriodicTask.last_run_at``.

    ``grace_days`` must be at least the entry's natural cadence or every run looks
    like an outage: a daily entry needs a day, a monthly one needs its whole month.
    """
    def detect(ctx):
        window = missed_window(beat_entry, ctx.as_of, grace_days)
        if window is None:
            return SeriesGap(series_name, kind, detail='watermark fresh')
        start, end = window
        if kind == KIND_REPLAY:
            dates = tuple(d for d in ctx.open_dates if start.date() <= d <= end.date())
            return SeriesGap(
                series_name, KIND_REPLAY, missing_dates=dates,
                estimated_calls=estimated_calls,
                detail=f'{len(dates)} trading days missed since {start:%Y-%m-%d}',
            )
        return SeriesGap(
            series_name, KIND_RANGE, window_start=start.date(), window_end=end.date(),
            estimated_calls=estimated_calls,
            detail=f'{beat_entry} last dispatched {start:%Y-%m-%d}',
        )
    return detect


# --- Class C: cross-sectional --------------------------------------------------

def detect_ohlcv_gap(ctx):
    dates = tuple(cross_sectional_gap_dates(OHLCV, ctx))
    return SeriesGap(
        'ohlcv', KIND_DATES, missing_dates=dates, estimated_calls=0,
        detail=(f'{len(dates)} dates with a collapsed cross-section; one '
                'sync_daily_a_shares run repairs all of them'),
    )


def detect_capital_flow_gap(ctx):
    dates = tuple(cross_sectional_gap_dates(CapitalFlowSnapshot, ctx))
    return SeriesGap(
        'capital_flow', KIND_DATES, missing_dates=dates, estimated_calls=2,
        detail=f'{len(dates)} dates with a collapsed cross-section',
    )


def detect_fundamentals_gap(ctx):
    dates = tuple(cross_sectional_gap_dates(FundamentalFactorSnapshot, ctx))
    return SeriesGap(
        'fundamentals', KIND_DATES, missing_dates=dates, estimated_calls=3,
        detail=f'{len(dates)} dates with a collapsed cross-section',
    )


# --- Derived layer -------------------------------------------------------------

def _local_date(value):
    """The Beijing session date of a stored timestamp.

    ``TechnicalIndicator.timestamp`` is written as the session-key midnight in
    ``SESSION_TZ`` (``apps.core.date_floor.session_key_timestamp``), so under
    ``TIME_ZONE=Asia/Shanghai`` the conversion is an identity -- but it is what makes
    the comparison a calendar-date question rather than an instant one, and it is
    exactly the rule ``apps/analytics/freshness.py`` applies to the same column. The
    panel and this detector must read the stored watermark the same way.
    """
    if value is None:
        return None
    if timezone.is_naive(value):
        value = timezone.make_aware(value, SESSION_TZ)
    return timezone.localtime(value).date()


def _session_watermark_gap(series, watermark_date, ctx, detail):
    """Open sessions after a stored watermark, bounded by ``ctx.as_of``.

    The reference is the official calendar the service already resolved
    (``ctx.open_dates``, served by the (exchange_code, trade_date) index), never
    ``OHLCV.aggregate(Max('date'))``: ``markets_ohlcv.date`` carries no index of
    its own, so that MAX is a full scan of 6.5M rows -- apps/analytics/freshness.py
    pays for exactly that scan behind a 900 s cache, and a detector must not add a
    second uncached copy per hourly tick.

    A session whose bars have not landed is not this series' hole: ``ohlcv``
    (priority 30) is a ``depends_on`` edge, so ``_blocking_upstream`` records
    BLOCKED_UPSTREAM instead, and ``_without_unclosed_session`` drops the session
    that is still trading.
    """
    if watermark_date is None:
        # Nothing stored is not a gap this loop can close: a repair bounded to
        # ctx.open_dates cannot bootstrap an empty table, and an unrepairable gap
        # blocks every dependent series forever. Same decision as
        # detect_etf_features_gap.
        return SeriesGap(series, KIND_REPLAY, detail=f'no stored rows for {series}')
    missing = tuple(day for day in ctx.open_dates if watermark_date < day <= ctx.as_of)
    return SeriesGap(series, KIND_REPLAY, missing_dates=missing, estimated_calls=0,
                     detail=f'{detail}; {len(missing)} session(s) behind the calendar')


def detect_technical_indicator_gap(ctx):
    """The indicator table's newest non-RS row, not the dispatcher watermark.

    ``technical_indicators`` runs as a link of the post-sync chain, a chord body off
    the daily dispatcher, so the dispatcher's ``last_run_at`` stayed
    fresh through the 2026-11 backlog while a budget-eating ``capital_flow`` step kept
    the indicator step from running at all -- and a watermark detector cannot see a
    step that never started.

    ``exclude(indicator_type='RS_SCORE')`` is mandatory: RS_SCORE is written and
    repaired by the separate ``model_data_rs_score`` series, so a fresh RS_SCORE row
    on a stale non-RS set would reproduce the exact blind spot this exists to close.
    The reverse index scan (not ``aggregate(Max('timestamp'))``) is what lets the
    exclusion short-circuit on the standalone ``(timestamp)`` btree -- a MAX cannot
    short-circuit around a filter.
    """
    watermark = _local_date(
        TechnicalIndicator.objects
        .exclude(indicator_type='RS_SCORE')
        .order_by('-timestamp')
        .values_list('timestamp', flat=True)
        .first()
    )
    return _session_watermark_gap('technical_indicators', watermark, ctx,
                                  detail=f'indicators end {watermark}')


def detect_rs_score_gap(ctx):
    """RS_SCORE rows, owned by ``model_data_rs_score`` / ``backfill_model_data``.

    Deliberately not ``SignalEvent.HIGH_RS_SCORE`` (only the top 20% of the
    cross-section gets one, so it is sparse and false-negative-prone) and not an
    unfiltered ``SignalEvent`` MAX (that would attribute non-RS signal staleness to a
    series ``backfill_model_data`` cannot repair). The filter is the same one
    ``replay_model_data`` uses to decide what it rewrites.
    """
    watermark = _local_date(
        TechnicalIndicator.objects
        .filter(indicator_type='RS_SCORE')
        .order_by('-timestamp')
        .values_list('timestamp', flat=True)
        .first()
    )
    return _session_watermark_gap('model_data_rs_score', watermark, ctx,
                                  detail=f'RS_SCORE ends {watermark}')


def detect_signal_event_gap(ctx):
    """The newest **non-RS** ``SignalEvent`` row, not the dispatcher watermark.

    ``backfill_model_data`` writes ``HIGH_RS_SCORE`` as a side effect, so the domain's
    freshness card looked healthy while every other signal type froze. Excluding it is
    mandatory for the same reason ``technical_indicators`` excludes ``RS_SCORE``: RS
    rows belong to ``model_data_rs_score``, and a fresh RS row on a stale non-RS set
    would reproduce the blind spot this series exists to close. The reverse scan uses
    the ``(signal_type, timestamp)`` index.
    """
    watermark = _local_date(
        SignalEvent.objects
        .exclude(signal_type='HIGH_RS_SCORE')
        .order_by('-timestamp')
        .values_list('timestamp', flat=True)
        .first()
    )
    return _session_watermark_gap('signal_events', watermark, ctx,
                                  detail=f'non-RS signal events end {watermark}')


def detect_factor_score_gap(ctx):
    """COMPOSITE factor scores only -- the same slice the freshness panel reads.

    A wider detector (any ``mode``) would report NO_GAP while ``_probe_stock_factor_scores``
    -- which filters exactly this way -- kept the panel red; that mismatch is the failure
    mode ``detect_etf_signal_gap`` names. ``date`` is a ``DateField``, so there is no
    timestamp to convert.
    """
    watermark = (
        FactorScore.objects
        .filter(mode=FactorScore.FactorMode.COMPOSITE)
        .order_by('-date')
        .values_list('date', flat=True)
        .first()
    )
    return _session_watermark_gap('factor_scores', watermark, ctx,
                                  detail=f'composite factor scores end {watermark}')


def detect_prediction_gap(ctx):
    """Stored-prediction coverage, via the reconcile module that already owns it.

    Deliberately not a watermark: ``reconcile-prediction-coverage-hourly`` fires
    every hour and self-heals, so its ``last_run_at`` is never stale and would hide
    exactly the holes this exists to find. ``coverage_gaps`` is the data-level
    question and it is already written and tested.
    """
    gaps = coverage_gaps(as_of=ctx.as_of,
                         lookback_trading_days=settings.PREDICTION_RECONCILE_LOOKBACK_TRADING_DAYS)
    dates = tuple(sorted({g.trade_date for g in gaps if g.missing_asset_ids}))
    return SeriesGap(
        'predictions', KIND_REPLAY, missing_dates=dates, estimated_calls=0,
        detail=f'{len(dates)} trading dates with missing stored predictions',
    )


def detect_etf_features_gap(ctx):
    """The feature job's newest stored snapshot, not its beat watermark.

    ``compute-etf-features-daily`` publishes at cold start, so ``last_run_at``
    stays fresh while the snapshot table freezes at the last real run -- and
    ``replay.py`` documents that publication is not success. After the 2026-11-29
    outage the bars were repaired to 11-27 while the snapshots stopped at 11-20,
    and the watermark detector returned ``NO_GAP`` forever.

    Deliberately unfiltered on ``is_eligible``: this asks whether the job produced
    rows. The eligible cross-section is the signal detector's question, and
    filtering here would report a permanent unrepairable gap on a day the whole
    pool is ineligible.
    """
    bar_max = ETFDaily.objects.aggregate(newest=Max('date'))['newest']
    feature_max = ETFFeatureSnapshot.objects.aggregate(newest=Max('date'))['newest']
    if bar_max is None or feature_max is None:
        # An empty feed is feed_health's job, and a gap no repair can close would
        # block every dependent series forever.
        return SeriesGap('etf_features', KIND_REPLAY, detail='no ETF bars or snapshots')
    missing = tuple(day for day in ctx.open_dates if feature_max < day <= bar_max)
    return SeriesGap(
        'etf_features', KIND_REPLAY, missing_dates=missing, estimated_calls=0,
        detail=f'features end {feature_max}, bars end {bar_max}',
    )


def detect_etf_signal_gap(ctx):
    """One as-of unit -- never one per missed session.

    Same source as ``signals.resolve_trade_date``: the newest session whose
    eligible cross-section is non-empty. Replaying the sessions between the two
    watermarks would write a trade history that never happened; the generator
    re-reads the newest eligible snapshot itself, so one occurrence heals it.

    The current watermark excludes ``SHADOW`` because the signal page does: see
    ``ETFRotationSignalViewSet.get_queryset``, which filters SHADOW out by default
    and is what ``freshness`` reads through. A detector with a wider definition
    would report NO_GAP while the page stays red -- a SHADOW row on the target
    date masks the missing production signal it is a shadow *of*.
    """
    target = ETFFeatureSnapshot.objects.filter(is_eligible=True).aggregate(
        newest=Max('date'))['newest']
    current = (ETFRotationSignal.objects
               .exclude(signal_type=ETFRotationSignal.SignalType.SHADOW)
               .exclude(backfilled=True)
               .aggregate(newest=Max('date'))['newest'])
    if target is None:
        return SeriesGap('etf_rotation_signal', KIND_DATES, detail='no eligible snapshot to rank')
    if current is None:
        return SeriesGap('etf_rotation_signal', KIND_DATES, detail='no stored signal to compare')
    if current >= target:
        return SeriesGap('etf_rotation_signal', KIND_DATES, detail=f'signal current through {current}')
    return SeriesGap(
        'etf_rotation_signal', KIND_DATES, missing_dates=(target,), estimated_calls=0,
        detail=f'newest eligible snapshot {target} has no signal',
    )


def detect_etf_signal_session_gap(ctx):
    """A hole *inside* the signal history, not only at its newest date.

    ``detect_etf_signal_gap`` compares two MAX dates, so as soon as a newer signal exists the
    hole disappears from view for good. This walks the calendar from the last **contiguous**
    covered session and reports every open session after it, so a 18-of-40 hole stays
    visible instead of reading as "current through <newest>".

    ``backfilled`` rows are excluded on purpose: a reconstructed row says what the strategy
    would have said, not what it decided. Counting it as covered would let a backfill close
    the very hole it documents.

    A session whose eligible cross-section has not landed is ``etf_features``' hole (its
    ``depends_on`` edge), not this series'.
    """
    open_dates = list(ctx.open_dates)
    if not open_dates:
        return SeriesGap('etf_rotation_signal_history', KIND_DATES,
                         detail='no open sessions in the window')

    covered = set(
        ETFRotationSignal.objects
        .exclude(signal_type=ETFRotationSignal.SignalType.SHADOW)
        .exclude(backfilled=True)
        .filter(date__gte=open_dates[0], date__lte=open_dates[-1])
        .values_list('date', flat=True)
    )
    watermark = None
    for day in open_dates:
        if day in covered:
            watermark = day
        else:
            break
    if watermark is None:
        return SeriesGap('etf_rotation_signal_history', KIND_DATES,
                         detail='no contiguously covered session in the window')

    feature_dates = set(
        ETFFeatureSnapshot.objects.filter(
            is_eligible=True, date__gte=open_dates[0], date__lte=open_dates[-1],
        ).values_list('date', flat=True)
    )
    missing = tuple(
        day for day in open_dates if day > watermark and day in feature_dates
    )
    return SeriesGap(
        'etf_rotation_signal_history', KIND_DATES, missing_dates=missing, estimated_calls=0,
        detail=f'signal contiguous only through {watermark}; '
               f'{len(missing)} session(s) uncovered after it',
    )
