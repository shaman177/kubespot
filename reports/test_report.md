# KubeSpot Test & Coverage Report

Generated automatically by `scripts/run_checks.py` at 2026-12-27 18:09:58 UTC.

## Check Summary

| Check | Status | Duration (s) |
| --- | --- | ---: |
| Ruff lint | PASS | 1.08 |
| Mypy typecheck (core modules) | PASS | 25.55 |
| Pytest suite + module coverage (>=85%) | PASS | 89.88 |
| Frontend ESLint | PASS | 4.03 |
| Frontend TypeScript (tsc) | PASS | 8.87 |
| Frontend Vitest | PASS | 7.07 |
| Experimental Go (`scheduler-go/`) | SKIPPED (`go` toolchain not installed) | 0.00 |

- **Pytest summary:** `138 passed, 3 deselected, 28 warnings in 85.49s (0:01:25)`
- **Frontend Vitest summary:** `Tests  3 passed (3)`

## Core Module Coverage

| Module | Stmts | Miss | Cover |
| --- | ---: | ---: | ---: |
| `backend\app\loops.py` | 64 | 2 | 97% |
| `controller\reclaimer.py` | 252 | 34 | 87% |
| `controller\scheduler.py` | 331 | 34 | 90% |
| `placement.py` | 153 | 19 | 88% |
| `scoring.py` | 85 | 1 | 99% |
| `services\ml\forecaster.py` | 329 | 42 | 87% |
| `services\rag\engine.py` | 184 | 21 | 89% |
| `services\safety\engine.py` | 202 | 20 | 90% |
| `TOTAL` | 1600 | 173 | 89% |

## Key Command Outputs

### Ruff lint (exit 0)

```text
All checks passed!
```

### Mypy typecheck (core modules) (exit 0)

```text
Success: no issues found in 37 source files
```

### Pytest suite + module coverage (>=85%) (exit 0)

```text
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=============================== tests coverage ================================
_______________ coverage: platform win32, python 3.14.4-final-0 _______________

Name                        Stmts   Miss  Cover   Missing
---------------------------------------------------------
backend\app\loops.py           64      2    97%   70, 134
controller\reclaimer.py       252     34    87%   51, 53, 57, 63-69, 80, 82, 85, 106-107, 152, 158, 160, 165, 238-239, 269-270, 318-319, 335, 358-361, 472-481, 617, 620
controller\scheduler.py       331     34    90%   32, 49, 96-97, 137, 139, 192-195, 393-395, 410, 420, 427, 433-436, 440, 462-463, 520-521, 548-549, 660-692, 769
placement.py                  153     19    88%   73, 91, 102, 121-133, 201, 216, 223
scoring.py                     85      1    99%   141
services\ml\forecaster.py     329     42    87%   111, 113, 117-118, 135, 160-164, 203, 230-231, 247-248, 363-364, 367-370, 474-493, 545, 548, 583, 604, 620-628, 642-644, 648, 659-660
services\rag\engine.py        184     21    89%   133-142, 152, 164-165, 187-190, 206, 221, 280, 293
services\safety\engine.py     202     20    90%   22, 30, 33, 37-38, 161, 195-196, 241-242, 247-248, 257-258, 260-261, 274-275, 277-278
---------------------------------------------------------
TOTAL                        1600    173    89%
Required test coverage of 85% reached. Total coverage: 89.19%
138 passed, 3 deselected, 28 warnings in 85.49s (0:01:25)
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

 ✓ src/lib/format.test.ts (2 tests) 6ms
 ✓ src/App.test.tsx (1 test) 248ms

 Test Files  2 passed (2)
      Tests  3 passed (3)
   Start at  23:39:53
   Duration  5.36s (transform 388ms, setup 0ms, collect 1.45s, tests 255ms, environment 4.25s, prepare 435ms)
```
