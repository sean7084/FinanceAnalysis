"""Import-graph gate for the slim, fetch-only worker image.

The NAS deployment runs a fetch-only Celery worker + beat image that has no
``torch``, ``lightgbm``, ``scikit-learn`` or ``mlflow`` installed. Celery
autodiscovery imports every ``apps.<app>.tasks`` module (plus everything
``CELERY_IMPORTS`` names) at worker startup, so a module-level import of one of
those packages anywhere on that import graph crashes the whole worker before a
single sync task is registered. This module is the gate that keeps it that way:

1. The AST scan walks every ``apps/*/tasks*.py`` seed, every
   ``apps/etf_rotation/train_*.py`` seed, and their intra-``apps`` module-level
   import closure (BFS; test modules ``tests*.py`` excluded) and rejects banned
   module-level imports. Imports under ``if TYPE_CHECKING:`` are skipped because
   they never execute at runtime, and imports inside a ``try`` whose handlers
   catch ``ImportError`` are allowed -- that guard is how the two LightGBM
   modules already stay importable without the wheel, and the smoke test below
   proves the real import still succeeds with the packages absent.
2. Every module named in ``settings.CELERY_IMPORTS`` must be inside the scanned
   closure -- otherwise the gate scans a graph that differs from what a worker
   actually imports at startup.
3. Synthetic negative controls prove the scanner rejects an unguarded
   ``import torch`` / ``from sklearn... import ...`` rather than passing
   vacuously.
4. A subprocess smoke test imports the scanned seed modules in a fresh
   interpreter with the banned packages made unimportable and asserts it
   succeeds.
"""

import ast
import os
import subprocess
import sys
import tempfile
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Packages the fetch-only image does not install. Any unguarded module-level
#: import of one of these on the task import graph breaks worker startup.
BANNED_PACKAGES = frozenset({'torch', 'lightgbm', 'sklearn', 'mlflow'})

#: Exception names that make a ``try: import ...`` block safe at import time when
#: the package is absent.
_IMPORT_GUARD_EXCEPTIONS = frozenset({
    'ImportError', 'ModuleNotFoundError', 'Exception', 'BaseException',
})


@dataclass(frozen=True)
class Violation:
    module: str
    lineno: int
    package: str
    statement: str


@dataclass(frozen=True)
class ScanResult:
    scanned: dict
    violations: list
    guarded: list


def _is_test_module(path: Path) -> bool:
    return path.suffix == '.py' and path.name.startswith('tests')


def _module_name(path: Path, root: Path) -> str:
    relative = path.resolve().relative_to(root.resolve()).with_suffix('')
    parts = list(relative.parts)
    if parts and parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(parts)


def _is_package_path(path: Path) -> bool:
    return path.name == '__init__.py'


def _module_files(module_name: str, root: Path) -> list[Path]:
    """Every file that could satisfy ``import module_name`` (module or package)."""
    base = root.joinpath(*module_name.split('.'))
    files = []
    module_file = base.with_suffix('.py')
    if module_file.is_file():
        files.append(module_file.resolve())
    package_file = base / '__init__.py'
    if package_file.is_file():
        files.append(package_file.resolve())
    return files


def _seed_paths(root: Path) -> list[Path]:
    """The task-module seeds the gate scans: ``apps/*/tasks*.py`` + ``etf_rotation/train_*.py``."""
    root = root.resolve()
    candidates = list(root.glob('apps/*/tasks*.py'))
    train_dir = root / 'apps' / 'etf_rotation'
    if train_dir.is_dir():
        candidates.extend(train_dir.glob('train_*.py'))
    seeds = []
    for path in sorted(candidates):
        if path.is_file() and not _is_test_module(path) and path.resolve() not in seeds:
            seeds.append(path.resolve())
    return seeds


def _is_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == 'TYPE_CHECKING'
    if isinstance(test, ast.Attribute):
        return test.attr == 'TYPE_CHECKING'
    return False


def _handler_exception_names(handler: ast.ExceptHandler) -> set[str]:
    if handler.type is None:
        return {'BaseException'}
    names: set[str] = set()

    def collect(node):
        if isinstance(node, ast.Tuple):
            for element in node.elts:
                collect(element)
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)

    collect(handler.type)
    return names


def _catches_import_error(node: ast.Try) -> bool:
    return any(
        _handler_exception_names(handler) & _IMPORT_GUARD_EXCEPTIONS
        for handler in node.handlers
    )


def _walk_module_imports(tree: ast.Module):
    """Yield ``(import_node, guarded, type_checking)`` for imports evaluated at import time.

    Function bodies are not descended into: an import there runs only when the
    function is called, which is exactly the lazy-import mechanism the gate
    exists to protect. Class bodies are descended into because a class body runs
    at class-definition (import) time.
    """
    def visit(node, guarded, type_checking):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return
        if isinstance(node, ast.If):
            body_type_checking = _is_type_checking(node.test)
            for child in node.body:
                yield from visit(child, guarded, type_checking or body_type_checking)
            for child in node.orelse:
                yield from visit(child, guarded, type_checking)
            return
        if isinstance(node, ast.Try):
            inner_guarded = guarded or _catches_import_error(node)
            for child in node.body:
                yield from visit(child, inner_guarded, type_checking)
            for handler in node.handlers:
                for child in handler.body:
                    yield from visit(child, guarded, type_checking)
            for child in [*node.orelse, *node.finalbody]:
                yield from visit(child, guarded, type_checking)
            return
        if isinstance(node, ast.Import):
            yield node, guarded, type_checking
            return
        if isinstance(node, ast.ImportFrom):
            yield node, guarded, type_checking
            return
        for child in ast.iter_child_nodes(node):
            yield from visit(child, guarded, type_checking)

    yield from visit(tree, False, False)


def _import_packages(node) -> list[str]:
    """Top-level package names imported by ``node`` (relative imports have none)."""
    if isinstance(node, ast.Import):
        return [alias.name.split('.')[0] for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        if node.level:
            return []
        return [(node.module or '').split('.')[0]]
    return []


def _banned_imports_in_tree(tree: ast.Module, module_name: str):
    """Return ``(violations, guarded_banned)`` for one parsed module."""
    violations = []
    guarded = []
    for node, is_guarded, is_type_checking in _walk_module_imports(tree):
        if is_type_checking:
            continue
        for package in _import_packages(node):
            if package not in BANNED_PACKAGES:
                continue
            record = Violation(
                module=module_name,
                lineno=node.lineno,
                package=package,
                statement=ast.unparse(node).strip(),
            )
            if is_guarded:
                guarded.append(record)
            else:
                violations.append(record)
    return violations, guarded


def _banned_imports_in_source(source: str, module_name: str = 'synthetic.module') -> list[Violation]:
    violations, _guarded = _banned_imports_in_tree(ast.parse(source), module_name)
    return violations


def _resolve_from_base(current_module: str, is_package: bool, level: int, module: str) -> str:
    base_parts = current_module.split('.')
    if not is_package:
        base_parts = base_parts[:-1]
    if level > 1:
        base_parts = base_parts[:-(level - 1)]
    if module:
        base_parts = base_parts + module.split('.')
    return '.'.join(base_parts)


def _dependencies_in_tree(tree: ast.Module, current_module: str, is_package: bool, root: Path) -> set[Path]:
    """Resolve the intra-``apps`` module-level imports of one parsed module."""
    candidates: set[str] = set()
    for node, _guarded, is_type_checking in _walk_module_imports(tree):
        if is_type_checking:
            continue
        if isinstance(node, ast.Import):
            for alias in node.names:
                candidates.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = _resolve_from_base(current_module, is_package, node.level, node.module)
            else:
                base = node.module or ''
            if base:
                candidates.add(base)
                for alias in node.names:
                    if alias.name != '*':
                        candidates.add(f'{base}.{alias.name}')

    dependencies: set[Path] = set()
    for candidate in candidates:
        if not (candidate == 'apps' or candidate.startswith('apps.')):
            continue
        for path in _module_files(candidate, root):
            if not _is_test_module(path):
                dependencies.add(path)
        # ``import apps.foo.bar`` also imports the ``apps.foo`` package __init__.
        parts = candidate.split('.')
        for length in range(2, len(parts)):
            ancestor = '.'.join(parts[:length])
            for path in _module_files(ancestor, root):
                if _is_package_path(path) and not _is_test_module(path):
                    dependencies.add(path)
    return dependencies


def _scan_import_graph(root=REPO_ROOT, seeds=None) -> ScanResult:
    root = Path(root).resolve()
    seed_paths = [Path(path).resolve() for path in seeds] if seeds is not None else _seed_paths(root)
    queue = deque(seed_paths)
    scanned: dict[Path, str] = {}
    violations: list[Violation] = []
    guarded: list[Violation] = []

    while queue:
        path = queue.popleft()
        if path in scanned:
            continue
        module_name = _module_name(path, root)
        scanned[path] = module_name
        source = path.read_text(encoding='utf-8')
        tree = ast.parse(source, filename=str(path))
        module_violations, module_guarded = _banned_imports_in_tree(tree, module_name)
        violations.extend(module_violations)
        guarded.extend(module_guarded)
        for dependency in sorted(_dependencies_in_tree(tree, module_name, _is_package_path(path), root)):
            if dependency not in scanned:
                queue.append(dependency)

    return ScanResult(scanned=scanned, violations=violations, guarded=guarded)


def _configured_celery_imports() -> list[str]:
    return [str(name) for name in (settings.CELERY_IMPORTS or ())]


class TaskImportGraphGateTests(SimpleTestCase):
    """The AST gate: no banned module-level import on the task import graph."""

    def test_task_import_graph_has_no_banned_module_level_import(self):
        result = _scan_import_graph()
        scanned_names = set(result.scanned.values())

        # Guard against a vacuous pass: the seed glob must find the task modules and
        # the BFS must follow their intra-apps imports.
        for required in (
            'apps.analytics.tasks',
            'apps.backtest.tasks',
            'apps.catchup.tasks',
            'apps.core.tasks',
            'apps.etf_rotation.tasks',
            'apps.etf_rotation.train_lightgbm',
            'apps.etf_rotation.train_lstm',
            'apps.factors.tasks',
            'apps.macro.tasks',
            'apps.markets.tasks',
            'apps.prediction.tasks',
            'apps.prediction.tasks_lightgbm',
            'apps.prediction.tasks_lstm',
            'apps.stock_ledger.tasks',
        ):
            self.assertIn(required, scanned_names)
        self.assertIn('apps.prediction.models', scanned_names)
        self.assertIn('apps.etf_rotation.walk_forward', scanned_names)
        self.assertGreater(len(result.scanned), len(_seed_paths(REPO_ROOT)))

        details = '\n'.join(
            f'{violation.module}:{violation.lineno}: {violation.statement}'
            for violation in result.violations
        )
        self.assertEqual(
            result.violations,
            [],
            'Module-level import of a package missing from the fetch-only image. '
            'Move the import into the function that needs it (or guard it with '
            'try/except ImportError):\n' + details,
        )

    def test_every_celery_import_is_covered_by_the_scan(self):
        configured = _configured_celery_imports()
        self.assertTrue(configured, 'settings.CELERY_IMPORTS is empty; the coverage check would be vacuous.')
        result = _scan_import_graph()
        covered = set(result.scanned)
        for module_name in configured:
            files = _module_files(module_name, REPO_ROOT)
            self.assertTrue(files, f'CELERY_IMPORTS names {module_name!r}, but no module file exists.')
            self.assertTrue(
                any(path in covered for path in files),
                f'CELERY_IMPORTS names {module_name!r}, but its import graph was not scanned.',
            )

    def test_pre_change_import_block_is_rejected(self):
        """The exact imports the slim change removed must fail the scanner."""
        source = (
            'import torch\n'
            'from sklearn.preprocessing import StandardScaler\n'
            'from torch import nn\n'
            'from torch.utils.data import DataLoader, TensorDataset\n'
            'import lightgbm as lgb\n'
            'import mlflow\n'
        )
        violations = _banned_imports_in_source(source, 'apps.prediction.tasks_lstm')
        self.assertEqual(
            [(v.lineno, v.package) for v in violations],
            [
                (1, 'torch'),
                (2, 'sklearn'),
                (3, 'torch'),
                (4, 'torch'),
                (5, 'lightgbm'),
                (6, 'mlflow'),
            ],
        )

    def test_type_checking_block_is_skipped(self):
        source = (
            'from typing import TYPE_CHECKING\n'
            'if TYPE_CHECKING:\n'
            '    import torch\n'
            '    from sklearn.preprocessing import StandardScaler\n'
            'else:\n'
            '    import os\n'
        )
        self.assertEqual(_banned_imports_in_source(source), [])

    def test_import_guarded_by_try_except_is_allowed(self):
        source = (
            'try:\n'
            '    import lightgbm as lgb\n'
            '    from sklearn.preprocessing import StandardScaler\n'
            'except ImportError:\n'
            '    lgb = None\n'
        )
        self.assertEqual(_banned_imports_in_source(source), [])

    def test_try_block_catching_an_unrelated_exception_is_still_rejected(self):
        source = (
            'try:\n'
            '    import torch\n'
            'except ValueError:\n'
            '    pass\n'
        )
        violations = _banned_imports_in_source(source, 'apps.x.tasks')
        self.assertEqual([(v.lineno, v.package) for v in violations], [(2, 'torch')])

    def test_function_local_import_is_not_a_module_level_import(self):
        source = (
            'def train():\n'
            '    import torch\n'
            '    from torch import nn\n'
            '    return torch, nn\n'
        )
        self.assertEqual(_banned_imports_in_source(source, 'apps.x.tasks_lstm'), [])

    def test_closure_follows_intra_apps_imports_and_excludes_test_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for package in ('apps', 'apps/alpha', 'apps/beta'):
                directory = root / package
                directory.mkdir(parents=True, exist_ok=True)
                (directory / '__init__.py').write_text('', encoding='utf-8')
            (root / 'apps' / 'alpha' / 'tasks.py').write_text(
                'from apps.beta.helpers import ok\n'
                'from . import sibling\n',
                encoding='utf-8',
            )
            (root / 'apps' / 'alpha' / 'sibling.py').write_text('VALUE = 1\n', encoding='utf-8')
            (root / 'apps' / 'beta' / 'helpers.py').write_text('import torch\n', encoding='utf-8')
            (root / 'apps' / 'beta' / 'tests_helpers.py').write_text('import torch\n', encoding='utf-8')

            result = _scan_import_graph(root=root)
            scanned_names = set(result.scanned.values())

            self.assertIn('apps.alpha.tasks', scanned_names)
            self.assertIn('apps.alpha.sibling', scanned_names)
            self.assertIn('apps.beta.helpers', scanned_names)
            self.assertNotIn('apps.beta.tests_helpers', scanned_names)
            self.assertEqual(
                [(v.module, v.lineno, v.package) for v in result.violations],
                [('apps.beta.helpers', 1, 'torch')],
            )


_SMOKE_IMPORT_SCRIPT = '''\
import builtins
import sys

BANNED = %r
MODULES = %r

_real_import = builtins.__import__


def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = str(name).split('.')[0]
    if root in BANNED:
        raise ModuleNotFoundError(f'No module named {root!r}', name=root)
    return _real_import(name, globals, locals, fromlist, level)


builtins.__import__ = _guarded_import

import django

django.setup()

for module_name in MODULES:
    __import__(module_name)

loaded = sorted(name for name in sys.modules if name.split('.')[0] in BANNED)
if loaded:
    raise SystemExit(f'banned packages were imported: {loaded}')
print(f'imported {len(MODULES)} modules without {sorted(BANNED)}')
'''


class SlimImportSmokeTests(SimpleTestCase):
    """Behavioural second layer: the real import really succeeds without the heavy stack."""

    def test_all_task_modules_import_with_banned_packages_unimportable(self):
        modules = [_module_name(path, REPO_ROOT) for path in _seed_paths(REPO_ROOT)]
        for module_name in _configured_celery_imports():
            if module_name not in modules:
                modules.append(module_name)

        script = _SMOKE_IMPORT_SCRIPT % (tuple(sorted(BANNED_PACKAGES)), tuple(modules))
        env = os.environ.copy()
        env.setdefault('DJANGO_SETTINGS_MODULE', settings.SETTINGS_MODULE)
        if (REPO_ROOT / '.env').exists():
            env.setdefault('DJANGO_READ_DOT_ENV_FILE', 'True')
        result = subprocess.run(
            [sys.executable, '-c', script],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(
            result.returncode,
            0,
            f'Importing the task modules without torch/lightgbm/sklearn/mlflow failed:\n'
            f'{result.stdout}\n{result.stderr}',
        )
        self.assertIn(f'imported {len(modules)} modules', result.stdout)
