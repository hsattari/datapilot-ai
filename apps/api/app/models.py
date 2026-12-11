"""Operational metadata schema (control plane). Analytical data lives elsewhere."""
import uuid
from datetime import date, datetime, timezone

import sqlalchemy as sa
from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    name: Mapped[str] = mapped_column(String(200))
    currency: Mapped[str] = mapped_column(String(3), default="GBP")
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/London")
    # Build models and approve the built-in metrics automatically when the uploaded columns are recognised.
    auto_model: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa.true())
    # Organisation policy: everyone with a password sign-in must use two-step verification (SSO accounts rely on the IdP).
    require_mfa: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa.false())
    custom_quality_rules: Mapped[list | None] = mapped_column(JSON, nullable=True)   # structured rules written by the customer
    quality_settings: Mapped[dict | None] = mapped_column(JSON, nullable=True)   # thresholds, see services/quality.py
    plan: Mapped[str] = mapped_column(String(20), default="starter", server_default="starter")  # set by the service owner
    business_description: Mapped[str | None] = mapped_column(Text, nullable=True)   # what the organisation does (context for people and AI prompts)
    notifications: Mapped[dict | None] = mapped_column(JSON, nullable=True)   # {alerts: bool, weekly_summary: bool}: e-mail to the administrators
    column_classification: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {"fields": {...}, "metrics": {...}}, see services/classification.py
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    mfa_secret: Mapped[str | None] = mapped_column(Text, nullable=True)      # encrypted at rest
    mfa_recovery: Mapped[list] = mapped_column(JSON, default=list)           # sha256 of unused recovery codes
    mfa_last_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    consent_version: Mapped[str | None] = mapped_column(String(40), nullable=True)   # terms/privacy version accepted
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UserIdentity(Base):
    """Links a DataPilot user to an identity at an OIDC provider. Matching is by (issuer, subject), never by e-mail
    after the first link, so a changed or spoofed e-mail claim cannot take over an account."""
    __tablename__ = "user_identities"
    __table_args__ = (UniqueConstraint("issuer", "subject"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    issuer: Mapped[str] = mapped_column(String(300))
    subject: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class TenantMembership(Base):
    __tablename__ = "tenant_memberships"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(20), default="admin")  # admin | analyst | viewer


class Invitation(Base):
    """An administrator's invitation for one e-mail address. Only a hash of the one-time token is stored."""
    __tablename__ = "invitations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    email: Mapped[str] = mapped_column(String(320), index=True)
    role: Mapped[str] = mapped_column(String(20))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    invited_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    email_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DataSource(Base):
    __tablename__ = "data_sources"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30), default="file")
    # How often new data should arrive (days). If nothing arrives in that time the source is reported as "late".
    expected_every_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # URL connector: a public https address fetched on demand or every `sync_every_hours`.
    url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    sync_every_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    db_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)         # {engine, host, port, database, query} (no secrets)
    pagination: Mapped[dict | None] = mapped_column(JSON, nullable=True)       # {type: next_url|page|cursor, records_field, ...}
    credential_enc: Mapped[str | None] = mapped_column(Text, nullable=True)       # sealed {type, ...}; never returned by the API
    credential_hint: Mapped[str | None] = mapped_column(String(80), nullable=True)  # e.g. 'Bearer token', 'Header X-Api-Key': safe to show
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sync_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SourceFile(Base):
    __tablename__ = "source_files"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("data_sources.id"), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str] = mapped_column(String(500))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    file_id: Mapped[str] = mapped_column(ForeignKey("source_files.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|running|succeeded|failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error_category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    rows_loaded: Mapped[int] = mapped_column(Integer, default=0)
    rows_rejected: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Dataset(Base):
    __tablename__ = "datasets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    file_id: Mapped[str] = mapped_column(ForeignKey("source_files.id"))
    name: Mapped[str] = mapped_column(String(200))
    table_name: Mapped[str] = mapped_column(String(200))
    profile: Mapped[dict] = mapped_column(JSON, default=dict)
    model_status: Mapped[str] = mapped_column(String(30), default="proposed")  # proposed|approved
    column_mapping: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Metric(Base):
    __tablename__ = "metrics"
    __table_args__ = (UniqueConstraint("tenant_id", "name", "version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    label: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    expression: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(String(100))
    aggregation: Mapped[str] = mapped_column(String(20), default="sum")
    dimensions: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(30), default="requires_business_approval")
    version: Mapped[int] = mapped_column(Integer, default=1)
    # Descriptive metadata: editing it never changes the definition, the version or the approval.
    owner: Mapped[str | None] = mapped_column(String(200), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(30), nullable=True)
    example_questions: Mapped[list] = mapped_column(JSON, default=list)
    # Scope: part of the definition. Changing it bumps the version and needs approval again.
    default_filters: Mapped[list] = mapped_column(JSON, default=list)       # [{"field": "region", "value": "North"}]
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AnalyticalQuery(Base):
    __tablename__ = "analytical_queries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    question: Mapped[str] = mapped_column(Text)
    plan: Mapped[dict] = mapped_column(JSON, default=dict)
    sql_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    outcome: Mapped[str] = mapped_column(String(30))  # answered|refused|clarification
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    action: Mapped[str] = mapped_column(String(100))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Document(Base):
    """Business knowledge (data dictionaries, policies, notes). Untrusted text, never instructions."""
    __tablename__ = "documents"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    filename: Mapped[str | None] = mapped_column(String(300), nullable=True)
    sha256: Mapped[str] = mapped_column(String(64))
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    embedding_mode: Mapped[str] = mapped_column(String(30), default="azure")  # azure | local_hash
    created_by: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list] = mapped_column(JSON)  # portable copy; PostgreSQL also gets embedding_vec (pgvector)


class SchemaVersion(Base):
    """One row per ingested version of a dataset (same source + dataset name); records drift vs the previous version."""
    __tablename__ = "schema_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), index=True)
    source_id: Mapped[str] = mapped_column(String(36), index=True)
    dataset_name: Mapped[str] = mapped_column(String(200))
    version: Mapped[int] = mapped_column(Integer)
    columns: Mapped[list] = mapped_column(JSON, default=list)   # [{name, type}]
    changes: Mapped[dict] = mapped_column(JSON, default=dict)   # {added, removed, type_changed}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class QualityResult(Base):
    """Outcome of one data-quality rule for one dataset at one stage (profile | model)."""
    __tablename__ = "quality_results"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), index=True)
    stage: Mapped[str] = mapped_column(String(20))               # profile | model
    rule: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(10))              # pass | warn | fail
    message: Mapped[str] = mapped_column(Text, default="")
    observed: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Report(Base):
    """A saved question: the validated plan is stored and re-run through the governed engine each time."""
    __tablename__ = "reports"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    question: Mapped[str] = mapped_column(Text)
    plan: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    schedule: Mapped[str | None] = mapped_column(String(10), nullable=True)      # weekly | monthly: e-mailed to the creator
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Alert(Base):
    """Threshold rule on an approved metric total, evaluated on demand (scheduling comes with the worker queue)."""
    __tablename__ = "alerts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    metric: Mapped[str] = mapped_column(String(100))
    comparison: Mapped[str] = mapped_column(String(10))  # above | below
    threshold: Mapped[float] = mapped_column(Float)
    last_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_state: Mapped[str | None] = mapped_column(String(20), nullable=True)  # ok | triggered | error
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DeletionRecord(Base):
    """Proof that a tenant was erased. Deliberately holds no name, e-mail or business data: only ids, counts, time."""
    __tablename__ = "deletion_log"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)   # not a foreign key: the tenant no longer exists
    requested_by: Mapped[str] = mapped_column(String(36))            # opaque user id (that user is erased with the tenant)
    counts: Mapped[dict] = mapped_column(JSON, default=dict)
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Conversation(Base):
    """A person's chat with their data. Private to the person who started it (and erased with them)."""
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(120), default="New conversation")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ConversationMessage(Base):
    """One question and the answer given. The stored plan is what makes follow-ups and exports re-checkable."""
    __tablename__ = "conversation_messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    question: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(String(30))                 # answered | explanation | refusal | clarification
    plan: Mapped[dict] = mapped_column(JSON, default=dict)
    interpreted: Mapped[str | None] = mapped_column(Text, nullable=True)    # follow-ups: the full question as understood
    answer: Mapped[dict] = mapped_column(JSON, default=dict)         # what was shown; rows capped (the export re-runs the plan)
    feedback: Mapped[str | None] = mapped_column(String(10), nullable=True)   # up | down
    feedback_comment: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Summary(Base):
    """A management summary generated from approved metrics and operations (weekly by the worker, or on request)."""
    __tablename__ = "summaries"
    __table_args__ = (UniqueConstraint("tenant_id", "kind", "period_start"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="weekly")        # weekly (scheduled) | on_demand
    period_start: Mapped[str] = mapped_column(String(10))                  # ISO date, first day covered
    period_end: Mapped[str] = mapped_column(String(10))                    # ISO date, last day covered
    content: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Kpi(Base):
    """A customer-defined key performance indicator: an approved metric (or a ratio of two) with a target per month."""
    __tablename__ = "kpis"
    __table_args__ = (UniqueConstraint("tenant_id", "name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(String(300), nullable=True)
    metric: Mapped[str] = mapped_column(String(80))                       # approved metric (the numerator for a ratio)
    denominator_metric: Mapped[str | None] = mapped_column(String(80), nullable=True)
    unit: Mapped[str] = mapped_column(String(10), default="number")       # number | percent | currency
    target: Mapped[float] = mapped_column(Float)                          # per complete month; for percent: 35 means 35%
    direction: Mapped[str] = mapped_column(String(10), default="higher")  # higher is better | lower is better
    warn_ratio: Mapped[float] = mapped_column(Float, default=0.9)         # at least this share of target = at risk, not off track
    owner: Mapped[str | None] = mapped_column(String(120), nullable=True) # a name or role, free text
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class RecommendationAction(Base):
    """What the team did about a recommendation (matched by its stable id, e.g. 'net_revenue:fall')."""
    __tablename__ = "recommendation_actions"
    __table_args__ = (UniqueConstraint("tenant_id", "rec_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    rec_id: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20))            # acted | dismissed | open
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Dashboard(Base):
    """A named set of tiles. A tile is a metric (total + monthly trend) or a saved report; every view is recomputed
    through the governed engine, so approval, definitions and permissions are re-checked each time it is opened."""
    __tablename__ = "dashboards"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    tiles: Mapped[list] = mapped_column(JSON, default=list)     # [{kind: metric|report, metric?|report_id?}]
    created_by: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AiUsage(Base):
    """Model tokens used per organisation per month and kind (plan / embed). Counts only, never content."""
    __tablename__ = "ai_usage"
    __table_args__ = (UniqueConstraint("tenant_id", "month", "kind"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    month: Mapped[str] = mapped_column(String(7))            # YYYY-MM (UTC)
    kind: Mapped[str] = mapped_column(String(20))
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    calls: Mapped[int] = mapped_column(Integer, default=0)
