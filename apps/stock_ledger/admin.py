from django.contrib import admin

from .models import StockLedgerConfig, StockPosition, StockSelectionSignal


@admin.register(StockSelectionSignal)
class StockSelectionSignalAdmin(admin.ModelAdmin):
    list_display = ('date', 'driver', 'horizon_days', 'max_positions')
    list_filter = ('driver',)


@admin.register(StockPosition)
class StockPositionAdmin(admin.ModelAdmin):
    list_display = ('asset', 'entry_date', 'exit_date', 'status', 'entry_price', 'exit_price', 'pnl')
    list_filter = ('status', 'exit_reason')


@admin.register(StockLedgerConfig)
class StockLedgerConfigAdmin(admin.ModelAdmin):
    list_display = ('singleton_key', 'driver', 'horizon_days', 'top_n', 'max_positions', 'revision')
