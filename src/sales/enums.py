"""Vocabularies for sales."""

from enum import StrEnum


class AccountKind(StrEnum):
    PROSPECT = "prospect"
    CUSTOMER = "customer"
    DISTRIBUTOR = "distributor"
    INTEGRATOR = "integrator"
    PARTNER = "partner"
    PUBLIC_BUYER = "public_buyer"


class Confidence(StrEnum):
    """How far a record can be relied on."""

    UNVERIFIED = "unverified"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class BuyingRole(StrEnum):
    UNKNOWN = "unknown"
    DECISION_MAKER = "decision_maker"
    PROCUREMENT = "procurement"
    TECHNICAL_EVALUATOR = "technical_evaluator"
    USER = "user"
    INFLUENCER = "influencer"
    GATEKEEPER = "gatekeeper"


class LawfulBasis(StrEnum):
    """Why it is permissible to write to someone. ``NONE`` blocks outreach."""

    NONE = "none"
    CONSENT = "consent"
    EXISTING_RELATIONSHIP = "existing_relationship"
    #: Business contact details the organisation itself published for enquiries.
    PUBLISHED_BUSINESS_CONTACT = "published_business_contact"


class LeadStage(StrEnum):
    DISCOVERED = "discovered"
    ENRICHED = "enriched"
    QUALIFIED = "qualified"
    CONTACTED = "contacted"
    ENGAGED = "engaged"
    #: An opportunity now carries it; the remaining stages belong to that.
    CONVERTED = "converted"
    LOST = "lost"
    NURTURE = "nurture"


class OpportunityStage(StrEnum):
    DISCOVERY_MEETING = "discovery_meeting"
    SITE_ASSESSMENT = "site_assessment"
    TECHNICAL_EVALUATION = "technical_evaluation"
    PILOT_PROPOSAL = "pilot_proposal"
    COMMERCIAL_PROPOSAL = "commercial_proposal"
    NEGOTIATION = "negotiation"
    WON = "won"
    LOST = "lost"
    NURTURE = "nurture"


class Criterion(StrEnum):
    """What a lead is assessed on."""

    INDUSTRY = "industry"
    APPLICATION = "application"
    USE_CASE = "use_case"
    INFRASTRUCTURE_SCALE = "infrastructure_scale"
    PROJECT_VALUE = "project_value"
    GEOGRAPHY = "geography"
    PROCUREMENT_READINESS = "procurement_readiness"
    TECHNICAL_FEASIBILITY = "technical_feasibility"
    PROCUREMENT_CYCLE = "procurement_cycle"
    BUDGET_EVIDENCE = "budget_evidence"
    DECISION_MAKER_ACCESS = "decision_maker_access"
    STRATEGIC_IMPORTANCE = "strategic_importance"
    CONVERSION_PROBABILITY = "conversion_probability"


class SiteOutcome(StrEnum):
    SUITABLE = "suitable"
    WITH_CONDITIONS = "suitable_with_conditions"
    NOT_SUITABLE = "not_suitable"


class CanMeet(StrEnum):
    TO_CHECK = "to_check"
    YES = "yes"
    PARTLY = "partly"
    NO = "no"


class Feasibility(StrEnum):
    NOT_ASSESSED = "not_assessed"
    FEASIBLE = "feasible"
    FEASIBLE_WITH_WORK = "feasible_with_work"
    NOT_FEASIBLE = "not_feasible"


class ActivityKind(StrEnum):
    NOTE = "note"
    EMAIL_SENT = "email_sent"
    EMAIL_REPLY = "email_reply"
    CALL = "call"
    MEETING = "meeting"
    SITE_SURVEY = "site_survey"
    LINKEDIN = "linkedin"
    DOCUMENT = "document"
    STAGE_CHANGE = "stage_change"


class DocumentKind(StrEnum):
    PRODUCT_PROPOSAL = "product_proposal"
    TECHNICAL_PROPOSAL = "technical_proposal"
    COMMERCIAL_PROPOSAL = "commercial_proposal"
    SCOPE_OF_WORK = "scope_of_work"
    PILOT_PROPOSAL = "pilot_proposal"
    PROOF_OF_CONCEPT = "proof_of_concept"
    QUOTATION = "quotation"
    STATEMENT_OF_WORK = "statement_of_work"
    SERVICE_PROPOSAL = "service_proposal"
    DISTRIBUTOR_AGREEMENT = "distributor_agreement"


class DocumentState(StrEnum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    ISSUED = "issued"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    SUPERSEDED = "superseded"


class OrderState(StrEnum):
    RECORDED = "recorded"
    CONFIRMED = "confirmed"
    DELIVERED = "delivered"
    ACCEPTED = "accepted"
    CANCELLED = "cancelled"


class TenderState(StrEnum):
    IDENTIFIED = "identified"
    ASSESSED = "assessed"
    BIDDING = "bidding"
    NOT_BIDDING = "not_bidding"
    SUBMITTED = "submitted"
    AWARDED = "awarded"
    NOT_AWARDED = "not_awarded"


class RequirementKind(StrEnum):
    ELIGIBILITY = "eligibility"
    TECHNICAL = "technical"
    FINANCIAL = "financial"
    DOCUMENT = "document"


class Met(StrEnum):
    """Three-valued on purpose: not knowing is not the same as meeting it."""

    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"


class ReplyClass(StrEnum):
    POSITIVE = "positive"
    MEETING_REQUESTED = "meeting_requested"
    #: They asked for the pitch deck, or a brochure.
    DECK_REQUESTED = "deck_requested"
    #: They want to know more.
    QUESTION = "question"
    NOT_NOW = "not_now"
    NEGATIVE = "negative"
    UNSUBSCRIBE = "unsubscribe"
    OUT_OF_OFFICE = "out_of_office"
    BOUNCE = "bounce"
    #: They named someone else to write to.
    REFERRED = "referred"
    WRONG_PERSON = "wrong_person"
    UNCLEAR = "unclear"


INTERESTED = (ReplyClass.POSITIVE, ReplyClass.MEETING_REQUESTED, ReplyClass.DECK_REQUESTED)
