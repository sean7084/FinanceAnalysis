"""Tests for the backfill HTTP surface: history, survey, trigger guardrails.

The survey tests seed every series healthy, because "NO_GAP" is only meaningful
when no detector has a reason to complain: a fixture with an unrelated hole would
make a green verdict prove nothing. ``AS_OF`` is a fixed past session, so nothing
here drifts with the day the suite runs.
"""

from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.catchup import registry, service
from apps.catchup.detectors import calendar_scan_start
from apps.catchup.models import CatchUpRun
from apps.catchup.tests_detectors import DAILY_DISPATCHER, seed_periodic_task, watermark_at
from apps.catchup.views import CatchUpRunViewSet
from apps.etf_rotation.models import ETFDaily, ETFUniverse
from apps.factors.models import CapitalFlowSnapshot, FundamentalFactorSnapshot
from apps.markets.models import (
    Asset,
    BenchmarkIndexDaily,
    ExchangeTradingCalendar,
    Market,
    OHLCV,
)
from apps.markets.tasks import DEFAULT_INDEX_CODES
from apps.prediction.models import PredictionResult
from apps.prediction.models_lightgbm import LightGBMPrediction

AS_OF = date(2026, 10, 30)
OPEN_DAYS = [date(2026, 10, 26), date(2026, 10, 27), date(2026, 10, 28),
             date(2026, 10, 29), date(2026, 10, 30)]
CLOSED_DAY = date(2026, 10, 17)   # a Saturday inside the calendar scan window
JOBS_URL = '/api/v1/catchup/runs/'
GAPS_URL = '/api/v1/catchup/runs/gaps/'
TRIGGER_URL = '/api/v1/catchup/runs/trigger/'
SERIES_URL = '/api/v1/catchup/series/'

SURVEY_KEYS = {'series', 'priority', 'layer', 'depends_on', 'outcome', 'gap_start',
               'gap_end', 'units_remaining', 'estimated_calls', 'detail'}
SERIES_KEYS = {'name', 'priority', 'layer', 'depends_on', 'cost_shape',
               'calls_per_unit', 'detector_class', 'beat_task_name',
               'max_calls_per_run'}


@override_settings(CATCHUP_LOOKBACK_TRADING_DAYS=10)
class BackfillApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self._seed_calendar()
        self.market = Market.objects.create(code='CN', name='China')
        self.assets = [
            Asset.objects.create(market=self.market, symbol=f'60000{index}',
                                 ts_code=f'60000{index}.SH', name=f'A{index}',
                                 list_date=date(2015, 1, 1))
            for index in range(4)
        ]

    def tearDown(self):
        cache.clear()

    def _seed_calendar(self):
        """Every calendar day the pre-open_dates scan reads, open or not.

        Backfilling writes a row for closed days too, so a sparse fixture would
        start every test from a phantom calendar gap.
        """
        rows = []
        day = calendar_scan_start(AS_OF)
        while day <= AS_OF:
            rows.append(ExchangeTradingCalendar(
                exchange_code='SSE', trade_date=day, is_open=day in OPEN_DAYS))
            day += timedelta(days=1)
        ExchangeTradingCalendar.objects.bulk_create(rows)

    def seed_healthy(self):
        """Fill every series a survey reads, so each detector can report NO_GAP.

        The prediction detector reaches the universe through the real entry
        point, and this database has no point-in-time membership for the fixture
        dates, so the universe is patched the same way ``tests_reconciliation``
        does it. Everything else is real rows, because a hole in any one of them
        would make a green survey verdict meaningless.
        """
        patcher = patch(
            'apps.prediction.reconciliation.effective_universe_tradeable_assets',
            return_value=self.assets,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        seed_periodic_task(DAILY_DISPATCHER, watermark_at(AS_OF, 0))

        OHLCV.objects.bulk_create([
            OHLCV(asset=asset, date=day, open=1, high=1, low=1, close=1,
                  adj_close=1, volume=1, amount=1)
            for asset in self.assets for day in OPEN_DAYS
        ])
        CapitalFlowSnapshot.objects.bulk_create([
            CapitalFlowSnapshot(asset=asset, date=day)
            for asset in self.assets for day in OPEN_DAYS
        ])
        FundamentalFactorSnapshot.objects.bulk_create([
            FundamentalFactorSnapshot(asset=asset, date=day)
            for asset in self.assets for day in OPEN_DAYS
        ])
        BenchmarkIndexDaily.objects.bulk_create([
            BenchmarkIndexDaily(index_code=code, index_name=code, trade_date=day,
                                close=Decimal('1'))
            for code in DEFAULT_INDEX_CODES for day in OPEN_DAYS
        ])
        etf = ETFUniverse.objects.create(ts_code='510500.SH', symbol='510500',
                                         name='CSI 500 ETF')
        ETFDaily.objects.bulk_create([
            ETFDaily(etf=etf, date=day, open=1, high=1, low=1, close=1,
                     adj_close=1, volume=100, amount=1000)
            for day in OPEN_DAYS
        ])
        PredictionResult.objects.bulk_create([
            PredictionResult(asset=asset, date=day, horizon_days=3,
                             up_probability=Decimal('0.5'),
                             flat_probability=Decimal('0.25'),
                             down_probability=Decimal('0.25'),
                             confidence=Decimal('0.5'), predicted_label='UP')
            for asset in self.assets for day in OPEN_DAYS
        ])
        LightGBMPrediction.objects.bulk_create([
            LightGBMPrediction(asset=asset, date=day, horizon_days=3,
                               up_probability=Decimal('0.5'),
                               flat_probability=Decimal('0.25'),
                               down_probability=Decimal('0.25'),
                               confidence=Decimal('0.5'), predicted_label='UP')
            for asset in self.assets for day in OPEN_DAYS
        ])

    def survey(self, *, closed=True):
        """The gaps endpoint as the page calls it, pinned to the fixture date."""
        closed_patch = patch('apps.catchup.service.session_has_closed',
                             return_value=closed)
        with patch('apps.catchup.views.session_today', return_value=AS_OF), closed_patch:
            return self.client.get(GAPS_URL)

    def entries_by_series(self, response):
        return {entry['series']: entry for entry in response.json()['domains']}

    # --- the audit trail ---------------------------------------------------

    def test_runs_list_paginates_and_is_newest_first(self):
        early = CatchUpRun.objects.create(series='ohlcv', triggered_by='beat',
                                          outcome='NO_GAP', detail='early')
        late = CatchUpRun.objects.create(series='ohlcv', triggered_by='beat',
                                         outcome='OK', detail='late')
        CatchUpRun.objects.filter(pk=early.pk).update(
            started_at=datetime(2026, 10, 1, 3, tzinfo=dt_timezone.utc))
        CatchUpRun.objects.filter(pk=late.pk).update(
            started_at=datetime(2026, 10, 2, 3, tzinfo=dt_timezone.utc))

        body = self.client.get(JOBS_URL).json()

        self.assertEqual(body['count'], 2)
        self.assertEqual([row['detail'] for row in body['results']], ['late', 'early'])

    def test_runs_list_filters_on_each_admin_column(self):
        CatchUpRun.objects.create(series='ohlcv', triggered_by='beat', outcome='OK')
        CatchUpRun.objects.create(series='benchmark_index', triggered_by='manual',
                                  outcome='PARTIAL')
        CatchUpRun.objects.create(series='ohlcv', triggered_by='api', outcome='NO_GAP')

        for params, expected in (
                ({'series': 'ohlcv'}, 2),
                ({'outcome': 'PARTIAL'}, 1),
                ({'triggered_by': 'api'}, 1),
                ({'series': 'ohlcv', 'outcome': 'NO_GAP'}, 1),
        ):
            with self.subTest(params=params):
                body = self.client.get(JOBS_URL, params).json()
                self.assertEqual(body['count'], expected)

    def test_runs_list_serializes_every_admin_column(self):
        CatchUpRun.objects.create(series='ohlcv', triggered_by='api', outcome='PARTIAL',
                                  cause='provider_gap', gap_start=OPEN_DAYS[0],
                                  gap_end=OPEN_DAYS[1], units_remaining=2,
                                  estimated_calls=3, detail='collapsed cross-section')
        row = self.client.get(JOBS_URL).json()['results'][0]

        self.assertEqual(row['triggered_by'], 'api')
        self.assertEqual(row['gap_start'], OPEN_DAYS[0].isoformat())
        self.assertEqual(row['units_remaining'], 2)
        self.assertIn('repaired_dates', row)
        self.assertIn('finished_at', row)

    # --- the survey --------------------------------------------------------

    def test_gaps_reports_one_entry_per_series_with_every_key(self):
        self.seed_healthy()

        response = self.survey()
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['as_of'], AS_OF.isoformat())
        self.assertIsNone(body['lock_holder'])
        self.assertIn('generated_at', body)

        domains = body['domains']
        self.assertEqual([entry['series'] for entry in domains],
                         [descriptor.name for descriptor in registry.ordered()])
        for entry in domains:
            with self.subTest(series=entry['series']):
                self.assertEqual(set(entry), SURVEY_KEYS)
                self.assertEqual(entry['outcome'], CatchUpRun.Outcome.NO_GAP)
                self.assertEqual(entry['units_remaining'], 0)
                self.assertEqual(entry['estimated_calls'], 0)
        self.assertEqual(CatchUpRun.objects.count(), 0)

    def test_gaps_reports_a_real_hole(self):
        self.seed_healthy()
        BenchmarkIndexDaily.objects.filter(trade_date=OPEN_DAYS[2]).delete()

        entry = self.entries_by_series(self.survey())['benchmark_index']

        self.assertEqual(entry['outcome'], CatchUpRun.Outcome.PARTIAL)
        self.assertEqual(entry['gap_start'], OPEN_DAYS[2].isoformat())
        self.assertEqual(entry['gap_end'], OPEN_DAYS[2].isoformat())
        self.assertEqual(entry['units_remaining'], 1)
        self.assertEqual(entry['estimated_calls'], len(DEFAULT_INDEX_CODES))
        self.assertEqual(CatchUpRun.objects.count(), 0)

    def test_gaps_reports_the_survey_while_a_pass_holds_the_lock(self):
        self.seed_healthy()
        BenchmarkIndexDaily.objects.filter(trade_date=OPEN_DAYS[2]).delete()
        cache.set(service.LOCK_KEY, 'beat', 600)

        response = self.survey()
        body = response.json()

        # A dry run would answer [] here and the page would read it as "no gaps".
        self.assertEqual(body['lock_holder'], 'beat')
        self.assertEqual({entry['series']: entry for entry in body['domains']}
                         ['benchmark_index']['outcome'], CatchUpRun.Outcome.PARTIAL)

    def test_gaps_neither_takes_nor_releases_the_lock(self):
        self.seed_healthy()
        cache.set(service.LOCK_KEY, 'beat', 600)

        with patch.object(service, 'cache') as service_cache:
            self.survey()

        service_cache.add.assert_not_called()
        service_cache.set.assert_not_called()
        service_cache.delete.assert_not_called()
        self.assertEqual(cache.get(service.LOCK_KEY), 'beat')

    def test_gaps_skips_the_still_trading_session(self):
        self.seed_healthy()
        BenchmarkIndexDaily.objects.filter(trade_date=AS_OF).delete()

        entry = self.entries_by_series(self.survey(closed=False))['benchmark_index']

        # Between 08:00 and 15:00 Beijing no daily bar can exist for today; that is
        # "not due yet", not a hole, and the nightly sync fills it unaided.
        self.assertEqual(entry['outcome'], CatchUpRun.Outcome.NO_GAP)
        self.assertIn('has not closed trading', entry['detail'])

    def test_gaps_reports_the_same_hole_once_the_session_closed(self):
        self.seed_healthy()
        BenchmarkIndexDaily.objects.filter(trade_date=AS_OF).delete()

        entry = self.entries_by_series(self.survey(closed=True))['benchmark_index']

        self.assertEqual(entry['outcome'], CatchUpRun.Outcome.PARTIAL)
        self.assertEqual(entry['gap_start'], AS_OF.isoformat())

    def test_gaps_flags_downstream_verdicts_when_the_calendar_is_incomplete(self):
        self.seed_healthy()
        ExchangeTradingCalendar.objects.filter(trade_date=CLOSED_DAY).delete()

        entries = self.entries_by_series(self.survey())

        self.assertEqual(entries['trading_calendar']['outcome'],
                         CatchUpRun.Outcome.PARTIAL)
        for name, entry in entries.items():
            if name == registry.CALENDAR_SERIES:
                continue
            with self.subTest(series=name):
                self.assertTrue(
                    entry['detail'].startswith(service.CALENDAR_INCOMPLETE_PREFIX))

    def test_survey_is_a_pure_read(self):
        self.seed_healthy()

        with patch.object(service, 'cache') as service_cache, \
                patch('apps.catchup.repairs.call_command') as repair_command:
            entries = service.survey_gaps(as_of=AS_OF)

        service_cache.add.assert_not_called()
        service_cache.set.assert_not_called()
        repair_command.assert_not_called()
        self.assertEqual(len(entries), len(registry.SERIES))
        self.assertEqual(CatchUpRun.objects.count(), 0)

    def test_survey_can_be_limited_to_a_subset(self):
        self.seed_healthy()

        entries = service.survey_gaps(as_of=AS_OF, series=['benchmark_index'])

        self.assertEqual([entry['series'] for entry in entries], ['benchmark_index'])

    # --- the trigger -------------------------------------------------------

    @patch('apps.catchup.views.catch_up_missed_runs.delay')
    def test_trigger_clamps_an_oversized_budget(self, delay):
        delay.return_value.id = 'task-123'

        response = self.client.post(TRIGGER_URL, {'max_calls': 99999,
                                                  'max_seconds': 99999}, format='json')

        self.assertEqual(response.status_code, 202)
        delay.assert_called_once_with(
            max_calls=settings.CATCHUP_MAX_CALLS_PER_RUN,
            max_seconds=settings.CATCHUP_MAX_SECONDS_PER_RUN,
            trigger=CatchUpRun.Trigger.API,
        )
        self.assertEqual(response.json(), {
            'task_id': 'task-123',
            'max_calls': settings.CATCHUP_MAX_CALLS_PER_RUN,
            'max_seconds': settings.CATCHUP_MAX_SECONDS_PER_RUN,
        })

    @patch('apps.catchup.views.catch_up_missed_runs.delay')
    def test_trigger_defaults_to_the_configured_budget(self, delay):
        delay.return_value.id = 'task-456'

        response = self.client.post(TRIGGER_URL, {}, format='json')

        self.assertEqual(response.status_code, 202)
        delay.assert_called_once_with(
            max_calls=settings.CATCHUP_MAX_CALLS_PER_RUN,
            max_seconds=settings.CATCHUP_MAX_SECONDS_PER_RUN,
            trigger=CatchUpRun.Trigger.API,
        )

    @patch('apps.catchup.views.catch_up_missed_runs.delay')
    def test_trigger_clamps_the_floor_to_one(self, delay):
        delay.return_value.id = 'task-789'

        self.client.post(TRIGGER_URL, {'max_calls': 0, 'max_seconds': -5}, format='json')

        delay.assert_called_once_with(max_calls=1, max_seconds=1,
                                      trigger=CatchUpRun.Trigger.API)

    @patch('apps.catchup.views.catch_up_missed_runs.delay')
    def test_trigger_rejects_a_non_numeric_budget(self, delay):
        response = self.client.post(TRIGGER_URL, {'max_calls': 'plenty'}, format='json')

        self.assertEqual(response.status_code, 400)
        delay.assert_not_called()

    @patch('apps.catchup.views.catch_up_missed_runs.delay')
    def test_trigger_returns_409_while_a_pass_is_in_flight(self, delay):
        cache.set(service.LOCK_KEY, 'beat', 600)

        response = self.client.post(TRIGGER_URL, {}, format='json')

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['lock_holder'], 'beat')
        delay.assert_not_called()
        self.assertEqual(cache.get(service.LOCK_KEY), 'beat')

    @patch('apps.catchup.views.catch_up_missed_runs.delay')
    def test_trigger_is_rate_limited(self, delay):
        delay.return_value.id = 'task'

        statuses = [
            self.client.post(TRIGGER_URL, {}, format='json').status_code
            for _ in range(7)
        ]

        self.assertEqual(statuses[:6], [202] * 6)
        self.assertEqual(statuses[6], 429)
        self.assertEqual(delay.call_count, 6)

    def test_trigger_declares_its_throttle_scope(self):
        self.assertEqual(CatchUpRunViewSet.trigger.kwargs['throttle_scope'],
                         'catchup-trigger')
        self.assertEqual(settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']['catchup-trigger'],
                         '6/hour')

    # --- the registry ------------------------------------------------------

    def test_series_lists_the_registry(self):
        body = self.client.get(SERIES_URL).json()

        self.assertEqual([row['name'] for row in body],
                         [descriptor.name for descriptor in registry.ordered()])
        for row in body:
            with self.subTest(series=row['name']):
                self.assertEqual(set(row), SERIES_KEYS)
        self.assertEqual(body[0]['name'], registry.CALENDAR_SERIES)
        capital_flow = next(row for row in body if row['name'] == 'capital_flow')
        self.assertIsNone(capital_flow['beat_task_name'])
        self.assertIsNone(capital_flow['max_calls_per_run'])
        self.assertEqual(capital_flow['depends_on'], ['trading_calendar', 'ohlcv'])
