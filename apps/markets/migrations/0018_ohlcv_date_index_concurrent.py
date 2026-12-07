"""Add the date-leading index on markets_ohlcv non-atomically (#293).

Measured before adding — docs/reports/ohlcv-date-index-measurement-2026-12-07.md:
production 382.9 ms (catch-up 60-session cross-section) and 500.7 ms (freshness
newest date), both parallel sequential scans; on a full-table replica the index
builds in 4.66 s, weighs 75 MB, and changes the two plans to 105.7 ms (bitmap
index scan) and 0.032 ms (index-only backward), at +19.7% on a 200k-row insert
(~+7 ms/day at the current daily sync volume).

CONCURRENTLY so the nightly write path is never blocked; that forbids running
inside a transaction, hence ``atomic = False`` and the separated state operation.
Same non-atomic discipline as analytics 0016/0017.
"""
from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models

INDEX = models.Index(fields=['date'], name='markets_ohlcv_date_idx')


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ('markets', '0017_assetnamechange_assetstinterval'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                AddIndexConcurrently(model_name='ohlcv', index=INDEX),
            ],
            state_operations=[
                migrations.AddIndex(model_name='ohlcv', index=INDEX),
            ],
        ),
    ]
