"""Train the local champion and emit a portable SageMaker model.tar.gz."""

from __future__ import annotations

import argparse
import json
import pickle
import tarfile
import tempfile
from pathlib import Path

from ml.churn.train import train_dataset


def build(dataset: Path, output: Path) -> dict[str, str]:
    with tempfile.TemporaryDirectory(prefix="predictive-sagemaker-") as temp_dir:
        artifact_dir = Path(temp_dir) / "model"
        metadata = train_dataset(dataset, artifact_dir)
        champion = metadata["champion"]
        if champion != "logistic_regression":
            raise RuntimeError("portable SageMaker artifact currently requires logistic_regression")
        with (artifact_dir / "logistic_regression.pkl").open("rb") as file:
            pipeline = pickle.load(file)
        scaler = pipeline.named_steps["standardscaler"]
        classifier = pipeline.named_steps["logisticregression"]
        model = {
            "model_name": "churn",
            "model_version": metadata["model_version"],
            "feature_columns": metadata["models"][champion]["feature_columns"],
            "means": [float(value) for value in scaler.mean_],
            "scales": [float(value) for value in scaler.scale_],
            "coefficients": [float(value) for value in classifier.coef_[0]],
            "intercept": float(classifier.intercept_[0]),
        }
        bundle = Path(temp_dir) / "bundle"
        bundle.mkdir()
        (bundle / "model.json").write_text(json.dumps(model, indent=2), encoding="utf-8")
        inference = Path(__file__).resolve().parents[1] / "services/sagemaker/inference.py"
        (bundle / "inference.py").write_text(inference.read_text(encoding="utf-8"), encoding="utf-8")
        output.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(output, "w:gz") as archive:
            archive.add(bundle / "model.json", arcname="model.json")
            archive.add(bundle / "inference.py", arcname="inference.py")
    return {"model_version": model["model_version"], "artifact": str(output)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=Path("/private/tmp/predictive-synthetic.csv"))
    parser.add_argument("--output", type=Path, default=Path(".artifacts/sagemaker/churn-model.tar.gz"))
    args = parser.parse_args()
    if not args.dataset.exists():
        from ml.churn.synthetic import write_csv

        write_csv(args.dataset, users=10_000)
    print(json.dumps(build(args.dataset, args.output), indent=2))


if __name__ == "__main__":
    main()
