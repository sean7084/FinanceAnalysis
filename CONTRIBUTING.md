# Contributing

Conventions actually in use in this repository. They are written down because they
were previously only inferable from history.

This is a private, single-maintainer project. "Contribution" mostly means future
you, or an agent working on your behalf, being able to read the repository six
months from now.

---

## 1. Branching and commits

Work lands on `main` through a `<type>/<slug>` branch and a pull request. Every merge
from #56 onward followed that shape (`feat/date-contract-and-data-limits`,
`fix/ohlcv-adjustment-basis`, `refactor/timezone-unification`, …), and
`.github/PULL_REQUEST_TEMPLATE.md` exists alongside issue templates, `LABELS.md` and
`PROJECT_WORKFLOW.md`.

This section previously claimed "Work happens on `main`. There is no protected-branch
workflow, no PR template, and no CI", which the history contradicted — so the branching
convention was inferable only from git log, which is exactly what the claim said was
unnecessary.

CI does run, and both jobs are **required status checks**:

| Job | Required check name | What it gates |
| --- | --- | --- |
| `backend` | `Django checks and test suite` | ruff DTZ + a `time.strftime` grep, `manage.py check`, `makemigrations --check --dry-run`, `export_documentation_facts --check`, page-load budget tests, and the full suite |
| `frontend` | `Frontend tests, type-check, and lint` | `npm ci`, the ratcheted type-check and lint, and vitest |

Because those names are branch-protection rules, **renaming a job requires re-applying
branch protection** — deleting or adding steps inside a job does not.

Both test jobs assert a **minimum discovered test count** as well as a green result
(`MIN_TEST_COUNT`, live only in `.github/workflows/ci.yml` — read the current values there
rather than from prose that has already drifted once). That floor is the load-bearing part: a workflow checking
only the exit code reported success through the whole period when `manage.py test` was
discovering **zero** tests, which is how 109 failures stayed hidden. Raise the floor when
you add tests. Lowering one needs a stated reason, since the count can only fall if
discovery breaks or tests are deleted.

CI is a gate, not a review. It cannot tell whether a metric is honest, whether a window
was already spent, or whether a commit message describes the staged diff — the
discipline below is what covers those.

### Conventional Commits

```
<type>(<scope>): <imperative summary>

<why, then what — the body explains the motivation and the mechanism>

- <file or area>: <what changed>
- <file or area>: <what changed>
```

Types in use: `feat`, `fix`, `perf`, `refactor`, `chore`, `docs`, `test`.

Scopes are app or area names: `backtest`, `celery`, `lightgbm`, `lstm`,
`pagination`, `scripts`, `docker`, `env`, `readme`.

Examples from history:

```
perf(backtest): group inline matrix runs by horizon and reset process caches
feat(celery): split backtest and model training onto dedicated queues
refactor(env): consolidate environment variable configuration to a single .env file
perf(frontend): share one query cache and stop blocking pages on their slowest call
```

Rules that matter:

- **Imperative mood** — "add", not "added" or "adds".
- **Summary under ~72 characters.** History contains a commit whose subject is
  five conventional commits concatenated onto one line. Do not do that; make five
  commits.
- **Body explains why.** A summary says what changed; the body says what was wrong
  before and what mechanism fixes it. Future readers need the second part.

### Commit by category

One logical change per commit. When a working session touches several independent
concerns, split them:

| Instead of | Do |
| --- | --- |
| One commit with a launcher change, a settings change, and an engine change | Three commits, each self-consistent |
| A test file bundled with an unrelated feature | Stage the test hunk that belongs to each feature |

Splitting a single file across commits is legitimate. Stage the relevant hunks,
commit, then restore and stage the rest. Verify the final file is byte-identical to
your working state before finishing.

### Describe the staged diff, not the session

Before writing a message, run `git diff --cached --stat` and read what is actually
there. Do not write the message from memory of what you worked on.

A long session accumulates edits, and some of them may already be committed — by an
earlier pass, by a collaborator, or by you committing a half-finished fix before an
outage interrupted verification. Describing work that landed in a previous commit
produces a message that overclaims and misattributes it in the permanent record, and
`git blame` inherits the error.

This has already happened here: `ffe2347`'s message describes a two-part fix while its
diff contains only the second part, because the first part had been committed as
`6ec691d`. It was left uncorrected rather than rebased, since both were already
published. See the cluster-3 note in [`BACKLOG_ARCHIVE.md`](BACKLOG_ARCHIVE.md) §A.

The same check catches the inverse error — committing less than the message claims,
which leaves a build or test suite broken at that commit. Verify the commit stands on
its own: if the message says tests pass, the staged tree should pass them.

Never commit:

- `.env` (gitignored — contains `TUSHARE_TOKEN` and database credentials)
- `reports/` (gitignored — generated local output, including checkpoint state)
- `get-pip.py` or any other downloaded bootstrap installer
- Scratch notes, pasted log output, or TODO lists — those belong in a GitHub issue or
  [`BACKLOG_ARCHIVE.md`](BACKLOG_ARCHIVE.md), never in a document

---

## 2. Documentation ownership

Documentation is split by whether a human or a machine owns the content. **This is
the most important convention in the repository** — violating it is what caused
every stale fact found in past audits.

### Generated — never hand-edit

| File | Source of truth |
| --- | --- |
| `docs/reference/metrics.md` | Database row counts and coverage ranges |
| `docs/reference/models.md` | Prediction registry tables plus `models/*/metadata.json` |
| `docs/reference/commands.md` | `get_commands()` and each command's argument parser |
| `docs/reference/celery.md` | The Celery app registry, routes, and beat schedule |
| `docs/reference/env.md` | Every `env(...)` read in `config/settings/*.py` |

Regenerate after any change that touches them:

```bash
python manage.py export_documentation_facts
git diff docs/reference/
```

**Commit the regenerated output with the change that caused it.** The diff is the
clearest available summary of what your change did to the system.

Verify nothing drifted:

```bash
python manage.py export_documentation_facts --check
python scripts/check-backlog-references.py
python scripts/check-archive-verbatim.py
```

`--check` exits non-zero on drift. Generated output is deterministic apart from a
timestamp line, which `--check` ignores.

If you find yourself typing a row count, a coverage date, an accuracy, a feature
count, or an artifact version into a hand-written document — **stop**. It belongs
in a generated sheet, and it will be wrong within weeks otherwise.

### Authored — hand-written and reviewed

| File | Owns |
| --- | --- |
| `README.md` | Orientation only: what it is, architecture sketch, quickstart, links. Target under 150 lines |
| `TECHNICAL_GUIDE.md` | Explanation only: contracts, formulas, semantics, rationale. **No counts, dates, or version strings** |
| `docs/reference/api.md` | API contracts the OpenAPI schema cannot express |
| `docs/how-to/*.md` | Procedures, in task order, with the reasoning that makes the order matter |
| `CHANGELOG.md` | What shipped, per release |
| `BACKLOG.md` | **Thin index only**: open GitHub issues, data-gated items, owner decisions, deferred pointers |
| `BACKLOG_ARCHIVE.md` | Verbatim provenance: resolved narratives, measurement evidence, no-action decisions |
| `frontend/README.md` | Frontend architecture and conventions |

### Where a fact goes

| It is… | Put it in |
| --- | --- |
| A number the database knows | generated sheet |
| A formula or threshold in code | `TECHNICAL_GUIDE.md`, citing the module |
| A procedure with an order | `docs/how-to/` |
| A failure mode and its remedy | a runbook under `docs/how-to/` |
| A reason a design is the way it is | `TECHNICAL_GUIDE.md` |
| Something broken or unfinished, with work to do | a **GitHub issue**, indexed from `BACKLOG.md` |
| Something waiting on data or on an owner decision | an issue labelled `blocked`, with the coverage evidence and the restart condition in its body |
| A finished investigation whose numbers must survive it | `BACKLOG_ARCHIVE.md`, verbatim |
| Something that shipped | `CHANGELOG.md` |

`README.md` links; it does not explain. `TECHNICAL_GUIDE.md` explains; it does not
instruct. `docs/how-to/` instructs; it does not justify.

### CHANGELOG structure

Every released version uses the same sections:

```markdown
### version 0.1.N[: short title] [✓ when complete]

**Objective**: one or two sentences on what the release was for.

**Implemented Features**:
- grouped bullets, each naming the files or commands touched

**Current Notes**:
- behaviour changes a reader must know, caveats, known limitations

**Key Files**:
- the paths most worth reading to understand the release

**Focused Coverage Added**:
- test modules added or extended
```

Do not commit a version section that is still a working checklist. Draft audits go
in a GitHub issue or `BACKLOG_ARCHIVE.md` until they are conclusions.

---

## 3. Code conventions

Python is checked by `ruff` (`ruff.toml`, line length 119, currently only the `DTZ` timezone
rules) and CI runs `ruff check apps config scripts`; `pyproject.toml` exists for project
metadata. No formatter and no `mypy` are configured. Style is by consistency with surrounding
code. The frontend has ESLint (`npm run lint`).

Observed Python conventions:

- 4-space indent, single quotes for strings in application code.
- Module-level docstring explaining **why the module exists**, not what each
  function does. `apps/markets/benchmarking.py` is the model.
- `verbose_name` on every model field, wrapped in `gettext_lazy` as `_`.
- `Decimal`, never `float`, for money, prices, probabilities, and ratios. Model
  fields use explicit `max_digits` / `decimal_places`.
- `models.TextChoices` / `IntegerChoices` for every enumerated column.
- Point-in-time lookups use `date__lte=as_of` (or `date <= as_of`) with an
  explicit ordering, never a same-day-only filter, and always behind a freshness
  guard.
- Explicit neutral fallbacks with documented values. Never an implicit `None`
  propagating into arithmetic.
- `db_index=True` on columns that are filtered or joined in hot paths, plus
  explicit `Meta.indexes` and `unique_together` where the combination matters.

When adding a management command:

- Every argument gets `help=` text. It is published verbatim into
  `docs/reference/commands.md`.
- Destructive commands default to **dry run** and require `--execute`.
  `purge_pre_floor_historical_data` and
  `reconcile_suspension_ohlcv_overlaps` are the pattern.
- Long commands accept `--chunk-size-days`, `--checkpoint-file`, and
  `--resume-from-checkpoint`, and write checkpoints under `reports/ops_logs/`.
- Date defaults computed from today are fine — the generator normalises them — but
  prefer an explicit fixed floor (`2010-01-01`) for `--start-date`.

When adding a Celery task:

- Decide the queue deliberately. Long or CPU-heavy work does **not** belong on
  `ops`; add a route in `config/settings/base.py`.
- Set an explicit `soft_time_limit` / `time_limit` if the global 60s / 300s is
  wrong for the task. The override is published into
  `docs/reference/celery.md`.
- Catching an exception and returning a string makes Celery report **success**.
  Either let it raise or make the failure unmistakable in the return value.

---

## 4. Tests

Required for behaviour changes. See [`docs/how-to/testing.md`](docs/how-to/testing.md).

```bash
python manage.py test --keepdb          # backend
cd frontend && npm test                 # frontend
```

Always `--keepdb`. Without it a stale test database triggers an interactive drop
prompt that aborts in any non-interactive shell.

Conventions:

- `django.test.TestCase` with `unittest.mock.patch`. No pytest, no fixtures
  framework.
- Patch collaborators **at the import site**, not the defining module.
- Class names encode the area (`Phase15BacktestTests`,
  `BacktestManagementCommandTests`); add to the matching class.
- Configuration tests read `django.conf.settings` rather than restating expected
  values, so they track the real module.
- Seed rows per test, not per class — ordering must not matter.

Known non-hermetic tests are documented in
[`docs/how-to/testing.md`](docs/how-to/testing.md) §6. Do not add to that list.

---

## 5. Migrations

- One logical schema change per migration.
- Do not rename an existing migration that has been applied anywhere.
- After adding a model field, check whether a backfill is needed to populate
  history. A nullable additive column plus a backfill command is the normal
  pattern — see how `pe_ttm` was introduced alongside `pe`.
- Removing a column that fed a model feature is a **model lifecycle event**, not
  just a migration. Check which artifact generations reference it; see
  [`docs/how-to/retrain.md`](docs/how-to/retrain.md).
- `python manage.py makemigrations --check` should be clean before committing.

---

## 6. Model artifacts

`models/` is **not tracked in git**. `git ls-files models/` returns zero and
`.gitignore:102` has ignored the tree since 2026-10-10. Artifacts live in the MinIO
object store on the NAS (`ARTIFACT_STORE_BACKEND=s3`, bucket `armillary-artifacts`,
versioning on); the local `models/` tree is a retrainable cache.

This section previously said the opposite — "`models/` is tracked in git, 132 files
including `.pkl` and `.pt`" — and instructed committing a new artifact family together
with the registry change that activates it. **Following that instruction would commit
multi-MB binaries into a repository that deliberately stopped carrying them.** The
portability problem it was solving is solved differently now: new artifacts store
`BASE_DIR`-relative paths, and that relative path doubles as the object-store key.

The correct sequence for a new artifact family:

```
python manage.py migrate_artifacts_to_store --execute
python manage.py verify_artifact_store
```

Then commit the **registry** change (and any migration), not the binaries. A fresh
clone repopulates its cache with `sync_artifacts_from_store`.

Consequences to respect:

- Never overwrite an existing artifact directory. Retrain with a new
  `--version-tag`; `(horizon_days, version)` is unique and rollback depends on
  every generation being retained. The object store's versioning is the backstop,
  not a licence to reuse a version key.
- Regenerate `docs/reference/models.md` after any registry change. It is a generated
  sheet and is DB-gated, so CI's `--check` skips it — refresh it locally and commit it.
- Legacy rows written on other hosts (`/app/...`, a Linux home dir, `C:\...`) do not
  resolve. They are inactive; `migrate_artifacts_to_store --normalize-registry`
  rewrites any that map under the current `BASE_DIR`.
- An `ARCHIVED` `ModelVersion` cannot be active, and pinned loaders refuse archived
  versions. Archive rather than delete when retiring a family.

Procedure and ops: `docs/how-to/artifact-store.md`. NAS runbook: HomeServer
`docs/runbooks/minio.md`. Forward-only note: existing git history still carries ~58 MB
of blobs from before the cutover; `.git` simply stops growing one family per retrain.

---

## 7. Definition of done

Before committing:

- [ ] `python manage.py test --keepdb` passes, or new failures are filed as a GitHub
      issue with a cause
- [ ] `cd frontend && npm test` and `npm run lint` pass, if frontend code changed
- [ ] `python manage.py export_documentation_facts --check` passes
- [ ] `python scripts/check-backlog-references.py` passes; `--self-test` shows it can fail, and it deliberately does not police paths quoted inside `BACKLOG_ARCHIVE.md` prose
- [ ] `python scripts/check-archive-verbatim.py` passes — no archived measurement sentence has been reworded (the gate's own control perturbs one and expects a failure)
- [ ] `python manage.py makemigrations --check` reports no changes
- [ ] Generated sheets regenerated and their diff reviewed
- [ ] Authored docs updated where behaviour changed
- [ ] Nothing hand-typed into a generated file
- [ ] No row counts, coverage dates, accuracies, or artifact versions added to
      `README.md` or `TECHNICAL_GUIDE.md`
- [ ] Scratch notes went to an issue or `BACKLOG_ARCHIVE.md`, not into a document
- [ ] Commits split by category, conventional format, body explains why

---

## 8. Getting oriented

Read in this order:

1. [`README.md`](README.md) — the shape of the system
2. [`docs/how-to/local-setup.md`](docs/how-to/local-setup.md) — a running stack
3. [`TECHNICAL_GUIDE.md`](TECHNICAL_GUIDE.md) §1 — the universe contract. Every
   cross-sectional behaviour depends on it
4. [`TECHNICAL_GUIDE.md`](TECHNICAL_GUIDE.md) §2–§3 — stored versus runtime
   features, and why staleness is refused rather than tolerated
5. The generated sheets — current facts
6. [`BACKLOG.md`](BACKLOG.md) — the index of open issues, and
   [`BACKLOG_ARCHIVE.md`](BACKLOG_ARCHIVE.md) for the evidence behind a decision

The single most common mistake is assuming a documented number is current. It
almost never is. Read the generated sheets.
