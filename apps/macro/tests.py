from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
import tempfile
from unittest.mock import patch

import pandas as pd
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.factors.models import FactorScore
from apps.markets.models import Market, Asset
from . import providers
from .models import MacroSnapshot, MarketContext
from .tasks import refresh_current_market_context, sync_macro_data_monthly, sync_market_context_for_snapshot


class Phase12MacroTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.market = Market.objects.create(code='P12', name='Phase 12 Market')
        self.asset1 = Asset.objects.create(
            market=self.market,
            symbol='601001',
            ts_code='601001.SH',
            name='Macro Asset 1',
        )
        self.asset2 = Asset.objects.create(
            market=self.market,
            symbol='601002',
            ts_code='601002.SH',
            name='Macro Asset 2',
        )

    def test_refresh_context_infers_recession(self):
        snap = MacroSnapshot.objects.create(
            date=timezone.now().date(),
            pmi_manufacturing=Decimal('48.2'),
            pmi_non_manufacturing=Decimal('49.0'),
            cn10y_yield=Decimal('2.10'),
            cn3y_yield=Decimal('2.35'),
            cpi_yoy=Decimal('1.1'),
        )
        refresh_current_market_context(snapshot_id=snap.id, event_tag='trade_war')
        current = MarketContext.objects.filter(context_key='current', is_active=True).first()
        self.assertIsNotNone(current)
        self.assertEqual(current.macro_phase, MarketContext.MacroPhase.RECESSION)
        self.assertEqual(current.event_tag, 'trade_war')

    def test_refresh_context_preserves_history_and_reuses_same_month(self):
        january = MacroSnapshot.objects.create(
            date=date(2024, 1, 1),
            pmi_manufacturing=Decimal('48.2'),
            pmi_non_manufacturing=Decimal('49.0'),
            cn10y_yield=Decimal('2.10'),
            cn3y_yield=Decimal('2.35'),
            cpi_yoy=Decimal('1.1'),
        )
        february = MacroSnapshot.objects.create(
            date=date(2024, 2, 1),
            pmi_manufacturing=Decimal('52.4'),
            pmi_non_manufacturing=Decimal('53.1'),
            cn10y_yield=Decimal('2.40'),
            cn3y_yield=Decimal('2.10'),
            cpi_yoy=Decimal('1.0'),
        )

        refresh_current_market_context(snapshot_id=january.id)
        refresh_current_market_context(snapshot_id=february.id)
        refresh_current_market_context(snapshot_id=february.id, event_tag='rate_cut_cycle')

        contexts = list(MarketContext.objects.filter(context_key='current').order_by('starts_at', 'updated_at'))
        self.assertEqual(len(contexts), 2)
        self.assertTrue(all(context.is_active for context in contexts))
        self.assertEqual(contexts[0].starts_at, date(2024, 1, 1))
        self.assertEqual(contexts[0].ends_at, date(2024, 1, 31))
        self.assertEqual(contexts[0].macro_phase, MarketContext.MacroPhase.RECESSION)
        self.assertEqual(contexts[1].starts_at, date(2024, 2, 1))
        self.assertIsNone(contexts[1].ends_at)
        self.assertEqual(contexts[1].macro_phase, MarketContext.MacroPhase.OVERHEAT)
        self.assertEqual(contexts[1].event_tag, 'rate_cut_cycle')

    def test_sync_market_context_prefers_active_duplicate_for_same_month(self):
        snapshot = MacroSnapshot.objects.create(
            date=date(2024, 4, 1),
            pmi_manufacturing=Decimal('48.2'),
            pmi_non_manufacturing=Decimal('49.0'),
            cn10y_yield=Decimal('2.10'),
            cn3y_yield=Decimal('2.35'),
            cpi_yoy=Decimal('1.1'),
        )
        active_context = MarketContext.objects.create(
            context_key='current',
            macro_phase=MarketContext.MacroPhase.RECOVERY,
            starts_at=snapshot.date,
            is_active=True,
        )
        inactive_duplicate = MarketContext.objects.create(
            context_key='current',
            macro_phase=MarketContext.MacroPhase.OVERHEAT,
            starts_at=snapshot.date,
            is_active=False,
        )

        context, created = sync_market_context_for_snapshot(snapshot)
        active_context.refresh_from_db()
        inactive_duplicate.refresh_from_db()

        self.assertFalse(created)
        self.assertEqual(context.id, active_context.id)
        self.assertTrue(active_context.is_active)
        self.assertFalse(inactive_duplicate.is_active)
        self.assertEqual(MarketContext.objects.filter(context_key='current', starts_at=snapshot.date, is_active=True).count(), 1)

    def test_market_context_current_endpoint(self):
        MarketContext.objects.create(
            context_key='current',
            macro_phase=MarketContext.MacroPhase.RECOVERY,
            event_tag='rate_cut_cycle',
            is_active=True,
            starts_at=timezone.now().date() - timedelta(days=1),
        )
        response = self.client.get('/api/v1/macro/contexts/current/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['macro_phase'], MarketContext.MacroPhase.RECOVERY)

    @patch('apps.macro.tasks.refresh_current_market_context.delay')
    def test_sync_macro_data_monthly_uses_payload_date_as_row_month(self, mock_refresh_delay):
        # The payload date names the data month (lag-0); the row must land on that month,
        # not on a month inferred from the wall clock, and metadata must state the same month.
        result = sync_macro_data_monthly(payload={
            'date': '2026-05-05',
            'fxcm_usdollar': Decimal('101.0'),
            'cny_usd': Decimal('0.1400'),
            'cn6m_yield': Decimal('2.10'),
            'cn1y_yield': Decimal('2.20'),
            'cn3y_yield': Decimal('2.30'),
            'cn5y_yield': Decimal('2.40'),
            'cn7y_yield': Decimal('2.50'),
            'cn10y_yield': Decimal('2.80'),
            'cn30y_yield': Decimal('3.40'),
            'pmi_manufacturing': Decimal('50.2'),
            'pmi_non_manufacturing': Decimal('51.0'),
            'cpi_yoy': Decimal('0.9'),
            'ppi_yoy': Decimal('-0.4'),
            'metadata': {'source': 'tushare'},
        })

        snapshot = MacroSnapshot.objects.get(date=date(2026, 5, 1))
        self.assertEqual(snapshot.metadata['month'], '202605')
        self.assertEqual(snapshot.cn6m_yield, Decimal('2.10'))
        self.assertEqual(snapshot.cn1y_yield, Decimal('2.20'))
        self.assertEqual(snapshot.cn3y_yield, Decimal('2.30'))
        self.assertEqual(snapshot.cn5y_yield, Decimal('2.40'))
        self.assertEqual(snapshot.cn7y_yield, Decimal('2.50'))
        self.assertEqual(snapshot.cn10y_yield, Decimal('2.80'))
        self.assertEqual(snapshot.cn3y_yield, Decimal('2.30'))
        self.assertEqual(snapshot.cn30y_yield, Decimal('3.40'))
        mock_refresh_delay.assert_called_once_with(snapshot.id)
        self.assertEqual(result, 'Macro snapshot synced for 2026-05-01')

    @override_settings(HISTORICAL_DATA_FLOOR='2004-12-01')
    def test_backfill_market_context_builds_history_from_macro_snapshots(self):
        MacroSnapshot.objects.create(
            date=date(2004, 12, 1),
            cpi_yoy=Decimal('1.1'),
        )
        MacroSnapshot.objects.create(
            date=date(2005, 1, 1),
            pmi_manufacturing=Decimal('54.7'),
            pmi_non_manufacturing=Decimal('54.0'),
            cn10y_yield=Decimal('2.40'),
            cn3y_yield=Decimal('2.10'),
            cpi_yoy=Decimal('1.0'),
        )
        MacroSnapshot.objects.create(
            date=date(2005, 2, 1),
            pmi_manufacturing=Decimal('49.0'),
            pmi_non_manufacturing=Decimal('50.0'),
            cpi_yoy=Decimal('3.1'),
        )
        MacroSnapshot.objects.create(
            date=date(2005, 3, 1),
            pmi_manufacturing=Decimal('48.0'),
            pmi_non_manufacturing=Decimal('49.0'),
            cn10y_yield=Decimal('2.10'),
            cn3y_yield=Decimal('2.30'),
            cpi_yoy=Decimal('1.5'),
        )
        MacroSnapshot.objects.create(
            date=date(2005, 4, 1),
            pmi_manufacturing=Decimal('50.5'),
            pmi_non_manufacturing=Decimal('50.2'),
            cpi_yoy=Decimal('1.2'),
        )

        output = StringIO()
        call_command(
            'backfill_market_context',
            start_date='2004-12-01',
            end_date='2005-04-30',
            stdout=output,
        )

        contexts = list(MarketContext.objects.filter(context_key='current').order_by('starts_at'))
        self.assertEqual([context.starts_at for context in contexts], [
            date(2005, 1, 1),
            date(2005, 2, 1),
            date(2005, 3, 1),
            date(2005, 4, 1),
        ])
        self.assertTrue(all(context.is_active for context in contexts))
        self.assertEqual([context.macro_phase for context in contexts], [
            MarketContext.MacroPhase.OVERHEAT,
            MarketContext.MacroPhase.STAGFLATION,
            MarketContext.MacroPhase.RECESSION,
            MarketContext.MacroPhase.RECOVERY,
        ])
        self.assertEqual(contexts[0].ends_at, date(2005, 1, 31))
        self.assertEqual(contexts[1].ends_at, date(2005, 2, 28))
        self.assertEqual(contexts[2].ends_at, date(2005, 3, 31))
        self.assertIsNone(contexts[3].ends_at)
        self.assertIn('MarketContext backfill completed: created=4, updated=0', output.getvalue())

    def test_event_impact_route_is_gone(self):
        # #9: macro_eventimpactstat had no production writer (its news feeder was
        # deleted with #52), so the model, endpoint, serializer, admin and tests were
        # removed together rather than left as an API that can only return nothing.
        from django.urls import NoReverseMatch, reverse

        with self.assertRaises(NoReverseMatch):
            reverse('event-impact-list')

    @patch('apps.factors.views.calculate_factor_scores_for_date.delay')
    def test_bottom_candidates_recalculate_accepts_macro_context(self, mock_delay):
        payload = {
            'macro_context': 'RECESSION',
            'event_tag': 'trade_war',
            'financial_weight': 0.4,
            'flow_weight': 0.3,
            'technical_weight': 0.3,
        }
        response = self.client.post('/api/v1/screener/bottom-candidates/recalculate/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data['macro_context'], 'RECESSION')
        self.assertEqual(response.data['event_tag'], 'trade_war')
        mock_delay.assert_called_once()

    def test_bottom_candidates_list_with_context_exposes_adjusted_score(self):
        d = timezone.now().date()
        FactorScore.objects.create(
            asset=self.asset1,
            date=d,
            mode=FactorScore.FactorMode.COMPOSITE,
            fundamental_score=Decimal('0.90'),
            capital_flow_score=Decimal('0.20'),
            technical_score=Decimal('0.50'),
            composite_score=Decimal('0.57'),
            bottom_probability_score=Decimal('0.57'),
        )
        FactorScore.objects.create(
            asset=self.asset2,
            date=d,
            mode=FactorScore.FactorMode.COMPOSITE,
            fundamental_score=Decimal('0.30'),
            capital_flow_score=Decimal('0.70'),
            technical_score=Decimal('0.50'),
            composite_score=Decimal('0.49'),
            bottom_probability_score=Decimal('0.49'),
        )

        response = self.client.get('/api/v1/screener/bottom-candidates/?macro_context=RECESSION&event_tag=trade_war')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('adjusted_bottom_probability_score', response.data['results'][0])
        self.assertIn('context_applied', response.data['results'][0])


class MacroProviderAndBackfillTests(TestCase):
    @patch('apps.macro.providers._sleep_if_needed')
    @patch('apps.macro.providers._safe_tushare_client')
    def test_fetch_macro_snapshot_from_tushare_reads_uppercase_pmi_month(self, mock_client, _mock_sleep):
        class StubClient:
            def cn_cpi(self, **kwargs):
                assert kwargs['m'] == '202604'
                return pd.DataFrame([
                    {'month': '202604', 'nt_yoy': 0.8},
                ])

            def cn_ppi(self, **kwargs):
                assert kwargs['m'] == '202604'
                return pd.DataFrame([
                    {'month': '202604', 'ppi_yoy': -1.1},
                ])

            def cn_pmi(self, **kwargs):
                assert kwargs['m'] == '202604'
                return pd.DataFrame([
                    # MONTH is the data month; CREATE_TIME is only the publication stamp.
                    # Reading CREATE_TIME instead of MONTH would land on 202605 and the
                    # value would then be dropped as a month mismatch.
                    {'MONTH': '202604', 'CREATE_TIME': '2026-05-15 13:31:13', 'PMI010000': 50.4, 'PMI020100': 50.1},
                ])

            def yc_cb(self, curve_term, **kwargs):
                return pd.DataFrame([
                    {'trade_date': '20260331', 'yield': 2.5 if curve_term == 10 else 2.1},
                ])

            def fx_daily(self, ts_code, **kwargs):
                return pd.DataFrame([])

        mock_client.return_value = StubClient()

        payload = providers.fetch_macro_snapshot_from_tushare(snapshot_date=timezone.datetime(2026, 4, 1).date())

        # The old expectation pinned date == 2026-03-01, i.e. the month TuShare last
        # published, which was exactly the lag being fixed. The row month is now the
        # requested month and the providers may not overwrite it.
        self.assertEqual(payload['date'], timezone.datetime(2026, 4, 1).date())
        self.assertEqual(payload['pmi_manufacturing'], Decimal('50.4'))
        self.assertEqual(payload['pmi_non_manufacturing'], Decimal('50.1'))
        self.assertEqual(payload['metadata']['field_months'], {
            'cpi_yoy': '202604',
            'ppi_yoy': '202604',
            'pmi_manufacturing': '202604',
            'pmi_non_manufacturing': '202604',
        })

    @patch('apps.macro.providers._sleep_if_needed')
    @patch('apps.macro.providers._safe_tushare_client')
    def test_fetch_macro_snapshot_from_tushare_reads_bid_ask_fx_quotes(self, mock_client, _mock_sleep):
        class StubClient:
            def cn_cpi(self, **kwargs):
                assert kwargs['m'] == '202604'
                return pd.DataFrame([
                    {'month': '202604', 'nt_yoy': 0.8},
                ])

            def cn_ppi(self, **kwargs):
                assert kwargs['m'] == '202604'
                return pd.DataFrame([
                    {'month': '202604', 'ppi_yoy': -1.1},
                ])

            def cn_pmi(self, **kwargs):
                assert kwargs['m'] == '202604'
                return pd.DataFrame([
                    {'month': '202604', 'PMI010000': 50.2, 'PMI020100': 51.0},
                ])

            def yc_cb(self, curve_term, **kwargs):
                return pd.DataFrame([
                    {'trade_date': '20260423', 'yield': 2.5 if curve_term == 10 else 2.1},
                ])

            def fx_daily(self, ts_code, **kwargs):
                if ts_code == 'USDOLLAR.FXCM':
                    return pd.DataFrame([])
                if ts_code == 'USDOLLAR':
                    return pd.DataFrame([
                        {'trade_date': '20260423', 'bid_close': 12642.0, 'ask_close': 12644.0},
                    ])
                if ts_code == 'USDCNH.FXCM':
                    return pd.DataFrame([
                        {'trade_date': '20260423', 'bid_close': 6.83638, 'ask_close': 6.83693},
                    ])
                raise AssertionError(f'unexpected ts_code: {ts_code}')

        mock_client.return_value = StubClient()

        payload = providers.fetch_macro_snapshot_from_tushare(snapshot_date=timezone.datetime(2026, 4, 1).date())

        self.assertEqual(payload['fxcm_usdollar'], Decimal('126.4300'))
        self.assertEqual(payload['cny_usd'], Decimal('0.1463'))
        self.assertEqual(payload['metadata']['field_sources']['fxcm_usdollar'], 'tushare')
        self.assertEqual(payload['metadata']['fx_quote_sources']['cny_usd'], 'USDCNH.FXCM')

    @patch('apps.macro.providers._sleep_if_needed')
    @patch('apps.macro.providers._safe_tushare_client')
    @patch('apps.macro.providers._akshare_module')
    def test_fetch_macro_snapshot_from_tushare_selects_treasury_curve_and_first_trade_date_in_month(
        self,
        mock_akshare,
        mock_client,
        _mock_sleep,
    ):
        class StubClient:
            def cn_cpi(self, **kwargs):
                assert kwargs['m'] == '202604'
                return pd.DataFrame([
                    {'month': '202604', 'nt_yoy': 0.8},
                ])

            def cn_ppi(self, **kwargs):
                assert kwargs['m'] == '202604'
                return pd.DataFrame([
                    {'month': '202604', 'ppi_yoy': -1.1},
                ])

            def cn_pmi(self, **kwargs):
                assert kwargs['m'] == '202604'
                return pd.DataFrame([
                    {'month': '202604', 'PMI010000': 50.2, 'PMI020100': 51.0},
                ])

            def fx_daily(self, ts_code, **kwargs):
                if ts_code == 'USDOLLAR.FXCM':
                    return pd.DataFrame([])
                if ts_code == 'USDOLLAR':
                    return pd.DataFrame([
                        {'trade_date': '20260423', 'bid_close': 12642.0, 'ask_close': 12644.0},
                    ])
                if ts_code == 'USDCNH.FXCM':
                    return pd.DataFrame([
                        {'trade_date': '20260423', 'bid_close': 6.83638, 'ask_close': 6.83693},
                    ])
                raise AssertionError(f'unexpected ts_code: {ts_code}')

        class StubAkshare:
            def __init__(self):
                self.bond_china_yield_calls = []

            def bond_china_yield(self, start_date, end_date):
                self.bond_china_yield_calls.append({'start_date': start_date, 'end_date': end_date})
                # chinabond publishes several curves per day. Only 中债国债收益率曲线 may reach
                # the payload, and the earliest trade date in the month must beat the later one
                # (build_monthly_yield_points takes each month's first day, #154).
                return pd.DataFrame([
                    {
                        '曲线名称': '中债商业银行普通债收益率曲线(AAA)', '日期': '2026-04-01',
                        '6月': 8.51, '1年': 8.62, '3年': 8.83, '5年': 9.04, '7年': 9.25,
                        '10年': 9.51, '30年': 9.99,
                    },
                    {
                        '曲线名称': '中债国债收益率曲线', '日期': '2026-04-01',
                        '6月': 1.25, '1年': 1.42, '3年': 2.1, '5年': 2.33, '7年': 2.44,
                        '10年': 2.5, '30年': 2.91,
                    },
                    {
                        '曲线名称': '中债国债收益率曲线', '日期': '2026-04-02',
                        '6月': 1.35, '1年': 1.52, '3年': 2.2, '5年': 2.43, '7年': 2.54,
                        '10年': 2.6, '30年': 3.01,
                    },
                ])

            def bond_zh_us_rate(self, start_date):
                # Agrees only on 2026-04-01, so the cross-check also fails if the lookup
                # date is not the earliest trade date of the month.
                return pd.DataFrame([
                    {
                        '日期': '2026-04-01', '中国国债收益率5年': 2.33,
                        '中国国债收益率10年': 2.5, '中国国债收益率30年': 2.91,
                    },
                    {
                        '日期': '2026-04-02', '中国国债收益率5年': 5.0,
                        '中国国债收益率10年': 5.0, '中国国债收益率30年': 5.0,
                    },
                ])

        stub_akshare = StubAkshare()
        mock_akshare.return_value = stub_akshare
        mock_client.return_value = StubClient()

        payload = providers.fetch_macro_snapshot_from_tushare(snapshot_date=timezone.datetime(2026, 4, 1).date())

        self.assertEqual(payload['cn6m_yield'], Decimal('1.25'))
        self.assertEqual(payload['cn1y_yield'], Decimal('1.42'))
        self.assertEqual(payload['cn3y_yield'], Decimal('2.1'))
        self.assertEqual(payload['cn5y_yield'], Decimal('2.33'))
        self.assertEqual(payload['cn7y_yield'], Decimal('2.44'))
        self.assertEqual(payload['cn10y_yield'], Decimal('2.5'))
        self.assertEqual(payload['cn30y_yield'], Decimal('2.91'))
        self.assertNotIn('cn2y_yield', payload)
        self.assertEqual(
            stub_akshare.bond_china_yield_calls,
            [{'start_date': '20260401', 'end_date': '20260401'}],
        )
        sources = payload['metadata']['yield_sources']
        self.assertEqual(sources['cn10y_yield']['source'], 'chinabond_akshare')
        self.assertEqual(sources['cn10y_yield']['curve'], '中债国债收益率曲线')
        self.assertEqual(sources['cn10y_yield']['curve_column'], '10年')
        self.assertEqual(sources['cn10y_yield']['trade_date'], '20260401')
        self.assertEqual(sources['cn3y_yield']['curve_column'], '3年')
        self.assertEqual(sources['cn3y_yield']['trade_date'], '20260401')
        self.assertNotIn('curve_type', sources['cn10y_yield'])
        self.assertIs(payload['metadata']['yield_cross_check']['ok'], True)

    @patch('apps.macro.providers._sleep_if_needed')
    @patch('apps.macro.providers._safe_tushare_client')
    def test_fetch_macro_snapshot_from_tushare_uses_legacy_fxcm_usdollar_code_for_older_history(self, mock_client, _mock_sleep):
        class StubClient:
            def cn_cpi(self, **kwargs):
                assert kwargs['m'] == '201101'
                return pd.DataFrame([
                    {'month': '201101', 'nt_yoy': 5.1},
                ])

            def cn_ppi(self, **kwargs):
                assert kwargs['m'] == '201101'
                return pd.DataFrame([
                    {'month': '201101', 'ppi_yoy': 6.8},
                ])

            def cn_pmi(self, **kwargs):
                assert kwargs['m'] == '201101'
                return pd.DataFrame([
                    {'month': '201101', 'PMI010000': 52.1, 'PMI020100': None},
                ])

            def yc_cb(self, curve_term, **kwargs):
                return pd.DataFrame([
                    {'trade_date': '20110131', 'yield': 4.1 if curve_term == 10 else 3.0},
                ])

            def fx_daily(self, ts_code, **kwargs):
                if ts_code == 'USDOLLAR.FXCM':
                    return pd.DataFrame([
                        {'trade_date': '20110103', 'bid_close': 8010.0, 'ask_close': 8012.0},
                    ])
                if ts_code == 'USDOLLAR':
                    return pd.DataFrame([])
                if ts_code == 'USDCNH.FXCM':
                    return pd.DataFrame([])
                raise AssertionError(f'unexpected ts_code: {ts_code}')

        mock_client.return_value = StubClient()

        payload = providers.fetch_macro_snapshot_from_tushare(snapshot_date=timezone.datetime(2011, 1, 1).date())

        self.assertEqual(payload['fxcm_usdollar'], Decimal('80.1100'))
        self.assertEqual(payload['metadata']['fx_quote_sources']['fxcm_usdollar'], 'USDOLLAR.FXCM')

    @patch('apps.macro.providers.fetch_macro_snapshot_from_akshare')
    @patch('apps.macro.providers.fetch_macro_snapshot_from_tushare')
    def test_fetch_macro_snapshot_with_fallback_backfills_missing_fx_fields(self, mock_tushare, mock_akshare):
        mock_tushare.return_value = {
            'date': timezone.localdate().replace(day=1),
            'fxcm_usdollar': None,
            'cny_usd': None,
            'cn10y_yield': Decimal('2.30'),
            'pmi_manufacturing': Decimal('50.2'),
            'pmi_non_manufacturing': Decimal('51.3'),
            'cpi_yoy': Decimal('0.8'),
            'ppi_yoy': Decimal('-1.1'),
            'metadata': {'source': 'tushare', 'source_used': 'tushare'},
        }
        mock_akshare.return_value = {
            'date': timezone.localdate().replace(day=1),
            'fxcm_usdollar': Decimal('104.2'),
            'cny_usd': Decimal('0.1389'),
            'cn10y_yield': None,
            'pmi_manufacturing': None,
            'pmi_non_manufacturing': None,
            'cpi_yoy': None,
            'ppi_yoy': None,
            'metadata': {'source': 'akshare', 'source_used': 'akshare'},
        }

        payload = providers.fetch_macro_snapshot_with_fallback()

        self.assertEqual(payload['fxcm_usdollar'], Decimal('104.2'))
        self.assertEqual(payload['cny_usd'], Decimal('0.1389'))
        self.assertEqual(payload['cn10y_yield'], Decimal('2.30'))
        self.assertEqual(payload['metadata']['source_used'], 'tushare+akshare')
        self.assertEqual(payload['metadata']['fallback_fields'], ['fxcm_usdollar', 'cny_usd'])
        self.assertEqual(payload['metadata']['field_sources']['cn10y_yield'], 'tushare')
        self.assertEqual(payload['metadata']['field_sources']['cny_usd'], 'akshare')

    @patch('apps.macro.management.commands.backfill_macro_snapshots.fetch_chinabond_yield_frame')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.refresh_current_market_context')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.ts.pro_api')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.fetch_macro_snapshot_from_akshare')
    @patch('apps.macro.management.commands.backfill_macro_snapshots._sleep_if_needed')
    @patch('apps.macro.management.commands.backfill_macro_snapshots._yield_sleep_if_needed')
    @patch('apps.macro.providers.sleep')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.settings.TUSHARE_TOKEN', 'test-token')
    def test_backfill_macro_snapshots_reads_uppercase_pmi_month(self, mock_provider_sleep, mock_yield_sleep, mock_command_sleep, mock_fallback, mock_pro_api, mock_refresh, mock_chinabond):
        # The yield band now reaches a real provider; without this the test would need network.
        mock_chinabond.return_value = pd.DataFrame([])
        class StubPro:
            # The backfill command stays range-based (limit=5000, months filtered by the
            # command); it must not be switched to the live sync's m=<target month> call.
            def cn_cpi(self, **kwargs):
                assert kwargs.get('m') is None and kwargs['limit'] == 5000
                return pd.DataFrame([])

            def cn_ppi(self, **kwargs):
                assert kwargs.get('m') is None and kwargs['limit'] == 5000
                return pd.DataFrame([])

            def cn_pmi(self, **kwargs):
                assert kwargs.get('m') is None and kwargs['limit'] == 5000
                return pd.DataFrame([
                    {'MONTH': '202603', 'CREATE_TIME': '2026-04-15 13:31:13', 'PMI010000': 50.4, 'PMI020100': 50.1},
                    {'MONTH': '202602', 'CREATE_TIME': '2026-04-15 13:31:13', 'PMI010000': 49.0, 'PMI020100': 49.5},
                ])

            def yc_cb(self, curve_term, **kwargs):
                return pd.DataFrame([])

            def fx_daily(self, ts_code, **kwargs):
                return pd.DataFrame([])

        mock_pro_api.return_value = StubPro()
        mock_fallback.return_value = {
            'date': timezone.localdate().replace(day=1),
            'fxcm_usdollar': None,
            'cny_usd': None,
            'cn10y_yield': None,
            'pmi_manufacturing': None,
            'pmi_non_manufacturing': None,
            'cpi_yoy': None,
            'ppi_yoy': None,
            'metadata': {'source': 'akshare', 'source_used': 'akshare'},
        }

        call_command(
            'backfill_macro_snapshots',
            start_date='2026-02-01',
            end_date='2026-03-31',
        )

        feb_snapshot = MacroSnapshot.objects.get(date='2026-02-01')
        mar_snapshot = MacroSnapshot.objects.get(date='2026-03-01')
        self.assertEqual(feb_snapshot.pmi_manufacturing, Decimal('49.0'))
        self.assertEqual(feb_snapshot.pmi_non_manufacturing, Decimal('49.5'))
        self.assertEqual(mar_snapshot.pmi_manufacturing, Decimal('50.4'))
        self.assertEqual(mar_snapshot.pmi_non_manufacturing, Decimal('50.1'))
        mock_refresh.assert_called_once()

    @patch('apps.macro.management.commands.backfill_macro_snapshots.refresh_current_market_context')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.ts.pro_api')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.fetch_macro_snapshot_from_akshare')
    @patch('apps.macro.management.commands.backfill_macro_snapshots._sleep_if_needed')
    @patch('apps.macro.management.commands.backfill_macro_snapshots._yield_sleep_if_needed')
    @patch('apps.macro.providers.sleep')
    @patch('apps.macro.providers._akshare_module')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.settings.TUSHARE_TOKEN', 'test-token')
    def test_backfill_macro_snapshots_persists_yields_and_fills_missing_fx_per_field(
        self,
        mock_akshare,
        mock_provider_sleep,
        mock_yield_sleep,
        mock_command_sleep,
        mock_fallback,
        mock_pro_api,
        mock_refresh,
    ):
        class StubPro:
            # Same contract as above: the backfill path uses limit=5000, never m=.
            def cn_cpi(self, **kwargs):
                assert kwargs.get('m') is None and kwargs['limit'] == 5000
                return pd.DataFrame([
                    {'month': '202401', 'nt_yoy': 0.8},
                ])

            def cn_ppi(self, **kwargs):
                assert kwargs.get('m') is None and kwargs['limit'] == 5000
                return pd.DataFrame([
                    {'month': '202401', 'ppi_yoy': -1.1},
                ])

            def cn_pmi(self, **kwargs):
                assert kwargs.get('m') is None and kwargs['limit'] == 5000
                return pd.DataFrame([
                    {'month': '202401', 'PMI010000': 50.2, 'PMI020100': 50.7},
                ])

            def fx_daily(self, ts_code, **kwargs):
                if ts_code == 'USDOLLAR.FXCM':
                    return pd.DataFrame([])
                if ts_code == 'USDOLLAR':
                    return pd.DataFrame([
                        {'trade_date': '20240131', 'bid_close': 10423.0, 'ask_close': 10425.0},
                    ])
                if ts_code == 'USDCNH.FXCM':
                    return pd.DataFrame([])
                raise AssertionError(f'unexpected ts_code: {ts_code}')

        class StubAkshare:
            def bond_china_yield(self, start_date, end_date):
                return pd.DataFrame([
                    {
                        '曲线名称': '中债国债收益率曲线', '日期': '2024-01-31',
                        '6月': 1.8, '1年': 1.9, '3年': 2.1, '5年': 2.2, '7年': 2.3,
                        '10年': 2.5, '30年': 2.85,
                    },
                ])

        mock_akshare.return_value = StubAkshare()
        mock_pro_api.return_value = StubPro()
        mock_fallback.return_value = {
            'date': timezone.localdate().replace(day=1),
            'fxcm_usdollar': Decimal('104.2'),
            'cny_usd': Decimal('0.1389'),
            'cn10y_yield': None,
            'cn6m_yield': None,
            'cn1y_yield': None,
            'cn3y_yield': None,
            'cn5y_yield': None,
            'cn7y_yield': None,
            'cn30y_yield': None,
            'pmi_manufacturing': None,
            'pmi_non_manufacturing': None,
            'cpi_yoy': None,
            'ppi_yoy': None,
            'metadata': {'source': 'akshare', 'source_used': 'akshare'},
        }

        output = StringIO()
        call_command(
            'backfill_macro_snapshots',
            start_date='2024-01-01',
            end_date='2024-01-31',
            stdout=output,
        )

        snapshot = MacroSnapshot.objects.get(date='2024-01-01')
        self.assertEqual(snapshot.cn10y_yield, Decimal('2.5'))
        self.assertEqual(snapshot.cn3y_yield, Decimal('2.1'))
        # fxcm_usdollar is filled by the second TuShare code while the empty USDCNH.FXCM
        # answer for cny_usd must not leak into it. The AkShare fallback cannot prove a
        # month for its cny_usd, so the column stays NULL -- refusing that shape is the
        # point of #276, and accepting it here would re-create the 2026-05 incident.
        self.assertEqual(snapshot.fxcm_usdollar, Decimal('104.2400'))
        self.assertIsNone(snapshot.cny_usd)
        self.assertEqual(snapshot.metadata['yield_sources']['cn10y_yield']['source'], 'chinabond_akshare')
        self.assertEqual(snapshot.metadata['yield_sources']['cn10y_yield']['trade_date'], '20240131')
        self.assertNotIn('fallback_fields', snapshot.metadata)
        mock_refresh.assert_called_once()

    @patch('apps.macro.management.commands.backfill_macro_snapshots.refresh_current_market_context')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.ts.pro_api')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.fetch_macro_snapshot_from_akshare')
    @patch('apps.macro.management.commands.backfill_macro_snapshots._sleep_if_needed')
    @patch('apps.macro.management.commands.backfill_macro_snapshots._yield_sleep_if_needed')
    @patch('apps.macro.providers.sleep')
    @patch('apps.macro.providers._akshare_module')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.settings.TUSHARE_TOKEN', 'test-token')
    def test_backfill_macro_snapshots_resume_yields_skips_completed_months(
        self,
        mock_akshare,
        mock_provider_sleep,
        mock_yield_sleep,
        mock_command_sleep,
        mock_fallback,
        mock_pro_api,
        mock_refresh,
    ):
        class StubPro:
            def cn_cpi(self, **kwargs):
                return pd.DataFrame([
                    {'month': '202401', 'nt_yoy': 0.8},
                    {'month': '202402', 'nt_yoy': 0.9},
                ])

            def cn_ppi(self, **kwargs):
                return pd.DataFrame([
                    {'month': '202401', 'ppi_yoy': -1.1},
                    {'month': '202402', 'ppi_yoy': -0.8},
                ])

            def cn_pmi(self, **kwargs):
                return pd.DataFrame([
                    {'month': '202401', 'PMI010000': 50.2, 'PMI020100': 50.7},
                    {'month': '202402', 'PMI010000': 50.5, 'PMI020100': 51.2},
                ])

            def fx_daily(self, ts_code, **kwargs):
                if ts_code == 'USDOLLAR.FXCM':
                    return pd.DataFrame([])
                if ts_code == 'USDOLLAR':
                    return pd.DataFrame([
                        {'trade_date': '20240229', 'bid_close': 10423.0, 'ask_close': 10425.0},
                    ])
                if ts_code == 'USDCNH.FXCM':
                    return pd.DataFrame([
                        {'trade_date': '20240229', 'bid_close': 7.2, 'ask_close': 7.2},
                    ])
                raise AssertionError(f'unexpected ts_code: {ts_code}')

        class StubAkshare:
            def __init__(self):
                self.bond_china_yield_calls = []

            def bond_china_yield(self, start_date, end_date):
                self.bond_china_yield_calls.append({'start_date': start_date, 'end_date': end_date})
                # January is complete already: its fetched rows must be filtered out by the
                # resume start, so these obviously different January values must never be
                # written over the stored ones.
                return pd.DataFrame([
                    {
                        '曲线名称': '中债国债收益率曲线', '日期': '2024-01-31',
                        '6月': 3.05, '1年': 3.15, '3年': 3.25, '5年': 3.35, '7年': 3.45,
                        '10年': 3.55, '30年': 3.95,
                    },
                    {
                        '曲线名称': '中债国债收益率曲线', '日期': '2024-02-29',
                        '6月': 1.8, '1年': 1.9, '3年': 2.1, '5年': 2.2, '7年': 2.3,
                        '10年': 2.5, '30年': 2.85,
                    },
                ])

        MacroSnapshot.objects.create(
            date='2024-01-01',
            cn6m_yield=Decimal('1.8'),
            cn1y_yield=Decimal('1.9'),
            cn3y_yield=Decimal('2.1'),
            cn5y_yield=Decimal('2.2'),
            cn7y_yield=Decimal('2.3'),
            cn10y_yield=Decimal('2.4'),
            cn30y_yield=Decimal('2.8'),
            metadata={'yield_sources': {'cn10y_yield': {'curve_type': '0'}}},
        )

        stub_akshare = StubAkshare()
        mock_akshare.return_value = stub_akshare
        mock_pro_api.return_value = StubPro()
        mock_fallback.return_value = {
            'date': timezone.localdate().replace(day=1),
            'fxcm_usdollar': None,
            'cny_usd': None,
            'cn10y_yield': None,
            'cn6m_yield': None,
            'cn1y_yield': None,
            'cn3y_yield': None,
            'cn5y_yield': None,
            'cn7y_yield': None,
            'cn30y_yield': None,
            'pmi_manufacturing': None,
            'pmi_non_manufacturing': None,
            'cpi_yoy': None,
            'ppi_yoy': None,
            'metadata': {'source': 'akshare', 'source_used': 'akshare'},
        }

        call_command(
            'backfill_macro_snapshots',
            start_date='2024-01-01',
            end_date='2024-02-29',
            resume_yields=True,
        )

        january_snapshot = MacroSnapshot.objects.get(date='2024-01-01')
        feb_snapshot = MacroSnapshot.objects.get(date='2024-02-01')
        self.assertEqual(feb_snapshot.cn10y_yield, Decimal('2.5'))
        self.assertEqual(feb_snapshot.cn3y_yield, Decimal('2.1'))
        self.assertEqual(january_snapshot.cn6m_yield, Decimal('1.8'))
        self.assertEqual(january_snapshot.cn10y_yield, Decimal('2.4'))
        self.assertEqual(january_snapshot.metadata['yield_sources'], {'cn10y_yield': {'curve_type': '0'}})
        self.assertEqual(
            stub_akshare.bond_china_yield_calls,
            [{'start_date': '20240101', 'end_date': '20240229'}],
        )
        mock_refresh.assert_called_once()

    @patch('apps.macro.management.commands.backfill_macro_snapshots.refresh_current_market_context')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.ts.pro_api')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.fetch_macro_snapshot_from_akshare')
    @patch('apps.macro.management.commands.backfill_macro_snapshots._sleep_if_needed')
    @patch('apps.macro.management.commands.backfill_macro_snapshots._yield_sleep_if_needed')
    @patch('apps.macro.providers.sleep')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.settings.TUSHARE_TOKEN', 'test-token')
    def test_backfill_macro_snapshots_uses_yahoo_cny_usd_before_tushare_start(
        self,
        mock_provider_sleep,
        mock_yield_sleep,
        mock_command_sleep,
        mock_fallback,
        mock_pro_api,
        mock_refresh,
    ):
        class StubPro:
            def cn_cpi(self, **kwargs):
                return pd.DataFrame([])

            def cn_ppi(self, **kwargs):
                return pd.DataFrame([])

            def cn_pmi(self, **kwargs):
                return pd.DataFrame([])

            def yc_cb(self, curve_term, **kwargs):
                return pd.DataFrame([])

            def fx_daily(self, ts_code, **kwargs):
                if ts_code == 'USDOLLAR.FXCM':
                    return pd.DataFrame([])
                if ts_code == 'USDOLLAR':
                    return pd.DataFrame([])
                if ts_code == 'USDCNH.FXCM':
                    return pd.DataFrame([
                        {'trade_date': '20120229', 'bid_close': 6.0000, 'ask_close': 6.0000},
                        {'trade_date': '20120301', 'bid_close': 6.2500, 'ask_close': 6.2500},
                    ])
                raise AssertionError(f'unexpected ts_code: {ts_code}')

        mock_pro_api.return_value = StubPro()
        mock_fallback.return_value = {
            'date': timezone.localdate().replace(day=1),
            'fxcm_usdollar': None,
            'cny_usd': None,
            'cn6m_yield': None,
            'cn1y_yield': None,
            'cn3y_yield': None,
            'cn5y_yield': None,
            'cn7y_yield': None,
            'cn10y_yield': None,
            'cn30y_yield': None,
            'pmi_manufacturing': None,
            'pmi_non_manufacturing': None,
            'cpi_yoy': None,
            'ppi_yoy': None,
            'metadata': {'source': 'akshare', 'source_used': 'akshare'},
        }

        with tempfile.NamedTemporaryFile('w', suffix='.csv', delete=False) as handle:
            handle.write(
                'month,open, high,low ,close\n'
                '2012-1,0.1585,0.1591,0.1592,0.1584\n'
                '2012-2,0.1584,0.1591,0.1583,0.1588\n'
            )
            cnyusd_csv_path = handle.name

        # The yield CSV is also loaded for dates before CSV_YIELD_MONTH_END (2016-06-01).
        # Build a minimal fixture in a temp directory so the test does not depend on
        # the gitignored source_data/CGBYieldCurve_2010to2016.csv.
        with tempfile.NamedTemporaryFile('w', suffix='.csv', delete=False) as handle:
            handle.write(
                'Date,6M,1Y,3Y,5Y,7Y,10Y,30Y\n'
                '2012/01/31,2.5,2.6,2.8,3.0,3.2,3.5,4.0\n'
                '2012/02/29,2.5,2.6,2.8,3.0,3.2,3.5,4.0\n'
                '2012/03/31,2.5,2.6,2.8,3.0,3.2,3.5,4.0\n'
            )
            yield_csv_path = handle.name

        with override_settings(MACRO_CNYUSD_CSV_PATH=cnyusd_csv_path, MACRO_YIELD_CSV_PATH=yield_csv_path):
            call_command(
                'backfill_macro_snapshots',
                start_date='2012-01-01',
                end_date='2012-03-31',
            )

        january_snapshot = MacroSnapshot.objects.get(date='2012-01-01')
        february_snapshot = MacroSnapshot.objects.get(date='2012-02-01')
        march_snapshot = MacroSnapshot.objects.get(date='2012-03-01')

        self.assertEqual(january_snapshot.cny_usd, Decimal('0.1585'))
        self.assertEqual(february_snapshot.cny_usd, Decimal('0.1584'))
        self.assertEqual(march_snapshot.cny_usd, Decimal('0.1600'))
        self.assertEqual(february_snapshot.metadata['field_sources']['cny_usd'], 'yahoo_cnyusd_monthly_csv')
        self.assertEqual(february_snapshot.metadata['fx_sources']['cny_usd']['quote_field'], 'open')
        self.assertEqual(march_snapshot.metadata['field_sources']['cny_usd'], 'tushare_fx_daily')
        self.assertEqual(march_snapshot.metadata['fx_sources']['cny_usd']['trade_date'], '20120301')
        mock_refresh.assert_called_once()

    @patch('apps.macro.management.commands.backfill_macro_snapshots.refresh_current_market_context')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.ts.pro_api')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.fetch_macro_snapshot_from_akshare')
    @patch('apps.macro.management.commands.backfill_macro_snapshots._sleep_if_needed')
    @patch('apps.macro.management.commands.backfill_macro_snapshots._yield_sleep_if_needed')
    @patch('apps.macro.providers.sleep')
    @patch('apps.macro.providers._akshare_module')
    @patch('apps.macro.management.commands.backfill_macro_snapshots.settings.TUSHARE_TOKEN', 'test-token')
    def test_backfill_macro_snapshots_uses_csv_before_tushare_yield_start(
        self,
        mock_akshare,
        mock_provider_sleep,
        mock_yield_sleep,
        mock_command_sleep,
        mock_fallback,
        mock_pro_api,
        mock_refresh,
    ):
        class StubPro:
            def cn_cpi(self, **kwargs):
                return pd.DataFrame([])

            def cn_ppi(self, **kwargs):
                return pd.DataFrame([])

            def cn_pmi(self, **kwargs):
                return pd.DataFrame([])

            def fx_daily(self, ts_code, **kwargs):
                return pd.DataFrame([])

        class StubAkshare:
            def __init__(self):
                self.bond_china_yield_calls = []

            def bond_china_yield(self, start_date, end_date):
                self.bond_china_yield_calls.append({'start_date': start_date, 'end_date': end_date})
                # July is the first month past the CSV band. The 07-01 row must beat the later
                # 07-29 row, so every expected value below differs from its 07-29 twin.
                return pd.DataFrame([
                    {
                        '曲线名称': '中债国债收益率曲线', '日期': '2016-07-01',
                        '6月': 2.2692, '1年': 2.3611, '3年': 2.5293, '5年': 2.6556, '7年': 2.8102,
                        '10年': 2.8038, '30年': 3.5248,
                    },
                    {
                        '曲线名称': '中债国债收益率曲线', '日期': '2016-07-29',
                        '6月': 2.1951, '1年': 2.2394, '3年': 2.4802, '5年': 2.5827, '7年': 2.7752,
                        '10年': 2.7768, '30年': 3.3486,
                    },
                ])

        stub_akshare = StubAkshare()
        mock_akshare.return_value = stub_akshare
        mock_pro_api.return_value = StubPro()
        mock_fallback.return_value = {
            'date': timezone.localdate().replace(day=1),
            'fxcm_usdollar': None,
            'cny_usd': None,
            'cn6m_yield': None,
            'cn1y_yield': None,
            'cn3y_yield': None,
            'cn5y_yield': None,
            'cn7y_yield': None,
            'cn10y_yield': None,
            'cn30y_yield': None,
            'pmi_manufacturing': None,
            'pmi_non_manufacturing': None,
            'cpi_yoy': None,
            'ppi_yoy': None,
            'metadata': {'source': 'akshare', 'source_used': 'akshare'},
        }

        with tempfile.NamedTemporaryFile('w', suffix='.csv', delete=False) as handle:
            handle.write(
                'Yield Curve Name,Date,3M,6M,1Y,3Y,5Y,7Y,10Y,30Y\n'
                'ChinaBond Government Bond Yield Curve,2016/6/30,2.1978,2.2718,2.3901,2.5484,2.6865,2.85,2.8411,3.5348\n'
                'ChinaBond Government Bond Yield Curve,2016/6/1,2.2,2.25,2.35,2.45,2.55,2.65,2.75,3.55\n'
            )
            csv_path = handle.name

        with override_settings(MACRO_YIELD_CSV_PATH=csv_path):
            call_command(
                'backfill_macro_snapshots',
                start_date='2016-06-01',
                end_date='2016-07-31',
            )

        june_snapshot = MacroSnapshot.objects.get(date='2016-06-01')
        july_snapshot = MacroSnapshot.objects.get(date='2016-07-01')

        self.assertEqual(june_snapshot.cn10y_yield, Decimal('2.75'))
        self.assertEqual(june_snapshot.cn3y_yield, Decimal('2.45'))
        self.assertEqual(june_snapshot.cn6m_yield, Decimal('2.25'))
        self.assertEqual(june_snapshot.metadata['yield_sources']['cn10y_yield']['source'], 'chinabond_gov_yield_csv')
        self.assertEqual(june_snapshot.metadata['yield_sources']['cn10y_yield']['trade_date'], '20160601')

        self.assertEqual(july_snapshot.cn10y_yield, Decimal('2.8038'))
        self.assertEqual(july_snapshot.cn3y_yield, Decimal('2.5293'))
        self.assertEqual(july_snapshot.cn6m_yield, Decimal('2.2692'))
        self.assertEqual(july_snapshot.metadata['yield_sources']['cn10y_yield']['source'], 'chinabond_akshare')
        self.assertEqual(july_snapshot.metadata['yield_sources']['cn10y_yield']['trade_date'], '20160701')
        # The chinabond band starts where the CSV band ends: July only, never June as well.
        self.assertEqual(
            stub_akshare.bond_china_yield_calls,
            [{'start_date': '20160701', 'end_date': '20160731'}],
        )
        mock_refresh.assert_called_once()
