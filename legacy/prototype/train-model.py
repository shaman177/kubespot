"""Train the XGBoost 5-minute CPU predictor and write model metadata."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import joblib
import numpy as np
from sklearn.metrics import mean_squared_error, r2_score
from sklearn.model_selection import train_test_split
from xgboost import XGBRegressor

from config import settings
from scoring import FEATURE_NAMES
from telemetry import DEFAULT_SAMPLES, DEFAULT_SEED, generate_dataset

MODEL_VERSION = "xgboost-v1"


def main() -> None:
    print("Generating cluster workload telemetry dataset...")
    frame = generate_dataset(DEFAULT_SAMPLES, DEFAULT_SEED)
    csv_path = settings.root / "cluster_telemetry.csv"
    frame.to_csv(csv_path, index=False)
    print(f"Dataset written to {csv_path} ({len(frame)} rows)")

    x = frame[FEATURE_NAMES]
    y = frame["future_cpu_5m"]
    x_train, x_test, y_train, y_test = train_test_split(
        x, y, test_size=0.2, random_state=42
    )

    print("Training XGBoost Regressor...")
    model = XGBRegressor(
        n_estimators=150,
        max_depth=5,
        learning_rate=0.08,
        subsample=0.85,
        random_state=42,
    )
    model.fit(x_train, y_train)

    predictions = model.predict(x_test)
    rmse = float(np.sqrt(mean_squared_error(y_test, predictions)))
    r2 = float(r2_score(y_test, predictions))

    print("\n--- Model Evaluation Results ---")
    print(f"RMSE (prediction error): {rmse:.2f}% CPU")
    print(f"R2 score (accuracy):     {r2:.4f}")

    joblib.dump(model, settings.model_path)
    meta = {
        "model_version": MODEL_VERSION,
        "trained_at": datetime.now(UTC).isoformat(),
        "dataset": "synthetic",
        "rows": int(len(frame)),
        "seed": DEFAULT_SEED,
        "features": FEATURE_NAMES,
        "target": "future_cpu_5m",
        "rmse_cpu_percent": round(rmse, 4),
        "r2": round(r2, 6),
    }
    settings.model_meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(f"Saved model to {settings.model_path}")
    print(f"Saved metadata to {settings.model_meta_path}")


if __name__ == "__main__":
    main()
