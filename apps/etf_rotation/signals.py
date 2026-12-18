"""Persist one live ETF rotation signal for one trade date.

The management command is argument parsing and rendering; every correctness claim lives
here so ``tests.py`` can drive the pipeline without ``call_command``. The load-bearing
property is that this path calls the same two things the backtest calls:
``backtest_engine.DatabaseDataSource.snapshots`` for the cross-section and
``rotation_engine.score_snapshots``/``build_rotation_plan`` for the book. A live signal that
ranks differently from the backtest which validated the parameters makes the strategy's
reported history fictional, so nothing here re-derives a pool, a filter or a weight.

Examples of what is deliberately *not* done here:

* No ``eligible_universe`` intersection. ``ETFFeatureSnapshot.is_eligible`` already carries
  the same age/delisting/``is_rankable`` verdict plus the rolling-turnover test that a
  queryset cannot express, so intersecting the two would re-filter an already-filtered
  cross-section for no change in the result. The backtest does not intersect either.
* No ``ic_history`` for ENSEMBLE. The backtest ranks with base weights (no per-date queries,
  no training-window leakage), so the live signal does too.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import logging

import pandas as pd
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.etf_rotation import rotation_engine as engine
from apps.etf_rotation import signal_runs
from apps.etf_rotation.backtest_engine import DatabaseDataSource
from apps.etf_rotation.models import (
    ETFDaily,
    ETFFeatureSnapshot,
    ETFUniverse,
    ETFRotationPosition,
    ETFRotationSignal,
)
from apps.prediction.models import ModelVersion


logger = logging.getLogger(__name__)

#: Registry label behind each ML scorer. RULE has no artifact, so its ``model_version`` is
#: legitimately blank rather than a fabricated tag.
REGISTRY_LABELS = {'LIGHTGBM': 'ETF_LIGHTGBM', 'LSTM': 'ETF_LSTM'}
ENSEMBLE_REGISTRY_LABEL = 'ETF_ENSEMBLE'

#: Sessions of benchmark history behind ``benchmark_return_20d``, read over a wider calendar
#: window so a holiday week cannot starve the count.
BENCHMARK_LOOKBACK_SESSIONS = 20
BENCHMARK_WINDOW_DAYS = 60

#: Recent eligible sessions ``resolve_trade_date`` will accept before giving up: a snapshot
#: date can exist while every row on it belongs to a non-rankable vehicle, which is an empty
#: cross-section for the ranker even though the table has rows.
DATE_SEARCH_CANDIDATES = 5

MODEL_VERSION_MAX_LENGTH = 50
#: ``selected_etfs`` weights plus the defensive sleeve must be a whole book.
WEIGHT_SUM_TOLERANCE = 1e-6

#: Minimum trade unit for an ETF: one lot is 100 shares, and a simulated book cannot buy a
#: fraction of one. Kept local rather than imported from ``backtest_engine`` so the signal
#: path does not gain a dependency on the backtest module for a single constant.
ETF_LOT_SIZE = 100


class SignalGenerationError(RuntimeError):
    """The date, the pool or the model registry cannot produce a usable signal.

    ``reason_code`` lets the caller persist a machine-readable verdict without parsing the
    message; the message stays the operator-facing explanation.
    """

    def __init__(self, message, *, reason_code='signal_error', diagnostics=None):
        super().__init__(message)
        self.reason_code = reason_code
        self.diagnostics = dict(diagnostics or {})


def build_config(max_positions=None, momentum_lookback=None) -> engine.RotationConfig:
    """``RotationConfig`` with settings defaults and the command's overrides applied.

    The turnover and breadth knobs are left at ``RotationConfig``'s defaults on purpose:
    ``BacktestConfig`` forwards those same literals into its ``RotationConfig``, so an
    override here would make the live book differ from the backtested one.
    """
    return engine.rotation_config_from_settings(
        max_positions=max_positions,
        momentum_lookback=momentum_lookback,
    )


def resolve_trade_date(trade_date=None, *, source=None, allow_stale=False) -> date:
    """Explicit date, else the newest session whose eligible cross-section is non-empty.

    Not ``timezone.localdate()``: on a non-trading day or a day the feature job has not
    reached yet, the engine would answer "fully defensive" for a reason that has nothing to
    do with momentum, and the row would be indistinguishable from a genuine market call.

    A date resolved here (rather than passed) also has to be current: see
    :func:`_check_feature_freshness`. An explicit ``trade_date`` returns before that check, so
    a historical replay can never be refused -- the bypass is structural, not a second flag.
    """
    if trade_date not in (None, ''):
        day = _as_date(trade_date)
        if day is None:
            raise SignalGenerationError(
                f'trade_date {trade_date!r} is neither a date nor YYYY-MM-DD.',
                reason_code='bad_arguments',
            )
        return day

    reader = source or DatabaseDataSource()
    candidates = list(
        ETFFeatureSnapshot.objects.filter(is_eligible=True)
        .order_by('-date').values_list('date', flat=True).distinct()[:DATE_SEARCH_CANDIDATES]
    )
    for day in candidates:
        if len(reader.snapshots(day)):
            _check_feature_freshness(day, allow_stale=allow_stale)
            return day
    raise SignalGenerationError(
        'ETFFeatureSnapshot has no eligible row with a rankable cross-section'
        f'{f" in its newest {len(candidates)} session(s)" if candidates else " at all"}; '
        'run compute_etf_features for the window, or pass --date for a covered session.',
        reason_code='no_eligible_rows',
    )


def _check_feature_freshness(day, *, allow_stale=False) -> None:
    """A resolved cross-section older than the newest bar is the cold-start race.

    The nightly ETF chain is ordered on the clock -- bars 00:45, benchmark 01:05, features
    01:20, signal 03:45 CST -- but beat does not enforce that order. On 2026-11-29 the box
    came back after 9.6 days down and ``DatabaseScheduler`` published every overdue entry in
    the same second, so the signal job ranked a cross-section six sessions behind the bars it
    never saw and wrote a plan for a market that no longer existed.

    ``ETF_SIGNAL_REQUIRE_FRESH_FEATURES`` ships False, which makes this log-only: the lag is
    logged for three trading nights and the signal is still written, because refusing before
    the rollout is observed would trade one silent defect for another. Flip it to refuse once
    those nights show no ``feature_lag`` line. ``--allow-stale-features`` bypasses both modes
    for an operator who wants the plan anyway.

    Both sides empty is not a lag: ``_session_count_after`` counts zero when there is no bar
    or the snapshot is already the newest session, and those cases belong to
    ``no_eligible_rows`` and feed health, not to this guard.
    """
    if allow_stale:
        return
    latest_bar = signal_runs.latest_bar_date()
    # Same definition and query as signal_runs.feature_lag_sessions: distinct bar dates in
    # (snapshot_date, bar_max]. Imported rather than copied so the two can never disagree.
    lag = signal_runs._session_count_after(day, latest_bar)
    if lag <= 0:
        return
    message = (
        f'the resolved feature snapshot {day} is {lag} session(s) behind the newest ETFDaily '
        f'bar {latest_bar}: the nightly chain ran out of order, so ranking this cross-section '
        'would write a plan on a stale market.'
    )
    if getattr(settings, 'ETF_SIGNAL_REQUIRE_FRESH_FEATURES', False):
        raise SignalGenerationError(
            message,
            reason_code='feature_lag',
            diagnostics={
                'latest_snapshot_date': day.isoformat(),
                'latest_bar_date': latest_bar.isoformat(),
                'feature_lag_sessions': lag,
            },
        )
    logger.error(message)


def load_snapshots(trade_date, *, source=None) -> pd.DataFrame:
    """This session's eligible point-in-time cross-section, labels excluded."""
    frame = (source or DatabaseDataSource()).snapshots(trade_date)
    if frame is None or len(frame) == 0:
        raise SignalGenerationError(
            f'No eligible ETFFeatureSnapshot rows on {trade_date} -- the point-in-time feature '
            'job has not produced a pool for this date, so there is nothing to rank. Run '
            'compute_etf_features for the window before generating a signal.',
            reason_code='no_eligible_rows',
        )
    return frame


def _active_version(registry_label: str):
    """The ``ModelVersion`` row the corresponding loader would actually serve, else ``None``.

    Mirrors both ``train_lightgbm.load_active_predictor`` and ``train_lstm._resolve_active_version``:
    the newest active READY row, then any READY row, because an interrupted retrain can leave
    every row inactive while a servable artifact still exists.
    """
    ready = ModelVersion.objects.filter(
        model_type=getattr(ModelVersion.ModelType, registry_label),
        status=ModelVersion.Status.READY,
    )
    return (
        ready.filter(is_active=True).order_by('-trained_at', '-created_at').first()
        or ready.order_by('-trained_at', '-created_at').first()
    )


def rule_model_version(config) -> str:
    """A stable, config-derived identity for the RULE model.

    RULE has no artifact, so ``model_version`` used to be the empty string and the /etf
    page had nothing to show as "the current model" -- which read like a broken row rather
    than like a hand-written scoring rule. The tag is derived from the knobs that actually
    change the book, so two signals with the same tag are reproducible from the tag alone.
    """
    if config is None:
        return 'rule-v1'
    return (
        f'rule-v1:mom{int(config.momentum_lookback)}-{config.weighting}'
        f'{":dedup" if config.dedup_track_index else ":nodedup"}'
        f':cap{int(config.max_per_category)}'
    )[:50]


def pinned_predictors(model_type: str, model_version: str) -> tuple[str, dict, dict[str, str]]:
    """Load a *named* READY artifact without activating it.

    ``resolve_model_version`` answers "which model is serving", and by design that is the
    active one. A shadow arm has the opposite requirement: it must run an artifact that is
    deliberately **not** active, or the only way to measure a candidate would be to make it
    the production model -- the one thing the activation gate forbids.

    Returns ``(version label for the row, scorer kwargs, registry versions)``.
    """
    label = str(model_version or '').strip()
    if not label:
        raise SignalGenerationError('model_version is empty.', reason_code='bad_arguments')
    if model_type == 'ENSEMBLE':
        raise SignalGenerationError(
            'pinning an ENSEMBLE version is not supported: pin its members instead '
            '(train them, then request LIGHTGBM or LSTM with --model-version).',
            reason_code='bad_arguments',
        )
    try:
        if model_type == 'LIGHTGBM':
            from . import train_lightgbm as trainer
            predictor = trainer.load_predictor_for_version(label)
            kwargs = {'lgb_predictor': predictor}
        else:
            from . import train_lstm as trainer
            predictor = trainer.load_predictor_for_version(label)
            kwargs = {'lstm_predictor': predictor}
    except (ValueError, RuntimeError) as exc:
        raise SignalGenerationError(
            f'no READY {model_type} ModelVersion {label!r} could be loaded ({exc}); '
            'train it or check the version key.',
            reason_code='model_registry_missing',
        ) from exc
    if predictor is None:
        raise SignalGenerationError(
            f'no READY {model_type} ModelVersion {label!r} could be loaded; train it first.',
            reason_code='model_registry_missing',
        )
    return label, kwargs, {REGISTRY_LABELS.get(model_type, model_type): label}


def resolve_model_version(model_type: str, config=None) -> tuple[str, dict[str, str]]:
    """``(model_version for the row, every registry version resolved)``.

    Reading the version is also the availability gate. ``rotation_engine`` resolves
    predictors lazily and, for ENSEMBLE, renormalises over whichever sources it can load --
    so without this check an ensemble with nothing trained silently degrades to the rule
    blend while the row claims ``model_type='ENSEMBLE'``. A signal that looks model-driven
    but is not is worse than a failed run.
    """
    if model_type == 'RULE':
        return rule_model_version(config), {}

    members = {
        label: row
        for label in (*REGISTRY_LABELS.values(), ENSEMBLE_REGISTRY_LABEL)
        if (row := _active_version(label)) is not None
    }
    required = REGISTRY_LABELS.get(model_type)
    if not members or (required and required not in members):
        wanted = required or '/'.join(REGISTRY_LABELS.values())
        raise SignalGenerationError(
            f'no READY {wanted} ModelVersion is registered, so {model_type} cannot be scored; '
            'train one with manage.py train_etf_rotation_model before requesting this model type.',
            reason_code='model_registry_missing',
        )

    versions = {label: str(row.version) for label, row in members.items()}
    if required:
        return _clip(versions[required]), versions
    if ENSEMBLE_REGISTRY_LABEL in versions:
        return _clip(versions[ENSEMBLE_REGISTRY_LABEL]), versions
    # Both members are servable but nobody has registered a weighted ensemble row yet, so
    # name the artifacts actually scoring rather than leaving the column blank.
    return _clip('+'.join(versions[label] for label in REGISTRY_LABELS.values() if label in versions)), versions


def previous_book(signal_type: str, trade_date, arm: str = '') -> dict[str, float]:
    """The book the strategy last asked for, as the turnover constraint's incumbents.

    Read off the previous signal of the same ``signal_type`` rather than from
    ``ETFRotationPosition``: ``apply_turnover_constraint`` only tests *which* codes are held,
    the prior signal is the strategy's own last word, and a re-run of one date cannot be
    biased by legs the first run wrote. The defensive sleeve is included because the backtest
    holds it too -- ``_plan_to_target_weights`` puts it in the target book -- so it is
    displaced on the same terms.

    ``arm`` scopes the look-up to one book. Two shadow arms publish on the same date and
    cadence (that is what the arm discriminator exists for), and without this filter the
    turnover constraint of whichever arm ran second would be measured against the other arm's
    holdings -- so the two books would not be independent observations of the same panel.
    Empty means the production book, which is every row written before arms existed.
    """
    day = _as_date(trade_date)
    prior = (
        ETFRotationSignal.objects.filter(
            signal_type=signal_type, arm=arm, date__lt=day, backfilled=False,
        )
        .order_by('-date').first()
    )
    if prior is None:
        return {}

    weights: dict[str, float] = {}
    for item in prior.selected_etfs or []:
        code = str(item.get('ts_code') or '')
        weight = float(item.get('weight') or 0.0)
        if code and weight > 0:
            weights[code] = weights.get(code, 0.0) + weight
    if prior.defensive_allocation > 0 and prior.defensive_asset:
        weights.setdefault(prior.defensive_asset, float(prior.defensive_allocation))
    return weights


def verify_book(plan, selected: list[dict]) -> float:
    """Sum the emitted book and refuse one that is not whole.

    ``build_rotation_plan`` asserts on its own legs; this checks the payload that reaches
    ``ETFRotationSignal.selected_etfs``, which is what every downstream reader sizes off.
    """
    total = sum(float(item['weight']) for item in selected) + float(plan.defensive_allocation)
    if abs(total - 1.0) > WEIGHT_SUM_TOLERANCE:
        raise SignalGenerationError(
            f'selected_etfs weights plus the {plan.defensive_asset} sleeve sum to {total:.9f}, '
            f'not 1.0 (defensive {plan.defensive_allocation:.6f}).',
            reason_code='weight_sum_invalid',
        )
    return round(total, 6)


def benchmark_return_20d(trade_date, *, source=None) -> float | None:
    """Trailing 20-session benchmark return, or ``None`` when the index has too little history.

    Read through the backtest's own ``benchmark_close`` seam so the yardstick a live signal
    reports is the one the backtest compared against. Left NULL rather than filled with a
    pool average: a stand-in computed from the very funds being ranked would make an
    underperforming month look ordinary.
    """
    index_code = str(getattr(settings, 'ETF_BENCHMARK_CODE', '') or '')
    if not index_code:
        return None
    closes = (source or DatabaseDataSource()).benchmark_close(
        index_code, trade_date - timedelta(days=BENCHMARK_WINDOW_DAYS), trade_date,
    )
    if closes is None or len(closes) < BENCHMARK_LOOKBACK_SESSIONS + 1:
        return None
    newest = float(closes.iloc[-1])
    oldest = float(closes.iloc[-(BENCHMARK_LOOKBACK_SESSIONS + 1)])
    if oldest <= 0:
        return None
    return round(newest / oldest - 1.0, 6)


def _sized_shares(capital_base: float, weight: float, entry_price: float) -> int | None:
    """Whole-lot share count for one leg, or ``None`` when no capital base is configured.

    The strategy targets a *weight*, not a share count, so nothing is invented when
    ``ETF_SIM_CAPITAL_BASE`` is 0: that keeps the historical ``shares=NULL`` / ``pnl=NULL``
    ledger byte-for-byte. With a base, the leg's notional is ``base x weight`` and shares
    are floored to whole lots -- rounding up would spend money the book does not have and
    make the first ``pnl`` mark optimistic rather than merely different.
    """
    base = float(capital_base or 0.0)
    price = float(entry_price or 0.0)
    if base <= 0 or price <= 0:
        return None
    lots = int((base * float(weight)) / price // ETF_LOT_SIZE)
    return lots * ETF_LOT_SIZE


@transaction.atomic
def persist_signal(*, trade_date, signal_type: str, model_type: str, config, plan,
                   selected: list[dict], metadata: dict, model_version: str,
                   benchmark_return: float | None, arm: str = '',
                   backfilled: bool = False) -> dict:
    """Upsert the ``(date, signal_type, arm)`` signal and rebuild the legs hanging off it.

    ``update_or_create`` on the model's unique key is what makes a re-run overwrite instead of
    appending a second row for "the latest signal" to choose between. The day's positions are
    deleted and rewritten from this plan, so a re-run whose ranking changed cannot leave the
    previous ranking's legs open under the same signal.

    A fund already OPEN for this signal type is carried, not reopened: one row is one
    holding, and the ledger's realised history would otherwise count the same position
    once per signal. The carried row keeps its original ``signal``/``entry_date`` (the
    trade that opened it) and only its target weight and ranking metadata are refreshed.
    """
    signal, created = ETFRotationSignal.objects.update_or_create(
        date=trade_date,
        signal_type=signal_type,
        arm=arm,
        defaults={
            'model_type': model_type,
            'rankings': plan.rankings,
            'selected_etfs': selected,
            'defensive_allocation': float(plan.defensive_allocation),
            'defensive_asset': plan.defensive_asset,
            'model_version': model_version,
            'benchmark_return_20d': benchmark_return,
            'max_positions': config.max_positions,
            'metadata': metadata,
            'backfilled': bool(backfilled),
        },
    )
    # Only OPEN legs are rebuilt. A leg the ledger closed is realised history: deleting it
    # on a same-day regeneration would erase the only record of a completed trade and make
    # the live track record depend on how often the signal job was rerun.
    replaced_qs = ETFRotationPosition.objects.filter(
        signal=signal, status=ETFRotationPosition.Status.OPEN,
        backfilled=bool(backfilled),
    )
    # Count first: delete() reports cascaded rows too, and the per-session marks hang off the
    # leg now, so .delete()[0] would count legs + marks and read as twice the replaced legs.
    replaced = replaced_qs.count()
    replaced_qs.delete()

    codes = [leg.ts_code for leg in plan.legs]
    prices = _entry_prices(trade_date, codes)
    # A configured capital base turns each new leg's target weight into a whole-lot share
    # count, which is what lets the daily ledger state a yuan pnl. Carried rows keep the
    # shares they were opened with: a carry-forward refreshes the *target* weight, but the
    # holding's cost basis and size are history and must not be restated at a price it
    # never paid. Rows opened while the base was 0 therefore stay NULL.
    capital_base = float(getattr(settings, 'ETF_SIM_CAPITAL_BASE', 0) or 0)
    etf_ids = dict(ETFUniverse.objects.filter(ts_code__in=codes).values_list('ts_code', 'id'))
    # A fund the newest signal still selects is the same holding it was on the previous
    # signal, not a second one. Re-creating a row for it would double the live book on
    # every signal; the ledger would then close both duplicates only when the fund is
    # finally dropped. Earliest row wins so ``entry_date``/``entry_price`` stay the
    # original entry, and ``last_selected_signal`` records the latest re-confirmation.
    held: dict[str, ETFRotationPosition] = {}
    existing_legs = (
        ETFRotationPosition.objects
        .filter(status=ETFRotationPosition.Status.OPEN, etf__ts_code__in=codes,
                backfilled=bool(backfilled))
        .filter(Q(signal__signal_type=signal_type) | Q(metadata__signal_type=signal_type))
        .order_by('entry_date', 'id')
    )
    for position in existing_legs:
        held.setdefault(position.etf.ts_code, position)
    legs = []
    carried = []
    unpriced = []
    for leg in plan.legs:
        price = prices.get(leg.ts_code)
        if price is None or leg.ts_code not in etf_ids:
            # ``entry_price`` is non-null, so a leg with no bar on or before the signal date
            # is recorded nowhere rather than booked at a fabricated price. It stays in
            # ``selected_etfs``, and ``legs_without_price`` says which.
            unpriced.append(leg.ts_code)
            continue
        existing = held.get(leg.ts_code)
        if existing is not None:
            metadata = dict(existing.metadata or {})
            metadata.update({
                'rank': leg.rank,
                'score': leg.score,
                'reason': leg.reason,
                'last_selected_signal': signal.pk,
            })
            existing.weight = leg.weight
            existing.metadata = metadata
            existing.save(update_fields=['weight', 'metadata'])
            carried.append(leg.ts_code)
            continue
        legs.append(ETFRotationPosition(
            signal=signal,
            etf_id=etf_ids[leg.ts_code],
            entry_date=trade_date,
            entry_price=price,
            weight=leg.weight,
            shares=_sized_shares(capital_base, leg.weight, price),
            status=ETFRotationPosition.Status.OPEN,
            backfilled=bool(backfilled),
            metadata={
                'rank': leg.rank,
                'score': leg.score,
                'reason': leg.reason,
                'signal_type': signal_type,
                'model_type': model_type,
            },
        ))
    ETFRotationPosition.objects.bulk_create(legs)
    return {
        'signal': signal,
        'created': created,
        'positions_written': len(legs),
        'positions_carried': len(carried),
        'positions_replaced': replaced,
        'legs_without_price': unpriced,
    }


def _whole_pool_unscorable(snapshots, scored, model_type: str, day) -> str:
    """Return a refusal message when the scorer excluded every row for missing inputs.

    ``_rule_scores`` drops a fund whose scoring inputs are null, which is right for the three
    names that listed last month: excluding a row that cannot be judged is what keeps the
    percentile grid honest. Read across the whole cross-section the same signal means
    something else -- the column is gone, not the funds. On 2026-10-22 that was exactly what
    happened: ``rs_vs_benchmark_60d`` was null for all 488 eligible rows because CSI
    publishes its total-return index after the ETF bars for the day have landed.

    Left alone, the engine answers ``no_scored_candidates`` and puts 100% of the book in the
    money fund -- a risk-off decision the model never made, written as a signal row the page
    presents as current. Refusing leaves the last signal that could actually see the market in
    place, and the freshness endpoint reports it as lagging by a session, which is the truth.
    """
    pool_size = int(len(snapshots))
    if pool_size == 0 or int(len(scored)) > 0:
        return ''
    rotation = dict(getattr(scored, 'attrs', {}).get('rotation') or {})
    if rotation.get('empty_cross_section') or str(rotation.get('model_type') or model_type) != 'RULE':
        return ''
    if int(rotation.get('excluded_missing_features') or 0) < pool_size:
        return ''
    required = (
        str(rotation.get('momentum_column') or ''),
        engine.VOLATILITY_COLUMN,
        str(rotation.get('relative_strength_column') or ''),
    )
    gone = [
        column for column in required
        if column in snapshots.columns and snapshots[column].isna().all()
    ]
    if not gone:
        return ''
    return (
        f'no candidate in the {day.isoformat()} pool could be scored: {", ".join(sorted(gone))} '
        f'is null for all {pool_size} eligible rows, which is a feed gap rather than a market '
        'signal. The RULE scorer needs the benchmark cross-section, so this run is refused '
        'instead of writing an all-defensive book. Check that the benchmark index sync reached '
        'this session before compute_etf_features ran.'
    )


def generate_rotation_signal(*, signal_type: str = 'MONTHLY', model_type: str = 'RULE',
                             trade_date=None, max_positions=None, momentum_lookback=None,
                             dry_run: bool = False, model_version: str | None = None,
                             arm: str = '', allow_stale_features: bool = False,
                             backfilled: bool = False) -> dict:
    """Rank one session's pool, persist the plan, and return a summary dict.

    The one date's pipeline: resolve the date -> read the point-in-time cross-section ->
    score -> build the plan (with the previous signal's book as the turnover constraint's
    incumbents) -> verify the book is whole -> persist ``ETFRotationSignal`` and its
    ``ETFRotationPosition`` rows. ``dry_run`` runs everything up to and including the weight
    check and writes nothing.

    ``model_version`` pins one READY artifact instead of resolving the active one. That is how
    a shadow arm measures a candidate without activating it (see :func:`pinned_predictors`);
    the pinned key is recorded in ``metadata['model_versions']`` so the row names exactly what
    scored it.

    ``allow_stale_features`` is the operator's override for the freshness guard on a resolved
    date; it does not apply to an explicit ``trade_date``, which is a replay.
    """
    signal_type = str(signal_type or '').strip().upper()
    model_type = str(model_type or '').strip().upper()
    # The arm is a book discriminator, not a cadence: two arms share a date and signal_type and
    # are still separate books. Empty means the production book.
    arm = str(arm or '').strip().upper()[:32]
    if signal_type not in ETFRotationSignal.SignalType.values:
        raise SignalGenerationError(
            f'signal_type must be one of {ETFRotationSignal.SignalType.values}, got {signal_type!r}.',
            reason_code='bad_arguments',
        )
    if model_type not in engine.MODEL_TYPES:
        raise SignalGenerationError(
            f'model_type must be one of {engine.MODEL_TYPES}, got {model_type!r}.',
            reason_code='bad_arguments',
        )

    source = DatabaseDataSource()
    day = resolve_trade_date(trade_date, source=source, allow_stale=allow_stale_features)
    snapshots = load_snapshots(day, source=source)
    config = build_config(max_positions=max_positions, momentum_lookback=momentum_lookback)
    pinned = {}
    if model_version:
        if model_type == 'RULE':
            raise SignalGenerationError(
                'model_version does not apply to RULE: the rule blend has no artifact.',
                reason_code='bad_arguments',
            )
        model_version, pinned, model_versions = pinned_predictors(model_type, model_version)
    else:
        model_version, model_versions = resolve_model_version(model_type, config)
    current_weights = previous_book(signal_type, day, arm)

    try:
        scored = engine.score_snapshots(
            snapshots, model_type=model_type, momentum_lookback=config.momentum_lookback,
            **pinned,
        )
        blind_reason = _whole_pool_unscorable(snapshots, scored, model_type, day)
        if blind_reason:
            raise SignalGenerationError(blind_reason, reason_code='blind_cross_section')
        plan = engine.build_rotation_plan(scored, snapshots, config, current_weights=current_weights)
    except engine.RotationEngineError as exc:
        raise SignalGenerationError(
            f'rotation engine failed for {day}: {exc}', reason_code='rotation_engine_error',
        ) from exc

    selected = plan.selected_etfs()
    weights_total = verify_book(plan, selected)
    benchmark_return = benchmark_return_20d(day, source=source)
    turnover = plan.metadata.get('turnover') or {}

    metadata = dict(plan.metadata)
    metadata.update({
        'requested_model_type': model_type,
        'signal_type': signal_type,
        'pool_size': int(len(snapshots)),
        'model_versions': model_versions,
        'previous_book': sorted(current_weights),
        'weights_total': weights_total,
        'benchmark_return_20d': benchmark_return,
        'benchmark_code': str(getattr(settings, 'ETF_BENCHMARK_CODE', '') or ''),
    })
    if backfilled:
        # What the strategy *would* have said for a session it never ran. Excluded from every
        # forward-evidence read; the provenance is for a human reading the row later.
        metadata['backfilled'] = True
        metadata['backfilled_at'] = timezone.now().isoformat()

    summary = {
        'date': day.isoformat(),
        'signal_type': signal_type,
        'model_type': model_type,
        'model_version': model_version,
        'dry_run': bool(dry_run),
        'legs': selected,
        'defensive_allocation': float(plan.defensive_allocation),
        'defensive_asset': plan.defensive_asset,
        'defensive_reason': plan.metadata.get('defensive_reason'),
        'weights_total': weights_total,
        'max_positions': config.max_positions,
        'momentum_column': plan.metadata.get('momentum_column'),
        'pool_size': int(len(snapshots)),
        'scored_size': int(len(scored)),
        'ranked_size': len(plan.rankings),
        'benchmark_return_20d': benchmark_return,
        'turnover': {
            'mode': turnover.get('mode'),
            'entries': len(turnover.get('entries') or []),
            'exits': len(turnover.get('exits') or []),
            'swaps_used': turnover.get('swaps_used'),
        },
        'signal_pk': None,
        'created': False,
        'positions_written': 0,
        'positions_carried': 0,
        'positions_replaced': 0,
        'legs_without_price': [],
    }
    if dry_run:
        return summary

    written = persist_signal(
        trade_date=day, signal_type=signal_type, model_type=model_type, config=config,
        plan=plan, selected=selected, metadata=metadata, model_version=model_version,
        benchmark_return=benchmark_return, arm=arm, backfilled=backfilled,
    )
    summary.update({
        'signal_pk': written['signal'].pk,
        'created': written['created'],
        'positions_written': written['positions_written'],
        'positions_carried': written['positions_carried'],
        'positions_replaced': written['positions_replaced'],
        'legs_without_price': written['legs_without_price'],
    })
    logger.info(
        'ETF rotation signal %s for %s %s: %s leg(s), defensive %.4f, ranked %s of %s.',
        written['signal'].pk, day, signal_type, len(plan.legs), plan.defensive_allocation,
        len(plan.rankings), len(snapshots),
    )
    return summary


def _entry_prices(trade_date, codes) -> dict[str, object]:
    """Close on the signal date, or the most recent bar at or before it, per code.

    A suspended fund's last traded price is the honest mark; refusing the leg would make the
    recorded book smaller than the signal says it is.
    """
    if not codes:
        return {}
    return dict(
        ETFDaily.objects.filter(etf__ts_code__in=list(codes), date__lte=trade_date)
        .order_by('etf__ts_code', '-date').distinct('etf__ts_code')
        .values_list('etf__ts_code', 'close')
    )


def _as_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _clip(version: str) -> str:
    return version[:MODEL_VERSION_MAX_LENGTH]
