import pytest

from app.search_evaluation import metrics, percentile95


def test_graded_metrics_and_missing_relevant_entity():
    assert metrics(["Q1", "Q2"], {"Q1": 3, "Q2": 2}) == {"recall_at_10": 1, "ndcg_at_10": 1}
    partial = metrics(["Q2"], {"Q1": 3, "Q2": 2})
    assert partial["recall_at_10"] == 0.5
    assert partial["ndcg_at_10"] == pytest.approx(3 / (7 + 3 / 1.584962500721156))
    assert metrics([], {"Q1": 3}) == {"recall_at_10": 0, "ndcg_at_10": 0}
    assert metrics([], {}) == {"recall_at_10": 1, "ndcg_at_10": 1}
    assert metrics(["Q1"], {}) == {"recall_at_10": 0, "ndcg_at_10": 0}


def test_top_ten_and_nearest_rank_percentile():
    assert metrics([f"Q{i}" for i in range(1, 12)], {"Q11": 3})["recall_at_10"] == 0
    assert percentile95(list(range(1, 41))) == 38
