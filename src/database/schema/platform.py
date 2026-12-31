"""Core platform encrypted secrets and agent run audit ORM models."""

"""SQLAlchemy database models."""

from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Enum as SQLEnum,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.config.constants import (
    TERMINAL_TARGET_STAGES,
    ApplicationStatus,
    ApprovalStatus,
    ClaimStatus,
    CommitmentStatus,
    DispatchStatus,
    EmailStatus,
    FinancialAuditAction,
    FinancialBasis,
    InvestmentStage,
    MeetingStatus,
    MessageState,
    OpportunityType,
    Priority,
    RedistributionStatus,
    ReviewStatus,
    RoundStatus,
    StakeholderType,
    SuppressionScope,
    SuppressionSource,
    TargetStage,
    TaskStatus,
    TRLLevel,
)
from src.database.connection import Base
from src.database.types import str_enum
from src.sales.enums import Confidence, LawfulBasis


from src.database.schema.mixins import TimestampMixin


class AppSecret(Base):
    """An encrypted credential, configurable from the interface.

    Only ciphertext and a masked hint are stored. The plaintext is recoverable
    solely with ``SECRET_ENCRYPTION_KEY`` from the environment, so a database
    dump alone does not disclose credentials.

    There is deliberately no relationship to a user or role: access control is
    the API layer's job, and adding a nullable owner here would imply a
    per-secret permission model that does not exist yet.
    """

    __tablename__ = "app_secrets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    #: Must be a name in :data:`src.config.secrets.MANAGED_SECRETS`.
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)

    ciphertext: Mapped[str] = mapped_column(Text, nullable=False)

    #: Last four characters, for confirming which key is configured.
    hint: Mapped[str | None] = mapped_column(String(50), nullable=True)

    updated_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("name", name="uq_app_secret_name"),)


class AgentRun(Base):
    """A record of one skill executed by an agent.

    This is the structured platform record that replaces the upstream skills'
    file-based outputs. It exists for accountability as much as for retrieval:
    when an agent states a financial figure, this row shows which skill it ran,
    which figures it was given, and whether those figures had cleared review.

    Append-only in the same spirit as :class:`FinancialAuditEntry`: a run is
    what happened, so it is never rewritten. Review decisions are recorded by
    updating ``review_status`` only, and any such change is additionally logged
    to the financial audit trail.
    """

    __tablename__ = "agent_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False, index=True
    )

    agent_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    skill_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    skill_pack: Mapped[str] = mapped_column(String(100), nullable=False)

    #: Who or what initiated the run.
    actor: Mapped[str] = mapped_column(String(200), nullable=False)

    request: Mapped[str] = mapped_column(Text, nullable=False)
    output: Mapped[str] = mapped_column(Text, nullable=False)

    #: Figures handed to the agent, as exact decimal strings. Stored verbatim so
    #: a disputed number can be traced to what the engine actually supplied.
    figures_used: Mapped[dict | None] = mapped_column(JSON, default=dict)

    #: Provenance of those figures.
    figures_month: Mapped[str | None] = mapped_column(String(7), nullable=True)
    figures_basis: Mapped[FinancialBasis | None] = mapped_column(
        SQLEnum(FinancialBasis), nullable=True
    )
    figures_approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    #: Output referencing company finances requires review before it may be
    #: used in an external representation.
    review_status: Mapped[ReviewStatus] = mapped_column(
        SQLEnum(ReviewStatus), nullable=False, default=ReviewStatus.DRAFT, index=True
    )

    warnings: Mapped[dict | None] = mapped_column(JSON, default=dict)

    #: Whose records it handled. Empty for the finance skills, which predate this.
    area: Mapped[str | None] = mapped_column(String(40), nullable=True)
    state: Mapped[str] = mapped_column(
        String(20), nullable=False, default="succeeded", server_default="succeeded"
    )
    inputs: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    tools_used: Mapped[list | None] = mapped_column(JSON, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    seconds: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    #: In the currency the prices in Settings were entered in.
    cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    #: True while a person must still read what it wrote.
    needs_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    __table_args__ = (
        Index("idx_agent_run_agent_skill", "agent_name", "skill_name", "created_at"),
        Index("idx_agent_run_review", "review_status", "created_at"),
    )

    @property
    def is_publishable(self) -> bool:
        """Whether this output may be used externally.

        Requires both that the run itself was reviewed and that the figures it
        quoted were approved actuals. An approved write-up of provisional
        numbers is still provisional.
        """
        return (
            self.review_status == ReviewStatus.APPROVED
            and self.figures_approved
            and self.figures_basis in (None, FinancialBasis.ACTUAL)
        )


