"""JSON-only checkpoints in an isolated schema; setup is maintenance-only."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row


class JsonOnly:
    def dumps_typed(self, obj: Any) -> tuple[str, bytes]:
        return "json", json.dumps(obj, allow_nan=False).encode()

    def loads_typed(self, data: tuple[str, bytes]) -> Any:
        if data[0] != "json":
            raise ValueError("Only JSON checkpoint values are allowed")
        return json.loads(data[1])


@contextmanager
def saver(url: str) -> Iterator[PostgresSaver]:
    with psycopg.connect(
        url.replace("postgresql+psycopg:", "postgresql:", 1),
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
        options="-c search_path=graph_checkpoints,public -c statement_timeout=3000",
        connect_timeout=3,
    ) as connection:
        yield PostgresSaver(connection, serde=JsonOnly())
