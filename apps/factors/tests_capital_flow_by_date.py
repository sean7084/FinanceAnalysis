"""Equivalence gate: vectorized by-date capital-flow derivation vs the per-asset oracle.

``derive_capital_flow_for_date`` (called by ``sync_full_market_date``) must produce
the exact rows the pre-existing per-asset command path writes for the same date:
same provider-date lookback, same formulas, same ``Decimal(str(...))`` conversion
order, same metadata. The per-asset command path is kept importable and is run
here as the reference oracle on identical seeded raw tables; every field of every
``CapitalFlowSnapshot`` is compared for exact equality.

Scenarios cover the semantics that are easy to get wrong: long histories that
exceed the 4-row moneyflow / 5-row margin lookback, suspension gaps (provider
dates, not calendar dates), missing raw rows on the date itself, window-boundary
lookbacks (exactly 4 margin rows before the date => diff(5) is None), null legs
(fillna(0)) and a null ``rzrqye`` at the lookback boundary.
"""

from datetime import date
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

import pandas as pd
from django.test import TestCase

from apps.factors import capital_flow_io
from apps.factors.capital_flow_io import (
    MARGIN_FIELDS,
    MONEYFLOW_FIELDS,
    derive_capital_flow_for_date,
)
from apps.factors.management.commands.backfill_capital_flow_snapshots import Command
from apps.factors.models import (
    AssetMarginDetailSnapshot,
    AssetMoneyFlowSnapshot,
    CapitalFlowSnapshot,
)
from apps.markets.models import OHLCV, Asset, Market

PRIOR_DATES = [
    date(2024, 3, 25), date(2024, 3, 26), date(2024, 3, 27), date(2024, 3, 28), date(2024, 3, 29),
    date(2024, 4, 1), date(2024, 4, 2), date(2024, 4, 3), date(2024, 4, 4), date(2024, 4, 5),
]
TARGET_DATE = date(2024, 4, 8)


def _token(day):
    return day.strftime('%Y%m%d')


class CapitalFlowEquivalenceFixture:
    def seed_asset(self, symbol, name):
        return Asset.objects.create(
            market=self.market, symbol=symbol, ts_code=f'{symbol}.SH', name=name,
        )

    def seed_bar(self, asset, day, close='10.00'):
        OHLCV.objects.create(
            asset=asset, date=day,
            open=Decimal(close), high=Decimal(close), low=Decimal(close),
            close=Decimal(close), adj_close=Decimal(close),
            volume=1000, amount=Decimal('1000'),
            raw_close=Decimal(close), adj_factor=Decimal('1.000000'),
        )

    def seed_moneyflow(self, asset, day, main_force_daily):
        value = Decimal(str(main_force_daily))
        buy_lg = value if value >= 0 else Decimal('0')
        sell_lg = -value if value < 0 else Decimal('0')
        AssetMoneyFlowSnapshot.objects.create(
            asset=asset, date=day,
            buy_sm_amount=Decimal('1.0'), sell_sm_amount=Decimal('1.0'),
            buy_md_amount=Decimal('2.0'), sell_md_amount=Decimal('2.0'),
            buy_lg_amount=buy_lg, sell_lg_amount=sell_lg,
            buy_elg_amount=Decimal('0.0'), sell_elg_amount=Decimal('0.0'),
            net_mf_amount=value,
            metadata={'source': 'tushare_moneyflow'},
        )

    def seed_margin(self, asset, day, rzrqye):
        value = None if rzrqye is None else Decimal(str(rzrqye))
        AssetMarginDetailSnapshot.objects.create(
            asset=asset, date=day,
            rzye=value, rqye=Decimal('0.0'), rzmre=Decimal('1.0'), rzche=Decimal('1.0'),
            rqyl=Decimal('0.0'), rqchl=Decimal('0.0'), rqmcl=Decimal('0.0'), rzrqye=value,
            metadata={'source': 'tushare_margin_detail'},
        )

    def seed_all_scenarios(self):
        """Nine assets on one date, each pinning a distinct lookback/merge edge."""
        self.market = Market.objects.create(code='CFE', name='Capital Flow Equivalence')
        self.assets = {}
        target = TARGET_DATE

        # 1. Long history: last 4 moneyflow rows + D (rolling 5) and last 5 margin
        #    rows + D (diff 5) -- rows older than the lookback must be excluded.
        asset = self.seed_asset('600101', 'Full History')
        self.assets['full_history'] = asset
        self.seed_bar(asset, target)
        for index, day in enumerate([*PRIOR_DATES, target], start=1):
            self.seed_moneyflow(asset, day, index)
            self.seed_margin(asset, day, 90 + index * 10)
        # main_force: 7+8+9+10+11=45; margin: 200 - 150 = 50

        # 2. Suspension gaps: provider-date series, not a calendar join.
        asset = self.seed_asset('600102', 'Suspension Gaps')
        self.assets['suspension_gaps'] = asset
        self.seed_bar(asset, target)
        for day, value in [
            (date(2024, 3, 25), 4), (date(2024, 3, 29), -3),
            (date(2024, 4, 3), 5), (date(2024, 4, 5), 2), (target, 6),
        ]:
            self.seed_moneyflow(asset, day, value)
        for day, value in [
            (date(2024, 3, 26), 100), (date(2024, 3, 29), 110), (date(2024, 4, 1), 120),
            (date(2024, 4, 2), 130), (date(2024, 4, 4), 140), (target, 160),
        ]:
            self.seed_margin(asset, day, value)
        # main_force: 4-3+5+2+6=14; margin: 160 - 100 = 60

        # 3. Moneyflow missing on the date itself, margin present.
        asset = self.seed_asset('600103', 'Missing Moneyflow On Date')
        self.assets['missing_moneyflow'] = asset
        self.seed_bar(asset, target)
        for day, value in [(date(2024, 4, 3), 5), (date(2024, 4, 4), 6), (date(2024, 4, 5), 7)]:
            self.seed_moneyflow(asset, day, value)
        for offset, day in enumerate([date(2024, 4, 1), date(2024, 4, 2), date(2024, 4, 3),
                                      date(2024, 4, 4), date(2024, 4, 5), target]):
            self.seed_margin(asset, day, 150 + offset * 10)
        # main_force: None; margin: 200 - 150 = 50

        # 4. Margin missing on the date itself, moneyflow present.
        asset = self.seed_asset('600104', 'Missing Margin On Date')
        self.assets['missing_margin'] = asset
        self.seed_bar(asset, target)
        for day, value in [(date(2024, 4, 2), 2), (date(2024, 4, 3), 3),
                           (date(2024, 4, 4), 4), (date(2024, 4, 5), 5), (target, 6)]:
            self.seed_moneyflow(asset, day, value)
        for offset, day in enumerate([date(2024, 4, 1), date(2024, 4, 2), date(2024, 4, 3),
                                      date(2024, 4, 4), date(2024, 4, 5)]):
            self.seed_margin(asset, day, 150 + offset * 10)
        # main_force: 2+3+4+5+6=20; margin: None

        # 5. Boundary: exactly 4 margin rows before D -> diff(5) has no row five
        #    places back -> None. Moneyflow with only 2 prior rows sums 3 rows.
        asset = self.seed_asset('600105', 'Short Margin History')
        self.assets['short_margin_history'] = asset
        self.seed_bar(asset, target)
        for day, value in [(date(2024, 4, 4), 3), (date(2024, 4, 5), 4), (target, 5)]:
            self.seed_moneyflow(asset, day, value)
        for offset, day in enumerate([date(2024, 4, 2), date(2024, 4, 3),
                                      date(2024, 4, 4), date(2024, 4, 5), target]):
            self.seed_margin(asset, day, 100 + offset * 10)
        # main_force: 3+4+5=12; margin: None

        # 6. No prior rows at all: moneyflow D-only, margin absent entirely.
        asset = self.seed_asset('600106', 'Short Moneyflow History')
        self.assets['short_moneyflow_history'] = asset
        self.seed_bar(asset, target)
        self.seed_moneyflow(asset, target, 9)
        # main_force: 9; margin: None

        # 7. Null legs fill with 0; rzrqye null at the lookback boundary => diff NaN.
        asset = self.seed_asset('600107', 'Null Fields')
        self.assets['null_fields'] = asset
        self.seed_bar(asset, target)
        AssetMoneyFlowSnapshot.objects.create(
            asset=asset, date=date(2024, 4, 5),
            buy_sm_amount=None, sell_sm_amount=None, buy_md_amount=None, sell_md_amount=None,
            buy_lg_amount=None, sell_lg_amount=None, buy_elg_amount=None, sell_elg_amount=None,
            net_mf_amount=None, metadata={'source': 'tushare_moneyflow'},
        )
        AssetMoneyFlowSnapshot.objects.create(
            asset=asset, date=target,
            buy_sm_amount=Decimal('1.0'), sell_sm_amount=Decimal('1.0'),
            buy_md_amount=Decimal('2.0'), sell_md_amount=Decimal('2.0'),
            buy_lg_amount=Decimal('10.0'), sell_lg_amount=None,
            buy_elg_amount=None, sell_elg_amount=Decimal('3.0'),
            net_mf_amount=None, metadata={'source': 'tushare_moneyflow'},
        )
        self.seed_margin(asset, date(2024, 4, 1), None)
        for day, value in [(date(2024, 4, 2), 110), (date(2024, 4, 3), 120),
                           (date(2024, 4, 4), 130), (date(2024, 4, 5), 140), (target, 160)]:
            self.seed_margin(asset, day, value)
        # main_force: 0 + 7 = 7; margin: None (rzrqye 2024-04-01 is null)

        # 8. Raw rows on the date but no OHLCV bar: must not be derived for.
        asset = self.seed_asset('600108', 'No Bar On Date')
        self.assets['raw_without_bar'] = asset
        self.seed_bar(asset, date(2024, 4, 5))
        self.seed_moneyflow(asset, target, 100)
        self.seed_margin(asset, target, 100)

        # 9. Bar on the date but no raw rows at all: both measures None.
        asset = self.seed_asset('600109', 'No Raw Rows At All')
        self.assets['no_raw_rows'] = asset
        self.seed_bar(asset, target)

        self.expected_assets = [
            self.assets[key] for key in (
                'full_history', 'suspension_gaps', 'missing_moneyflow', 'missing_margin',
                'short_margin_history', 'short_moneyflow_history', 'null_fields',
                'no_raw_rows',
            )
        ]

    def snapshot_map(self):
        return {
            row.asset_id: {
                'date': row.date,
                'main_force_net_5d': row.main_force_net_5d,
                'margin_balance_change_5d': row.margin_balance_change_5d,
                'metadata': row.metadata,
            }
            for row in CapitalFlowSnapshot.objects.all()
        }

    def build_per_asset_stub(self):
        """Provider frames the old per-asset command would have fetched for TARGET_DATE."""
        moneyflow_by_code = {}
        margin_by_code = {}
        for asset in self.expected_assets:
            row = AssetMoneyFlowSnapshot.objects.filter(asset=asset, date=TARGET_DATE).first()
            if row is not None:
                moneyflow_by_code[asset.ts_code] = [{
                    'trade_date': _token(TARGET_DATE),
                    **{
                        field: (None if getattr(row, field) is None else float(getattr(row, field)))
                        for field in MONEYFLOW_FIELDS
                    },
                }]
            row = AssetMarginDetailSnapshot.objects.filter(asset=asset, date=TARGET_DATE).first()
            if row is not None:
                margin_by_code[asset.ts_code] = [{
                    'trade_date': _token(TARGET_DATE),
                    **{
                        field: (None if getattr(row, field) is None else float(getattr(row, field)))
                        for field in MARGIN_FIELDS
                    },
                }]
        return PerAssetStubPro(moneyflow_by_code, margin_by_code)


class PerAssetStubPro:
    """``pro`` stub for the per-asset command: one row per asset for TARGET_DATE."""

    def __init__(self, moneyflow_by_code, margin_by_code):
        self.moneyflow_by_code = moneyflow_by_code
        self.margin_by_code = margin_by_code

    def moneyflow(self, ts_code, **kwargs):
        records = self.moneyflow_by_code.get(ts_code, [])
        if not records:
            return pd.DataFrame(columns=['trade_date', *MONEYFLOW_FIELDS])
        return pd.DataFrame(records)

    def margin_detail(self, ts_code, **kwargs):
        records = self.margin_by_code.get(ts_code, [])
        if not records:
            return pd.DataFrame(columns=['trade_date', *MARGIN_FIELDS])
        return pd.DataFrame(records)


class CapitalFlowByDateEquivalenceTests(CapitalFlowEquivalenceFixture, TestCase):
    def setUp(self):
        self.seed_all_scenarios()

    def test_vectorized_derivation_matches_the_per_asset_oracle_exactly(self):
        expected_ids = {asset.id for asset in self.expected_assets}

        # NEW: vectorized by-date derivation.
        new_count = derive_capital_flow_for_date(TARGET_DATE)
        self.assertEqual(new_count, len(self.expected_assets))
        new_snapshots = self.snapshot_map()
        self.assertEqual(set(new_snapshots), expected_ids)
        self.assertNotIn(self.assets['raw_without_bar'].id, new_snapshots)

        # Pin the values explicitly so a shared bug in both paths cannot pass silently.
        by_key = {asset.id: key for key, asset in self.assets.items()}
        def new_value(asset_key, field):
            asset = self.assets[asset_key]
            return new_snapshots[asset.id][field]

        self.assertEqual(new_value('full_history', 'main_force_net_5d'), Decimal('45'))
        self.assertEqual(new_value('full_history', 'margin_balance_change_5d'), Decimal('50'))
        self.assertEqual(new_value('suspension_gaps', 'main_force_net_5d'), Decimal('14'))
        self.assertEqual(new_value('suspension_gaps', 'margin_balance_change_5d'), Decimal('60'))
        self.assertIsNone(new_value('missing_moneyflow', 'main_force_net_5d'))
        self.assertEqual(new_value('missing_moneyflow', 'margin_balance_change_5d'), Decimal('50'))
        self.assertEqual(new_value('missing_margin', 'main_force_net_5d'), Decimal('20'))
        self.assertIsNone(new_value('missing_margin', 'margin_balance_change_5d'))
        self.assertEqual(new_value('short_margin_history', 'main_force_net_5d'), Decimal('12'))
        self.assertIsNone(new_value('short_margin_history', 'margin_balance_change_5d'))
        self.assertEqual(new_value('short_moneyflow_history', 'main_force_net_5d'), Decimal('9'))
        self.assertIsNone(new_value('short_moneyflow_history', 'margin_balance_change_5d'))
        self.assertEqual(new_value('null_fields', 'main_force_net_5d'), Decimal('7'))
        self.assertIsNone(new_value('null_fields', 'margin_balance_change_5d'))
        self.assertIsNone(new_value('no_raw_rows', 'main_force_net_5d'))
        self.assertIsNone(new_value('no_raw_rows', 'margin_balance_change_5d'))
        for asset_id in expected_ids:
            self.assertEqual(new_snapshots[asset_id]['date'], TARGET_DATE)
            self.assertEqual(
                new_snapshots[asset_id]['metadata'],
                {
                    'source': 'tushare_moneyflow_margin_detail',
                    'main_force_formula': 'rolling_sum_5d(buy_lg_amount + buy_elg_amount - sell_lg_amount - sell_elg_amount)',
                    'margin_formula': 'diff_5d(rzrqye)',
                },
            )

        # Idempotent re-run: same rows, same values.
        self.assertEqual(derive_capital_flow_for_date(TARGET_DATE), len(self.expected_assets))
        self.assertEqual(self.snapshot_map(), new_snapshots)
        self.assertEqual(CapitalFlowSnapshot.objects.count(), len(self.expected_assets))

        # OLD: per-asset command derivation on the same seeded raw tables.
        CapitalFlowSnapshot.objects.all().delete()
        command = Command(stdout=StringIO(), stderr=StringIO())
        command.request_sleep_seconds = 0.0
        command.retry_sleep_seconds = 0.0
        stub = self.build_per_asset_stub()
        for asset in sorted(self.expected_assets, key=lambda item: item.id):
            counts = command._backfill_asset(stub, asset, [TARGET_DATE])
            self.assertEqual(counts['capital_rows'], 1, asset.ts_code)

        old_snapshots = self.snapshot_map()
        self.assertEqual(set(old_snapshots), set(new_snapshots))
        for asset_id in sorted(expected_ids):
            key = by_key[asset_id]
            with self.subTest(asset=key):
                for field in ('date', 'main_force_net_5d', 'margin_balance_change_5d', 'metadata'):
                    self.assertEqual(
                        old_snapshots[asset_id][field],
                        new_snapshots[asset_id][field],
                        f'{field} differs for {key}',
                    )

    def test_no_ohlcv_bar_on_the_date_returns_zero(self):
        self.assertEqual(derive_capital_flow_for_date(date(2024, 4, 9)), 0)
        self.assertEqual(CapitalFlowSnapshot.objects.count(), 0)

    def test_refactored_command_delegates_row_builders_to_capital_flow_io(self):
        asset = self.assets['full_history']
        moneyflow_df = pd.DataFrame([{
            'date': pd.Timestamp(date(2024, 4, 1)),
            **{field: Decimal('1.0') for field in MONEYFLOW_FIELDS},
        }])
        margin_df = pd.DataFrame([{
            'date': pd.Timestamp(date(2024, 4, 1)),
            **{field: Decimal('1.0') for field in MARGIN_FIELDS},
        }])
        command = Command(stdout=StringIO(), stderr=StringIO())
        with patch(
            'apps.factors.capital_flow_io.upsert_moneyflow_rows',
            wraps=capital_flow_io.upsert_moneyflow_rows,
        ) as moneyflow_upsert, patch(
            'apps.factors.capital_flow_io.upsert_margin_rows',
            wraps=capital_flow_io.upsert_margin_rows,
        ) as margin_upsert, patch(
            'apps.factors.capital_flow_io.upsert_capital_flow_rows',
            wraps=capital_flow_io.upsert_capital_flow_rows,
        ) as capital_upsert:
            self.assertEqual(command._upsert_moneyflow_rows(asset, moneyflow_df), 1)
            self.assertEqual(command._upsert_margin_rows(asset, margin_df), 1)
            self.assertEqual(
                command._upsert_capital_flow_rows(asset, [date(2024, 4, 1)], moneyflow_df, margin_df),
                1,
            )
        self.assertEqual(moneyflow_upsert.call_count, 1)
        self.assertEqual(margin_upsert.call_count, 1)
        self.assertEqual(capital_upsert.call_count, 1)
