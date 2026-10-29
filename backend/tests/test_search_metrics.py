import pytest

from app.retrieval_quality import metrics, percentile95


def test_graded_metrics_and_missing_relevant_entity():
    complete = metrics(["Q1", "Q2"], {"Q1": 3, "Q2": 2})
    assert complete["recall_at_10"] == complete["ndcg_at_10"] == 1
    assert complete["mrr_at_10"] == complete["hit_rate_at_10"] == 1
    assert complete["precision_at_10"] == 0.2
    assert complete["returned_precision"] == 1
    partial = metrics(["Q2"], {"Q1": 3, "Q2": 2})
    assert partial["recall_at_10"] == 0.5
    assert partial["ndcg_at_10"] == pytest.approx(3 / (7 + 3 / 1.584962500721156))
    assert metrics([], {"Q1": 3})["recall_at_10"] == 0
    assert metrics([], {})["recall_at_10"] is None
    assert metrics([], {})["abstention_accuracy"] == 1
    assert metrics(["Q1"], {})["abstention_accuracy"] == 0
    assert metrics(["Q9", "Q1"], {"Q1": 3})["mrr_at_10"] == 0.5
    with pytest.raises(ValueError, match="Duplicate"):
        metrics(["Q1", "Q1"], {"Q1": 3})


def test_top_ten_and_nearest_rank_percentile():
    assert metrics([f"Q{i}" for i in range(1, 12)], {"Q11": 3})["recall_at_10"] == 0
    assert percentile95(list(range(1, 41))) == 38
