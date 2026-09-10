"""Generate and evaluate a leakage-safe synthetic dataset for matching.

This validates the training/inference plumbing and the ranking contract. It is
not evidence that the model generalizes to a production domain.
"""

from __future__ import annotations

import argparse
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

from ml.matching.features import similarity
from ml.matching.model import fit_match_model, score_pair

CITIES = ("SP", "RJ", "BH", "POA", "REC", "BSB")
INTERESTS = ("ai", "music", "design", "fintech", "sports", "climate", "books", "games", "food", "travel")
AVAILABILITIES = ("morning", "evening", "weekend")


def _profile(rng: random.Random) -> dict[str, Any]:
    return {
        "city": rng.choice(CITIES),
        "age": rng.randint(22, 48),
        "interests": sorted(rng.sample(INTERESTS, 3)),
        "availability": rng.choice(AVAILABILITIES),
    }


def _latent_compatibility(profile: dict[str, Any], candidate: dict[str, Any]) -> float:
    return round(
        0.35 * similarity(profile["city"], candidate["city"])
        + 0.35 * similarity(profile["interests"], candidate["interests"])
        + 0.15 * similarity(profile["age"], candidate["age"])
        + 0.15 * similarity(profile["availability"], candidate["availability"]),
        6,
    )


def _candidate(rng: random.Random, profile: dict[str, Any], desired_label: int) -> dict[str, Any]:
    """Create a pair around a decision boundary, then keep its latent label."""

    for _ in range(100):
        if desired_label:
            city = profile["city"] if rng.random() < 0.82 else rng.choice(CITIES)
            interests = list(profile["interests"])
            if rng.random() < 0.55:
                interests.pop(rng.randrange(len(interests)))
            interests.append(rng.choice(INTERESTS))
            age = max(18, min(70, profile["age"] + rng.randint(-9, 9)))
            availability = profile["availability"] if rng.random() < 0.82 else rng.choice(AVAILABILITIES)
        else:
            other_cities = [city for city in CITIES if city != profile["city"]]
            city = rng.choice(other_cities) if rng.random() < 0.82 else profile["city"]
            unrelated = [interest for interest in INTERESTS if interest not in profile["interests"]]
            interests = rng.sample(unrelated, 2) + ([rng.choice(profile["interests"])] if rng.random() < 0.18 else [])
            age = max(18, min(70, profile["age"] + rng.choice((-1, 1)) * rng.randint(14, 25)))
            availability = rng.choice([item for item in AVAILABILITIES if item != profile["availability"]])

        candidate = {
            "city": city,
            "age": age,
            "interests": sorted(set(interests)),
            "availability": availability,
        }
        noisy_score = _latent_compatibility(profile, candidate) + rng.uniform(-0.06, 0.06)
        label = int(noisy_score >= 0.52)
        if label == desired_label:
            return candidate
    raise RuntimeError(f"could not generate a stable synthetic {desired_label} example")


def generate_dataset(source_count: int, seed: int, label_noise: float = 0.08) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    source_ids = [f"source_{index:04d}" for index in range(source_count)]
    shuffled = source_ids[:]
    rng.shuffle(shuffled)
    train_sources = set(shuffled[: int(source_count * 0.8)])
    rows: list[dict[str, Any]] = []
    for source_id in source_ids:
        profile = _profile(rng)
        for pair_index in range(6):
            desired_label = pair_index % 2
            candidate = _candidate(rng, profile, desired_label)
            observed_label = desired_label if rng.random() >= label_noise else 1 - desired_label
            rows.append(
                {
                    "split": "train" if source_id in train_sources else "test",
                    "source_id": source_id,
                    "candidate_id": f"{source_id}_candidate_{pair_index}",
                    "profile": profile,
                    "candidate": candidate,
                    "label": observed_label,
                }
            )
    rng.shuffle(rows)
    return rows


def _auc(scores: list[float], labels: list[int]) -> float:
    positives = [score for score, label in zip(scores, labels) if label]
    negatives = [score for score, label in zip(scores, labels) if not label]
    if not positives or not negatives:
        return 0.0
    wins = sum(1.0 if positive > negative else 0.5 if positive == negative else 0.0 for positive in positives for negative in negatives)
    return wins / (len(positives) * len(negatives))


def _average_precision(scores: list[float], labels: list[int]) -> float:
    positive_count = sum(labels)
    if positive_count == 0:
        return 0.0
    ordered = sorted(zip(scores, labels), key=lambda item: item[0], reverse=True)
    hits = 0
    total = 0.0
    for index, (_, label) in enumerate(ordered, start=1):
        if label:
            hits += 1
            total += hits / index
    return total / positive_count


def _ndcg_at_k(rows: list[tuple[float, int]], k: int) -> float:
    def dcg(values: list[int]) -> float:
        return sum((2**value - 1) / math.log2(index + 2) for index, value in enumerate(values))

    ordered = [label for _, label in sorted(rows, key=lambda item: item[0], reverse=True)[:k]]
    ideal = sorted((label for _, label in rows), reverse=True)[:k]
    ideal_dcg = dcg(ideal)
    return dcg(ordered) / ideal_dcg if ideal_dcg else 0.0


def evaluate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    train_rows = [row for row in rows if row["split"] == "train"]
    test_rows = [row for row in rows if row["split"] == "test"]
    model = fit_match_model(
        [{key: row[key] for key in ("profile", "candidate", "label")} for row in train_rows],
        "synthetic-match-v1",
    )

    def scored(rows_to_score: list[dict[str, Any]]) -> tuple[list[float], list[int]]:
        pairs = [score_pair(model, row["profile"], row["candidate"])[0] for row in rows_to_score]
        return pairs, [int(row["label"]) for row in rows_to_score]

    train_scores, train_labels = scored(train_rows)
    test_scores, test_labels = scored(test_rows)
    grouped: dict[str, list[tuple[float, int]]] = defaultdict(list)
    for row, score in zip(test_rows, test_scores):
        grouped[row["source_id"]].append((score, int(row["label"])))
    ndcg = sum(_ndcg_at_k(values, 3) for values in grouped.values()) / len(grouped)
    return {
        "seed": 42,
        "algorithm": model.algorithm,
        "sources": len({row["source_id"] for row in rows}),
        "train_examples": len(train_rows),
        "test_examples": len(test_rows),
        "train_positive_rate": round(sum(train_labels) / len(train_labels), 6),
        "test_positive_rate": round(sum(test_labels) / len(test_labels), 6),
        "train": {
            "accuracy": round(sum((score >= 0.5) == bool(label) for score, label in zip(train_scores, train_labels)) / len(train_labels), 6),
            "roc_auc": round(_auc(train_scores, train_labels), 6),
            "pr_auc": round(_average_precision(train_scores, train_labels), 6),
        },
        "test": {
            "accuracy": round(sum((score >= 0.5) == bool(label) for score, label in zip(test_scores, test_labels)) / len(test_labels), 6),
            "roc_auc": round(_auc(test_scores, test_labels), 6),
            "pr_auc": round(_average_precision(test_scores, test_labels), 6),
            "ndcg_at_3": round(ndcg, 6),
        },
        "warning": "synthetic data validates plumbing and metric computation, not real-world generalization",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=int, default=300)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--label-noise", type=float, default=0.08)
    parser.add_argument("--output", type=Path, default=Path("artifacts/matching/synthetic.jsonl"))
    parser.add_argument("--report", type=Path, default=Path("artifacts/matching/evaluation.json"))
    args = parser.parse_args()
    if args.sources < 20:
        parser.error("--sources must be at least 20")
    if not 0 <= args.label_noise < 0.5:
        parser.error("--label-noise must be in [0, 0.5)")
    rows = generate_dataset(args.sources, args.seed, args.label_noise)
    report = evaluate(rows)
    report["seed"] = args.seed
    report["label_noise"] = args.label_noise
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
