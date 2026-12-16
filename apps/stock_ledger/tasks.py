from celery import shared_task


@shared_task(name='apps.stock_ledger.tasks.generate_stock_selection_signal_daily')
def generate_stock_selection_signal_daily():
    from .signals import generate_stock_selection_signal

    return generate_stock_selection_signal()


@shared_task(name='apps.stock_ledger.tasks.mark_stock_positions_daily')
def mark_stock_positions_daily():
    from .position_ledger import mark_positions

    return mark_positions()
