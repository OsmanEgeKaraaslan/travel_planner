import json

import pytest

from app.ingestion.contracts import MODEL_REVISION
from app.ingestion.embeddings import EXPECTED_SHA256, REPOSITORY, LocalBGE


def test_model_manifest_cannot_supply_unreviewed_hashes(tmp_path):
    # Integrity fails before ONNX execution; no model or network is needed for this test.
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "repository": REPOSITORY,
                "revision": MODEL_REVISION,
                "sha256": {name: "0" * 64 for name in EXPECTED_SHA256},
            }
        )
    )
    with pytest.raises(ValueError, match="checksum"):
        LocalBGE(tmp_path)


def test_model_download_does_not_forward_wikimedia_contact(monkeypatch):
    import sys

    from app.ingestion import cli

    captured = []
    monkeypatch.setattr(cli, "download_model", lambda directory, agent: captured.append(agent))
    monkeypatch.setattr(
        sys,
        "argv",
        ["ingest", "download-model", "--user-agent", "SyntheticBot/1.0 (test@example.invalid)"],
    )
    assert cli.main() == 0
    assert len(captured) == 1
    assert "test@example.invalid" not in captured[0]
