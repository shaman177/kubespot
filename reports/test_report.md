# KubeSpot Test & Coverage Report

Generated automatically by `scripts/run_checks.py` at 2026-12-16 10:23:41 UTC.

## Check Summary

| Check | Status | Duration (s) |
| --- | --- | ---: |
| Ruff lint | PASS | 0.17 |
| Mypy typecheck (core modules) | PASS | 6.80 |
| Pytest suite + module coverage (>=85%) | PASS | 51.00 |
| Frontend ESLint | PASS | 2.51 |
| Frontend TypeScript (tsc) | PASS | 3.67 |
| Frontend Vitest | PASS | 4.38 |
| Experimental Go (`scheduler-go/`) | SKIPPED (`go` toolchain not installed) | 0.00 |

- **Pytest summary:** `131 passed, 3 deselected, 26 warnings in 48.70s`
- **Frontend Vitest summary:** `Tests  3 passed (3)`

## Core Module Coverage

| Module | Stmts | Miss | Cover |
| --- | ---: | ---: | ---: |
| `backend\app\loops.py` | 61 | 2 | 97% |
| `controller\reclaimer.py` | 245 | 34 | 86% |
| `controller\scheduler.py` | 311 | 31 | 90% |
| `placement.py` | 153 | 19 | 88% |
| `scoring.py` | 85 | 1 | 99% |
| `services\ml\forecaster.py` | 177 | 24 | 86% |
| `services\rag\engine.py` | 184 | 21 | 89% |
| `services\safety\engine.py` | 202 | 20 | 90% |
| `TOTAL` | 1418 | 152 | 89% |

## Key Command Outputs

### Ruff lint (exit 0)

```text
All checks passed!
```

### Mypy typecheck (core modules) (exit 0)

```text
Success: no issues found in 36 source files
```

### Pytest suite + module coverage (>=85%) (exit 0)

```text
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=============================== tests coverage ================================
_______________ coverage: platform win32, python 3.14.4-final-0 _______________

Name                        Stmts   Miss  Cover   Missing
---------------------------------------------------------
backend\app\loops.py           61      2    97%   69, 116
controller\reclaimer.py       245     34    86%   51, 53, 57, 63-69, 80, 82, 85, 106-107, 152, 158, 160, 165, 238-239, 269-270, 318-319, 335, 358-361, 445-454, 542, 545
controller\scheduler.py       311     31    90%   32, 49, 94, 96, 149-152, 350-352, 367, 377, 384, 390-393, 397, 419-420, 477-478, 505-506, 570-590, 637
placement.py                  153     19    88%   73, 91, 102, 121-133, 201, 216, 223
scoring.py                     85      1    99%   141
services\ml\forecaster.py     177     24    86%   127-128, 229-230, 233-236, 295, 331-350, 376-384, 398-400, 404
services\rag\engine.py        184     21    89%   133-142, 152, 164-165, 187-190, 206, 221, 280, 293
services\safety\engine.py     202     20    90%   22, 30, 33, 37-38, 161, 195-196, 241-242, 247-248, 257-258, 260-261, 274-275, 277-278
---------------------------------------------------------
TOTAL                        1418    152    89%
Required test coverage of 85% reached. Total coverage: 89.28%
131 passed, 3 deselected, 26 warnings in 48.70s
```

### Frontend ESLint (exit 0)

```text
> kubespot-frontend@1.0.0 lint
> eslint .
```

### Frontend TypeScript (tsc) (exit 0)

```text
> kubespot-frontend@1.0.0 typecheck
> tsc --noEmit
```

### Frontend Vitest (exit 0)

```text
> kubespot-frontend@1.0.0 test
> vitest --run


 RUN  v2.1.9 D:/kubesopt/frontend

 ✓ src/lib/format.test.ts (2 tests) 3ms
 ✓ src/App.test.tsx (1 test) 170ms

 Test Files  2 passed (2)
      Tests  3 passed (3)
   Start at  15:53:38
   Duration  3.01s (transform 203ms, setup 0ms, collect 1.03s, tests 173ms, environment 1.78s, prepare 1.08s)
```
