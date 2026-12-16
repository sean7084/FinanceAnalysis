"""The simulated stock position ledger.

Mirrors the ETF rotation ledger's shape: a signal row per date, position legs
attributable to the signal that opened them, and a singleton config row that
drives selection and exit rules. There is no history before the first run.
"""
from django.db import models


class StockSelectionSignal(models.Model):
    class Driver(models.TextChoices):
        LIGHTGBM = 'LIGHTGBM', 'LightGBM'
        HEURISTIC = 'HEURISTIC', 'Heuristic'
        ENSEMBLE = 'ENSEMBLE', 'Ensemble'

    date = models.DateField(db_index=True)
    driver = models.CharField(max_length=16, choices=Driver.choices, default=Driver.LIGHTGBM, db_index=True)
    horizon_days = models.PositiveIntegerField(default=7)
    rankings = models.JSONField(default=list, blank=True,
                                help_text='[{"asset_id", "symbol", "name", "up_probability", "rank"}, ...]')
    selected_assets = models.JSONField(default=list, blank=True)
    model_version = models.CharField(max_length=64, blank=True, default='')
    max_positions = models.PositiveIntegerField(default=5)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date']
        constraints = [models.UniqueConstraint(
            fields=['date', 'driver', 'horizon_days'],
            name='stock_selection_signal_date_driver_horizon_uniq',
        )]

    def __str__(self):
        return f'{self.date} {self.driver} {self.horizon_days}d'


class StockPosition(models.Model):
    class Status(models.TextChoices):
        OPEN = 'OPEN', 'Open'
        CLOSED = 'CLOSED', 'Closed'

    class ExitReason(models.TextChoices):
        DISPLACED_BY_SIGNAL = 'DISPLACED_BY_SIGNAL', 'Displaced by signal'
        HOLDING_PERIOD = 'HOLDING_PERIOD', 'Holding period elapsed'
        STOP_TARGET = 'STOP_TARGET', 'Stop or target hit'

    signal = models.ForeignKey(
        StockSelectionSignal, on_delete=models.SET_NULL, related_name='positions',
        null=True, blank=True,
    )
    asset = models.ForeignKey(
        'markets.Asset', on_delete=models.CASCADE, related_name='stock_ledger_positions',
    )
    entry_date = models.DateField()
    exit_date = models.DateField(null=True, blank=True)
    entry_price = models.DecimalField(max_digits=12, decimal_places=4)
    exit_price = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    weight = models.FloatField(default=0.0)
    shares = models.BigIntegerField(null=True, blank=True)
    pnl = models.FloatField(null=True, blank=True)
    return_pct = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True)
    exit_reason = models.CharField(
        max_length=32, blank=True, default='', choices=ExitReason.choices,
        help_text='Empty while OPEN; the ledger sets it when the leg is closed.',
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-entry_date']
        indexes = [
            models.Index(fields=['status', 'entry_date']),
            models.Index(fields=['asset', 'status']),
            models.Index(fields=['status', 'exit_date']),
        ]

    def __str__(self):
        return f'{self.asset_id} {self.entry_date} {self.status}'


class StockLedgerConfig(models.Model):
    class Driver(models.TextChoices):
        LIGHTGBM = 'LIGHTGBM', 'LightGBM'
        HEURISTIC = 'HEURISTIC', 'Heuristic'
        ENSEMBLE = 'ENSEMBLE', 'Ensemble'

    class ExitMode(models.TextChoices):
        DISPLACED_BY_SIGNAL = 'DISPLACED_BY_SIGNAL', 'Displaced by signal'
        HOLDING_PERIOD = 'HOLDING_PERIOD', 'Holding period elapsed'
        STOP_TARGET = 'STOP_TARGET', 'Stop or target hit'

    class RankMetric(models.TextChoices):
        UP_PROBABILITY = 'UP_PROBABILITY', 'Up probability'
        TRADE_SCORE = 'TRADE_SCORE', 'Trade score'

    singleton_key = models.CharField(max_length=16, default='default', editable=False)
    driver = models.CharField(max_length=16, choices=Driver.choices, default=Driver.LIGHTGBM)
    horizon_days = models.PositiveIntegerField(default=7)
    rank_metric = models.CharField(max_length=20, choices=RankMetric.choices, default=RankMetric.UP_PROBABILITY)
    top_n = models.PositiveIntegerField(default=10)
    min_up_probability = models.FloatField(default=0.5)
    max_positions = models.PositiveIntegerField(default=5)
    capital_base = models.FloatField(default=100000.0)
    exit_mode = models.CharField(max_length=24, choices=ExitMode.choices, default=ExitMode.DISPLACED_BY_SIGNAL)
    holding_period_days = models.PositiveIntegerField(default=20)
    stop_loss_pct = models.FloatField(null=True, blank=True)
    take_profit_pct = models.FloatField(null=True, blank=True)
    enable_stop_target_exit = models.BooleanField(default=False)
    commission_rate_per_mille = models.FloatField(default=0.1)
    commission_min = models.FloatField(default=5.0)
    stamp_duty_rate_per_mille = models.FloatField(default=0.5)
    transfer_fee_rate_per_mille = models.FloatField(default=0.01)
    revision = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['singleton_key'], name='stockledgerconfig_singleton')]

    @classmethod
    def load(cls):
        config, _ = cls.objects.get_or_create(singleton_key='default')
        return config

    def __str__(self):
        return f'StockLedgerConfig({self.driver} {self.horizon_days}d top{self.top_n})'
