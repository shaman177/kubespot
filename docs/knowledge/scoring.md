# KubeSopt scoring and tie-breaking

The ML service predicts CPU utilisation five minutes ahead from six features:

- `cpu_now`
- `cpu_1m_ago`
- `cpu_5m_avg`
- `cpu_slope` (derived as `cpu_now - cpu_1m_ago`)
- `ram_avail_mb`
- `pod_count`

Suitability score, where higher is better:

```
(100 - predicted_cpu_5m) + (ram_avail_mb / 120) - (pod_count * 0.5)
```

A node predicted to reach high CPU loses score, a node with more free RAM gains
score, and pod density is penalised. If the ML service is unavailable, KubeSopt
uses the same formula with the current CPU value as the prediction.

When two or more candidates are within 0.05 points of the top score, the
scheduler breaks the tie by preferring the least recently selected node, then the
node with fewer pods, then the lexicographically smaller node name. The choice is
recorded in the `tie_break` field of the decision log.

The shipped model is trained on synthetic telemetry. Its R² of about 0.9908
measures fit to the simulated generator, not real cluster accuracy.
