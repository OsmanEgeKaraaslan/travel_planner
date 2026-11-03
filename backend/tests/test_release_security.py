import io
import os

import pytest
from cryptography.exceptions import InvalidTag
from pydantic import ValidationError

from app.config import Settings
from app.release_crypto import MAGIC, authenticated_snapshot, encrypt, plaintext
from app.release_ops import require_empty, restore


def archive(data=b"synthetic private database rows", key=None):
    key = key or os.urandom(32)
    output = io.BytesIO()
    encrypt(io.BytesIO(data), output, key)
    return output.getvalue(), key


def test_encrypted_archive_roundtrip_streaming_and_unique_nonce():
    data = b"synthetic row\n" * 20000
    blob, key = archive(data)
    assert blob.startswith(MAGIC) and data[:100] not in blob
    with authenticated_snapshot(io.BytesIO(blob), key) as snapshot:
        assert b"".join(plaintext(snapshot, key)) == data
    assert archive(data, key)[0] != blob


@pytest.mark.parametrize("change", ["key", "ciphertext", "tag", "header", "truncated"])
def test_bad_archive_never_reaches_restore_destination(tmp_path, monkeypatch, change):
    blob, key = archive()
    if change == "key":
        key = os.urandom(32)
    elif change == "truncated":
        blob = blob[:10]
    else:
        changed = bytearray(blob)
        changed[{"header": 0, "ciphertext": len(MAGIC) + 14, "tag": -1}[change]] ^= 1
        blob = bytes(changed)
    path = tmp_path / "tampered.ctpb"
    path.write_bytes(blob)
    monkeypatch.setattr(
        "app.release_ops.connect",
        lambda _: pytest.fail("Unauthenticated restore connected to destination"),
    )
    with pytest.raises((InvalidTag, ValueError)):
        restore(path, "not-contacted", key)


def test_nonempty_target_is_refused_without_destructive_sql():
    class Database:
        def execute(self, query):
            assert query.startswith("SELECT")
            return self

        def fetchone(self):
            return (1,)

    with pytest.raises(ValueError, match="never overwritten"):
        require_empty(Database())


def test_mounted_secrets_and_ambiguous_configuration(tmp_path, monkeypatch):
    for name in ("DATABASE_URL", "SESSION_SECRET", "DATABASE_URL_FILE", "SESSION_SECRET_FILE"):
        monkeypatch.delenv(name, raising=False)
    database, session = tmp_path / "url", tmp_path / "secret"
    database.write_text("postgresql+psycopg://runtime:synthetic@localhost/test")
    session.write_text("synthetic-mounted-session-" * 3)
    settings = Settings(database_url_file=database, session_secret_file=session, _env_file=None)
    assert settings.database_url.startswith("postgresql+psycopg://runtime:")
    assert "synthetic-mounted-session" not in repr(settings)
    with pytest.raises(ValidationError, match="not both"):
        Settings(
            database_url="postgresql+psycopg://localhost/test",
            database_url_file=database,
            session_secret_file=session,
            _env_file=None,
        )
    with pytest.raises(ValidationError, match="Mounted secret unavailable"):
        Settings(
            database_url_file=tmp_path / "missing", session_secret_file=session, _env_file=None
        )
