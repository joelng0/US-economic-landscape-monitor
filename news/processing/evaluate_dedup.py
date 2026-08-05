"""
news/processing/evaluate_dedup.py — scores dedup.py's two clustering
implementations against labeled, human-verified ground truth.

Two ground-truth sets (ground_truth_*.json), each 200 real articles carrying
a human-reviewed "true_cluster_id". Metrics from sklearn.metrics.cluster:
adjusted_rand_score (chance-corrected pairwise agreement), homogeneity (low =
false merges), completeness (low = false splits), v_measure (their harmonic
mean). Background + results: DEVLOG.md 2026-07-17/18.
"""

import json
from pathlib import Path

from sklearn.metrics.cluster import adjusted_rand_score, homogeneity_completeness_v_measure

from news.processing.dedup import dedup_articles, leader_cluster_articles

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
GROUND_TRUTH_SETS = {
    "geopolitical_conflict": Path(__file__).resolve().parent / "ground_truth_geopolitical_conflict.json",
    "monetary_policy": Path(__file__).resolve().parent / "ground_truth_monetary_policy.json",
}


def load_ground_truth(path: Path) -> tuple[list[dict], list[str]]:
    with open(path, "r", encoding="utf-8") as f:
        records = json.load(f)
    articles = [{k: v for k, v in r.items() if k != "true_cluster_id"} for r in records]
    true_labels = [r["true_cluster_id"] for r in records]
    return articles, true_labels


def clusters_to_labels(articles: list[dict], clusters: list[list[dict]]) -> list[int]:
    """Convert list[list[dict]] clusters to one integer label per article,
    matched by object identity (both clusterers preserve the original dicts).
    """
    id_to_label = {}
    for label, cluster in enumerate(clusters):
        for a in cluster:
            id_to_label[id(a)] = label
    return [id_to_label[id(a)] for a in articles]


def evaluate(name: str, predicted_labels: list[int], true_labels: list[str]) -> None:
    ari = adjusted_rand_score(true_labels, predicted_labels)
    homogeneity, completeness, v_measure = homogeneity_completeness_v_measure(
        true_labels, predicted_labels
    )
    n_predicted = len(set(predicted_labels))
    n_true = len(set(true_labels))
    print(f"[{name}] {n_predicted} predicted clusters (ground truth: {n_true})")
    print(f"  adjusted_rand_score: {ari:.4f}")
    print(f"  homogeneity:         {homogeneity:.4f}  (low = false merges / chaining)")
    print(f"  completeness:        {completeness:.4f}  (low = false splits)")
    print(f"  v_measure:           {v_measure:.4f}")
    print()


if __name__ == "__main__":
    for bucket_name, path in GROUND_TRUTH_SETS.items():
        articles, true_labels = load_ground_truth(path)
        print(f"=== {bucket_name} ===")
        print(f"Evaluating against {len(articles)} labeled real articles "
              f"({len(set(true_labels))} true stories)\n")

        linkage_clusters = dedup_articles(articles)
        linkage_labels = clusters_to_labels(articles, linkage_clusters)
        evaluate("dedup_articles (linkage)", linkage_labels, true_labels)

        leader_clusters = leader_cluster_articles(articles)
        leader_labels = clusters_to_labels(articles, leader_clusters)
        evaluate("leader_cluster_articles (centroid)", leader_labels, true_labels)
