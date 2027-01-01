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
from django.utils import timezone
from rest_framework.test import APIClient

from apps.analytics.models import TechnicalIndicator
from apps.catchup import registry, service
from apps.catchup.detectors import calendar_scan_start
from apps.catchup.models import CatchUpRun
from apps.catchup.tests_detectors import DAILY_DISPATCHER, seed_periodic_task, watermark_at
from apps.catchup.views import CatchUpRunViewSet
from apps.core.date_floor import session_key_timestamp
from apps.etf_rotation.models import ETFDaily, ETFUniverse
from apps.factors.models import CapitalFlowSnapshot, FactorScore, FundamentalFactorSnapshot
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
# ``as_of``/``generated_at`` describe when the verdicts were computed and come from
# the memoised payload; ``served_at`` is the only request-time stamp.
GAPS_KEYS = {'as_of', 'generated_at', 'served_at', 'cached', 'lock_holder', 'domains'}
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
        would make a green survey verdict meaningless. The derived-layer series
        are detected from their stored rows -- not from the beat watermark -- so
        they are seeded at ``AS_OF`` too: detection reads the tables, and a fresh
        dispatcher watermark next to an empty table is exactly the state the
        2026-11 backlog hid behind.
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
        TechnicalIndicator.objects.create(
            asset=self.assets[0], timestamp=session_key_timestamp(AS_OF),
            indicator_type='SMA', value=Decimal('1'))
        TechnicalIndicator.objects.create(
            asset=self.assets[0], timestamp=session_key_timestamp(AS_OF),
            indicator_type='RS_SCORE', value=Decimal('1'))
        FactorScore.objects.create(
            asset=self.assets[0], date=AS_OF, mode=FactorScore.FactorMode.COMPOSITE)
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
        """The gaps endpoint as the page calls it, pinned to the fixture date.

        The view injects no clock of its own -- ``as_of`` and ``generated_at`` come
        from the survey payload, which the service builds -- so only the service
        clocks are pinned here, or the cached survey would be built for the real
        today against a fixture calendar that ends at ``AS_OF``.
        """
        closed_patch = patch('apps.catchup.service.session_has_closed',
                             return_value=closed)
        with patch('apps.catchup.service.session_today', return_value=AS_OF), \
                closed_patch:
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
        self.assertEqual(set(body), GAPS_KEYS)
        self.assertEqual(body['as_of'], AS_OF.isoformat())
        self.assertIsNone(body['lock_holder'])
        self.assertFalse(body['cached'])
        self.assertIn('generated_at', body)
        self.assertIn('served_at', body)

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

    def test_gaps_reports_a_fresh_watermark_beside_stale_derived_tables(self):
        # The stock-side twin of EtfFeaturesGapTests'
        # test_gap_measures_stored_dates_even_when_the_watermark_is_fresh. All three
        # derived series hang off the dispatcher's post-sync chord and its watermark
        # is genuinely fresh here (seed_healthy sets it at AS_OF), so only a
        # data-level detector can see the tables stopping three sessions short.
        self.seed_healthy()
        TechnicalIndicator.objects.update(timestamp=session_key_timestamp(OPEN_DAYS[1]))
        FactorScore.objects.update(date=OPEN_DAYS[1])

        entries = self.entries_by_series(self.survey())

        for name in ('technical_indicators', 'model_data_rs_score', 'factor_scores'):
            with self.subTest(series=name):
                self.assertEqual(entries[name]['outcome'], CatchUpRun.Outcome.PARTIAL)
                self.assertEqual(entries[name]['gap_start'], OPEN_DAYS[2].isoformat())
                self.assertEqual(entries[name]['units_remaining'], 3)
                self.assertEqual(entries[name]['estimated_calls'], 0)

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
            service_cache.get.return_value = None
            self.survey()

        # The survey now writes its own payload cache; the lock must never be the
        # key it touches. Taking it is ``add``, releasing it is ``delete``, and a
        # ``set`` on LOCK_KEY would refresh a lock this function does not own.
        service_cache.add.assert_not_called()
        service_cache.delete.assert_not_called()
        for cache_set in service_cache.set.call_args_list:
            self.assertNotEqual(cache_set.args[0], service.LOCK_KEY)
        self.assertEqual(cache.get(service.LOCK_KEY), 'beat')

    def test_the_lock_holder_is_read_live_outside_the_cached_payload(self):
        self.seed_healthy()
        first = self.survey()
        self.assertIsNone(first.json()['lock_holder'])

        # Warm the survey cache, then change the things that must not be cached:
        # the data (a new hole the cached payload cannot see) and the lock (a pass
        # that started after the payload was built). The page reads the holder on
        # every request, so neither direction of the lock can be misreported.
        BenchmarkIndexDaily.objects.filter(trade_date=OPEN_DAYS[2]).delete()
        cache.set(service.LOCK_KEY, 'beat', 600)

        second = self.survey()
        self.assertEqual(second.json()['lock_holder'], 'beat')
        self.assertEqual(self.entries_by_series(second)['benchmark_index']['outcome'],
                         CatchUpRun.Outcome.NO_GAP)

        cache.delete(service.LOCK_KEY)
        third = self.survey()
        self.assertIsNone(third.json()['lock_holder'])

    def test_the_lock_holder_is_read_after_the_survey_returns(self):
        # On a cache miss the survey can take seconds. A holder read before it
        # would report a pass that started during the survey as absent (and one
        # that finished during it as still running), so the read must come after.
        calls = []

        def fake_survey():
            calls.append('survey')
            return {'as_of': AS_OF, 'generated_at': timezone.now(),
                    'cached': False, 'domains': []}

        def fake_cache_get(key):
            calls.append(('lock', key))
            return None

        with patch('apps.catchup.views.service.survey_gaps',
                   side_effect=fake_survey), \
                patch('apps.catchup.views.cache') as view_cache:
            view_cache.get.side_effect = fake_cache_get
            response = self.client.get(GAPS_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, ['survey', ('lock', service.LOCK_KEY)])

    def test_a_cached_survey_serves_its_own_as_of_and_generated_at(self):
        self.seed_healthy()
        first = self.survey().json()
        self.assertFalse(first['cached'])

        # The next request belongs to the following session -- exactly the state
        # the 08:00 Beijing boundary creates inside one cache TTL. The payload
        # must keep the session its verdicts were computed for, not restamp
        # itself with the new one, and must say it was served from the cache.
        with patch('apps.catchup.service.session_today',
                   return_value=AS_OF + timedelta(days=1)), \
                patch('apps.catchup.service.session_has_closed', return_value=True):
            second = self.client.get(GAPS_URL).json()

        self.assertTrue(second['cached'])
        self.assertEqual(second['as_of'], AS_OF.isoformat())
        self.assertEqual(second['generated_at'], first['generated_at'])
        self.assertEqual(second['domains'], first['domains'])
        self.assertIn('served_at', second)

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

    def test_a_calendar_missing_only_the_still_trading_session_is_not_incomplete(self):
        self.seed_healthy()
        # The raw calendar probe sees one hole -- today -- and the calendar row is
        # rendered from the narrowed gap as NO_GAP ("the nightly sync owns it").
        # The completeness flag must come from that same narrowed gap, or every
        # downstream row would claim the calendar is incomplete while the row
        # above it says there is no gap.
        ExchangeTradingCalendar.objects.filter(trade_date=AS_OF).delete()

        entries = self.entries_by_series(self.survey(closed=False))

        calendar_entry = entries[registry.CALENDAR_SERIES]
        self.assertEqual(calendar_entry['outcome'], CatchUpRun.Outcome.NO_GAP)
        self.assertIn('has not closed trading', calendar_entry['detail'])
        for name, entry in entries.items():
            if name == registry.CALENDAR_SERIES:
                continue
            with self.subTest(series=name):
                self.assertFalse(
                    entry['detail'].startswith(service.CALENDAR_INCOMPLETE_PREFIX))

    def test_survey_is_a_pure_read(self):
        self.seed_healthy()

        with patch.object(service, 'cache') as service_cache, \
                patch('apps.catchup.repairs.call_command') as repair_command:
            survey = service.survey_gaps(as_of=AS_OF)
        entries = survey['domains']

        service_cache.add.assert_not_called()
        service_cache.set.assert_not_called()
        repair_command.assert_not_called()
        self.assertEqual(len(entries), len(registry.SERIES))
        self.assertEqual(CatchUpRun.objects.count(), 0)

    def test_survey_can_be_limited_to_a_subset(self):
        self.seed_healthy()

        survey = service.survey_gaps(as_of=AS_OF, series=['benchmark_index'])

        self.assertEqual([entry['series'] for entry in survey['domains']],
                         ['benchmark_index'])

    def test_the_full_survey_is_cached_and_refresh_bypasses_the_read(self):
        self.seed_healthy()
        with patch('apps.catchup.service.session_today', return_value=AS_OF):
            fresh = service.survey_gaps()

            # A cached page load keeps serving the verdicts it built ...
            BenchmarkIndexDaily.objects.filter(trade_date=OPEN_DAYS[2]).delete()
            cached = service.survey_gaps()
            # ... and ``refresh`` is the caller's way past the cache.
            refreshed = service.survey_gaps(refresh=True)

        self.assertFalse(fresh['cached'])
        self.assertTrue(cached['cached'])
        self.assertFalse(refreshed['cached'])
        self.assertEqual(cached['domains'], fresh['domains'])
        self.assertEqual(
            {entry['series']: entry for entry in cached['domains']}
            ['benchmark_index']['outcome'],
            CatchUpRun.Outcome.NO_GAP)
        self.assertEqual(
            {entry['series']: entry for entry in refreshed['domains']}
            ['benchmark_index']['outcome'],
            CatchUpRun.Outcome.PARTIAL)
        self.assertIsNotNone(cache.get(service.SURVEY_CACHE_KEY))

    @override_settings(CATCHUP_SURVEY_CACHE_SECONDS=123)
    def test_the_survey_cache_ttl_comes_from_the_setting(self):
        self.seed_healthy()
        with patch('apps.catchup.service.session_today', return_value=AS_OF), \
                patch.object(service, 'cache') as service_cache:
            service_cache.get.return_value = None
            survey = service.survey_gaps()

        service_cache.set.assert_called_once()
        key, payload, ttl = service_cache.set.call_args.args
        self.assertEqual(key, service.SURVEY_CACHE_KEY)
        self.assertEqual(payload, survey)
        self.assertEqual(ttl, 123)

    def test_an_injected_as_of_is_never_written_to_the_cache(self):
        self.seed_healthy()

        # A payload built for a simulated clock must never be handed to a page
        # asking about today; that is why the view injects no ``as_of`` at all.
        service.survey_gaps(as_of=AS_OF, refresh=True)

        self.assertIsNone(cache.get(service.SURVEY_CACHE_KEY))

    def test_a_narrowed_survey_is_never_cached(self):
        self.seed_healthy()
        with patch('apps.catchup.service.session_today', return_value=AS_OF):
            service.survey_gaps(series=['benchmark_index'], refresh=True)

        # A subset under the full-survey key would render as a complete registry.
        self.assertIsNone(cache.get(service.SURVEY_CACHE_KEY))

    def test_a_non_dict_cache_entry_is_a_miss_and_gets_overwritten(self):
        """An intermediate build cached a bare list; ``{**list}`` 500s the page.

        The hit path must only trust the documented payload shape, and the
        subsequent write must replace the stale value rather than leave it for
        the next request inside the same TTL.
        """
        self.seed_healthy()
        cache.set(service.SURVEY_CACHE_KEY, ['not', 'a', 'payload'], 60)

        response = self.survey()

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['cached'])
        self.assertIsInstance(cache.get(service.SURVEY_CACHE_KEY), dict)

    def test_a_raising_detector_is_isolated_to_its_own_verdict(self):
        self.seed_healthy()
        real_detect = service._detect

        def fail_one(descriptor, ctx, memo):
            if descriptor.name == 'benchmark_index':
                raise RuntimeError('boom ' * 400)
            return real_detect(descriptor, ctx, memo)

        with patch('apps.catchup.service.session_today', return_value=AS_OF), \
                patch('apps.catchup.service.session_has_closed', return_value=True), \
                patch.object(service, '_detect', side_effect=fail_one), \
                self.assertLogs('apps.catchup.service', level='WARNING') as logs:
            response = self.client.get(GAPS_URL)

        self.assertEqual(response.status_code, 200)
        entries = self.entries_by_series(response)
        failed = entries['benchmark_index']
        self.assertEqual(failed['outcome'], service.SURVEY_PROBE_FAILED)
        self.assertIsNone(failed['units_remaining'])
        self.assertTrue(failed['detail'].startswith('RuntimeError: boom'))
        self.assertEqual(len(failed['detail']), service.ERROR_DETAIL_LIMIT)
        # The other verdicts survive: one bad probe must not hide the page.
        others = [entry for name, entry in entries.items() if name != 'benchmark_index']
        self.assertTrue(others)
        for entry in others:
            self.assertEqual(entry['outcome'], CatchUpRun.Outcome.NO_GAP)
        warnings = [record for record in logs.records
                    if 'benchmark_index' in record.getMessage()]
        self.assertEqual(len(warnings), 1)

    def test_a_failed_calendar_probe_marks_downstream_verdicts_unreliable(self):
        self.seed_healthy()
        real_detect = service._detect

        def fail_calendar(descriptor, ctx, memo):
            if descriptor.name == registry.CALENDAR_SERIES:
                raise RuntimeError('calendar unavailable')
            return real_detect(descriptor, ctx, memo)

        with patch('apps.catchup.service.session_today', return_value=AS_OF), \
                patch.object(service, '_detect', side_effect=fail_calendar), \
                self.assertLogs('apps.catchup.service', level='WARNING'):
            survey = service.survey_gaps()
        entries = {entry['series']: entry for entry in survey['domains']}

        self.assertEqual(entries[registry.CALENDAR_SERIES]['outcome'],
                         service.SURVEY_PROBE_FAILED)
        for name, entry in entries.items():
            if name == registry.CALENDAR_SERIES:
                continue
            self.assertTrue(
                entry['detail'].startswith(service.CALENDAR_INCOMPLETE_PREFIX))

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
    def test_trigger_rejects_an_infinite_budget(self, delay):
        # ``1e999`` parses to ``float('inf')`` and ``int(inf)`` raises
        # OverflowError; an uncaught one would 500 an unauthenticated endpoint.
        response = self.client.post(
            TRIGGER_URL, '{"max_calls": 1e999}', content_type='application/json')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'detail': 'max_calls must be an integer'})
        delay.assert_not_called()

    @patch('apps.catchup.views.catch_up_missed_runs.delay')
    def test_trigger_rejects_a_body_that_is_not_a_json_object(self, delay):
        # A JSON list or bare string has no fields to read; answering 202 would
        # report a pass queued with budgets the caller never supplied.
        for body in ('[1, 2]', '"x"'):
            with self.subTest(body=body):
                response = self.client.post(
                    TRIGGER_URL, body, content_type='application/json')

                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(),
                                 {'detail': 'request body must be a JSON object'})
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
        # By-date: the per-date budget covers it, so the old 40-call per-asset cap
        # is gone.
        self.assertIsNone(capital_flow['max_calls_per_run'])
        self.assertEqual(capital_flow['cost_shape'], registry.COST_PER_DATE)
        self.assertEqual(capital_flow['calls_per_unit'], 2)
        self.assertEqual(capital_flow['depends_on'], ['trading_calendar', 'ohlcv'])
        ohlcv = next(row for row in body if row['name'] == 'ohlcv')
        self.assertEqual(ohlcv['cost_shape'], registry.COST_PER_DATE)
        self.assertEqual(ohlcv['calls_per_unit'], 5)
        # The cap is per-series, not uniform: a fixed-cost series has no share to
        # ration, and the payload has to say so rather than imply a number.
        calendar = next(row for row in body if row['name'] == registry.CALENDAR_SERIES)
        self.assertIsNone(calendar['max_calls_per_run'])


CURRENT_URL = '/api/v1/catchup/runs/current/'
CURRENT_KEYS = {'in_flight', 'lock_holder', 'progress', 'current_series', 'budget',
                'next_beat_fire', 'generated_at'}
PROGRESS_KEYS = {'series', 'priority', 'outcome', 'units_done', 'units_remaining',
                 'estimated_calls', 'finished_at'}


class CurrentPassApiTests(TestCase):
    """``runs/current/`` is evidence plus an honest "cannot know", never a progress bar.

    Every row is seeded with an explicit ``finished_at`` because the payload orders by
    it: a pass repairs series in registry order but finishes them in dependency order,
    and "reached X" means the last row written, not the last series considered.
    """

    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def tearDown(self):
        cache.clear()

    def _row(self, *, series, triggered_by, minutes_ago, outcome='OK'):
        return CatchUpRun.objects.create(
            series=series, triggered_by=triggered_by, outcome=outcome,
            finished_at=timezone.now() - timedelta(minutes=minutes_ago),
        )

    def test_idle_reports_no_pass_and_no_evidence(self):
        body = self.client.get(CURRENT_URL).json()

        self.assertEqual(set(body), CURRENT_KEYS)
        self.assertFalse(body['in_flight'])
        self.assertIsNone(body['lock_holder'])
        self.assertEqual(body['progress'], [])
        self.assertIsNone(body['current_series'])
        self.assertEqual(set(body['budget']), {'max_calls', 'max_seconds', 'lock_seconds'})
        self.assertEqual(body['budget']['max_calls'], settings.CATCHUP_MAX_CALLS_PER_RUN)
        self.assertEqual(body['budget']['max_seconds'], settings.CATCHUP_MAX_SECONDS_PER_RUN)
        self.assertEqual(body['budget']['lock_seconds'], settings.CATCHUP_LOCK_SECONDS)
        # No beat entry seeded in this database, so the next attempt is unknown rather
        # than invented.
        self.assertIsNone(body['next_beat_fire'])
        self.assertIn('generated_at', body)

    def test_in_flight_lists_the_holders_rows_newest_first(self):
        cache.set(service.LOCK_KEY, 'beat', 60)
        self._row(series='ohlcv', triggered_by='beat', minutes_ago=9, outcome='PARTIAL')
        self._row(series='capital_flow', triggered_by='beat', minutes_ago=5)
        # Another holder's row inside the same window is not this pass's evidence.
        self._row(series='suspensions', triggered_by='manual', minutes_ago=1)

        body = self.client.get(CURRENT_URL).json()

        self.assertTrue(body['in_flight'])
        self.assertEqual(body['lock_holder'], 'beat')
        self.assertEqual([row['series'] for row in body['progress']],
                         ['capital_flow', 'ohlcv'])
        for row in body['progress']:
            with self.subTest(series=row['series']):
                self.assertEqual(set(row), PROGRESS_KEYS)
        self.assertEqual(body['progress'][0]['priority'],
                         registry.BY_NAME['capital_flow'].priority)

        current = body['current_series']
        self.assertEqual(current['series'], 'capital_flow')
        self.assertEqual(current['priority'], registry.BY_NAME['capital_flow'].priority)
        self.assertEqual(current['sequence'],
                         [descriptor.name for descriptor in registry.ordered()])

    def test_evidence_older_than_the_window_is_not_claimed(self):
        cache.set(service.LOCK_KEY, 'manual', 60)
        self._row(series='ohlcv', triggered_by='manual', minutes_ago=180)

        body = self.client.get(CURRENT_URL).json()

        self.assertTrue(body['in_flight'])
        self.assertEqual(body['progress'], [])
        self.assertIsNone(body['current_series'])

    def test_next_beat_fire_is_iso_with_an_offset(self):
        seed_periodic_task(service.CATCH_UP_BEAT_ENTRY, timezone.now() - timedelta(minutes=5))

        body = self.client.get(CURRENT_URL).json()

        self.assertIsNotNone(body['next_beat_fire'])
        next_fire = datetime.fromisoformat(body['next_beat_fire'])
        self.assertIsNotNone(next_fire.tzinfo)
        self.assertGreater(next_fire, timezone.now())
        self.assertLessEqual(next_fire, timezone.now() + timedelta(hours=1))

    def test_a_disabled_beat_entry_has_no_next_fire(self):
        seed_periodic_task(service.CATCH_UP_BEAT_ENTRY,
                           timezone.now() - timedelta(minutes=5), enabled=False)

        self.assertIsNone(self.client.get(CURRENT_URL).json()['next_beat_fire'])

    def test_a_never_run_beat_entry_has_no_next_fire(self):
        seed_periodic_task(service.CATCH_UP_BEAT_ENTRY, None)

        self.assertIsNone(self.client.get(CURRENT_URL).json()['next_beat_fire'])

    def test_the_lock_is_read_live_even_when_the_payload_is_cached(self):
        """A cached holder could claim a pass runs after it finished, or miss one starting."""
        self.client.get(CURRENT_URL)
        cache.set(service.LOCK_KEY, 'api', 60)

        body = self.client.get(CURRENT_URL).json()

        self.assertTrue(body['in_flight'])
        self.assertEqual(body['lock_holder'], 'api')

    def test_current_pass_memoises_and_honours_the_bypasses(self):
        with patch.object(service, '_build_current_pass',
                          wraps=service._build_current_pass) as build:
            service.current_pass()
            service.current_pass()
            self.assertEqual(build.call_count, 1, 'a second read must reuse the cache')
            service.current_pass(refresh=True)
            self.assertEqual(build.call_count, 2, 'refresh must bypass the read')
            service.current_pass()
            self.assertEqual(build.call_count, 2, 'a forced read still writes')
            service.current_pass(as_of=timezone.now())
            self.assertEqual(build.call_count, 3, 'an injected clock is never cached')
            service.current_pass(series=['ohlcv'])
            self.assertEqual(build.call_count, 4, 'a narrowed registry is never cached')

    @override_settings(CATCHUP_CURRENT_CACHE_SECONDS=0)
    def test_a_zero_ttl_disables_the_cache(self):
        with patch.object(service, '_build_current_pass',
                          wraps=service._build_current_pass) as build:
            service.current_pass()
            service.current_pass()

        self.assertEqual(build.call_count, 2)
