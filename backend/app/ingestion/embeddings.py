"""Pinned local BGE ingestion encoder. No query/search implementation."""

import hashlib
import json
from pathlib import Path
from typing import Any

import httpx

from app.ingestion.contracts import MODEL_REVISION

FILES = ("onnx/model.onnx", "tokenizer.json", "README.md")
REPOSITORY = "BAAI/bge-small-en-v1.5"
EXPECTED_SHA256 = {
    "onnx/model.onnx": "828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35",
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    "README.md": "ddb964361a55c6e5dfca6361615854b260c9c960205d04c7520151aaa1d75837",
}


def download_model(directory: Path, user_agent: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    hashes = {}
    with httpx.Client(
        headers={"User-Agent": user_agent},
        follow_redirects=True,
        timeout=httpx.Timeout(120, connect=10),
    ) as client:
        for name in FILES:
            path = directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            url = f"https://huggingface.co/{REPOSITORY}/resolve/{MODEL_REVISION}/{name}"
            temporary = path.with_suffix(path.suffix + ".partial")
            hasher = hashlib.sha256()
            total = 0
            with client.stream("GET", url) as response, temporary.open("wb") as output:
                response.raise_for_status()
                for block in response.iter_bytes():
                    total += len(block)
                    if total > 150_000_000:
                        raise ValueError("Model artifact exceeds reviewed size ceiling")
                    hasher.update(block)
                    output.write(block)
            if hasher.hexdigest() != EXPECTED_SHA256[name]:
                raise ValueError("Downloaded artifact does not match reviewed SHA256")
            temporary.replace(path)
            hashes[name] = hasher.hexdigest()
    manifest = {"repository": REPOSITORY, "revision": MODEL_REVISION, "sha256": hashes}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


class LocalBGE:
    name = "bge-small-en-v1.5-cls-v1"
    revision = MODEL_REVISION

    def __init__(self, directory: Path):
        import onnxruntime as ort  # type: ignore[import-untyped]
        from tokenizers import Tokenizer

        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        if manifest["revision"] != self.revision or manifest["repository"] != REPOSITORY:
            raise ValueError("Unreviewed model artifact")
        for name in FILES:
            if manifest["sha256"][name] != EXPECTED_SHA256[name]:
                raise ValueError("Unreviewed model checksum")
            if (
                hashlib.sha256((directory / name).read_bytes()).hexdigest()
                != manifest["sha256"][name]
            ):
                raise ValueError("Model artifact integrity check failed")
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.counter = Tokenizer.from_str(self.tokenizer.to_str())
        self.counter.no_truncation()
        self.counter.no_padding()
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(directory / "onnx/model.onnx"), options, providers=["CPUExecutionProvider"]
        )

    def token_count(self, value: str) -> int:
        return len(self.counter.encode(value).ids)

    def encode(self, texts: list[str]) -> list[list[float]]:
        import numpy as np

        if not texts or len(texts) > 8:
            raise ValueError("Embedding batches must contain 1..8 documents")
        # Do not silently truncate evidence. Pipeline chunks before this boundary.
        for text in texts:
            if self.token_count(text) >= 512:
                raise ValueError("Document must be chunked below model token limit")
        encoded = self.tokenizer.encode_batch(texts)
        arrays: dict[str, Any] = {
            "input_ids": np.array([e.ids for e in encoded], dtype=np.int64),
            "attention_mask": np.array([e.attention_mask for e in encoded], dtype=np.int64),
            "token_type_ids": np.array([e.type_ids for e in encoded], dtype=np.int64),
        }
        inputs = {value.name: arrays[value.name] for value in self.session.get_inputs()}
        vectors = self.session.run(None, inputs)[0][:, 0, :]
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
        if vectors.shape != (len(texts), 384) or not np.isfinite(vectors).all():
            raise ValueError("Invalid local embeddings")
        return vectors.tolist()  # type: ignore[no-any-return]
