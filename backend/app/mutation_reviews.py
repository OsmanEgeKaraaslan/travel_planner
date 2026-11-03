"""Owned review/apply transition. Approval never resumes model/provider execution."""

import hmac
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.agent_contracts import MutationIntent
from app.agent_models import AgentRun, MutationReview
from app.budgets import fingerprint
from app.execution import Deadline
from app.planning_contracts import ItineraryView, PlanCommand, SaveRequest, Snapshot, TripDiff
from app.planning_models import ItineraryVersion
from app.planning_service import PlanError, PlanningService
from app.review_contracts import ReviewDecision, ReviewView
from app.search import eligible_sql
from app.search_contracts import PlaceSearch
from app.telemetry import observed


def bound_hash(row: MutationReview) -> str:
    return fingerprint(
        {
            "id": str(row.id),
            "owner": str(row.principal_id),
            "run": str(row.run_id),
            "tool": row.tool,
            "arguments": row.arguments,
            "snapshot": row.snapshot,
            "diff": row.diff,
            "expires_at": row.expires_at.isoformat(),
        }
    )


class MutationReviews:
    def __init__(self, planning: PlanningService):
        self.planning, self.sessions = planning, planning.sessions
        self.telemetry = planning.telemetry

    @staticmethod
    def view(db: Session, row: MutationReview) -> ReviewView:
        before = None
        if row.diff:
            base = db.get(
                ItineraryVersion,
                (uuid.UUID(row.arguments["itinerary_id"]), row.diff["base_revision"]),
            )
            if base:
                before = Snapshot.model_validate(base.snapshot)
        return ReviewView(
            id=row.id,
            run_id=row.run_id,
            tool=row.tool,
            action_hash=row.action_hash,
            status="expired"
            if row.status == "pending" and row.expires_at <= datetime.now(UTC)
            else row.status,
            expires_at=row.expires_at,
            snapshot=Snapshot.model_validate(row.snapshot),
            before=before,
            diff=TripDiff.model_validate(row.diff) if row.diff else None,
            result=ItineraryView.model_validate(row.result) if row.result else None,
        )

    @observed("review.get")
    def get(self, owner: uuid.UUID, identifier: uuid.UUID) -> ReviewView:
        with self.sessions.begin() as db:
            self.planning.owner(db, owner)
            row = db.scalar(
                select(MutationReview).where(
                    MutationReview.id == identifier, MutationReview.principal_id == owner
                )
            )
            if not row:
                raise PlanError(404, "NOT_FOUND")
            return self.view(db, row)

    @observed("review.prepare")
    def prepare(
        self,
        owner: uuid.UUID,
        intent: MutationIntent,
        run_id: uuid.UUID | None = None,
        check: Callable[[], None] | None = None,
    ) -> ReviewView:
        check = Deadline(5, check).check
        check()
        request_hash = fingerprint(intent.model_dump(mode="json"))
        if intent.tool == "save_itinerary":
            request = SaveRequest.model_validate(intent.arguments)
            proposal = self.planning.proposal(owner, request.proposal_id)
            snapshot, diff = proposal.snapshot, None
            self.planning.accepted(snapshot, True)
        else:
            command = PlanCommand.model_validate(intent.arguments)
            assert command.itinerary_id and command.edit
            snapshot, diff = self.planning.preview_edit(
                owner, command.itinerary_id, command.edit, check
            )
        check()
        with self.sessions.begin() as db:
            self.planning.owner(db, owner)
            if run_id:
                run = db.get(AgentRun, run_id)
                if not run or run.principal_id != owner or run.cancel_requested:
                    raise PlanError(409, "REVIEW_CANCELLED")
                previous = db.scalar(
                    select(MutationReview).where(
                        MutationReview.run_id == run_id, MutationReview.request_hash == request_hash
                    )
                )
                if previous:
                    return self.view(db, previous)
            else:
                previous = db.scalar(
                    select(MutationReview)
                    .where(
                        MutationReview.principal_id == owner,
                        MutationReview.run_id.is_(None),
                        MutationReview.request_hash == request_hash,
                        MutationReview.status == "pending",
                        MutationReview.expires_at > datetime.now(UTC),
                    )
                    .order_by(MutationReview.created_at.desc())
                )
                if previous and previous.snapshot == snapshot.model_dump(mode="json"):
                    return self.view(db, previous)
            active = (
                db.scalar(
                    select(func.count())
                    .select_from(MutationReview)
                    .where(
                        MutationReview.principal_id == owner,
                        MutationReview.status == "pending",
                        MutationReview.expires_at > datetime.now(UTC),
                    )
                )
                or 0
            )
            total = (
                db.scalar(
                    select(func.count())
                    .select_from(MutationReview)
                    .where(MutationReview.principal_id == owner)
                )
                or 0
            )
            if active >= 20 or total >= 100:
                raise PlanError(429, "REVIEW_LIMIT")
            row = MutationReview(
                id=uuid.uuid4(),
                principal_id=owner,
                run_id=run_id,
                tool=intent.tool,
                arguments=intent.arguments,
                snapshot=snapshot.model_dump(mode="json"),
                diff=diff.model_dump(mode="json") if diff else None,
                request_hash=request_hash,
                status="pending",
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
            row.action_hash = bound_hash(row)
            check()
            db.add(row)
            db.flush()
            result = self.view(db, row)
            check()
            return result

    @staticmethod
    def permitted_snapshot(db: Session, snapshot: Snapshot) -> None:
        # Recheck publication permissions and revision manifests at the write boundary.
        ids = {i.place_id for day in snapshot.days for i in day.items if i.place_id}
        if not ids:
            return
        sql, params = eligible_sql(
            PlaceSearch(query="review", destination_id=snapshot.constraints.destination_id)
        )
        params["ids"] = [str(pid) for pid in ids]
        rows = list(
            db.execute(
                text(
                    sql + "SELECT entity_id,manifest FROM eligible "
                    "WHERE entity_id=ANY(CAST(:ids AS uuid[]))"
                ),
                params,
            ).mappings()
        )
        sources = {
            c.id: [s.model_dump(mode="json") for s in c.sources] for c in snapshot.candidates
        }
        current = {
            row["entity_id"] for row in rows if row["manifest"] == sources.get(row["entity_id"])
        }
        if current != ids:
            raise PlanError(409, "REVIEW_STALE")

    @observed("review.decide")
    def decide(
        self, owner: uuid.UUID, identifier: uuid.UUID, decision: ReviewDecision
    ) -> ReviewView:
        check = Deadline(5).check
        decision_hash = fingerprint(decision.model_dump(mode="json"))
        with self.sessions.begin() as db:
            self.planning.owner(db, owner)
            row = db.scalar(
                select(MutationReview)
                .where(MutationReview.id == identifier, MutationReview.principal_id == owner)
                .with_for_update()
            )
            if not row:
                raise PlanError(404, "NOT_FOUND")
            if not hmac.compare_digest(
                row.action_hash, decision.action_hash
            ) or not hmac.compare_digest(row.action_hash, bound_hash(row)):
                raise PlanError(409, "REVIEW_HASH_MISMATCH")
            if row.status != "pending":
                if row.decision_hash != decision_hash:
                    raise PlanError(409, "REVIEW_DECISION_CONFLICT")
                return self.view(db, row)
            if row.expires_at <= datetime.now(UTC):
                raise PlanError(409, "REVIEW_EXPIRED")
            if row.run_id:
                run = db.scalar(select(AgentRun).where(AgentRun.id == row.run_id).with_for_update())
                if (
                    not run
                    or run.cancel_requested
                    or run.status in {"cancelled", "interrupted", "failed"}
                ):
                    raise PlanError(409, "REVIEW_CANCELLED")
                if run.status not in {"completed", "partial"}:
                    raise PlanError(409, "REVIEW_NOT_READY")
            check()
            if decision.approved:
                snapshot = Snapshot.model_validate(row.snapshot)
                self.permitted_snapshot(db, snapshot)
                key = "review-" + str(row.id)
                if row.tool == "save_itinerary":
                    request = SaveRequest.model_validate(row.arguments).model_copy(
                        update={
                            "idempotency_key": key,
                            "accept_provisional": decision.accept_provisional,
                        }
                    )
                    result = self.planning.save(
                        owner,
                        request,
                        session=db,
                        expected_hash=fingerprint(row.snapshot),
                        check=check,
                    )
                else:
                    command = PlanCommand.model_validate(row.arguments)
                    assert command.edit and command.itinerary_id and row.diff
                    edit = command.edit.model_copy(
                        update={"accept_provisional": decision.accept_provisional}
                    )
                    result = self.planning.edit(
                        owner,
                        command.itinerary_id,
                        edit,
                        key,
                        session=db,
                        reviewed=(snapshot, TripDiff.model_validate(row.diff)),
                        check=check,
                    )
                row.result = result.model_dump(mode="json")
                row.status = "applied"
            else:
                row.status = "rejected"
            row.decision_hash = decision_hash
            db.flush()
            check()
            return self.view(db, row)
