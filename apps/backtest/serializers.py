"""Backtest API serialisation.

Responsible for two things beyond field mapping:

**Validating the parameter set on create.** The strategy surface lives in the
``parameters`` JSON rather than in columns, so the contract -- which candidate modes
exist, which horizons are valid, that ``fee_rate`` cannot be combined with the
structured fee parameters, that weekdays parse -- is enforced here rather than by
the database.

**Surfacing execution state.** ``get_backtest_run_task_owner_state`` is folded into
the representation so a client can tell a run that is genuinely executing from one
whose worker disappeared, without polling Celery directly.
"""

from rest_framework import serializers

from .models import BacktestRun, BacktestTrade
from apps.core.date_contract import (
    ASSET_STOCKS,
    STAGE_BACKTEST,
    ContractBoundaryError,
    enforce_date_contract,
)
from apps.core.task_health import get_backtest_run_task_owner_state
from .metrics import (
    DEFAULT_TOP_N_METRIC_BY_HORIZON,
    TOP_N_METRIC_HORIZON_MAP,
    VALID_TOP_N_METRICS,
)


VALID_ENTRY_WEEKDAYS = {'MON', 'TUE', 'WED', 'THU', 'FRI'}
VALID_CANDIDATE_MODES = {'top_n', 'trade_score'}
VALID_TRADE_SCORE_SCOPES = {'independent', 'combined'}
VALID_LIGHTGBM_INFERENCE_BACKENDS = {'auto', 'cpu_serial', 'cpu_batched', 'cuda'}
DEFAULT_LIGHTGBM_BATCH_SIZE = 256


class BacktestTradeSerializer(serializers.ModelSerializer):
    asset_symbol = serializers.CharField(source='asset.symbol', read_only=True)
    asset_name = serializers.CharField(source='asset.name', read_only=True)

    class Meta:
        model = BacktestTrade
        fields = [
            'id', 'backtest_run', 'asset', 'asset_symbol', 'asset_name',
            'trade_date', 'side', 'quantity', 'price', 'fee', 'slippage',
            'amount', 'pnl', 'signal_payload', 'metadata', 'created_at',
        ]


class BacktestRunSerializer(serializers.ModelSerializer):
    trades_count = serializers.IntegerField(source='trades.count', read_only=True)
    task_state = serializers.SerializerMethodField()
    task_age_seconds = serializers.SerializerMethodField()
    has_stale_task_owner = serializers.SerializerMethodField()

    def _get_task_owner_state(self, obj):
        state = getattr(obj, '_backtest_task_owner_state', None)
        if state is None:
            state = get_backtest_run_task_owner_state(obj)
            obj._backtest_task_owner_state = state
        return state

    def get_task_state(self, obj):
        return self._get_task_owner_state(obj)['task_state']

    def get_task_age_seconds(self, obj):
        return self._get_task_owner_state(obj)['task_age_seconds']

    def get_has_stale_task_owner(self, obj):
        return self._get_task_owner_state(obj)['has_stale_task_owner']

    class Meta:
        model = BacktestRun
        fields = [
            'id', 'name', 'strategy_type', 'status',
            'pending_control_action', 'task_state', 'task_age_seconds',
            'has_stale_task_owner',
            'start_date', 'end_date', 'initial_capital', 'cash', 'final_value',
            'total_return', 'annualized_return', 'max_drawdown', 'sharpe_ratio',
            'win_rate', 'total_trades', 'winning_trades', 'parameters', 'report',
            'error_message', 'started_at', 'completed_at', 'created_at', 'updated_at',
            'trades_count',
        ]
        read_only_fields = [
            'status', 'pending_control_action', 'task_state', 'task_age_seconds',
            'has_stale_task_owner',
            'cash', 'final_value', 'total_return', 'annualized_return',
            'max_drawdown', 'sharpe_ratio', 'win_rate', 'total_trades',
            'winning_trades', 'report', 'error_message', 'started_at', 'completed_at',
            'created_at', 'updated_at', 'trades_count',
        ]

    def validate(self, attrs):
        start_date = attrs.get('start_date')
        end_date = attrs.get('end_date')
        if start_date and end_date and start_date > end_date:
            raise serializers.ValidationError('start_date must be earlier than or equal to end_date.')

        strategy_type = attrs.get('strategy_type') or getattr(self.instance, 'strategy_type', None)
        parameters = dict(attrs.get('parameters') or getattr(self.instance, 'parameters', {}) or {})

        allow_pre_contract = parameters.get('allow_pre_contract_history', False)
        if not isinstance(allow_pre_contract, bool):
            raise serializers.ValidationError({'parameters': 'allow_pre_contract_history must be a boolean.'})
        requested_start = start_date if start_date is not None else getattr(self.instance, 'start_date', None)
        try:
            enforce_date_contract(
                asset_class=ASSET_STOCKS,
                stage=STAGE_BACKTEST,
                requested_start=requested_start,
                allow_pre_contract=allow_pre_contract,
            )
        except ContractBoundaryError as exc:
            raise serializers.ValidationError({'start_date': str(exc)}) from exc

        execution_model = str(parameters.get('execution_model', 'same_day_close')).lower()
        if execution_model not in {'same_day_close', 'next_day_open'}:
            raise serializers.ValidationError({'parameters': 'execution_model must be same_day_close or next_day_open.'})
        parameters['execution_model'] = execution_model

        universe_policy = parameters.get('universe_policy')
        if universe_policy is not None:
            from apps.markets.universe_policy import VALID_POLICIES

            if str(universe_policy) not in VALID_POLICIES:
                raise serializers.ValidationError({
                    'parameters': f'universe_policy must be one of {sorted(VALID_POLICIES)}.',
                })
            parameters['universe_policy'] = str(universe_policy)
        st_layer = parameters.get('st_layer')
        if st_layer is not None:
            from apps.markets.universe_policy import UniversePolicyError, resolve_st_layer

            if not isinstance(st_layer, bool):
                raise serializers.ValidationError({'parameters': 'st_layer must be a boolean or omitted.'})
            try:
                resolve_st_layer(universe_policy, st_layer)
            except UniversePolicyError as exc:
                raise serializers.ValidationError({'parameters': str(exc)}) from exc
            parameters['st_layer'] = st_layer

        prediction_universe = parameters.get('prediction_universe')
        if prediction_universe is not None:
            from apps.markets.universe_policy import VALID_PREDICTION_UNIVERSES

            resolved_universe = str(prediction_universe).lower()
            if resolved_universe not in VALID_PREDICTION_UNIVERSES:
                raise serializers.ValidationError({
                    'parameters': f'prediction_universe must be one of {sorted(VALID_PREDICTION_UNIVERSES)}.',
                })
            if (
                resolved_universe == 'superset'
                and str(parameters.get('prediction_source', 'heuristic')).lower() != 'lightgbm'
            ):
                raise serializers.ValidationError({
                    'parameters': 'prediction_universe=superset requires prediction_source=lightgbm; '
                                  'the heuristic path has no signal surface to share.',
                })
            parameters['prediction_universe'] = resolved_universe

        pit_index_codes = parameters.get('pit_index_codes')
        if pit_index_codes is not None:
            if not isinstance(pit_index_codes, list) or not all(isinstance(c, str) for c in pit_index_codes):
                raise serializers.ValidationError({'parameters': 'pit_index_codes must be a list of index code strings.'})
            parameters['pit_index_codes'] = pit_index_codes

        attrs['parameters'] = parameters

        if strategy_type == BacktestRun.StrategyType.PREDICTION_THRESHOLD:
            prediction_source = str(parameters.get('prediction_source', 'heuristic')).lower()
            if prediction_source not in {'heuristic', 'lightgbm', 'lstm'}:
                raise serializers.ValidationError({'parameters': 'prediction_source must be one of heuristic, lightgbm, or lstm.'})

            if prediction_source == 'lightgbm':
                lightgbm_inference_backend = str(parameters.get('lightgbm_inference_backend', 'auto')).lower()
                if lightgbm_inference_backend not in VALID_LIGHTGBM_INFERENCE_BACKENDS:
                    raise serializers.ValidationError({
                        'parameters': 'lightgbm_inference_backend must be one of auto, cpu_serial, cpu_batched, or cuda.',
                    })

                try:
                    lightgbm_batch_size = int(parameters.get('lightgbm_batch_size', DEFAULT_LIGHTGBM_BATCH_SIZE))
                except (TypeError, ValueError):
                    raise serializers.ValidationError({'parameters': 'lightgbm_batch_size must be an integer.'})

                if lightgbm_batch_size <= 0:
                    raise serializers.ValidationError({'parameters': 'lightgbm_batch_size must be greater than 0.'})

                parameters['lightgbm_inference_backend'] = lightgbm_inference_backend
                parameters['lightgbm_batch_size'] = lightgbm_batch_size
            else:
                unsupported_lightgbm_keys = [
                    key for key in ('lightgbm_inference_backend', 'lightgbm_batch_size')
                    if key in parameters
                ]
                if unsupported_lightgbm_keys:
                    raise serializers.ValidationError({
                        'parameters': (
                            ', '.join(unsupported_lightgbm_keys)
                            + ' are only supported when prediction_source is lightgbm.'
                        ),
                    })

            missing = [key for key in ['top_n', 'horizon_days', 'up_threshold'] if key not in parameters]
            if missing:
                raise serializers.ValidationError({'parameters': f'missing required keys for prediction threshold: {", ".join(missing)}'})

            try:
                top_n = int(parameters['top_n'])
                horizon_days = int(parameters['horizon_days'])
                up_threshold = float(parameters['up_threshold'])
            except (TypeError, ValueError):
                raise serializers.ValidationError({'parameters': 'top_n and horizon_days must be integers; up_threshold must be numeric.'})

            if top_n <= 0:
                raise serializers.ValidationError({'parameters': 'top_n must be greater than 0.'})
            if horizon_days not in {3, 7, 30}:
                raise serializers.ValidationError({'parameters': 'horizon_days must be one of 3, 7, or 30.'})
            if not 0 <= up_threshold <= 1:
                raise serializers.ValidationError({'parameters': 'up_threshold must be between 0 and 1.'})

            if 'holding_period_days' in parameters:
                try:
                    holding_period_days = int(parameters['holding_period_days'])
                except (TypeError, ValueError):
                    raise serializers.ValidationError({'parameters': 'holding_period_days must be an integer.'})
                if holding_period_days <= 0:
                    raise serializers.ValidationError({'parameters': 'holding_period_days must be greater than 0.'})

            if 'capital_fraction_per_entry' in parameters:
                try:
                    capital_fraction_per_entry = float(parameters['capital_fraction_per_entry'])
                except (TypeError, ValueError):
                    raise serializers.ValidationError({'parameters': 'capital_fraction_per_entry must be numeric.'})
                if not 0 < capital_fraction_per_entry <= 1:
                    raise serializers.ValidationError({'parameters': 'capital_fraction_per_entry must be between 0 and 1.'})

            structured_fee_keys = {
                'commission_rate_per_mille',
                'commission_min',
                'exchange_fee_rate_per_mille',
                'regulatory_fee_rate_per_mille',
                'stamp_duty_rate_per_mille',
                'transfer_fee_rate_per_mille',
            }
            if 'fee_rate' in parameters and any(key in parameters for key in structured_fee_keys):
                raise serializers.ValidationError({'parameters': 'fee_rate cannot be combined with structured fee parameters.'})

            for numeric_key in ['fee_rate', 'slippage_bps', *structured_fee_keys]:
                if numeric_key not in parameters:
                    continue
                try:
                    numeric_value = float(parameters[numeric_key])
                except (TypeError, ValueError):
                    raise serializers.ValidationError({'parameters': f'{numeric_key} must be numeric.'})
                if numeric_value < 0:
                    raise serializers.ValidationError({'parameters': f'{numeric_key} must be greater than or equal to 0.'})

            candidate_mode = str(parameters.get('candidate_mode', 'top_n')).lower()
            if candidate_mode not in VALID_CANDIDATE_MODES:
                raise serializers.ValidationError({'parameters': 'candidate_mode must be either top_n or trade_score.'})
            parameters['candidate_mode'] = candidate_mode

            top_n_metric = str(parameters.get('top_n_metric') or '').lower()
            if not top_n_metric:
                top_n_metric = DEFAULT_TOP_N_METRIC_BY_HORIZON.get(horizon_days, 'up_prob_7d')

            if top_n_metric not in VALID_TOP_N_METRICS:
                raise serializers.ValidationError({'parameters': (
                    'top_n_metric must be trade_score, up_prob_{3,7,30}d, '
                    'or up_minus_down_{3,7,30}d.'
                )})

            aligned_horizon = TOP_N_METRIC_HORIZON_MAP.get(top_n_metric)
            if aligned_horizon is not None:
                parameters['horizon_days'] = aligned_horizon
                horizon_days = aligned_horizon
            parameters['top_n_metric'] = top_n_metric

            if 'directional_threshold' in parameters:
                value = parameters.get('directional_threshold')
                if value is not None:
                    try:
                        threshold = float(value)
                    except (TypeError, ValueError):
                        raise serializers.ValidationError({'parameters': 'directional_threshold must be numeric.'})
                    if threshold < -1 or threshold > 1:
                        raise serializers.ValidationError({'parameters': 'directional_threshold must be within [-1, 1].'})
                    parameters['directional_threshold'] = threshold

            if 'max_positions' in parameters:
                try:
                    max_positions = int(parameters['max_positions'])
                except (TypeError, ValueError):
                    raise serializers.ValidationError({'parameters': 'max_positions must be an integer.'})
                if max_positions <= 0:
                    raise serializers.ValidationError({'parameters': 'max_positions must be greater than 0.'})

            if 'trade_score_threshold' in parameters:
                try:
                    float(parameters['trade_score_threshold'])
                except (TypeError, ValueError):
                    raise serializers.ValidationError({'parameters': 'trade_score_threshold must be numeric.'})

            trade_score_scope = str(parameters.get('trade_score_scope', 'independent')).lower()
            if trade_score_scope not in VALID_TRADE_SCORE_SCOPES:
                raise serializers.ValidationError({'parameters': 'trade_score_scope must be either independent or combined.'})
            parameters['trade_score_scope'] = trade_score_scope

            for boolean_key in ['use_macro_context', 'enable_stop_target_exit']:
                if boolean_key in parameters and not isinstance(parameters[boolean_key], bool):
                    raise serializers.ValidationError({'parameters': f'{boolean_key} must be a boolean.'})

            if 'trade_decision_policy' in parameters:
                policy = parameters['trade_decision_policy']
                if not isinstance(policy, dict):
                    raise serializers.ValidationError({'parameters': 'trade_decision_policy must be an object.'})

                normalized_policy = dict(policy)
                if 'include_near_round_target' in normalized_policy and not isinstance(normalized_policy['include_near_round_target'], bool):
                    raise serializers.ValidationError({'parameters': 'trade_decision_policy.include_near_round_target must be a boolean.'})

                for key in ['min_target_return_pct', 'min_stop_distance_pct']:
                    if key not in normalized_policy:
                        continue
                    try:
                        value = float(normalized_policy[key])
                    except (TypeError, ValueError):
                        raise serializers.ValidationError({'parameters': f'trade_decision_policy.{key} must be numeric.'})
                    if not 0 <= value <= 0.5:
                        raise serializers.ValidationError({'parameters': f'trade_decision_policy.{key} must be between 0 and 0.5.'})

                parameters['trade_decision_policy'] = normalized_policy

            if 'entry_weekdays' in parameters:
                raw_weekdays = parameters['entry_weekdays']
                if isinstance(raw_weekdays, str):
                    weekday_values = [part.strip().upper() for part in raw_weekdays.split(',') if part.strip()]
                elif isinstance(raw_weekdays, list):
                    weekday_values = [str(part).strip().upper() for part in raw_weekdays if str(part).strip()]
                else:
                    raise serializers.ValidationError({'parameters': 'entry_weekdays must be a list or comma-separated string.'})

                invalid = [value for value in weekday_values if value[:3] not in VALID_ENTRY_WEEKDAYS]
                if invalid:
                    raise serializers.ValidationError({'parameters': f'unsupported entry_weekdays values: {", ".join(invalid)}'})
                parameters['entry_weekdays'] = [value[:3] for value in weekday_values]

            compare_backtest_run_id = parameters.get('compare_backtest_run_id')
            if compare_backtest_run_id not in (None, ''):
                try:
                    compare_backtest_run_id = int(compare_backtest_run_id)
                except (TypeError, ValueError):
                    raise serializers.ValidationError({'parameters': 'compare_backtest_run_id must be an integer.'})

                if compare_backtest_run_id <= 0:
                    raise serializers.ValidationError({'parameters': 'compare_backtest_run_id must be greater than 0.'})

                if getattr(self.instance, 'id', None) == compare_backtest_run_id:
                    raise serializers.ValidationError({'parameters': 'compare_backtest_run_id cannot point to the same run.'})

                compare_run = BacktestRun.objects.filter(id=compare_backtest_run_id).first()
                if compare_run is None:
                    raise serializers.ValidationError({'parameters': 'compare_backtest_run_id does not exist.'})
                if compare_run.status != BacktestRun.Status.COMPLETED:
                    raise serializers.ValidationError({'parameters': 'compare_backtest_run_id must reference a completed run.'})
                if compare_run.strategy_type != strategy_type:
                    raise serializers.ValidationError({'parameters': 'compare_backtest_run_id must reference the same strategy_type.'})

                compare_source = str(
                    (compare_run.report or {}).get('prediction_source')
                    or (compare_run.parameters or {}).get('prediction_source')
                    or ''
                ).lower()
                if compare_source and compare_source != prediction_source:
                    raise serializers.ValidationError({'parameters': 'compare_backtest_run_id must use the same prediction_source.'})

                parameters['compare_backtest_run_id'] = compare_backtest_run_id

            parameters['prediction_source'] = prediction_source
            attrs['parameters'] = parameters

        return attrs
