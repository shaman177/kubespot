from scoring import FEATURE_NAMES
from telemetry import generate_dataset


def test_dataset_shape_and_columns():
    frame = generate_dataset(n_samples=200, seed=7)
    assert len(frame) == 200
    assert list(frame.columns) == FEATURE_NAMES + ["future_cpu_5m"]


def test_dataset_is_deterministic():
    first = generate_dataset(n_samples=50, seed=11)
    second = generate_dataset(n_samples=50, seed=11)
    assert first.equals(second)


def test_target_is_bounded():
    frame = generate_dataset(n_samples=200, seed=3)
    assert frame["future_cpu_5m"].between(1.0, 100.0).all()
    assert (frame["cpu_slope"] == frame["cpu_now"] - frame["cpu_1m_ago"]).all()
