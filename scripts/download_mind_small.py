"""Download the official MIND-small research dataset.

The dataset is not bundled with this repository. MIND is available for
research under Microsoft Research License Terms; review those terms before
using it outside experimentation.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import urllib.request
import zipfile
from pathlib import Path

OFFICIAL_URLS = {
    "train": "https://mind201910small.blob.core.windows.net/release/MINDsmall_train.zip",
    "dev": "https://mind201910small.blob.core.windows.net/release/MINDsmall_dev.zip",
}
RECZOO_URL = "https://huggingface.co/datasets/reczoo/MIND_small_x1/resolve/main/MIND_small_x1.zip"
RECZOO_SHA256 = "5429bae7263208b8e68c1edc31b5a09b8cbea9473df2b1e61d1dc4d8c96586b7"


def download(url: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "dodomeki-mind-adapter/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response, destination.open("wb") as output:
        shutil.copyfileobj(response, output, length=1024 * 1024)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_and_extract(split: str, output_dir: Path, force: bool) -> Path:
    split_dir = output_dir / split
    news_path = split_dir / "news.tsv"
    behaviors_path = split_dir / "behaviors.tsv"
    if news_path.exists() and behaviors_path.exists() and not force:
        print(f"{split}: already present at {split_dir}")
        return split_dir

    archive = output_dir / f"MINDsmall_{split}.zip"
    if force or not archive.exists():
        print(f"downloading {split} from {OFFICIAL_URLS[split]}")
        download(OFFICIAL_URLS[split], archive)
    split_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as compressed:
        compressed.extractall(split_dir)
    print(f"{split}: extracted to {split_dir}")
    return split_dir


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        choices=("official", "reczoo"),
        default="official",
        help="official Microsoft archive or a local-use RecZoo mirror",
    )
    parser.add_argument("--output-dir", type=Path, default=Path(".artifacts/mind-small"))
    parser.add_argument("--sets", nargs="+", choices=sorted(OFFICIAL_URLS), default=["train", "dev"])
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if args.source == "reczoo":
        archive = args.output_dir / "MIND_small_x1.zip"
        if args.force or not archive.exists():
            print(f"downloading RecZoo mirror from {RECZOO_URL}")
            download(RECZOO_URL, archive)
        actual_sha256 = sha256(archive)
        if actual_sha256 != RECZOO_SHA256:
            raise SystemExit(
                f"checksum mismatch for {archive}: expected {RECZOO_SHA256}, got {actual_sha256}"
            )
        print(f"reczoo: verified {archive} ({actual_sha256})")
        print(
            "reczoo: the archive is a local research mirror; it is not bundled or redistributed "
            "by Dodomeki"
        )
        return
    if args.source == "official" and not args.force:
        print("official: Microsoft research archive selected")
    for split in args.sets:
        download_and_extract(split, args.output_dir, args.force)


if __name__ == "__main__":
    main()
