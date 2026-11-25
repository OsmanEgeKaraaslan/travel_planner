"""Real PostgreSQL ownership/checkpoint tests; all provider traffic is mocked."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from ingestion_fixtures import FixtureEncoder, FixtureSource

from app.agent import AgentService
from app.agent_contracts import TurnInput
from app.agent_models import Conversation
from app.agent_policy import MODEL, MODELS, ProviderPolicy
from app.config import Settings
from app.ingestion.contracts import IngestionConfig
from app.ingestion.pipeline import Pipeline
from app.models import Principal, RuntimeControl
from app.search import SearchService

pytestmark = pytest.mark.integration


@pytest.fixture
def config(db):
    return Settings(
        database_url=db.kw["bind"].url.render_as_string(hide_password=False),
        session_secret="synthetic-agent-test-secret-" * 3,
        allowed_origin="https://travel.test",
        cookie_secure=True,
        _env_file=None,
    )


@pytest.fixture
def catalogue(db):
    cfg = IngestionConfig(user_agent="SyntheticAgentTests/1.0 (offline fixtures)")
    Pipeline(db, cfg, FixtureSource(cfg), FixtureEncoder()).execute()
    return SearchService(db, None)


@pytest.fixture
def service(config, catalogue):
    agent = AgentService(config, catalogue)
    agent.start()
    assert agent.running
    yield agent
    agent.close()


def actor(db):
    with db.begin() as session:
        owner = Principal(expires_at=datetime.now(UTC) + timedelta(days=1))
        session.add(owner)
        session.flush()
        conversation = Conversation(principal_id=owner.id, title="Synthetic conversation")
        session.add(conversation)
        session.flush()
        return owner.id, conversation.id


def admit(
    service,
    db,
    task="search_destinations",
    arguments=None,
    mode="local",
    key=None,
    address="192.0.2.1",
):
    owner, conversation = actor(db)
    run_id, created = service.admit(
        owner,
        conversation,
        key or uuid.uuid4().hex,
        TurnInput(
            message="Synthetic cultural interest",
            task=task,
            arguments=arguments or {"query": "synthetic"},
            mode=mode,
        ),
        address,
    )
    assert created
    return run_id, owner, conversation


def configure_live(service, db, provider="mistral", maximum=None, pipeline=False):
    # Loop tests keep exercising the tool-choosing loop; pipeline tests opt in.
    service.trip_enabled = (lambda: True) if pipeline else (lambda: False)
    if maximum is None:
        # Synthetic worst case at the per-call input bound: Gemini declares every tool.
        maximum = 5000 if provider == "gemini" else 3000
    service.settings.allow_live = True
    setattr(
        service.settings,
        provider + "_api_key" if provider != "ors" else "ors_api_key",
        "synthetic-provider-key",
    )
    # Settings assignment does not validate/coerce without validate_assignment.
    from pydantic import SecretStr

    setattr(
        service.settings,
        provider + "_api_key" if provider != "ors" else "ors_api_key",
        SecretStr("synthetic-provider-key"),
    )
    # Existing provider/accounting tests isolate the separate bot-verification seam.
    service.settings.turnstile_site_key = "synthetic-turnstile-site"
    service.settings.turnstile_secret_key = SecretStr("synthetic-turnstile-secret")
    service.turnstile.verify = lambda *_: None
    if provider == "tavily":
        service.settings.web_search_provider = "tavily"
    if provider == "gemini":
        from app.gemini_model import GeminiActions

        service.settings.llm_provider = "gemini"
        service.model = GeminiActions(service.http)
    service.providers.policies[provider] = ProviderPolicy(
        model=MODELS.get(provider, MODEL),
        review_version="synthetic-v1",
        verified_until=datetime.now(UTC) + timedelta(days=1),
        privacy_reviewed=True,
        storage_permitted=True,
        retention_days=7,
        confirmed_daily_credits=1000,
        confirmed_minute_credits=1000,
        credits_per_call=64 if provider == "ors" else 1,
        maximum_cost_micro=maximum,
        # Synthetic rate leaves room for full generated schemas within the same
        # 3,000-micro (Gemini: 5,000) worst-case call reservation. Not a provider quote.
        input_micro_per_million=100000,
        output_micro_per_million=600000,
        bounded_model_billing=True,
    )
    with db.begin() as session:
        control = session.get(RuntimeControl, "live_enabled")
        if control:
            control.enabled = True
        else:
            session.add(
                RuntimeControl(
                    name="live_enabled", enabled=True, description="Synthetic test control"
                )
            )
