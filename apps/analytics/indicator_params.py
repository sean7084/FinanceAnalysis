"""Canonical parameter keys for ``TechnicalIndicator``.

The stored ``parameters`` jsonb cannot serve as a uniqueness key: BBANDS, FIB_RET, STOCH
and ADX all write computed outputs into the same dict as their inputs, so a row is unique
by its own value and re-computation inserts instead of updating. The key below covers
inputs only, which restores idempotency and is narrow enough to index.

The spelling deliberately reproduces the bracket content of the data-quality gate's
``_technical_indicator_variant_name``, so the gate can name a variant from this column
without fetching the jsonb payload.
"""
from __future__ import annotations

import json

#: Computed outputs that share a payload with its inputs. A key containing its own output
#: is unique per row, so it cannot enforce idempotency -- and for FIB_RET the nested
#: ``levels`` dict makes the key longer than the column. Every writer looks up by inputs
#: only, so stripping restores the match. BBANDS and FIB_RET keep their outputs in the
#: payload because consumers read them from there; the STOCH/ADX writers store inputs
#: only (the primary output is in ``value``), but their outputs stay listed here because
#: rows written before that change carry them and must canonicalise to the same key.
COMPUTED_OUTPUT_KEYS = {
    'BBANDS': frozenset({'upper', 'middle', 'lower'}),
    'FIB_RET': frozenset({'high', 'low', 'range', 'levels', 'close'}),
    'STOCH': frozenset({'slowk', 'slowd'}),
    'ADX': frozenset({'adx', 'plus_di', 'minus_di'}),
}

#: Matches ``TechnicalIndicator.param_key``'s column width. The longest canonical key is
#: STOCH's inputs-only key; key length grows with the number of variants, never with a
#: payload value.
PARAM_KEY_MAX_LENGTH = 120


def canonical_param_key(indicator_type, parameters):
    """Return ``k=v`` pairs sorted by key name, or ``''`` for an empty parameter set.

    Values are formatted with ``str`` exactly as the gate formats them, so a key derived
    here and a variant name derived there agree character for character.
    """
    if parameters is None:
        return ''
    if not isinstance(parameters, dict):
        # jsonb can legally hold a scalar. Production has none (0 of 343,695 sampled), but
        # a write must not crash on one; keep it distinct using the gate's own spelling.
        return json.dumps(parameters, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    resolved = dict(parameters)
    outputs = COMPUTED_OUTPUT_KEYS.get(indicator_type)
    if outputs:
        resolved = {k: v for k, v in resolved.items() if k not in outputs}
    if not resolved:
        return ''
    return ','.join(f'{key}={resolved[key]}' for key in sorted(resolved))