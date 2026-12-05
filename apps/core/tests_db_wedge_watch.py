"""The wedge watchdog's classification rules, and the probe's redaction.

The load-bearing test is ``test_a_long_working_scan_is_never_wedged``: an hour-long
``validate_data_quality`` run is ``active`` with the same ``query_start`` across both
samples, exactly like the wedge. What separates them is the wait event -- IO or NULL
versus Client/ClientWrite. Classifying by duration alone would kill the release gate.

The classifier is a pure function so these rules are pinned without a database, and
``scripts/_stack_probe.py`` imports the same function rather than keeping a second
copy: three copies of ``redact()`` once existed and two were defective differently.
"""

import importlib.util
import io
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone as dt_timezone
from pathlib import Path

from django.test import SimpleTestCase, TestCase

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load(name):
    path = REPO_ROOT / 'scripts' / name
    spec = importlib.util.spec_from_file_location(name.replace('.py', ''), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


watch = _load('db_wedge_watch.py')

QUERY_START = datetime(2026, 11, 8, 1, 0, tzinfo=dt_timezone.utc)


def _backend(**overrides):
    row = {
        'pid': 4242,
        'state': 'active',
        'wait_event_type': 'Client',
        'wait_event': 'ClientWrite',
        'backend_type': 'client backend',
        'application_name': 'finance_analysis',
        'query_start': QUERY_START,
        'xact_start': QUERY_START,
        'query_age': 900.0,
        'xact_age': 900.0,
        'query_prefix': 'FETCH FORWARD 50000 FROM "_django_curs_12349"',
    }
    row.update(overrides)
    return row


class TerminateActionTests(TestCase):
    """The action, not the decision — and not mocked.

    The first live run of the watchdog classified an idle-in-transaction backend correctly
    and then raised ``KeyError: 0`` from ``terminate``: the connection uses RealDictCursor,
    so ``fetchone()`` returns a dict and a positional index fails. Every unit test had
    mocked ``terminate``, so the action itself was never executed. This asserts it against a
    real backend, which is the only way that class of bug surfaces.
    """

    def test_it_terminates_a_real_backend_and_reports_true(self):
        import psycopg2

        from django.db import connection

        if connection.vendor != 'postgresql':
            self.skipTest('pg_terminate_backend is PostgreSQL-specific')

        url = watch._database_url()
        victim = psycopg2.connect(url, connect_timeout=5)
        try:
            pid = victim.get_backend_pid()
            self.assertTrue(watch.terminate(url, pid))
            # And the backend really is gone: its next statement cannot run.
            with self.assertRaises(psycopg2.Error):
                with victim.cursor() as cursor:
                    cursor.execute('SELECT 1')
                    cursor.fetchone()
        finally:
            try:
                victim.close()
            except Exception:
                pass

    def test_the_watcher_can_reach_its_own_project_backends(self):
        """The filter the watchdog depends on, exercised against the live server."""
        from django.db import connection

        if connection.vendor != 'postgresql':
            self.skipTest('libpq options only apply to PostgreSQL')
        samples = watch.sample(watch._database_url())
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_backend_pid()')
            own_pid = cursor.fetchone()[0]
        self.assertIn(own_pid, samples)

    def test_connect_opens_an_autocommit_connection(self):
        """A read-only probe must not leave an implicit transaction open.

        Without autocommit, every pass opened a transaction with its SELECT and
        disconnected without committing. PostgreSQL counts each one as an aborted
        transaction -- at the 15 s default that is 4/minute, ~5,800/day, and it held
        netdata's rollback-ratio alarm in WARNING on an idle database.
        """
        connection = watch._connect(watch._database_url())
        try:
            self.assertIs(connection.autocommit, True)
        finally:
            connection.close()


class ClassifyBackendTests(SimpleTestCase):
    def test_the_observed_signature_is_wedged(self):
        previous, current = _backend(), _backend()
        self.assertEqual(
            watch.classify_backend(previous, current, client_write_max_age=300),
            watch.WEDGED,
        )

    def test_a_long_working_scan_is_never_wedged(self):
        """The release gate runs for an hour with the same query_start. It must live."""
        for wait_type, wait in (('IO', 'DataFileRead'), (None, None), ('Timeout', 'PgSleep')):
            with self.subTest(wait=(wait_type, wait)):
                row = _backend(wait_event_type=wait_type, wait_event=wait, query_age=3600.0)
                self.assertEqual(
                    watch.classify_backend(row, row, client_write_max_age=300),
                    watch.HEALTHY,
                )

    def test_a_first_sighting_cannot_condemn(self):
        self.assertEqual(
            watch.classify_backend(None, _backend(), client_write_max_age=300),
            watch.UNDECIDED,
        )

    def test_a_query_that_advanced_is_not_wedged(self):
        previous = _backend()
        current = _backend(query_start=datetime(2026, 11, 8, 2, 0, tzinfo=dt_timezone.utc))
        self.assertEqual(
            watch.classify_backend(previous, current, client_write_max_age=300),
            watch.UNDECIDED,
        )

    def test_the_age_is_a_floor_on_the_signature_not_the_test(self):
        row = _backend(query_age=120.0)
        self.assertEqual(
            watch.classify_backend(row, row, client_write_max_age=300),
            watch.UNDECIDED,
        )
        self.assertEqual(
            watch.classify_backend(row, row, client_write_max_age=60),
            watch.WEDGED,
        )

    def test_a_different_pid_is_not_the_same_backend(self):
        self.assertEqual(
            watch.classify_backend(_backend(pid=1), _backend(pid=2), client_write_max_age=300),
            watch.UNDECIDED,
        )

    def test_idle_in_transaction_is_flagged_on_its_own_age(self):
        row = _backend(state='idle in transaction', wait_event_type=None,
                       wait_event=None, xact_age=3600.0)
        self.assertEqual(
            watch.classify_backend(None, row, idle_in_txn_max_age=1800),
            watch.IDLE_IN_TRANSACTION,
        )
        self.assertEqual(
            watch.classify_backend(None, dict(row, xact_age=60.0), idle_in_txn_max_age=1800),
            watch.HEALTHY,
        )

    def test_an_idle_or_missing_backend_is_not_a_finding(self):
        self.assertEqual(
            watch.classify_backend(None, _backend(state='idle'), client_write_max_age=300),
            watch.HEALTHY,
        )
        self.assertEqual(watch.classify_backend(_backend(), None), watch.GONE)

    def test_the_activity_query_filters_on_our_application_name(self):
        self.assertIn('application_name = %s', watch.ACTIVITY_SQL)
        self.assertIn("backend_type = 'client backend'", watch.ACTIVITY_SQL)
        self.assertEqual(watch.APPLICATION_NAME, 'finance_analysis')


class RunPassTests(SimpleTestCase):
    def test_a_clean_pass_reports_and_exits_zero(self):
        out = io.StringIO()
        healthy = _backend(wait_event_type='IO', wait_event='DataFileRead')
        original = watch.sample
        try:
            watch.sample = lambda url: {4242: healthy}
            current, findings, status = watch.run_pass(
                'postgres://unused', {}, client_write_max_age=300,
                idle_in_txn_max_age=1800, do_terminate=False, out=out)
        finally:
            watch.sample = original
        self.assertEqual(findings, [])
        self.assertEqual(status, 0)
        self.assertIn('pgstat: clean', out.getvalue())
        self.assertEqual(current, {4242: healthy})

    def test_a_wedged_pass_reports_and_never_prints_a_dsn(self):
        out = io.StringIO()
        original_sample, original_terminate = watch.sample, watch.terminate
        terminated = []
        try:
            watch.sample = lambda url: {4242: _backend()}
            watch.terminate = lambda url, pid: terminated.append(pid) or True
            _, findings, status = watch.run_pass(
                'postgres://secretuser:secretpass@nas:5432/db', {4242: _backend()},
                client_write_max_age=300, idle_in_txn_max_age=1800,
                do_terminate=True, out=out)
        finally:
            watch.sample, watch.terminate = original_sample, original_terminate
        self.assertEqual(status, 1)
        self.assertEqual(len(findings), 1)
        self.assertEqual(terminated, [4242])
        text = out.getvalue()
        self.assertIn('wedged: pid=4242', text)
        self.assertNotIn('secretpass', text)
        self.assertNotIn('secretuser', text)

    def test_observation_only_does_not_terminate(self):
        out = io.StringIO()
        original_sample, original_terminate = watch.sample, watch.terminate
        terminated = []
        try:
            watch.sample = lambda url: {4242: _backend()}
            watch.terminate = lambda url, pid: terminated.append(pid) or True
            watch.run_pass('postgres://unused', {4242: _backend()},
                           client_write_max_age=300, idle_in_txn_max_age=1800,
                           do_terminate=False, out=out)
        finally:
            watch.sample, watch.terminate = original_sample, original_terminate
        self.assertEqual(terminated, [])
        self.assertIn('observation only', out.getvalue())


class StackProbePgstatTests(SimpleTestCase):
    def test_the_probe_shares_the_watchers_sql_and_classifier(self):
        """No second copy: that is how three redact() helpers drifted apart."""
        probe = _load('_stack_probe.py')
        source = (REPO_ROOT / 'scripts' / '_stack_probe.py').read_text(encoding='utf-8')
        self.assertIn('import db_wedge_watch', source)
        self.assertIn('db_wedge_watch.run_pass', source)
        self.assertNotIn('SELECT pid', source, 'the SQL must not be copied into the probe')
        self.assertTrue(hasattr(probe, 'probe_pgstat'))
        self.assertTrue(hasattr(probe, 'redact'))

    def test_the_probe_dispatches_pgstat_and_all(self):
        probe = _load('_stack_probe.py')
        self.assertEqual(probe.main(['_stack_probe.py', 'nonsense']), 2)

    def test_redact_still_strips_credentials_including_a_malformed_path(self):
        probe = _load('_stack_probe.py')
        self.assertNotIn('pw', probe.redact('postgres://user:pw@host:5432/db'))
        # A mistyped URL can push credentials into the path component; the guard must
        # refuse the whole path rather than try to decide whether it carries one.
        self.assertNotIn('pw', probe.redact('redis://user:pw@host/6379'))
        self.assertNotIn('pw', probe.redact('redis://host/user:pw@6379'))
        # Not a URL at all: must not raise, and must not invent credentials.
        self.assertIsInstance(probe.redact('not a url at all'), str)


def _test_database_dsn():
    """Key=value DSN for the *test* database, from Django's own connection settings.

    Deliberately not ``watch._database_url()``: that reads ``DATABASE_URL`` or ``.env``,
    which point at production in a developer shell. This test executes
    ``pg_terminate_backend``; it must never be one environment variable away from the
    real database.
    """
    import psycopg2.extensions

    from django.db import connection

    settings = connection.settings_dict
    params = {
        'dbname': settings['NAME'],
        'user': settings['USER'],
        'host': settings['HOST'] or 'localhost',
        'port': str(settings['PORT'] or 5432),
        'connect_timeout': '5',
    }
    if settings.get('PASSWORD'):
        params['password'] = settings['PASSWORD']
    return psycopg2.extensions.make_dsn(**params)


class WedgeEndToEndTests(TestCase):
    """A genuine ``Client/ClientWrite`` backend, two real samples, a real terminate, a survivor.

    The pure classifier tests pin the rules, and ``TerminateActionTests`` proves the action
    runs against a real backend -- but neither covers the path between them, which is where
    the first live run failed (the classifier was right and the action threw). This drives
    ``run_pass`` end to end: ``psql`` is made into the client that does not read (a COPY
    stream into an unread pipe parks the server in ``Client/ClientWrite``), a concurrent
    long query shares the same ``application_name`` and must not be touched, and the wedged
    backend is terminated by the real ``pg_terminate_backend``.

    The age floor is passed as 0: duration is only a floor on the signature match, and a
    real client cannot be made 300 s old without sleeping the suite. The floor itself is
    pinned by ``test_the_age_is_a_floor_on_the_signature_not_the_test``.
    """

    def setUp(self):
        from django.db import connection

        if connection.vendor != 'postgresql':
            self.skipTest('pg_stat_activity/ClientWrite is PostgreSQL-specific')
        if shutil.which('psql') is None:
            self.skipTest('psql is required to act as the client that does not read')
        self.dsn = _test_database_dsn()
        self.processes = []

    def tearDown(self):
        for process in self.processes:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)
        for pid, row in watch.sample(self.dsn).items():
            prefix = row.get('query_prefix') or ''
            if prefix.startswith(('COPY (SELECT repeat', 'SELECT pg_sleep')):
                try:
                    watch.terminate(self.dsn, pid)
                except Exception:
                    pass

    def _psql(self, sql):
        env = dict(os.environ, PGAPPNAME=watch.APPLICATION_NAME)
        process = subprocess.Popen(
            ['psql', self.dsn, '-X', '-q', '-c', sql],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
        )
        self.processes.append(process)
        return process

    def _await_backend(self, predicate, timeout=15.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for pid, row in watch.sample(self.dsn).items():
                if predicate(row):
                    return pid, row
            time.sleep(0.2)
        return None, None

    def _await_gone(self, pid, timeout=10.0):
        """pg_terminate_backend signals; the backend exits at its next interrupt check."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if pid not in watch.sample(self.dsn):
                return True
            time.sleep(0.2)
        return False

    def test_run_pass_terminates_a_real_wedge_and_spares_the_long_scan(self):
        wedged_process = self._psql(
            "COPY (SELECT repeat('x', 4096) FROM generate_series(1, 5000000)) TO STDOUT"
        )
        wedged_pid, _ = self._await_backend(
            lambda row: row.get('wait_event_type') == 'Client'
            and row.get('wait_event') == 'ClientWrite'
        )
        self.assertIsNotNone(wedged_pid, 'the unread COPY never reached Client/ClientWrite')
        self.assertIsNone(wedged_process.poll(), 'psql exited instead of blocking on the pipe')

        self._psql('SELECT pg_sleep(30)')
        healthy_pid, _ = self._await_backend(
            lambda row: row.get('state') == 'active'
            and 'pg_sleep' in (row.get('query_prefix') or '')
        )
        self.assertIsNotNone(healthy_pid, 'the control query never appeared')

        previous = watch.sample(self.dsn)
        self.assertEqual(previous[wedged_pid]['wait_event'], 'ClientWrite')
        time.sleep(0.3)

        out = io.StringIO()
        _, findings, status = watch.run_pass(
            self.dsn, previous,
            client_write_max_age=0, idle_in_txn_max_age=1800,
            do_terminate=True, out=out,
        )

        self.assertEqual(status, 1, out.getvalue())
        verdicts = {pid: verdict for pid, verdict, _ in findings}
        self.assertEqual(verdicts.get(wedged_pid), watch.WEDGED, out.getvalue())
        self.assertNotIn(healthy_pid, verdicts, 'the long scan was condemned')
        self.assertIn(f'pg_terminate_backend({wedged_pid}) -> True', out.getvalue())

        # The backend is gone from the server and the long scan is still there -- the
        # false-positive control at the scale that matters. The psql process itself stays
        # blocked writing into the unread stdout pipe even after its backend dies; its exit
        # is tearDown's business, not the watcher's. The server-side state is the signal.
        self.assertTrue(self._await_gone(wedged_pid), 'the backend survived pg_terminate_backend')
        self.assertIn(healthy_pid, watch.sample(self.dsn))


class ShortStatementTimeoutTests(TestCase):
    def test_the_timeout_is_set_inside_and_reverted_outside(self):
        from django.db import connection

        from apps.core.db_guard import short_statement_timeout

        if connection.vendor != 'postgresql':
            self.skipTest('SET LOCAL statement_timeout is PostgreSQL-specific')

        def show():
            with connection.cursor() as cursor:
                cursor.execute('SHOW statement_timeout')
                return cursor.fetchone()[0]

        before = show()
        with short_statement_timeout(1234):
            self.assertEqual(show(), '1234ms')
        self.assertEqual(show(), before)

    def test_a_slow_statement_is_cancelled_rather_than_wedging(self):
        from django.db import connection

        from apps.core.db_guard import short_statement_timeout

        if connection.vendor != 'postgresql':
            self.skipTest('PostgreSQL-specific')

        def show():
            with connection.cursor() as cursor:
                cursor.execute('SHOW statement_timeout')
                return cursor.fetchone()[0]

        with self.assertRaises(Exception):
            with short_statement_timeout(50):
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_sleep(2)')
        # The connection is usable afterwards, and the cancelled statement's timeout
        # did not survive it. TestCase wraps us in an outer atomic, so in_atomic_block
        # is legitimately still True here -- what matters is the setting.
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            self.assertEqual(cursor.fetchone()[0], 1)
        self.assertNotEqual(show(), '50ms')