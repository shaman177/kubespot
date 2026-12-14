# KubeSpot Evaluation Report

Generated from stored PostgreSQL `evaluation_runs` rows at 2026-12-14 12:17:48 UTC.
Scenario: `batch_fill_plus_critical_reclaim` (3 batch pods @ `5500m` CPU + 1 critical pod @ `4000m` CPU on 3-worker Kind cluster).

## Summary (Mean and Full Spread Across All Repeats)

| Metric | Default kube-scheduler | KubeSpot |
| --- | --- | --- |
| Repeats | 3 | 3 |
| Node CPU util avg | 14.04 % (min 6.99, max 18.68) | 22.80 % (min 18.38, max 27.09) |
| Node memory util avg | 30.58 % (min 30.52, max 30.63) | 30.53 % (min 30.47, max 30.61) |
| Idle worker CPU capacity used | 45.83 % (min 0.00, max 68.75) | 62.50 % |
| Critical deadline miss rate | 100.0 % | 0.0 % |
| Critical scheduling latency | — | 10625.7 ms (min 8618.9, max 12644.2) |
| Reclamation duration | — | 3145.1 ms (min 2386.2, max 3919.8) |
| Forecast CPU MAE | — | 2.938 % (min 2.933, max 2.941) |
| Forecast CPU RMSE | — | 3.910 % (min 3.910, max 3.911) |
| Forecast Mem MAE | — | 0.918 % (min 0.910, max 0.933) |
| Forecast Mem RMSE | — | 1.038 % (min 1.033, max 1.048) |

## Individual Recorded Runs

| Run ID | Scheduler | Repeat | Idle Cap Used (%) | Deadline Miss (%) | Prod Latency (ms) | Reclaim (ms) | CPU MAE (%) | Critical Node |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `eval-default-r1-b6be6b49` | `default` | 1 | 0.00 | 100.0 | — | — | — | `pending` |
| `eval-default-r2-fb497af2` | `default` | 2 | 68.75 | 100.0 | — | — | — | `pending` |
| `eval-default-r3-b7bc1e4d` | `default` | 3 | 68.75 | 100.0 | — | — | — | `pending` |
| `eval-kubespot-r1-1ede7cc4` | `kubespot` | 1 | 62.50 | 0.0 | 8618.9 | 3919.8 | 2.941 | `kubespot-cluster-worker3` |
| `eval-kubespot-r2-04f7f0ef` | `kubespot` | 2 | 62.50 | 0.0 | 12644.2 | 3129.2 | 2.941 | `kubespot-cluster-worker2` |
| `eval-kubespot-r3-15788296` | `kubespot` | 3 | 62.50 | 0.0 | 10613.9 | 2386.2 | 2.933 | `kubespot-cluster-worker3` |
