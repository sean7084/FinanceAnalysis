"""Repair entry points. Each one delegates to an already-idempotent sync path.

Nothing here fetches data itself -- every repair calls an existing management
command, Celery task or the shared by-date full-market sync core
(``apps.markets.full_market_sync``), so the catch-up inherits its upsert
semantics, its throttle pacing and its blackout handling rather than duplicating
them. All of the commands used here were verified to be ``call_command``-safe:
they write through ``self.stdout``/``self.stderr`` and never prompt, ``sys.exit``
or require a TTY.
"""

from dataclasses import dataclass
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command

from apps.markets.tasks import DEFAULT_INDEX_CODES, DEFAULT_MEMBERSHIP_INDEX_CODES

from .models import CatchUpRun

# Set once, without expiry, when TuShare refuses the yield-curve endpoint. The
# entitlement probe found yc_cb and monetary_policy denied on this token tier, so
# retrying costs MACRO_YIELD_BACKFILL_CALL_SLEEP_SECONDS (31s) per attempt to learn
# something that will not change. See docs/reports/tushare-entitlement-2026-10-27.md.
MACRO_YIELDS_DENIED_KEY = 'catchup:macro_yields_entitlement_denied'
#: Written with ``timeout=None`` on the first denial, so it outlives the denial itself:
#: upgrading the token does not clear it. Eviction is a documented step of the upgrade --
#: see docs/how-to/runbook-provider-blackout.md section 9.

PERMISSION_MARKERS = ('没有权限', '权限', 'permission', 'denied', '抱歉，您没有')

# Oldest-first dates one pass may recompute. calculate_factor_scores_for_date is a
# bulk read-and-upsert over the PIT union (no provider call, no inference), so the
# bound is wall clock, not quota: CATCHUP_MAX_SECONDS_PER_RUN is 900 s for the whole
# pass and TIME_MARGIN_SECONDS keeps 60 s in hand. Deliberately NOT max_calls_per_run
# -- that ceiling is denominated in TuShare calls and this series spends none, so
# routing it through _SeriesBudget would debit the run's quota for zero calls and
# steal it from capital_flow. Also deliberately not "let the soft limit stop it":
# _repair_series turns SoftTimeLimitExceeded into _StopCatchUp, which BREAKS the
# loop, so a factor-score overrun would cost etf_features, predictions and
# etf_rotation_signal their turn.
FACTOR_SCORE_MAX_DATES_PER_RUN = 5


@dataclass(frozen=True)
class RepairResult:
    units_done: int
    units_remaining: int
    estimated_calls_spent: int
    outcome: str
    cause: str = ''
    detail: str = ''
    repaired_dates: tuple = ()


def _ok(detail, *, calls=0, dates=(), remaining=0):
    return RepairResult(
        units_done=max(len(dates), 1) if dates else 1,
        units_remaining=remaining,
        estimated_calls_spent=calls,
        outcome=CatchUpRun.Outcome.OK,
        detail=detail,
        repaired_dates=tuple(dates),
    )


def _is_permission_error(exc):
    text = str(exc)
    return any(marker in text for marker in PERMISSION_MARKERS)


def _run(command, **kwargs):
    """Call a management command, discarding its stdout but keeping its failures."""
    output = StringIO()
    call_command(command, stdout=output, **kwargs)
    return output.getvalue().strip()


# --- Raw layer -----------------------------------------------------------------

def repair_calendar(ctx, gap, budget):
    summary = _run('backfill_trading_calendar',
                   start_date=gap.missing_dates[0].isoformat(),
                   end_date=gap.missing_dates[-1].isoformat(),
                   exchange_codes='SSE,SZSE')
    budget.spend(2)
    return _ok(summary or 'calendar refreshed', calls=2, dates=gap.missing_dates)


def repair_suspensions(ctx, gap, budget):
    """Re-fetch the whole watermark window in one pass.

    ``backfill_asset_suspensions`` deletes and recreates per 60-day window and pulls
    the entire market per window, so the window length barely changes the cost --
    one ``suspend_d`` call covers 60 days.
    """
    summary = _run('backfill_asset_suspensions',
                   start_date=gap.window_start.isoformat(),
                   end_date=gap.window_end.isoformat())
    budget.spend(1)
    return _ok(summary or 'suspensions refreshed', calls=1)


def _backfill_failures_message(failures):
    """One line naming the first few family failures from ``backfill_dates``."""
    parts = []
    for failure in failures[:5]:
        if isinstance(failure, dict):
            parts.append(
                f"{failure.get('trade_date', '?')} {failure.get('family', '?')}: "
                f"{str(failure.get('error', ''))[:120]}"
            )
        else:
            parts.append(str(failure)[:120])
    return f'{len(failures)} full-market sync failure(s): ' + '; '.join(parts)


def repair_ohlcv(ctx, gap, budget):
    """By-date full-market sync over the missing sessions, budgeted per date.

    ``backfill_dates`` pulls all five cross-sections for a session in five TuShare
    calls and writes OHLCV (plus daily_basic / moneyflow / margin and the derived
    CapitalFlowSnapshot) for the whole market, so the cost scales with the hole's
    length at ``CALLS_PER_DATE`` calls per date -- the per-asset ``sync_daily_a_shares``
    dispatcher fan-out it replaces is gone.

    Dates are taken oldest-first through the budget helper (mirroring
    ``repair_etf_daily``) and synced ascending so a multi-session hole's derived
    rolling lookbacks read the sessions already repaired. When the budget truncates
    the list the result is PARTIAL; any family failure raises so the run records
    FAILED instead of a green row over unsynced data.
    """
    from apps.markets.full_market_sync import ALL_FAMILIES, CALLS_PER_DATE, backfill_dates

    dates = budget.take_dates(gap.missing_dates, cost_per_unit=CALLS_PER_DATE)
    if not dates:
        return _ok('no missing OHLCV dates', calls=0, dates=())
    summary = backfill_dates(
        list(dates),
        families=ALL_FAMILIES,
        derive_capital_flow=True,
    )
    calls = CALLS_PER_DATE * len(dates)
    budget.spend(calls)
    failures = summary.get('failures') or []
    if failures:
        raise RuntimeError(_backfill_failures_message(failures))
    remaining = len(gap.missing_dates) - len(dates)
    outcome = CatchUpRun.Outcome.PARTIAL if remaining > 0 else CatchUpRun.Outcome.OK
    return RepairResult(
        units_done=len(dates), units_remaining=max(remaining, 0),
        estimated_calls_spent=calls, outcome=outcome,
        detail=(
            f'{len(dates)} of {len(gap.missing_dates)} missing dates synced by date; '
            f'family_rows={summary.get("family_rows") or {}}, '
            f'capital_flow_rows={summary.get("capital_flow_rows", 0)}'
        ),
        repaired_dates=tuple(dates),
    )


def repair_benchmark(ctx, gap, budget):
    summary = _run('sync_benchmark_index_history',
                   index_codes=','.join(DEFAULT_INDEX_CODES),
                   start_date=gap.missing_dates[0].isoformat(),
                   end_date=gap.missing_dates[-1].isoformat())
    calls = len(DEFAULT_INDEX_CODES)
    budget.spend(calls)
    return _ok(summary or 'benchmark refreshed', calls=calls, dates=gap.missing_dates)


def repair_membership(ctx, gap, budget):
    # skip_sync_dispatch is load-bearing: without it the command fans out one
    # sync_asset_history task per constituent, which is both redundant (the ohlcv
    # series already repaired them) and a quota spike nobody budgeted for.
    summary = _run('sync_index_constituents',
                   index_codes=','.join(DEFAULT_MEMBERSHIP_INDEX_CODES),
                   start_date=gap.window_start.isoformat(),
                   end_date=gap.window_end.isoformat(),
                   skip_sync_dispatch=True)
    budget.spend(4)
    return _ok(summary or 'membership refreshed', calls=4)


def repair_etf_daily(ctx, gap, budget):
    """Widen the range, not the beat entry.

    ``sync_etf_daily`` reuses ``missing_etf_daily_dates`` internally, so passing the
    full gap span gets real gap detection over an arbitrary window while the daily
    ``sync_etf_daily_recent`` entry keeps its 10-day bound.
    """
    dates = budget.take_dates(gap.missing_dates, cost_per_unit=2)
    summary = _run('sync_etf_daily',
                   start=dates[0].isoformat(),
                   end=dates[-1].isoformat())
    calls = 2 * len(dates)
    budget.spend(calls)
    remaining = len(gap.missing_dates) - len(dates)
    outcome = CatchUpRun.Outcome.PARTIAL if remaining else CatchUpRun.Outcome.OK
    return RepairResult(
        units_done=len(dates), units_remaining=max(remaining, 0),
        estimated_calls_spent=calls, outcome=outcome,
        detail=summary or f'{len(dates)} ETF dates synced',
        repaired_dates=tuple(dates),
    )


def repair_capital_flow(ctx, gap, budget):
    """By-date: two provider calls per date (moneyflow + margin_detail) plus local derive.

    ``backfill_dates`` fetches the whole market's ``moneyflow`` and ``margin_detail``
    cross-sections for one date in two calls and derives ``CapitalFlowSnapshot``
    locally. Dates are taken oldest-first through the budget helper and synced
    ascending so a multi-session hole's rolling lookbacks read the sessions already
    repaired. Budget truncation records PARTIAL; any family failure raises so the
    run records FAILED.
    """
    from apps.markets.full_market_sync import backfill_dates

    dates = budget.take_dates(gap.missing_dates, cost_per_unit=2)
    if not dates:
        return _ok('no missing capital-flow dates', calls=0, dates=())
    summary = backfill_dates(
        list(dates),
        families=('moneyflow', 'margin'),
        derive_capital_flow=True,
    )
    calls = 2 * len(dates)
    budget.spend(calls)
    failures = summary.get('failures') or []
    if failures:
        raise RuntimeError(_backfill_failures_message(failures))
    remaining = len(gap.missing_dates) - len(dates)
    outcome = CatchUpRun.Outcome.PARTIAL if remaining > 0 else CatchUpRun.Outcome.OK
    return RepairResult(
        units_done=len(dates), units_remaining=max(remaining, 0),
        estimated_calls_spent=calls, outcome=outcome,
        detail=(
            f'{len(dates)} of {len(gap.missing_dates)} missing dates synced by date; '
            f'capital_flow_rows={summary.get("capital_flow_rows", 0)}'
        ),
        repaired_dates=tuple(dates),
    )


def repair_fundamentals(ctx, gap, budget):
    """Per-asset. The command already skips assets it considers complete, so a
    repeat run is cheap by construction rather than by our bookkeeping.

    ``pit_union=True`` keeps catch-up inside the serving (CSI 500 PIT) universe:
    unscoped, the command walks every Asset row, which after full-market onboarding
    is 6,500+ assets and burns the 900 s catch-up budget on non-serving names.
    """
    limit = budget.affordable_assets(calls_per_asset=3)
    summary = _run('backfill_fundamental_snapshots',
                   start_date=gap.missing_dates[0].isoformat(),
                   end_date=gap.missing_dates[-1].isoformat(),
                   limit_assets=limit,
                   pit_union=True)
    calls = 3 * limit
    budget.spend(calls)
    return _ok(summary or f'fundamentals refreshed for up to {limit} assets',
               calls=calls, dates=gap.missing_dates)


def repair_macro_core(ctx, gap, budget):
    summary = _run('backfill_macro_snapshots',
                   start_date=gap.missing_dates[0].isoformat(),
                   end_date=gap.missing_dates[-1].isoformat(),
                   disable_fallback=True)
    budget.spend(5)
    return _ok(summary or 'macro snapshots refreshed', calls=5, dates=gap.missing_dates)


def repair_macro_yields(ctx, gap, budget):
    """Never retry a denied entitlement.

    ``yc_cb`` is refused on this token tier, and the yield phase sleeps 31s between
    calls by design. Retrying buys nothing and burns the run's wall clock, so the
    first refusal is cached without expiry and every later run short-circuits.
    """
    if cache.get(MACRO_YIELDS_DENIED_KEY):
        return RepairResult(
            units_done=0, units_remaining=0, estimated_calls_spent=0,
            outcome=CatchUpRun.Outcome.SKIPPED,
            cause=CatchUpRun.Cause.ENTITLEMENT,
            detail='yc_cb denied on this token tier; not retried',
        )
    try:
        summary = _run('backfill_macro_snapshots',
                       start_date=gap.missing_dates[0].isoformat(),
                       end_date=gap.missing_dates[-1].isoformat(),
                       resume_yields=True,
                       # Normalised runs never consult the AkShare fallback: it answers with
                       # the newest published value and cannot be addressed to a month.
                       disable_fallback=True)
    except Exception as exc:
        if _is_permission_error(exc):
            cache.set(MACRO_YIELDS_DENIED_KEY, True, timeout=None)
            return RepairResult(
                units_done=0, units_remaining=0, estimated_calls_spent=0,
                outcome=CatchUpRun.Outcome.SKIPPED,
                cause=CatchUpRun.Cause.ENTITLEMENT, detail=str(exc)[:500],
            )
        raise
    budget.spend(12)
    return _ok(summary or 'yield curve refreshed', calls=12, dates=gap.missing_dates)


# --- Derived layer -------------------------------------------------------------

def _checkpoint_path(ctx, tag):
    return f'reports/ops_logs/catchup_{tag}_{ctx.trigger}.json'


def replay_technical_indicators(ctx, gap, budget):
    summary = _run('backfill_technical_indicators',
                   start_date=gap.missing_dates[0].isoformat(),
                   end_date=gap.missing_dates[-1].isoformat(),
                   pit_union=True,
                   chunk_size_days=120,
                   checkpoint_file=_checkpoint_path(ctx, 'ti'),
                   resume_from_checkpoint=True)
    return _ok(summary or 'technical indicators rebuilt', dates=gap.missing_dates)


def replay_model_data(ctx, gap, budget):
    """RS_SCORE is owned by backfill_model_data, not backfill_technical_indicators.

    runbook-stale-data.md §3.3 calls running the wrong one of these "the most common
    wasted hour", so the split is worth a comment at the call site.
    """
    summary = _run('backfill_model_data',
                   start_date=gap.missing_dates[0].isoformat(),
                   end_date=gap.missing_dates[-1].isoformat(),
                   checkpoint_file=_checkpoint_path(ctx, 'md'),
                   resume_from_checkpoint=True)
    return _ok(summary or 'model data rebuilt', dates=gap.missing_dates)


def replay_signal_events(ctx, gap, budget):
    """Non-RS ``SignalEvent`` rows are owned by ``backfill_signal_events``.

    ``backfill_model_data`` writes only ``HIGH_RS_SCORE``; routing these dates through it
    would leave every other signal type untouched.
    """
    summary = _run('backfill_signal_events',
                   start_date=gap.missing_dates[0].isoformat(),
                   end_date=gap.missing_dates[-1].isoformat(),
                   pit_union=True,
                   checkpoint_file=_checkpoint_path(ctx, 'se'),
                   resume_from_checkpoint=True)
    return _ok(summary or 'signal events rebuilt', dates=gap.missing_dates)


def replay_factor_scores(ctx, gap, budget):
    """Oldest dates first, bounded by wall clock rather than by quota.

    ``calculate_factor_scores_for_date`` is a bulk read-and-upsert over the PIT
    union -- no provider call, no inference -- so the reason to truncate is the
    run's wall clock, and the reason not to route this through
    ``max_calls_per_run`` is that the ceiling is denominated in TuShare calls this
    series never spends. Letting the soft limit stop it is no better: a
    ``SoftTimeLimitExceeded`` here becomes ``_StopCatchUp``, which breaks the whole
    loop and costs ``etf_features``, ``predictions`` and ``etf_rotation_signal``
    their turn.

    No checkpoint file: the unit is one date and the upsert is idempotent per
    ``(asset, date, mode)``, so the database is the checkpoint.
    """
    from apps.factors.tasks import calculate_factor_scores_for_date

    dates = list(gap.missing_dates[:FACTOR_SCORE_MAX_DATES_PER_RUN])
    for day in dates:
        calculate_factor_scores_for_date(target_date=day.isoformat())
    remaining = len(gap.missing_dates) - len(dates)
    return RepairResult(
        units_done=len(dates), units_remaining=max(remaining, 0),
        estimated_calls_spent=0,
        outcome=(CatchUpRun.Outcome.PARTIAL if remaining else CatchUpRun.Outcome.OK),
        detail=f'factor scores recomputed for {len(dates)} of {len(gap.missing_dates)} dates',
        repaired_dates=tuple(dates),
    )


def replay_etf_features(ctx, gap, budget):
    from apps.etf_rotation.tasks import compute_etf_features_daily

    compute_etf_features_daily.run()
    return _ok('ETF features recomputed over the full feature window',
               dates=gap.missing_dates)


def repair_etf_signal(ctx, gap, budget):
    """The same entry point the beat writes, replayed for the newest session.

    No provider quota, so nothing is spent. The generator resolves the newest
    eligible snapshot itself, which is why the gap is one unit rather than one
    per missed session: an older occurrence would only rewrite the same as-of
    plan under a stale date.
    """
    summary = _run('generate_etf_rotation_signal',
                   signal_type='MONTHLY', model_type='RULE')
    return _ok(summary or f'rotation signal regenerated for {gap.missing_dates[0]}',
               calls=0, dates=gap.missing_dates)


def record_signal_history_gap(ctx, gap, budget):
    """Record a coverage hole as an observation -- never replay the missed decisions.

    The missed sessions are decisions the system never made; generating them now would
    fabricate a trade history. This writes one ``HEALTH / FEED_STALE`` row naming the hole, so
    it arrives on the existing feed-health ledger path, and stops.

    Idempotent per unchanged hole: the hourly loop calls the repair again while the gap
    stays open, and a second row for the same set of dates would be noise, not evidence.
    """
    from apps.etf_rotation.models import ETFRotationSignalRun
    from apps.etf_rotation.signal_runs import record_attempt

    missing = tuple(gap.missing_dates or ())
    if not missing:
        return _ok('no uncovered signal session', calls=0, dates=())
    iso = [day.isoformat() for day in missing]
    latest = (
        ETFRotationSignalRun.objects
        .filter(reason_code='signal_session_missing')
        .order_by('-created_at').first()
    )
    if latest is not None and (latest.diagnostics or {}).get('missing') == iso:
        return _ok(f'already recorded: {len(missing)} uncovered session(s)', calls=0, dates=())

    cause = ''
    try:
        from apps.catchup import replay
        cause = replay.classify_cause('generate-etf-rotation-signal-daily', ctx.as_of, 1, gap)
    except Exception:  # pragma: no cover - the observation matters, the cause is a bonus
        cause = ''
    record_attempt(
        day=missing[-1],
        signal_type=ETFRotationSignalRun.SignalType.HEALTH,
        outcome=ETFRotationSignalRun.Outcome.FEED_STALE,
        reason_code='signal_session_missing',
        message=(
            f'{len(missing)} open session(s) in the sealed window have no signal row '
            f'({iso[0]} .. {iso[-1]}). The forward-leg clock restarts after the last '
            f'contiguous covered session.'
        ),
        diagnostics={
            'missing': iso,
            'cause': cause,
            'contiguous_watermark': gap.detail,
        },
    )
    return _ok(f'recorded {len(missing)} uncovered session(s)', calls=0, dates=missing)


def delegate_predictions(ctx, gap, budget):
    """Hand the oldest hole to the reconcile task that already owns it.

    Never ``generate_predictions_for_date`` from here: that would double-run against
    the hourly ``reconcile-prediction-coverage-hourly`` entry, which applies its own
    per-run cap and is the mechanism designed for this.
    """
    from apps.prediction.tasks import reconcile_prediction_coverage

    day = gap.missing_dates[0]
    reconcile_prediction_coverage.delay(target_date=day.isoformat())
    remaining = max(len(gap.missing_dates) - 1, 0)
    return RepairResult(
        units_done=1, units_remaining=remaining, estimated_calls_spent=0,
        outcome=CatchUpRun.Outcome.PARTIAL if remaining else CatchUpRun.Outcome.OK,
        detail=f'queued prediction reconcile for {day}; {remaining} dates still behind',
        repaired_dates=(day,),
    )
