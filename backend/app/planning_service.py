"""Catalogue-backed planning/persistence. No provider calls or client-authored facts."""

import re
import uuid
from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.budgets import fingerprint
from app.execution import check_if
from app.ingestion.hours import stored_fact
from app.knowledge import EntityTag, SourceAssertion, SourceRecord
from app.models import Destination, Place, Principal
from app.planning import PlanningConflict, bounded_minutes, generate, revise, validate
from app.planning_contracts import (
    MAX_PLAN_CANDIDATES,
    Candidate,
    EditRequest,
    GenerateRequest,
    ItineraryView,
    ProposalView,
    SaveRequest,
    Snapshot,
    TripDiff,
)
from app.planning_facts import apply_receipts, normalize_hours
from app.planning_models import Itinerary, ItineraryVersion, PlanProposal
from app.search import SearchService, eligible_sql
from app.search_contracts import PlaceSearch
from app.telemetry import observed
from app.visit_evidence import classify_visit, closure_window

TOP_UP_BELOW = 12
TOP_UP_CATEGORIES = (
    ("park", "park"),
    ("monument", "monument"),
    ("historic_building", "historic building"),
    ("neighborhood", "neighbourhood"),
    ("church", "church"),
    ("castle", "castle"),
    ("archaeological_site", "archaeological site"),
    ("museum", "museum"),
)


def interest_terms(query: str) -> list[str]:
    """The whole query first, then up to four listed interests, without duplicates."""
    parts = [p.strip() for p in re.split(r",|;|/|\band\b|\bor\b|&", query, flags=re.I)]
    terms = [query.strip()] + [p for p in parts if len(p) >= 3]
    return list(dict.fromkeys(t for t in terms if t))[:5]


class PlanError(Exception):
    def __init__(self, status: int, code: str):
        self.status, self.code = status, code
        super().__init__(code)


class PlanningService:
    def __init__(self, search: SearchService):
        self.search, self.sessions = search, search.sessions
        self.telemetry = search.telemetry

    @staticmethod
    def owner(db: Session, owner_id: uuid.UUID) -> Principal:
        # Serialize owned mutations/quotas and check authority at the actual write boundary.
        db.execute(text("SET LOCAL lock_timeout = '1500ms'"))
        db.execute(text("SET LOCAL statement_timeout = '3000ms'"))
        owner = db.scalar(select(Principal).where(Principal.id == owner_id).with_for_update())
        if not owner or owner.revoked_at or owner.expires_at <= datetime.now(UTC):
            raise PlanError(401, "UNAUTHENTICATED")
        return owner

    @staticmethod
    def city(db: Session, destination_id: uuid.UUID) -> None:
        city = db.get(Destination, destination_id)
        # Wikidata Q84 is the ingested London scope; names alone cannot authorize a city.
        if (
            not city
            or city.slug != "q84"
            or city.status != "active"
            or city.timezone != "Europe/London"
        ):
            raise PlanError(422, "DESTINATION_UNSUPPORTED")

    def candidates(
        self,
        destination_id: uuid.UUID,
        ids: list[uuid.UUID],
        query: str = "cultural history",
        excluded_categories: list[str] | None = None,
        dates: list[date] | None = None,
    ) -> list[Candidate]:
        if not ids:
            # Search is relevance bounded and uses the existing permission/coverage filters.
            # A list of interests ("landmarks, parks and views") is also searched term by
            # term, because one combined query matches far fewer places than its parts.
            for term in interest_terms(query):
                hits = self.search.search(
                    PlaceSearch(query=term, destination_id=destination_id, limit=20)
                ).results
                ids += [v.id for v in hits if v.id not in ids]
                if len(ids) >= MAX_PLAN_CANDIDATES:
                    break
            if len(ids) < TOP_UP_BELOW:
                # Loose interests ("good pics", "food") match little in a strictly
                # relevance-bounded cultural catalogue. Top up per catalogue category,
                # still through the same search filters, skipping excluded categories.
                skip = set(excluded_categories or [])
                for category, word in TOP_UP_CATEGORIES:
                    if category in skip:
                        continue
                    hits = self.search.search(
                        PlaceSearch(
                            query=word,
                            destination_id=destination_id,
                            categories=[category],
                            limit=5,
                        )
                    ).results
                    ids += [v.id for v in hits if v.id not in ids]
                    if len(ids) >= MAX_PLAN_CANDIDATES:
                        break
            ids = ids[:MAX_PLAN_CANDIDATES]
        ids = list(dict.fromkeys(ids))
        if not ids:
            return []
        sql, params = eligible_sql(PlaceSearch(query=query, destination_id=destination_id))
        params["ids"] = [str(i) for i in ids]
        by_id: dict[uuid.UUID, Candidate] = {}
        with self.sessions() as db:
            rows = db.execute(
                text(
                    sql + "SELECT * FROM eligible WHERE entity_id=ANY(CAST(:ids AS uuid[])) "
                    "ORDER BY entity_id,doc_id"
                ),
                params,
            ).mappings()
            for row in rows:
                eid = row["entity_id"]
                if eid in by_id:
                    continue
                by_id[eid] = Candidate(
                    id=eid,
                    name=row["name"],
                    category=row["category"],
                    latitude=row["latitude"],
                    longitude=row["longitude"],
                    score=max(0.1, 1 - ids.index(eid) / 40),
                    citations=[m["url"] for m in row["manifest"]][:10],
                    sources=row["manifest"][:10],
                )
        if set(by_id) != set(ids):
            raise PlanError(422, "CANDIDATE_UNAVAILABLE_OR_OUTSIDE_DESTINATION")
        with self.sessions() as db:
            stored: dict[uuid.UUID, Any] = {
                pid: value
                for pid, value in db.execute(
                    select(Place.id, Place.opening_hours).where(Place.id.in_(ids))
                ).all()
            }
            tags: dict[uuid.UUID, list[str]] = {}
            for pid, label in db.execute(
                select(EntityTag.place_id, EntityTag.label).where(
                    EntityTag.place_id.in_(ids), EntityTag.kind == "type"
                )
            ):
                if pid is not None:
                    tags.setdefault(pid, []).append(label)
            facts: dict[uuid.UUID, dict[str, Any]] = {}
            for pid, source_id, prop, value in db.execute(
                select(
                    SourceRecord.place_id,
                    SourceRecord.id,
                    SourceAssertion.key,
                    SourceAssertion.value,
                )
                .join(SourceAssertion, SourceAssertion.source_id == SourceRecord.id)
                .where(
                    SourceRecord.place_id.in_(ids),
                    SourceRecord.provider == "wikidata",
                    SourceRecord.status == "active",
                    SourceAssertion.revision == SourceRecord.revision,
                    SourceAssertion.key.in_(["P3999", "P1619"]),
                )
            ):
                if pid is not None and any(c.source_id == source_id for c in by_id[pid].sources):
                    facts.setdefault(pid, {})[prop] = value
        for candidate in by_id.values():
            # OpenStreetMap hours (provider-reported, not official); stale or complex
            # values stay unknown. Closed dates apply to this trip's dates.
            fact = stored_fact(stored.get(candidate.id))
            if fact:
                candidate.hours = normalize_hours(fact, dates)
            candidate.visit_kind = classify_visit(
                candidate.category, tags.get(candidate.id, []), candidate.name
            )
            visiting = facts.get(candidate.id, {})
            candidate.closed_from, candidate.reopened_on = closure_window(
                visiting.get("P3999"), visiting.get("P1619")
            )
        return [by_id[i] for i in ids]

    def solve(
        self,
        request: GenerateRequest,
        receipts: list[dict[str, Any]] | None = None,
        check: Callable[[], None] | None = None,
    ) -> Snapshot:
        check_if(check)
        with self.sessions() as db:
            self.city(db, request.constraints.destination_id)
        ids = list(
            dict.fromkeys(
                request.candidate_ids
                + request.constraints.must_see_ids
                + [a.place_id for a in request.constraints.appointments]
            )
        )
        if len(ids) > MAX_PLAN_CANDIDATES:
            raise PlanError(422, "CANDIDATE_LIMIT")
        c = request.constraints
        candidates = self.candidates(
            c.destination_id,
            ids,
            request.query,
            c.excluded_categories,
            [c.date_from + timedelta(days=n) for n in range(c.days)],
        )
        days = {pid: index for index, group in enumerate(request.day_groups) for pid in group}
        positions = {pid: n for group in request.day_groups for n, pid in enumerate(group)}
        for candidate in candidates:
            candidate.day = days.get(candidate.id)
            if request.keep_order:
                candidate.order = positions.get(candidate.id)
            if candidate.id in request.visit_minutes and candidate.duration_minutes is None:
                # Plan-specific estimate (never replaces checked venue durations).
                candidate.duration_minutes = bounded_minutes(
                    candidate.category, request.visit_minutes[candidate.id]
                )
                candidate.duration_evidence = "estimated"
        routes = apply_receipts(candidates, request.constraints, receipts or [])
        snapshot = generate(request.constraints, candidates, routes)
        check_if(check)
        return snapshot

    @observed("planning.propose")
    def propose(
        self,
        owner: uuid.UUID,
        request: GenerateRequest,
        receipts: list[dict[str, Any]] | None = None,
        check: Callable[[], None] | None = None,
        write_guard: Callable[[Session], None] | None = None,
    ) -> ProposalView:
        snapshot = self.solve(request, receipts, check)
        with self.sessions.begin() as db:
            self.owner(db, owner)
            if write_guard:
                write_guard(db)
            count = (
                db.scalar(
                    select(func.count())
                    .select_from(PlanProposal)
                    .where(
                        PlanProposal.principal_id == owner,
                        PlanProposal.expires_at > datetime.now(UTC),
                    )
                )
                or 0
            )
            if count >= 50:
                raise PlanError(429, "PROPOSAL_LIMIT")
            proposal = PlanProposal(
                principal_id=owner,
                destination_id=request.constraints.destination_id,
                snapshot=snapshot.model_dump(mode="json"),
                expires_at=datetime.now(UTC) + timedelta(hours=24),
            )
            check_if(check)
            db.add(proposal)
            db.flush()
            check_if(check)
            return ProposalView(id=proposal.id, snapshot=snapshot, expires_at=proposal.expires_at)

    @staticmethod
    def view(version: ItineraryVersion) -> ItineraryView:
        return ItineraryView(
            id=version.itinerary_id,
            revision=version.revision,
            snapshot=Snapshot.model_validate(version.snapshot),
            diff=TripDiff.model_validate(version.diff) if version.diff else None,
        )

    def proposal(self, owner: uuid.UUID, identifier: uuid.UUID) -> ProposalView:
        with self.sessions.begin() as db:
            self.owner(db, owner)
            proposal = db.scalar(
                select(PlanProposal).where(
                    PlanProposal.id == identifier, PlanProposal.principal_id == owner
                )
            )
            if not proposal:
                raise PlanError(404, "NOT_FOUND")
            if proposal.expires_at <= datetime.now(UTC):
                raise PlanError(409, "PROPOSAL_EXPIRED")
            return ProposalView(
                id=proposal.id,
                snapshot=Snapshot.model_validate(proposal.snapshot),
                expires_at=proposal.expires_at,
            )

    @staticmethod
    def accepted(snapshot: Snapshot, allow_provisional: bool) -> None:
        # Recalculate rather than trusting an old serialized report.
        if snapshot.report.status in {"infeasible", "needs_clarification"}:
            raise PlanError(409, "PLAN_NOT_SAVEABLE")
        snapshot.report = validate(snapshot)
        if snapshot.report.status not in {"validated", "provisional"}:
            raise PlanError(409, "PLAN_NOT_SAVEABLE")
        if snapshot.report.status == "provisional" and not allow_provisional:
            raise PlanError(409, "PROVISIONAL_ACCEPTANCE_REQUIRED")

    @staticmethod
    def replay(db: Session, owner: uuid.UUID, key: str, digest: str) -> ItineraryView | None:
        previous = db.scalar(
            select(ItineraryVersion).where(
                ItineraryVersion.principal_id == owner, ItineraryVersion.save_key == key
            )
        )
        if previous:
            if previous.request_hash != digest:
                raise PlanError(409, "IDEMPOTENCY_CONFLICT")
            return PlanningService.view(previous)
        return None

    @observed("planning.save")
    def save(
        self,
        owner: uuid.UUID,
        request: SaveRequest,
        *,
        session: Session | None = None,
        expected_hash: str | None = None,
        check: Callable[[], None] | None = None,
        write_guard: Callable[[Session], None] | None = None,
    ) -> ItineraryView:
        check_if(check)
        digest = fingerprint(request.model_dump(mode="json"))
        with nullcontext(session) if session is not None else self.sessions.begin() as db:
            self.owner(db, owner)
            if write_guard:
                write_guard(db)
            replay = self.replay(db, owner, request.idempotency_key, digest)
            if replay:
                return replay
            proposal = db.scalar(
                select(PlanProposal).where(
                    PlanProposal.id == request.proposal_id, PlanProposal.principal_id == owner
                )
            )
            if not proposal:
                raise PlanError(404, "NOT_FOUND")
            if proposal.expires_at <= datetime.now(UTC):
                raise PlanError(409, "PROPOSAL_EXPIRED")
            if db.scalar(
                select(ItineraryVersion.revision).where(ItineraryVersion.proposal_id == proposal.id)
            ):
                raise PlanError(409, "PROPOSAL_ALREADY_SAVED")
            count = (
                db.scalar(
                    select(func.count())
                    .select_from(Itinerary)
                    .where(Itinerary.principal_id == owner)
                )
                or 0
            )
            if count >= 30:
                raise PlanError(429, "ITINERARY_LIMIT")
            snapshot = Snapshot.model_validate(proposal.snapshot)
            self.accepted(snapshot, request.accept_provisional)
            if expected_hash and fingerprint(snapshot.model_dump(mode="json")) != expected_hash:
                raise PlanError(409, "REVIEW_STALE")
            check_if(check)
            trip = Itinerary(
                id=snapshot.trip_id,
                principal_id=owner,
                destination_id=proposal.destination_id,
                latest_revision=1,
            )
            db.add(trip)
            db.flush()
            version = ItineraryVersion(
                itinerary_id=trip.id,
                revision=1,
                principal_id=owner,
                base_revision=None,
                proposal_id=proposal.id,
                save_key=request.idempotency_key,
                request_hash=digest,
                snapshot=snapshot.model_dump(mode="json"),
                diff=None,
            )
            db.add(version)
            db.flush()
            check_if(check)
            return self.view(version)

    @observed("planning.load")
    def load(
        self, owner: uuid.UUID, identifier: uuid.UUID, revision: int | None = None
    ) -> ItineraryView:
        with self.sessions.begin() as db:
            self.owner(db, owner)
            trip = db.scalar(
                select(Itinerary).where(Itinerary.id == identifier, Itinerary.principal_id == owner)
            )
            if not trip:
                raise PlanError(404, "NOT_FOUND")
            version = db.get(ItineraryVersion, (identifier, revision or trip.latest_revision))
            if not version:
                raise PlanError(404, "NOT_FOUND")
            return self.view(version)

    @observed("planning.edit")
    def edit(
        self,
        owner: uuid.UUID,
        identifier: uuid.UUID,
        request: EditRequest,
        key: str,
        receipts: list[dict[str, Any]] | None = None,
        *,
        session: Session | None = None,
        reviewed: tuple[Snapshot, TripDiff] | None = None,
        check: Callable[[], None] | None = None,
        write_guard: Callable[[Session], None] | None = None,
    ) -> ItineraryView:
        check_if(check)
        # Fetch replacement only from the current permitted London catalogue.
        replacement = None
        old = self.load(owner, identifier) if reviewed is None else None
        if old and request.replacement_place_id:
            replacement = self.candidates(
                old.snapshot.constraints.destination_id, [request.replacement_place_id]
            )[0]
        digest = fingerprint({"id": str(identifier), "edit": request.model_dump(mode="json")})
        with nullcontext(session) if session is not None else self.sessions.begin() as db:
            self.owner(db, owner)
            if write_guard:
                write_guard(db)
            replay = self.replay(db, owner, key, digest)
            if replay:
                return replay
            trip = db.scalar(
                select(Itinerary)
                .where(Itinerary.id == identifier, Itinerary.principal_id == owner)
                .with_for_update()
            )
            if not trip:
                raise PlanError(404, "NOT_FOUND")
            if trip.latest_revision != request.base_revision:
                raise PlanError(409, "REVISION_CONFLICT")
            if trip.latest_revision >= 100:
                raise PlanError(429, "REVISION_LIMIT")
            latest = db.get(ItineraryVersion, (identifier, trip.latest_revision))
            assert latest
            try:
                current = Snapshot.model_validate(latest.snapshot)
                if reviewed:
                    snapshot, diff = reviewed
                    snapshot = snapshot.model_copy(deep=True)
                    if (
                        snapshot.trip_id != current.trip_id
                        or diff.base_revision != request.base_revision
                        or snapshot.constraints != current.constraints
                    ):
                        raise PlanError(409, "REVIEW_STALE")
                    self.accepted(snapshot, request.accept_provisional)
                    if fingerprint(snapshot.model_dump(mode="json")) != fingerprint(
                        reviewed[0].model_dump(mode="json")
                    ):
                        raise PlanError(409, "REVIEW_STALE")
                else:
                    facts = current.candidates + ([replacement] if replacement else [])
                    routes = apply_receipts(facts, current.constraints, receipts or [])
                    snapshot, diff = revise(current, request, replacement, routes)
            except PlanningConflict as exc:
                raise PlanError(409, exc.code) from exc
            check_if(check)
            trip.latest_revision += 1
            version = ItineraryVersion(
                itinerary_id=identifier,
                principal_id=owner,
                revision=trip.latest_revision,
                base_revision=request.base_revision,
                proposal_id=None,
                save_key=key,
                request_hash=digest,
                snapshot=snapshot.model_dump(mode="json"),
                diff=diff.model_dump(mode="json"),
            )
            db.add(version)
            db.flush()
            check_if(check)
            return self.view(version)

    def preview_edit(
        self,
        owner: uuid.UUID,
        identifier: uuid.UUID,
        request: EditRequest,
        check: Callable[[], None],
    ) -> tuple[Snapshot, TripDiff]:
        check()
        old = self.load(owner, identifier)
        if old.revision != request.base_revision:
            raise PlanError(409, "REVISION_CONFLICT")
        replacement = None
        if request.replacement_place_id:
            replacement = self.candidates(
                old.snapshot.constraints.destination_id, [request.replacement_place_id]
            )[0]
        try:
            # This allows *previewing* uncertainty, never committing it without consent.
            result = revise(
                old.snapshot, request.model_copy(update={"accept_provisional": True}), replacement
            )
        except PlanningConflict as exc:
            raise PlanError(409, exc.code) from exc
        check()
        return result
