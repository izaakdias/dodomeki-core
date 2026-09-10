"""Build the source archive consumed by the optional SageMaker trainer."""

from __future__ import annotations

import argparse
import tarfile
from pathlib import Path


def build(output: Path) -> Path:
    root = Path(__file__).resolve().parents[1]
    output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output, "w:gz") as archive:
        archive.add(root / "scripts/sagemaker_train.py", arcname="train.py")
        archive.add(root / "services/sagemaker/inference.py", arcname="inference.py")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path(".artifacts/sagemaker/training-source.tar.gz"))
    args = parser.parse_args()
    print(build(args.output))
