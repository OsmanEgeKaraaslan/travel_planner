"""Independent offline checks of returned filters and stored evidence provenance."""

import math

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.ingestion.contracts import digest
from app.knowledge import (
    DocumentEvidence,
    EntityTag,
    SemanticDocument,
    SourceAssertion,
    SourceRecord,
)
from app.models import Destination, DestinationPlace, Place
from app.search_contracts import DestinationSearch, PlaceSearch, SearchResponse


def audit_results(
    request: PlaceSearch | DestinationSearch,
    result: SearchResponse,
    sessions: sessionmaker[Session],
) -> tuple[int, int]:
    filters = evidence = 0
    expected_kind = "place" if isinstance(request, PlaceSearch) else "destination"
    filters += int(result.kind != expected_kind)
    evidence += int(result.evidence_tokens > 6000)
    evidence += len(result.results) - len({hit.id for hit in result.results})
    with sessions() as db:
        for hit in result.results:
            bad = hit.id in request.exclude_ids
            stored = (
                db.get(Place, hit.id) if expected_kind == "place" else db.get(Destination, hit.id)
            )
            if stored is None:
                filters += 1
                evidence += 1
                continue
            bad |= stored.status != "active" or hit.name != stored.name
            bad |= hit.latitude != stored.latitude or hit.longitude != stored.longitude
            if isinstance(stored, Place):
                bad |= stored.merged_into_id is not None or hit.category != stored.primary_category
                country = db.scalar(
                    select(Destination.country_code)
                    .join(DestinationPlace)
                    .where(
                        DestinationPlace.place_id == hit.id,
                        DestinationPlace.relationship == "within",
                        DestinationPlace.is_primary.is_(True),
                        Destination.status == "active",
                    )
                    .order_by(Destination.id)
                    .limit(1)
                )
            else:
                country = stored.country_code
                bad |= hit.coverage != stored.coverage
            bad |= hit.country_code != country
            bad |= bool(request.country_codes and hit.country_code not in request.country_codes)
            if isinstance(request, PlaceSearch):
                bad |= bool(request.categories and hit.category not in request.categories)
                bad |= hit.category in request.exclude_categories
                if request.destination_id:
                    membership = db.get(DestinationPlace, (request.destination_id, hit.id))
                    bad |= membership is None or membership.relationship != "within"
            elif request.coverage:
                bad |= hit.coverage != request.coverage
            if request.tag_ids:
                owner_column = (
                    EntityTag.place_id if expected_kind == "place" else EntityTag.destination_id
                )
                tags = set(db.scalars(select(EntityTag.external_id).where(owner_column == hit.id)))
                bad |= not bool(tags.intersection(request.tag_ids))
            if request.bounds or request.radius:
                if hit.latitude is None or hit.longitude is None:
                    bad = True
                else:
                    if request.bounds:
                        box = request.bounds
                        longitude_ok = (
                            box.west <= hit.longitude <= box.east
                            if box.west <= box.east
                            else hit.longitude >= box.west or hit.longitude <= box.east
                        )
                        bad |= not (box.south <= hit.latitude <= box.north and longitude_ok)
                    if request.radius:
                        r = request.radius
                        a, b, c, d = map(
                            math.radians, (r.latitude, r.longitude, hit.latitude, hit.longitude)
                        )
                        h = (
                            math.sin((c - a) / 2) ** 2
                            + math.cos(a) * math.cos(c) * math.sin((d - b) / 2) ** 2
                        )
                        km = 6371.0088 * 2 * math.asin(math.sqrt(min(1, max(0, h))))
                        bad |= km > r.km + 1e-8
            filters += int(bad)
            evidence += int(not hit.evidence)
            for item in hit.evidence:
                doc = db.get(SemanticDocument, item.document_id)
                if doc is None:
                    evidence += 1
                    continue
                owner = doc.place_id if expected_kind == "place" else doc.destination_id
                valid = (
                    owner == hit.id
                    and doc.published
                    and doc.language == request.language
                    and doc.text == item.text
                    and doc.content_hash == digest(doc.text)
                    and doc.template_version == "evidence-v3"
                    and (doc.text == hit.name or doc.text.startswith(hit.name + "\n"))
                )
                entries = {(str(c.source_id), c.revision) for c in item.citations}
                valid &= bool(entries) and entries == {
                    (m["source_id"], m["revision"]) for m in doc.manifest
                }
                links = list(
                    db.scalars(
                        select(SourceAssertion)
                        .join(DocumentEvidence, DocumentEvidence.assertion_id == SourceAssertion.id)
                        .where(DocumentEvidence.document_id == doc.id)
                    )
                )
                valid &= bool(links) and {(str(a.source_id), a.revision) for a in links} == entries
                for assertion in links:
                    source = db.get(SourceRecord, assertion.source_id)
                    valid &= bool(
                        source
                        and source.status == "active"
                        and source.place_id == doc.place_id
                        and source.destination_id == doc.destination_id
                        and source.licence in {"CC0-1.0", "CC-BY-SA-4.0"}
                        and all(
                            source.permissions.get(p) is True for p in ("display", "cache", "embed")
                        )
                    )
                evidence += int(not valid)
    return filters, evidence
