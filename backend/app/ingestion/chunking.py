"""Parent-prefixed chunks with only the assertions used to render their text."""

import re
from collections.abc import Callable
from dataclasses import dataclass

from app.ingestion.contracts import Candidate
from app.ingestion.normalize import document_parts

CHUNK_TOKENS = 160


@dataclass
class SourcedChunk:
    text: str
    # Candidate source index and assertion key, resolved transactionally at publication.
    references: set[tuple[int, str]]


def sourced_chunks(
    candidate: Candidate, count: Callable[[str], int] | None = None
) -> list[SourcedChunk]:
    count = count or (lambda value: len(value.encode("utf-8")))
    if candidate.sources[0].claims.get("name") != candidate.name:
        raise ValueError("Parent identity must match its source assertion")
    prefix = candidate.name + "\n"
    if count(prefix) >= CHUNK_TOKENS:
        raise ValueError("Parent identity exceeds the chunk budget")
    current = prefix
    refs = {(0, "name")}
    result: list[SourcedChunk] = []
    for value, source, key in document_parts(candidate)[1:]:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", value):
            if not sentence.strip():
                continue
            # Preserve complete sentences where possible. Oversized sentences are
            # exact word excerpts; attribution already discloses shortening/chunking.
            fragments = [sentence]
            if count(prefix + sentence) > CHUNK_TOKENS:
                fragments = []
                fragment = ""
                for word in sentence.split():
                    trial = (fragment + " " + word).strip()
                    if count(prefix + trial) > CHUNK_TOKENS:
                        if not fragment:
                            raise ValueError("Source token exceeds the chunk budget")
                        fragments.append(fragment)
                        fragment = word
                    else:
                        fragment = trial
                if fragment:
                    fragments.append(fragment)
            for fragment in fragments:
                trial = current + (" " if current != prefix else "") + fragment
                if count(trial) > CHUNK_TOKENS and current != prefix:
                    result.append(SourcedChunk(current, refs))
                    current, refs = prefix, {(0, "name")}
                current += (" " if current != prefix else "") + fragment
                if count(current) > CHUNK_TOKENS:
                    raise ValueError("Source fragment exceeds the chunk budget")
                refs.add((source, key))
    if current != prefix:
        result.append(SourcedChunk(current, refs))
    return result or [SourcedChunk(candidate.name, {(0, "name")})]
