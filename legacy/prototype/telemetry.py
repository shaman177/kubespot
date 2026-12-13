"""Reproducible synthetic telemetry used to train the KubeSopt CPU predictor.

The generator is intentionally separate from training so the dataset can be
regenerated, inspected, or replaced with a real Prometheus export.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from scoring import FEATURE_NAMES

DEFAULT_SAMPLES = 6000
DEFAULT_SEED = 42


def generate_dataset(n_samples: int = DEFAULT_SAMPLES, seed: int = DEFAULT_SEED) -> pd.DataFrame:
    """Simulate node states with base load, momentum, RAM and pod density.

    Target: CPU utilisation five minutes in the future.
    """
    rng = np.random.default_rng(seed)

    cpu_5m_avg = rng.uniform(5.0, 75.0, n_samples)
    trend = rng.normal(0.0, 4.5, n_samples)

    cpu_1m_ago = np.clip(
        cpu_5m_avg + trend * 0.6 + rng.normal(0, 1.5, n_samples), 1.0, 98.0
    )
    cpu_now = np.clip(
        cpu_1m_ago + trend * 0.8 + rng.normal(0, 1.5, n_samples), 1.0, 99.0
    )

    cpu_slope = cpu_now - cpu_1m_ago
    ram_avail_mb = np.clip(
        8192 - (cpu_now * 55) + rng.normal(0, 400, n_samples), 256, 8000
    )
    pod_count = np.clip(
        np.round((cpu_now / 6.0) + rng.integers(1, 5, n_samples)), 1, 30
    )

    congestion_penalty = np.where(cpu_now > 65.0, (cpu_now - 65.0) * 0.35, 0.0)
    future_cpu_5m = np.clip(
        cpu_now
        + (cpu_slope * 1.4)
        + (pod_count * 0.25)
        + congestion_penalty
        + rng.normal(0, 2.2, n_samples),
        1.0,
        100.0,
    )

    frame = pd.DataFrame(
        {
            "cpu_now": cpu_now,
            "cpu_1m_ago": cpu_1m_ago,
            "cpu_5m_avg": cpu_5m_avg,
            "cpu_slope": cpu_slope,
            "ram_avail_mb": ram_avail_mb,
            "pod_count": pod_count,
            "future_cpu_5m": future_cpu_5m,
        }
    )
    return frame[FEATURE_NAMES + ["future_cpu_5m"]]


def main() -> None:
    from config import settings

    output = settings.root / "cluster_telemetry.csv"
    frame = generate_dataset()
    frame.to_csv(output, index=False)
    print(f"Wrote {len(frame)} rows to {output}")


if __name__ == "__main__":
    main()
