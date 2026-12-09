# ML runtime pins

The ETF rotation artifacts are only comparable when they were produced by the same
modelling stack. `requirements/base.txt` pins the stack; this sheet records what those pins
resolve to and where the accelerator reality differs from the hope.

## Pinned set (verified 2026-10-27 against the dev venv)

| package | pin |
| :--- | :--- |
| lightgbm | 4.6.0 |
| torch | 2.12.0 |
| scikit-learn | 1.8.0 |
| numpy | 2.4.6 |
| mlflow | 3.12.0 |
| akshare | 1.18.63 |
| tushare | 1.4.29 |
| TA-Lib | 0.6.8 |
| django-celery-beat | 2.9.0 |

The source of truth is `requirements/base.txt`; `PinnedRuntimeTests` refuses a venv whose
installed version of lightgbm / torch / scikit-learn / numpy disagrees with its pin, so a
rebuild cannot silently drift away from the recorded set.

## What the artifacts record

`train_lightgbm.train_walk_forward` and the LSTM artifact metadata both write
`library_versions` (`lightgbm`, `torch`, `numpy`, `scikit-learn`), and every measurement
ledger row carries the same block in its context. A reading whose stack is unknown cannot be
compared with one whose stack is pinned; the field makes that visible instead of implied.

## Accelerators, as measured

- **LightGBM stays on CPU.** The installed wheel has no OpenCL device, so `device=gpu`
  errors; `ETF_LGB_PARAMS` can still select it on a machine that has one. Thread count is
  `ETF_LGB_NUM_THREADS` (default `min(16, cpu_count - 2)`).
- **PyTorch sees a CUDA device in this WSL2 venv.** `torch.cuda.is_available()` is true and
  `torch.version.cuda` is 13.0, so the LSTM can train on the GPU. Record the accelerator next
  to any timing claim: a CPU run and a CUDA run of the same configuration are not
  interchangeable evidence.

## Per-runtime accelerators (owner declaration of 2026-12-09 + measured where possible)

**Owner statement, 2026-12-09: every runtime is assumed to have a GPU with CUDA available.**
Below, that statement is recorded as a *declaration* everywhere except this WSL2 venv, which is
measured. Each row names the command that would verify it on that host.

| runtime | torch / CUDA (LSTM) | LightGBM OpenCL | evidence |
| :--- | :--- | :--- | :--- |
| this WSL2 venv | **measured True**, `torch.version.cuda=13.0`, `torch 2.12.0+cu130` | **none** — `device=gpu` errors | measured 2026-11-19, re-confirmed 2026-12-09 |
| NAS | owner-declared available | unverified (same pinned wheel) | declaration, not measured |
| GitHub CI (`ubuntu-latest`) | no GPU device; CUDA wheels resolve but every op runs on CPU | none | CI runs GPU-less by design |
| Windows worker | owner-declared available | unverified (same pinned wheel) | declaration, not measured |

Verification command (any host):
`.venv/bin/python -c "import torch; print(torch.cuda.is_available(), torch.version.cuda)"`

## Backend requests vs runtime capability (#150 acceptance bullet 2)

The code currently answers this with an **explicit, recorded fallback**, not a silent one:
`_set_lightgbm_runtime_gpu` records the probe's `used_gpu`/`gpu_device_type`, and a `cuda`
request the probe cannot serve switches the reported backend to `cpu_batched`
(`apps/backtest/tasks.py:1656-1668`, `:1869`). Its docstring defends the choice — "the honest
expectation is used_gpu=False with a CPU fallback -- and the report must show that, not hide
it" — and two tests pin it (`test_lightgbm_prediction_map_cuda_matches_cpu_serial`,
`test_lightgbm_matrix_cache_hit_preserves_cuda_backend`).

The issue asks for a **refusal** instead. Implementing one now would reverse that contract,
break the two pinned tests, and contradict the owner's 2026-12-09 statement that CUDA is
available everywhere: the measured absence of an OpenCL device is a property of the
**LightGBM wheel**, not of the GPU. Until the owner chooses between
(a) keep the recorded fallback (recommended), (b) refuse at submission time when the probe
says the requested accelerator is unavailable, or (c) refuse at run start, this sheet only
documents the behaviour and **acceptance bullet 2 stays open**.
