"""Constants and enumerations for the platform."""

from enum import StrEnum


class Sector(StrEnum):
    """DeepTech sectors."""

    AI = "ai"
    DRONE = "drone"
    UAV = "uav"
    ROBOTICS = "robotics"
    COMPUTER_VISION = "computer_vision"
    AEROSPACE = "aerospace"
    INDUSTRIAL_AUTOMATION = "industrial_automation"
    DEFENCE_TECH = "defence_tech"
    MANUFACTURING_AI = "manufacturing_ai"
    AUTONOMOUS_SYSTEMS = "autonomous_systems"
    INDUSTRIAL_INSPECTION = "industrial_inspection"
    FIREFIGHTING_ROBOTICS = "firefighting_robotics"
    SMART_CITY = "smart_city"
    DEEPTECH_HARDWARE = "deeptech_hardware"
    EDGE_AI = "edge_ai"
    IOT = "iot"
    INDUSTRIAL_AI = "industrial_ai"


class OpportunityType(StrEnum):
    """Types of funding opportunities."""

    ACCELERATOR = "accelerator"
    INCUBATOR = "incubator"
    GRANT = "grant"
    VC = "vc"
    ANGEL_NETWORK = "angel_network"
    COMPETITION = "competition"
    GOVERNMENT_PROGRAM = "government_program"
    STARTUP_PROGRAM = "startup_program"
    CHALLENGE = "challenge"
    INNOVATION_HUB = "innovation_hub"
    TECHNOLOGY_TRANSFER = "technology_transfer"
    COMMERCIALIZATION = "commercialization"


class InvestmentStage(StrEnum):
    """Startup investment stages."""

    PRE_SEED = "pre_seed"
    SEED = "seed"
    SERIES_A = "series_a"
    SERIES_B = "series_b"
    SERIES_C = "series_c"
    GROWTH = "growth"
    LATE_STAGE = "late_stage"


class TRLLevel(StrEnum):
    """Technology Readiness Levels."""

    TRL_1 = "1"
    TRL_2 = "2"
    TRL_3 = "3"
    TRL_4 = "4"
    TRL_5 = "5"
    TRL_6 = "6"
    TRL_7 = "7"
    TRL_8 = "8"
    TRL_9 = "9"


class ApplicationStatus(StrEnum):
    """CRM application status."""

    DISCOVERED = "discovered"
    SAVED = "saved"
    APPLIED = "applied"
    IN_REVIEW = "in_review"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    FOLLOW_UP = "follow_up"
    WITHDRAWN = "withdrawn"


class EmailStatus(StrEnum):
    """Email verification status."""

    VALID = "valid"
    INVALID = "invalid"
    DISPOSABLE = "disposable"
    CATCH_ALL = "catch_all"
    UNKNOWN = "unknown"
    UNVERIFIED = "unverified"


class Priority(StrEnum):
    """Opportunity priority levels."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class FinancialBasis(StrEnum):
    """Whether a financial figure is recorded fact or a projection.

    Mixing these is how a forecast ends up in an investor update presented as
    an actual, so the distinction is stored per period and never inferred.
    """

    ACTUAL = "actual"
    FORECAST = "forecast"
    ASSUMPTION = "assumption"


class ReviewStatus(StrEnum):
    """Approval state for a financial record.

    Only APPROVED records may be used in an external representation such as an
    investor update, board report or data-room document.
    """

    DRAFT = "draft"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    REJECTED = "rejected"


class StakeholderType(StrEnum):
    """Cap-table holder classes.

    ``POOL`` is the unallocated option pool and is treated separately by the
    round model, so it must not be recorded as common stock.
    """

    COMMON = "common"
    PREFERRED = "preferred"
    POOL = "pool"
    ADVISOR = "advisor"
    SAFE = "safe"


class RoundStatus(StrEnum):
    """Lifecycle of a fundraising round.

    Ported from outreachr ``rounds.status``.
    """

    PLANNING = "planning"
    ACTIVE = "active"
    PAUSED = "paused"
    CLOSED = "closed"


class TargetStage(StrEnum):
    """Investor pipeline stage.

    Ported verbatim from outreachr ``targets.stage``. The ordering is
    meaningful: :data:`TARGET_STAGE_ORDER` uses it to distinguish advancement
    from regression.
    """

    RESEARCH = "research"
    QUALIFIED = "qualified"
    INTRO_REQUESTED = "intro_requested"
    READY_TO_CONTACT = "ready_to_contact"
    CONTACTED = "contacted"
    MEETING = "meeting"
    DILIGENCE = "diligence"
    PARTNER_MEETING = "partner_meeting"
    TERM_SHEET = "term_sheet"
    PASSED = "passed"
    COMMITTED = "committed"


#: Pipeline progression order. ``PASSED`` and ``COMMITTED`` are terminal and sit
#: outside the ladder, so they are not assigned a rank.
TARGET_STAGE_ORDER: tuple[TargetStage, ...] = (
    TargetStage.RESEARCH,
    TargetStage.QUALIFIED,
    TargetStage.INTRO_REQUESTED,
    TargetStage.READY_TO_CONTACT,
    TargetStage.CONTACTED,
    TargetStage.MEETING,
    TargetStage.DILIGENCE,
    TargetStage.PARTNER_MEETING,
    TargetStage.TERM_SHEET,
)

#: Stages from which no further progression is expected.
TERMINAL_TARGET_STAGES: frozenset[TargetStage] = frozenset(
    {TargetStage.PASSED, TargetStage.COMMITTED}
)


class MessageState(StrEnum):
    """Outreach message state machine.

    Ported from outreachr ``messages.state``. ``FAILED_SAFE`` means a send was
    abandoned before dispatch in a way that guarantees nothing left the system.
    """

    DRAFT = "draft"
    APPROVED = "approved"
    RESERVED = "reserved"
    SENT = "sent"
    FAILED_SAFE = "failed_safe"
    CANCELLED = "cancelled"


class ApprovalStatus(StrEnum):
    """State of a human approval for one message.

    An approval is bound to a content hash. Editing the message revokes it.
    """

    ACTIVE = "active"
    USED = "used"
    REVOKED = "revoked"
    EXPIRED = "expired"


class SuppressionScope(StrEnum):
    """What a suppression entry blocks."""

    GLOBAL = "global"
    EMAIL = "email"
    DOMAIN = "domain"
    PERSON = "person"
    FIRM = "firm"


class SuppressionSource(StrEnum):
    """Why a suppression exists."""

    FOUNDER = "founder"
    UNSUBSCRIBE = "unsubscribe"
    BOUNCE = "bounce"
    COMPLAINT = "complaint"
    POLICY = "policy"
    IMPORT = "import"


class DispatchStatus(StrEnum):
    """Send-ledger dispatch state.

    ``AMBIGUOUS`` records a dispatch whose outcome could not be confirmed. It is
    deliberately distinct from ``SENT`` and ``FAILED_PRE_DISPATCH``: treating an
    unconfirmed send as failed risks sending twice.
    """

    RESERVED = "reserved"
    DISPATCHING = "dispatching"
    SENT = "sent"
    AMBIGUOUS = "ambiguous"
    FAILED_PRE_DISPATCH = "failed_pre_dispatch"


class ClaimStatus(StrEnum):
    """Verification state of an evidence-backed claim."""

    ASSERTED = "asserted"
    VERIFIED = "verified"
    DISPUTED = "disputed"
    STALE = "stale"


class RedistributionStatus(StrEnum):
    """Whether sourced material may be redistributed.

    Carried so enrichment output can be filtered before it reaches anything
    user-facing or shared.
    """

    ALLOWED = "allowed"
    ATTRIBUTION_REQUIRED = "attribution_required"
    UNKNOWN = "unknown"
    PROHIBITED = "prohibited"


class MeetingStatus(StrEnum):
    """Investor meeting state."""

    TENTATIVE = "tentative"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


class TaskStatus(StrEnum):
    """Fundraising task state."""

    OPEN = "open"
    DONE = "done"
    CANCELLED = "cancelled"


class CommitmentStatus(StrEnum):
    """Soft-circle and commitment tracking."""

    SOFT_CIRCLED = "soft_circled"
    VERBAL = "verbal"
    SIGNED = "signed"
    WIRED = "wired"
    WITHDRAWN = "withdrawn"


class FinancialAuditAction(StrEnum):
    """Mutations recorded in the immutable financial audit trail."""

    CREATED = "created"
    UPDATED = "updated"
    SUBMITTED_FOR_REVIEW = "submitted_for_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    DELETED = "deleted"


# Target countries
TARGET_COUNTRIES: frozenset[str] = frozenset(
    {
        "india",
        "usa",
        "canada",
        "uk",
        "germany",
        "france",
        "netherlands",
        "switzerland",
        "israel",
        "singapore",
        "japan",
        "south_korea",
        "australia",
        "new_zealand",
        "uae",
        "saudi_arabia",
        "qatar",
        "norway",
        "sweden",
        "finland",
        "denmark",
        "italy",
        "spain",
        "portugal",
        "ireland",
        "belgium",
        "austria",
        "poland",
        "estonia",
        "lithuania",
        "latvia",
        "brazil",
    }
)

# Search queries for each sector
SEARCH_QUERIES: dict[str, list[str]] = {
    "accelerator": [
        "drone accelerator",
        "deeptech accelerator",
        "AI accelerator",
        "robotics accelerator",
        "hardware accelerator",
        "aerospace accelerator",
        "defence accelerator",
        "manufacturing accelerator",
        "industrial AI accelerator",
    ],
    "grant": [
        "prototype grant",
        "prototype funding",
        "deeptech grant",
        "startup grant",
        "innovation grant",
        "technology grant",
        "R&D grant",
    ],
    "program": [
        "government innovation program",
        "university accelerator",
        "startup challenge",
        "innovation competition",
        "incubator",
        "innovation hub",
    ],
    "investor": [
        "VC firm",
        "angel network",
        "corporate venture fund",
        "family office",
        "government fund",
    ],
}

# Government portals by country
GOVERNMENT_PORTALS: dict[str, list[str]] = {
    "india": [
        "dst.gov.in",
        "meity.gov.in",
        "startupindia.gov.in",
        "drdo.gov.in",
        "idex.gov.in",
        "niti.gov.in",
        "isro.gov.in",
        "in-space.gov.in",
        "msme.gov.in",
        "nsic.co.in",
        "birac.nic.in",
        "sidbi.in",
        "nabard.org",
        "digitalindia.gov.in",
    ],
    "usa": [
        "sbir.gov",
        "nsf.gov",
        "nasa.gov",
        "defense.gov",
        "energy.gov",
        "afwerx.com",
        "diu.mil",
        "darpa.mil",
        "usda.gov",
        "nih.gov",
    ],
    "eu": [
        "ec.europa.eu",
        "eic.ec.europa.eu",
        "horizoneurope.eu",
        "euroquity.com",
        "investeu.eu",
    ],
    "uk": [
        "innovateuk.ukri.org",
        "ukri.org",
        "beis.gov.uk",
    ],
}
