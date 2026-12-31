"""Backward-compatible re-export facade over domain-owned schema modules.

All ORM table definitions now live under ``src/database/schema/`` grouped by
bounded context (discovery, finance, platform, fundraising). Importing from
``src.database.models`` continues to work identically with zero Alembic drift.
"""

from src.config.constants import (  # noqa: F401 - backward-compatible enum re-exports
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
from src.database.schema.discovery import (
    Application,
    ApplicationHistory,
    Contact,
    DuplicateRecord,
    Investor,
    Opportunity,
    OutreachTemplate,
    ScrapingJob,
    SentOutreach,
    Startup,
)
from src.database.schema.finance import (
    CapTableStakeholder,
    FinancialAuditEntry,
    FinancialEvidence,
    FinancialPeriod,
    SafeInstrument,
)
from src.database.schema.fundraising import (
    Commitment,
    DiligenceRequest,
    FundraisingRound,
    FundraisingTask,
    InvestorFirm,
    InvestorMeeting,
    InvestorPerson,
    InvestorTarget,
    OutreachApproval,
    OutreachMessage,
    PipelineEvent,
    ResearchClaim,
    ResearchSource,
    SendLedger,
    Suppression,
    WarmIntroduction,
)
from src.database.schema.mixins import MONEY, RATIO, SHARES, TimestampMixin
from src.database.schema.platform import AgentRun, AppSecret

__all__ = [
    "Base", "MONEY", "RATIO", "SHARES", "TimestampMixin",
    "Opportunity", "Contact", "Investor", "Startup", "Application",
    "ApplicationHistory", "OutreachTemplate", "SentOutreach", "ScrapingJob", "DuplicateRecord",
    "FinancialPeriod", "FinancialEvidence", "FinancialAuditEntry",
    "CapTableStakeholder", "SafeInstrument",
    "AppSecret", "AgentRun",
    "FundraisingRound", "InvestorFirm", "InvestorPerson", "ResearchSource", "ResearchClaim",
    "InvestorTarget", "PipelineEvent", "WarmIntroduction", "OutreachMessage",
    "OutreachApproval", "Suppression", "SendLedger", "InvestorMeeting",
    "DiligenceRequest", "Commitment", "FundraisingTask",
]
