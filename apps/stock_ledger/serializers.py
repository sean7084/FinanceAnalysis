from rest_framework import serializers

from .models import StockLedgerConfig, StockPosition, StockSelectionSignal


class StockSelectionSignalSerializer(serializers.ModelSerializer):
    class Meta:
        model = StockSelectionSignal
        fields = '__all__'


class StockPositionSerializer(serializers.ModelSerializer):
    asset_symbol = serializers.CharField(source='asset.symbol', read_only=True)
    asset_name = serializers.CharField(source='asset.name', read_only=True)

    class Meta:
        model = StockPosition
        fields = [
            'id', 'signal', 'asset', 'asset_symbol', 'asset_name',
            'entry_date', 'exit_date', 'entry_price', 'exit_price', 'weight',
            'shares', 'pnl', 'return_pct', 'status', 'exit_reason', 'metadata',
            'created_at',
        ]


class StockLedgerConfigSerializer(serializers.ModelSerializer):
    revision = serializers.IntegerField(required=False)

    class Meta:
        model = StockLedgerConfig
        exclude = ['id', 'singleton_key']
        read_only_fields = ['updated_at']

    FEE_FIELDS = (
        'commission_rate_per_mille', 'commission_min',
        'stamp_duty_rate_per_mille', 'transfer_fee_rate_per_mille',
    )

    def validate(self, attrs):
        current = StockLedgerConfig.load()

        def merged(field):
            return attrs.get(field, getattr(current, field))

        top_n = merged('top_n')
        max_positions = merged('max_positions')
        if not 1 <= top_n <= 50:
            raise serializers.ValidationError({'top_n': 'top_n must be between 1 and 50.'})
        if not 1 <= max_positions <= top_n:
            raise serializers.ValidationError(
                {'max_positions': 'max_positions must be between 1 and top_n.'})
        if merged('horizon_days') not in (3, 7, 30):
            raise serializers.ValidationError({'horizon_days': 'horizon_days must be 3, 7 or 30.'})
        if not 0 <= merged('min_up_probability') <= 1:
            raise serializers.ValidationError(
                {'min_up_probability': 'min_up_probability must be between 0 and 1.'})
        if merged('capital_base') <= 0:
            raise serializers.ValidationError({'capital_base': 'capital_base must be positive.'})
        if not 1 <= merged('holding_period_days') <= 120:
            raise serializers.ValidationError(
                {'holding_period_days': 'holding_period_days must be between 1 and 120.'})
        if merged('exit_mode') == StockLedgerConfig.ExitMode.STOP_TARGET and (
            merged('stop_loss_pct') is None or merged('take_profit_pct') is None
        ):
            raise serializers.ValidationError(
                {'exit_mode': 'STOP_TARGET requires both stop_loss_pct and take_profit_pct.'})
        for field in self.FEE_FIELDS:
            if merged(field) < 0:
                raise serializers.ValidationError({field: f'{field} must be non-negative.'})
        return attrs
