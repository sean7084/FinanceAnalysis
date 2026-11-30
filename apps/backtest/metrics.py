"""Single source of truth for the candidate ranking metrics."""
TOP_N_METRIC_HORIZON_MAP = {
    'up_prob_3d': 3,
    'up_prob_7d': 7,
    'up_prob_30d': 30,
    'up_minus_down_3d': 3,
    'up_minus_down_7d': 7,
    'up_minus_down_30d': 30,
}
DEFAULT_TOP_N_METRIC_BY_HORIZON = {
    3: 'up_prob_3d',
    7: 'up_prob_7d',
    30: 'up_prob_30d',
}
VALID_TOP_N_METRICS = frozenset(TOP_N_METRIC_HORIZON_MAP) | {'trade_score'}
DIRECTIONAL_METRIC_PREFIX = 'up_minus_down_'
