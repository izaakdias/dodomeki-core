"""Adapt MIND-small impressions into Dodomeki match examples and evaluate them."""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from ml.matching.model import fit_match_model, score_pair

TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)


def _tokens(text: str, limit: int = 40) -> list[str]:
    return TOKEN_RE.findall(text.lower())[:limit]


def _entity_ids(value: str) -> list[str]:
    if "^" in value:
        return [item.lower() for item in value.split("^") if item][:40]
    try:
        entities = json.loads(value) if value else []
    except json.JSONDecodeError:
        return []
    if not isinstance(entities, list):
        return []
    result: list[str] = []
    for entity in entities:
        if isinstance(entity, dict):
            identifier = entity.get("WikidataId") or entity.get("Label")
            if identifier:
                result.append(str(identifier).lower())
    return result[:40]


def load_news(path: Path) -> dict[str, dict[str, Any]]:
    news: dict[str, dict[str, Any]] = {}
    with path.open(encoding="utf-8") as file:
        for line in file:
            fields = line.rstrip("\n").split("\t")
            if len(fields) < 7:
                continue
            if len(fields) >= 8:
                news_id, category, subcategory, title, abstract, _url, title_entities, abstract_entities = fields[:8]
            else:
                news_id, category, subcategory, title_entities, abstract_entities, title, abstract = fields[:7]
            news[news_id] = {
                "categories": [category] if category else [],
                "subcategories": [subcategory] if subcategory else [],
                "title_terms": _tokens(title),
                "entities": _entity_ids(title_entities) + _entity_ids(abstract_entities),
                "title": title,
                "abstract": abstract,
            }
    return news


def _history_values(value: str) -> list[str]:
    return [item for item in re.split(r"[\s^]+", value) if item]


def _profile_from_history(
    history: str,
    news: dict[str, dict[str, Any]],
    category_history: str = "",
    subcategory_history: str = "",
) -> dict[str, Any]:
    categories: list[str] = []
    subcategories: list[str] = []
    terms: list[str] = []
    entities: list[str] = []
    history_ids = _history_values(history)
    for news_id in history_ids:
        item = news.get(news_id)
        if not item:
            continue
        categories.extend(item["categories"])
        subcategories.extend(item["subcategories"])
        terms.extend(item["title_terms"])
        entities.extend(item["entities"])
    if not categories:
        categories.extend(_history_values(category_history))
    if not subcategories:
        subcategories.extend(_history_values(subcategory_history))
    return {
        "categories": sorted(set(categories)),
        "subcategories": sorted(set(subcategories)),
        "title_terms": [term for term, _ in Counter(terms).most_common(40)],
        "entities": sorted(set(entities))[:40],
    }


def _candidate_from_row(row: dict[str, str], news: dict[str, dict[str, Any]]) -> dict[str, Any]:
    candidate = news.get(row["news_id"], {})
    categories = candidate.get("categories") or ([row["cat"]] if row.get("cat") else [])
    subcategories = candidate.get("subcategories") or ([row["sub_cat"]] if row.get("sub_cat") else [])
    title_terms = list(candidate.get("title_terms", []))
    entities = list(candidate.get("entities", [])) or _entity_ids(row.get("title_entities", ""))
    entities.extend(_entity_ids(row.get("abstract_entities", "")))
    return {
        "categories": categories,
        "subcategories": subcategories,
        "title_terms": title_terms,
        "entities": sorted(set(entities))[:40],
    }


def load_impressions(
    split_dir: Path,
    split: str,
    max_impressions: int | None = None,
) -> list[dict[str, Any]]:
    news = load_news(split_dir / "news.tsv")
    rows: list[dict[str, Any]] = []
    with (split_dir / "behaviors.tsv").open(encoding="utf-8") as file:
        for impression_index, line in enumerate(file):
            if max_impressions is not None and impression_index >= max_impressions:
                break
            fields = line.rstrip("\n").split("\t")
            if len(fields) < 5:
                continue
            impression_id, user_id, timestamp, history, impressions = fields[:5]
            profile = _profile_from_history(history, news)
            for impression in impressions.split():
                try:
                    news_id, label_text = impression.rsplit("-", 1)
                    label = int(label_text)
                except ValueError:
                    continue
                candidate = news.get(news_id)
                if candidate is None:
                    continue
                rows.append(
                    {
                        "split": split,
                        "source_id": user_id,
                        "request_id": impression_id,
                        "candidate_id": news_id,
                        "timestamp": timestamp,
                        "profile": profile,
                        "candidate": {
                            "categories": candidate["categories"],
                            "subcategories": candidate["subcategories"],
                            "title_terms": candidate["title_terms"],
                            "entities": candidate["entities"],
                        },
                        "label": label,
                    }
                )
    return rows


def load_reczoo_impressions(
    archive_path: Path,
    split: str,
    max_impressions: int | None = None,
) -> list[dict[str, Any]]:
    """Read the RecZoo MIND-small mirror without expanding its multi-GB CSVs."""

    csv_name = "train.csv" if split == "train" else "valid.csv"
    rows: list[dict[str, Any]] = []
    profile_cache: dict[tuple[str, str, str], dict[str, Any]] = {}
    with ZipFile(archive_path) as archive:
        with archive.open("news_corpus.tsv") as raw_news:
            news = load_news_stream(io.TextIOWrapper(raw_news, encoding="utf-8"))
        with archive.open(csv_name) as raw_rows:
            reader = csv.DictReader(io.TextIOWrapper(raw_rows, encoding="utf-8"))
            seen_requests: set[tuple[str, str]] = set()
            for row in reader:
                request_key = (row["user_id"], row["imp_id"])
                if request_key not in seen_requests:
                    if max_impressions is not None and len(seen_requests) >= max_impressions:
                        break
                    seen_requests.add(request_key)
                cache_key = (row.get("news_his", ""), row.get("cat_his", ""), row.get("subcat_his", ""))
                profile = profile_cache.get(cache_key)
                if profile is None:
                    profile = _profile_from_history(
                        row.get("news_his", ""),
                        news,
                        row.get("cat_his", ""),
                        row.get("subcat_his", ""),
                    )
                    profile_cache[cache_key] = profile
                rows.append(
                    {
                        "split": split,
                        "source_id": row["user_id"],
                        "request_id": f"{split}:{row['imp_id']}:{row['user_id']}",
                        "candidate_id": row["news_id"],
                        "timestamp": row.get("hour", ""),
                        "profile": profile,
                        "candidate": _candidate_from_row(row, news),
                        "label": int(row["click"]),
                    }
                )
    return rows


def load_news_stream(stream: io.TextIOBase) -> dict[str, dict[str, Any]]:
    news: dict[str, dict[str, Any]] = {}
    reader = csv.DictReader(stream, delimiter="\t")
    for row in reader:
        news_id = row.get("news_id", "")
        if not news_id:
            continue
        news[news_id] = {
            "categories": [row["cat"]] if row.get("cat") else [],
            "subcategories": [row["sub_cat"]] if row.get("sub_cat") else [],
            "title_terms": _tokens(row.get("title", "")),
            "entities": _entity_ids(row.get("title_entities", ""))
            + _entity_ids(row.get("abstract_entities", "")),
        }
    return news


def load_split(
    data_dir: Path,
    split: str,
    max_impressions: int | None,
) -> tuple[list[dict[str, Any]], str]:
    official_dir = data_dir / split
    if (official_dir / "news.tsv").exists() and (official_dir / "behaviors.tsv").exists():
        return load_impressions(official_dir, split, max_impressions), "official-mind-small"
    mirror = data_dir / "MIND_small_x1.zip"
    if mirror.exists():
        return load_reczoo_impressions(mirror, split, max_impressions), "reczoo-mind-small-x1"
    return [], "unknown"


def _auc(scores: list[float], labels: list[int]) -> float:
    positive_count = sum(labels)
    negative_count = len(labels) - positive_count
    if not positive_count or not negative_count:
        return 0.0
    rank_sum = 0.0
    index = 0
    ordered = sorted(zip(scores, labels), key=lambda item: item[0])
    while index < len(ordered):
        score = ordered[index][0]
        tie_end = index + 1
        while tie_end < len(ordered) and ordered[tie_end][0] == score:
            tie_end += 1
        average_rank = (index + 1 + tie_end) / 2
        rank_sum += average_rank * sum(item_label for _, item_label in ordered[index:tie_end])
        index = tie_end
    return (rank_sum - positive_count * (positive_count + 1) / 2) / (positive_count * negative_count)


def _average_precision(scores: list[float], labels: list[int]) -> float:
    positive_count = sum(labels)
    if not positive_count:
        return 0.0
    ordered = sorted(zip(scores, labels), key=lambda item: item[0], reverse=True)
    hits = 0
    total = 0.0
    for index, (_, label) in enumerate(ordered, start=1):
        if label:
            hits += 1
            total += hits / index
    return total / positive_count


def _mrr(rows: list[tuple[float, int]]) -> float:
    ordered = sorted(rows, key=lambda item: item[0], reverse=True)
    for index, (_, label) in enumerate(ordered, start=1):
        if label:
            return 1.0 / index
    return 0.0


def _ndcg(rows: list[tuple[float, int]], k: int) -> float:
    def dcg(labels: list[int]) -> float:
        return sum((2**label - 1) / math.log2(index + 2) for index, label in enumerate(labels))

    ordered = [label for _, label in sorted(rows, key=lambda item: item[0], reverse=True)[:k]]
    ideal = sorted((label for _, label in rows), reverse=True)[:k]
    denominator = dcg(ideal)
    return dcg(ordered) / denominator if denominator else 0.0


def evaluate(train_rows: list[dict[str, Any]], test_rows: list[dict[str, Any]]) -> dict[str, Any]:
    model = fit_match_model(
        [{key: row[key] for key in ("profile", "candidate", "label")} for row in train_rows],
        "mind-small-match-v1",
    )
    scores = [score_pair(model, row["profile"], row["candidate"])[0] for row in test_rows]
    labels = [int(row["label"]) for row in test_rows]
    by_request: dict[str, list[tuple[float, int]]] = defaultdict(list)
    for row, score in zip(test_rows, scores):
        by_request[row["request_id"]].append((score, int(row["label"])))
    return {
        "algorithm": model.algorithm,
        "model_version": model.version,
        "train_examples": len(train_rows),
        "test_examples": len(test_rows),
        "train_positive_rate": round(sum(int(row["label"]) for row in train_rows) / len(train_rows), 6),
        "test_positive_rate": round(sum(labels) / len(labels), 6),
        "test": {
            "roc_auc": round(_auc(scores, labels), 6),
            "pr_auc": round(_average_precision(scores, labels), 6),
            "mrr": round(sum(_mrr(rows) for rows in by_request.values()) / len(by_request), 6),
            "ndcg_at_5": round(sum(_ndcg(rows, 5) for rows in by_request.values()) / len(by_request), 6),
            "ndcg_at_10": round(sum(_ndcg(rows, 10) for rows in by_request.values()) / len(by_request), 6),
        },
        "requests": len(by_request),
        "warning": "MIND is a news recommendation benchmark; results validate ranking adaptation, not every match domain",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path(".artifacts/mind-small"))
    parser.add_argument("--max-impressions", type=int, default=10_000)
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="optional local JSONL path; omit to avoid materializing derived research data",
    )
    parser.add_argument("--report", type=Path, default=Path("artifacts/matching/mind_small_evaluation.json"))
    args = parser.parse_args()
    train_rows, train_source = load_split(args.data_dir, "train", args.max_impressions)
    dev_rows, dev_source = load_split(args.data_dir, "dev", args.max_impressions)
    if not train_rows or not dev_rows:
        parser.error(
            "MIND data not found or empty; run scripts/download_mind_small.py "
            "or provide the official extracted files"
        )
    report = evaluate(train_rows, dev_rows)
    report["source"] = train_source if train_source == dev_source else f"{train_source}+{dev_source}"
    args.report.parent.mkdir(parents=True, exist_ok=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        rows = [*train_rows, *dev_rows]
        args.output.write_text(
            "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8"
        )
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
