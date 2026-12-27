"""Read-only daily equity reconstruction for the live ETF rotation book.

The live ledger stores only per-leg entries, exits and a latest mark, so the book-level
equity curve is rebuilt here from the legs and the daily closes: cash plus marked
holdings per session. Read-only by construction -- nothing in this module writes a
signal, a position or a metric -- and every price is as-of (the latest close at or
before the session), never a future bar.

Caliber: a fixed capital base with no compounding. Cash starts at
``ETF_SIM_CAPITAL_BASE``; an entry spends notional plus commission, an exit returns
proceeds net of commission, and an open leg is marked at the session's as-of close.
Entry and exit prices are the ledger's own recorded prices, so the reconstruction
reproduces the ledger's cash exactly.
"""
from __future__ import annotations

from bisect import bisect_right
from datetime import date as date_cls

from django.conf import settings
from django.utils import timezone

from apps.core.finance_metrics import (
    alpha_beta,
    annualized_return,
    calendar_year_bounds,
    forward_fill_to_sessions,
    max_drawdown,
    returns_from_equity,
    sharpe_ratio,
    yearly_comparison_rows,
)
from apps.markets.models import BenchmarkIndexDaily

from .live_track import _book_stats
from .models import ETFDaily, ETFRotationPosition
from .position_ledger import _commission, signal_type_of
from .serializers import ETFRotationPositionSerializer

LIVE_BOOK_KEY = 'selected_run'
LIVE_BOOK_LABEL = 'Live book'


def _series_key(code):
    return ''.join(char if char.isalnum() else '_' for char in str(code)).lower()


def _benchmark_closes(code, start, end):
    dates = []
    values = []
    rows = (
        BenchmarkIndexDaily.objects.filter(
            index_code=code, trade_date__gte=start, trade_date__lte=end,
        ).order_by('trade_date').values_list('trade_date', 'close')
    )
    for trade_date, close in rows:
        try:
            value = float(close)
        except (TypeError, ValueError):
            continue
        if value <= 0:
            continue
        dates.append(trade_date)
        values.append(value)
    return dates, values


def _benchmark_series(code, sessions, capital_base, inception, end):
    dates, values = _benchmark_closes(code, inception, end)
    ff_dates, ff_values = forward_fill_to_sessions(sessions, dates, values)
    if not ff_values or ff_values[0] <= 0:
        return None
    scale = capital_base / ff_values[0]
    scaled = [value * scale for value in ff_values]
    peak = None
    drawdowns = []
    for value in scaled:
        peak = value if peak is None else max(peak, value)
        drawdowns.append((value / peak - 1.0) if peak and peak > 0 else 0.0)
    return {
        'key': _series_key(code),
        'label': f'Benchmark {code}',
        'kind': 'benchmark',
        'index_code': code,
        'points': [
            {'date': day.isoformat(), 'value': float(value), 'drawdown': float(dd)}
            for day, value, dd in zip(ff_dates, scaled, drawdowns)
        ],
        'total_return': float(scaled[-1] / scaled[0] - 1.0),
        'max_drawdown': float(min(drawdowns)) if drawdowns else 0.0,
    }


def _load_bars(etf_ids, inception, end):
    bars = {}
    rows = (
        ETFDaily.objects.filter(etf_id__in=sorted(etf_ids), date__gte=inception, date__lte=end)
        .order_by('etf_id', 'date')
        .values_list('etf_id', 'date', 'close')
    )
    for etf_id, day, close in rows:
        if close is None:
            continue
        pair = bars.setdefault(etf_id, ([], []))
        pair[0].append(day)
        pair[1].append(float(close))
    return bars


def _asof_close(bars, code_id, day, fallback):
    pair = bars.get(code_id)
    if not pair:
        return fallback
    index = bisect_right(pair[0], day) - 1
    if index < 0:
        return fallback
    return pair[1][index]


def _empty_payload(capital_base, message):
    return {
        'book': {
            'asset': 'etf', 'scope': 'production',
            'inception': None, 'end_date': None,
            'capital_base': capital_base, 'unpriced_legs': 0,
        },
        'series': [],
        'available_series_keys': [],
        'compare_target': None,
        'message': message,
        'yearly': [],
        'stats': {
            'closed_count': 0, 'open_count': 0, 'win_rate': None, 'mean_return': None,
            'realised_pnl': None, 'open_market_value': None, 'open_unrealised_pnl': None,
            'equity_end': None, 'total_return': None, 'annualized_return': None,
            'max_drawdown': None, 'sharpe_ratio': None, 'alpha_annualized': None,
            'beta': None, 'benchmark_return': None, 'excess_return': None,
            'total_fees': None, 'cash_end': None, 'deployed_pct': None,
            'unpriced_legs': 0,
        },
        'open_positions': [],
    }


def build_etf_live_equity():
    capital_base = float(getattr(settings, 'ETF_SIM_CAPITAL_BASE', 0) or 0)
    # Shadow legs share the table but are a different book. Filtered in Python with the
    # ledger's own signal_type_of: an SQL ``exclude(Q(signal__...) | Q(metadata__...))``
    # drops rows whose nullable signal is NULL under SQL three-valued logic.
    positions = [
        position for position in ETFRotationPosition.objects.select_related('etf', 'signal')
        if str(signal_type_of(position) or '').upper() != 'SHADOW'
    ]
    if not positions:
        return _empty_payload(capital_base, 'No live ETF positions yet.')
    priced = [position for position in positions if position.shares]
    unpriced = [position for position in positions if not position.shares]
    open_legs = [
        position for position in positions
        if position.status == ETFRotationPosition.Status.OPEN
    ]
    if not priced:
        payload = _empty_payload(
            capital_base, 'No live ETF leg carries shares; the book cannot be priced.',
        )
        payload['book']['unpriced_legs'] = len(unpriced)
        payload['stats']['unpriced_legs'] = len(unpriced)
        payload['open_positions'] = ETFRotationPositionSerializer(open_legs, many=True).data
        return payload

    inception = min(position.entry_date for position in positions)
    end = ETFDaily.objects.order_by('-date').values_list('date', flat=True).first()
    if end is None or end < inception:
        return _empty_payload(capital_base, 'No ETF bars cover the live book window yet.')
    sessions = list(
        ETFDaily.objects.filter(date__gte=inception, date__lte=end)
        .values_list('date', flat=True).distinct().order_by('date')
    )
    if not sessions:
        return _empty_payload(capital_base, 'No ETF bars cover the live book window yet.')

    bars = _load_bars({position.etf_id for position in priced}, inception, end)

    total_fees = 0.0
    for position in priced:
        shares = int(position.shares)
        entry_amount = float(position.entry_price) * shares
        total_fees += _commission(entry_amount)
        if position.exit_date is not None and position.exit_price is not None:
            total_fees += _commission(float(position.exit_price) * shares)

    equity_values = []
    book_points = []
    peak = None
    cash_end = None
    holdings_end = None
    for day in sessions:
        cash = capital_base
        holdings = 0.0
        for position in priced:
            shares = int(position.shares)
            entry_price = float(position.entry_price)
            if position.entry_date > day:
                continue
            cash -= entry_price * shares + _commission(entry_price * shares)
            if position.exit_date is not None and position.exit_date <= day:
                exit_price = (
                    float(position.exit_price)
                    if position.exit_price is not None else entry_price
                )
                cash += exit_price * shares - _commission(exit_price * shares)
            else:
                close = _asof_close(bars, position.etf_id, day, entry_price)
                holdings += close * shares
        equity = cash + holdings
        peak = equity if peak is None else max(peak, equity)
        drawdown = (equity / peak - 1.0) if peak and peak > 0 else 0.0
        equity_values.append(equity)
        book_points.append({
            'date': day.isoformat(), 'value': float(equity), 'drawdown': float(drawdown),
        })
        cash_end = cash
        holdings_end = holdings

    book_series = {
        'key': LIVE_BOOK_KEY,
        'label': LIVE_BOOK_LABEL,
        'kind': 'backtest',
        'points': book_points,
        'total_return': (
            float(equity_values[-1] / capital_base - 1.0) if capital_base > 0 else None
        ),
        'max_drawdown': float(min(point['drawdown'] for point in book_points)),
    }
    payload = _empty_payload(capital_base, None)
    payload['book']['inception'] = inception.isoformat()
    payload['book']['end_date'] = end.isoformat()
    payload['book']['unpriced_legs'] = len(unpriced)
    payload['stats']['unpriced_legs'] = len(unpriced)
    payload['series'].append(book_series)

    primary = str(getattr(settings, 'ETF_BENCHMARK_CODE', '') or '').strip()
    benchmark_codes = [primary] if primary else []
    for code in getattr(settings, 'ETF_SECONDARY_BENCHMARK_CODES', []) or []:
        code = str(code or '').strip()
        if code and code not in benchmark_codes:
            benchmark_codes.append(code)
    missing = []
    for code in benchmark_codes:
        series = _benchmark_series(code, sessions, capital_base, inception, end)
        if series is None:
            missing.append(code)
            continue
        payload['series'].append(series)
    if missing:
        payload['message'] = (
            'No rows in markets.BenchmarkIndexDaily for: ' + ', '.join(missing)
        )
    payload['available_series_keys'] = [series['key'] for series in payload['series']]

    yearly = []
    benchmark_return = None
    benchmark_returns = None
    if primary:
        bench_dates, bench_values = _benchmark_closes(
            primary, date_cls(sessions[0].year, 1, 1), date_cls(sessions[-1].year, 12, 31),
        )
        if bench_dates:
            bounds = calendar_year_bounds(bench_dates)
            ff_dates, ff_values = forward_fill_to_sessions(
                sessions, bench_dates, bench_values,
            )
            yearly = yearly_comparison_rows(
                sessions, equity_values, ff_dates, ff_values, year_bounds=bounds,
                as_of=timezone.localdate(),
            )
            if ff_values and ff_values[0] > 0:
                benchmark_return = float(ff_values[-1] / ff_values[0] - 1.0)
                benchmark_returns = returns_from_equity(ff_values)
    payload['yearly'] = yearly

    returns = returns_from_equity(equity_values)
    regression = None
    if benchmark_returns is not None and len(benchmark_returns):
        regression = alpha_beta(returns, benchmark_returns)

    book_stats = _book_stats(positions)
    open_unrealised = None
    if open_legs:
        open_unrealised = 0.0
        for position in open_legs:
            if not position.shares:
                continue
            shares = int(position.shares)
            entry_price = float(position.entry_price)
            close = _asof_close(bars, position.etf_id, sessions[-1], entry_price)
            open_unrealised += (
                (close - entry_price) * shares - _commission(entry_price * shares)
            )

    total_return = book_series['total_return']
    payload['stats'].update({
        'closed_count': book_stats['closed_count'],
        'open_count': book_stats['open_count'],
        'win_rate': book_stats['win_rate'],
        'mean_return': book_stats['mean_return'],
        'realised_pnl': book_stats['realised_pnl'],
        'open_market_value': float(holdings_end) if holdings_end is not None else None,
        'open_unrealised_pnl': (
            float(open_unrealised) if open_unrealised is not None else None
        ),
        'equity_end': float(equity_values[-1]),
        'total_return': total_return,
        'annualized_return': annualized_return(equity_values),
        'max_drawdown': max_drawdown(equity_values),
        'sharpe_ratio': sharpe_ratio(returns),
        'alpha_annualized': regression['alpha_annualized'] if regression else None,
        'beta': regression['beta'] if regression else None,
        'benchmark_return': benchmark_return,
        'excess_return': (
            float(total_return - benchmark_return)
            if total_return is not None and benchmark_return is not None else None
        ),
        'total_fees': float(total_fees),
        'cash_end': float(cash_end) if cash_end is not None else None,
        'deployed_pct': (
            float(holdings_end / equity_values[-1]) if equity_values[-1] else None
        ),
    })
    payload['open_positions'] = ETFRotationPositionSerializer(open_legs, many=True).data
    return payload
