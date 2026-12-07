"""Database sentinels for the test suite, seeded once per test database.

``apply_universe_policy`` fails closed when the ST layer is enabled (it is, by
default) and ``AssetSTInterval`` holds no rows at all. That guard is right for
production, where an emptied table is a misconfiguration, but every test database
starts empty -- seeding one interval per affected fixture class would mean editing
dozens of unrelated suites. ``SentinelDiscoverRunner`` seeds this one closed
interval, which is far outside every test window and belongs to an asset that is
in no index, so it satisfies the coverage check without changing which assets are
ST on any tested date. Tests that need the empty-table behavior delete it inside
their own transaction (``StLayerFailClosedTests``).
"""
from datetime import date

SENTINEL_TS_CODE = '000000.SZ'
SENTINEL_START = date(1970, 1, 1)
SENTINEL_END = date(1970, 1, 2)


def seed_st_layer_sentinel():
    from apps.markets.models import Asset, AssetSTInterval, Market

    if AssetSTInterval.objects.exists():
        return
    market, _ = Market.objects.get_or_create(
        code='SENTINEL', defaults={'name': 'Test sentinel market'})
    asset, _ = Asset.objects.get_or_create(
        ts_code=SENTINEL_TS_CODE,
        defaults={'market': market, 'symbol': '000000', 'name': 'Sentinel (no index)'},
    )
    AssetSTInterval.objects.create(asset=asset, start_date=SENTINEL_START, end_date=SENTINEL_END)


def remove_st_sentinel(rehome_asset=None):
    """Delete the sentinel asset inside a test's transaction.

    Tests that enumerate every market/asset see the sentinel row and must remove
    it; the delete is rolled back with the test. Deleting the sentinel also drops
    the only ST interval, which would trip the ST-enabled fail-closed guard in any
    command that consults the universe policy, so ``rehome_asset`` re-plants the
    same closed out-of-window interval on an asset the test already created.
    """
    from apps.markets.models import Asset, AssetSTInterval

    Asset.objects.filter(ts_code=SENTINEL_TS_CODE).delete()
    if rehome_asset is not None and not AssetSTInterval.objects.exists():
        AssetSTInterval.objects.create(
            asset=rehome_asset, start_date=SENTINEL_START, end_date=SENTINEL_END)
