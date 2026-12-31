"""Models for B2B sales.

A company, a person, a lead, an opportunity, a proposal and an order are six
different things and get six tables. Collapsing any two is how a pipeline ends
up counting a phone number as revenue.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.database.connection import Base
from src.database.types import Stamped, str_enum, utcnow
from src.sales.enums import (
    AccountKind,
    ActivityKind,
    BuyingRole,
    CanMeet,
    Confidence,
    Criterion,
    DocumentKind,
    DocumentState,
    Feasibility,
    LawfulBasis,
    LeadStage,
    Met,
    OpportunityStage,
    OrderState,
    ReplyClass,
    RequirementKind,
    SiteOutcome,
    TenderState,
)

MONEY = Numeric(20, 2)
PERCENT = Numeric(7, 4)
QUANTITY = Numeric(18, 4)


class Sourced:
    """Where a record came from. Applied to everything found in the world."""

    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    #: What the source said, quoted, so a reviewer need not trust a summary.
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_verified_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    confidence: Mapped[Confidence] = mapped_column(
        str_enum(Confidence), nullable=False, default=Confidence.UNVERIFIED
    )


class SalesSegment(Base, Stamped):
    """A configurable customer segment and its geography."""

    __tablename__ = "sales_segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    application: Mapped[str] = mapped_column(String(300), nullable=False)
    #: Search phrases describing the organisations, e.g. "cement plant".
    search_terms: Mapped[list] = mapped_column(JSON, nullable=False)
    geographies: Mapped[list] = mapped_column(JSON, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: Where the next search continues, so repeated runs cover every combination.
    next_query: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_searched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class QualificationWeight(Base):
    """Weight of one criterion in the lead score. Absent means the default."""

    __tablename__ = "sales_qualification_weights"

    criterion: Mapped[Criterion] = mapped_column(str_enum(Criterion), primary_key=True)
    weight: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(320), nullable=False)

    __table_args__ = (CheckConstraint("weight >= 0", name="ck_weight_not_negative"),)


class SalesAccount(Base, Stamped, Sourced):
    """An organisation."""

    __tablename__ = "sales_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    #: Two accounts may share a name; they cannot share a web domain.
    domain: Mapped[str | None] = mapped_column(String(253), nullable=True, unique=True)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    kind: Mapped[AccountKind] = mapped_column(
        str_enum(AccountKind), nullable=False, default=AccountKind.PROSPECT, index=True
    )
    segment_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_segments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    industry: Mapped[str | None] = mapped_column(String(200), nullable=True)
    country: Mapped[str | None] = mapped_column(String(100), nullable=True)
    region: Mapped[str | None] = mapped_column(String(100), nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: When their website was last read, and what came of it.
    researched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    research_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class SalesContact(Base, Stamped, Sourced):
    """A person at an account."""

    __tablename__ = "sales_contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("sales_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    department: Mapped[str | None] = mapped_column(String(200), nullable=True)
    buying_role: Mapped[BuyingRole] = mapped_column(
        str_enum(BuyingRole), nullable=False, default=BuyingRole.UNKNOWN
    )
    email: Mapped[str | None] = mapped_column(String(320), nullable=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    linkedin_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    lawful_basis: Mapped[LawfulBasis] = mapped_column(
        str_enum(LawfulBasis), nullable=False, default=LawfulBasis.NONE
    )
    lawful_basis_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Set when mail to this address bounced.
    email_invalid_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint("account_id", "email", name="uq_contact_account_email"),)


class FindingKind(StrEnum):
    EMAIL = "email"
    PHONE = "phone"
    TENDER_PAGE = "tender_page"
    VENDOR_PAGE = "vendor_page"


class AccountFinding(Base, Stamped):
    """Something published on an organisation's own website, with its page."""

    __tablename__ = "sales_account_findings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("sales_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[FindingKind] = mapped_column(str_enum(FindingKind), nullable=False)
    value: Mapped[str] = mapped_column(String(1000), nullable=False)
    #: The words around it on the page.
    context: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    #: The contact a person made from it.
    contact_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_contacts.id", ondelete="SET NULL"), nullable=True
    )
    is_dismissed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (UniqueConstraint("account_id", "kind", "value", name="uq_finding_once"),)


class SalesLead(Base, Stamped, Sourced):
    """A possible need at an account. Not yet a deal."""

    __tablename__ = "sales_leads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("sales_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    use_case: Mapped[str | None] = mapped_column(Text, nullable=True)
    stage: Mapped[LeadStage] = mapped_column(
        str_enum(LeadStage), nullable=False, default=LeadStage.DISCOVERED, index=True
    )
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    #: Our guess at deal size. Never shown as, or added to, a budget.
    estimated_value: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    #: What the customer has said they have. Needs evidence, enforced below.
    confirmed_budget: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    budget_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")

    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True, index=True)
    score_detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    closed_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_follow_up_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    account: Mapped["SalesAccount"] = relationship(lazy="joined")
    assessments: Mapped[list["LeadAssessment"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )

    __table_args__ = (
        CheckConstraint(
            "confirmed_budget IS NULL OR budget_evidence IS NOT NULL",
            name="ck_lead_budget_evidenced",
        ),
    )


class LeadAssessment(Base):
    """A rating for one criterion, with the reason for it."""

    __tablename__ = "sales_lead_assessments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[int] = mapped_column(
        ForeignKey("sales_leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    criterion: Mapped[Criterion] = mapped_column(str_enum(Criterion), nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    basis: Mapped[str] = mapped_column(Text, nullable=False)
    assessed_by: Mapped[str] = mapped_column(String(320), nullable=False)
    assessed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("lead_id", "criterion", name="uq_assessment_once"),
        CheckConstraint("rating BETWEEN 0 AND 5", name="ck_assessment_rating"),
    )


class SalesOpportunity(Base, Stamped):
    """A deal being worked with a customer who has engaged."""

    __tablename__ = "sales_opportunities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("sales_accounts.id"), nullable=False, index=True
    )
    #: One lead converts at most once.
    lead_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_leads.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    stage: Mapped[OpportunityStage] = mapped_column(
        str_enum(OpportunityStage),
        nullable=False,
        default=OpportunityStage.DISCOVERY_MEETING,
        index=True,
    )
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    expected_value: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    confirmed_budget: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    #: Percent, 0-100.
    probability: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    expected_close_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    requirements: Mapped[str | None] = mapped_column(Text, nullable=True)
    competitors: Mapped[str | None] = mapped_column(Text, nullable=True)
    pilot_requirements: Mapped[str | None] = mapped_column(Text, nullable=True)
    site_survey: Mapped[str | None] = mapped_column(Text, nullable=True)
    feasibility: Mapped[Feasibility] = mapped_column(
        str_enum(Feasibility), nullable=False, default=Feasibility.NOT_ASSESSED
    )
    feasibility_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    closed_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    closed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    #: Optimistic lock: a stale write raises instead of overwriting.
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    account: Mapped["SalesAccount"] = relationship(lazy="joined")

    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        CheckConstraint("probability BETWEEN 0 AND 100", name="ck_opportunity_probability"),
    )


class CustomerRequirement(Base, Stamped):
    """One thing a customer said they need, and whether we can do it."""

    __tablename__ = "sales_requirements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_leads.id", ondelete="CASCADE"), nullable=True, index=True
    )
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_opportunities.id", ondelete="CASCADE"), nullable=True, index=True
    )
    category: Mapped[str] = mapped_column(String(60), nullable=False, default="general")
    description: Mapped[str] = mapped_column(Text, nullable=False)
    is_essential: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: Who said so and where: an email, a call, a tender clause.
    source: Mapped[str] = mapped_column(Text, nullable=False)
    can_meet: Mapped[CanMeet] = mapped_column(
        str_enum(CanMeet), nullable=False, default=CanMeet.TO_CHECK
    )
    #: Why we believe that. Needed for every answer but "to check".
    basis: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "lead_id IS NOT NULL OR opportunity_id IS NOT NULL", name="ck_requirement_about"
        ),
        CheckConstraint("can_meet = 'to_check' OR basis IS NOT NULL", name="ck_requirement_basis"),
    )


class SiteAssessment(Base, Stamped):
    """A visit to decide whether a site can be worked on, and how."""

    __tablename__ = "sales_site_assessments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("sales_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_opportunities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    site_name: Mapped[str] = mapped_column(String(300), nullable=False)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    planned_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    assessed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    assessor: Mapped[str | None] = mapped_column(String(200), nullable=True)

    structure: Mapped[str | None] = mapped_column(String(300), nullable=True)
    material: Mapped[str | None] = mapped_column(String(300), nullable=True)
    height_m: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    area_sqm: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    surface_condition: Mapped[str | None] = mapped_column(Text, nullable=True)
    existing_coating: Mapped[str | None] = mapped_column(Text, nullable=True)
    access_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    utilities_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    obstacles: Mapped[str | None] = mapped_column(Text, nullable=True)
    hazards: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: What applies at this site, where that was looked up, and when.
    airspace_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    airspace_source: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    permissions_needed: Mapped[str | None] = mapped_column(Text, nullable=True)
    customer_rules: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    outcome: Mapped[SiteOutcome | None] = mapped_column(str_enum(SiteOutcome), nullable=True)
    outcome_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    concluded_by: Mapped[str | None] = mapped_column(String(320), nullable=True)


class SalesActivity(Base):
    """One entry on an account's timeline."""

    __tablename__ = "sales_activities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    kind: Mapped[ActivityKind] = mapped_column(str_enum(ActivityKind), nullable=False)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("sales_accounts.id", ondelete="CASCADE"), nullable=False
    )
    contact_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    lead_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_opportunities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(String(320), nullable=False)
    #: Set for replies.
    reply_class: Mapped[ReplyClass | None] = mapped_column(str_enum(ReplyClass), nullable=True)
    #: Provider message id, so the same reply is never logged twice.
    external_id: Mapped[str | None] = mapped_column(String(300), nullable=True, unique=True)

    __table_args__ = (Index("ix_activity_timeline", "account_id", "occurred_at"),)


class Product(Base, Stamped):
    """A product or service Aerora sells. Synchronised to ERPNext as an Item."""

    __tablename__ = "sales_products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    is_service: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    unit: Mapped[str] = mapped_column(String(40), nullable=False, default="Nos")
    hsn_sac: Mapped[str | None] = mapped_column(String(8), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    list_price: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    #: Lowest price that may be quoted without a separate below-floor approval.
    floor_price: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    #: Percent. Null means nobody has confirmed the rate, which blocks issuing.
    tax_rate: Mapped[Decimal | None] = mapped_column(PERCENT, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    claims: Mapped[list["ProductClaim"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )


class ProductClaim(Base, Stamped):
    """A statement about a product. Only verified ones may reach a customer."""

    __tablename__ = "sales_product_claims"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("sales_products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class SalesDocument(Base, Stamped):
    """A proposal, quotation or statement of work."""

    __tablename__ = "sales_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    number: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    kind: Mapped[DocumentKind] = mapped_column(str_enum(DocumentKind), nullable=False)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("sales_opportunities.id"), nullable=False, index=True
    )
    state: Mapped[DocumentState] = mapped_column(
        str_enum(DocumentState), nullable=False, default=DocumentState.DRAFT, index=True
    )
    #: The document this revises, if any.
    revises_id: Mapped[int | None] = mapped_column(ForeignKey("sales_documents.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    scope: Mapped[str | None] = mapped_column(Text, nullable=True)
    exclusions: Mapped[str | None] = mapped_column(Text, nullable=True)
    payment_terms: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Free text, and labelled in the document as an estimate.
    delivery_estimate: Mapped[str | None] = mapped_column(Text, nullable=True)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    net_total: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    tax_total: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    grand_total: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0)
    created_by: Mapped[str] = mapped_column(String(320), nullable=False)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    lines: Mapped[list["SalesDocumentLine"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="SalesDocumentLine.position"
    )
    opportunity: Mapped["SalesOpportunity"] = relationship(lazy="joined")


class SalesDocumentLine(Base):
    """A priced line. Prices are copied in, so the catalogue can change later."""

    __tablename__ = "sales_document_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("sales_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("sales_products.id"), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY, nullable=False)
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    discount_percent: Mapped[Decimal] = mapped_column(PERCENT, nullable=False, default=0)
    tax_rate: Mapped[Decimal | None] = mapped_column(PERCENT, nullable=True)
    net_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)

    product: Mapped["Product"] = relationship(lazy="joined")

    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_line_quantity"),
        CheckConstraint("discount_percent BETWEEN 0 AND 100", name="ck_line_discount"),
    )


class CustomerOrder(Base, Stamped):
    """A customer's purchase order, received against an accepted document."""

    __tablename__ = "customer_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("sales_accounts.id"), nullable=False, index=True
    )
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("sales_opportunities.id"), nullable=False, index=True
    )
    #: One order per accepted document.
    document_id: Mapped[int] = mapped_column(
        ForeignKey("sales_documents.id"), nullable=False, unique=True
    )
    po_number: Mapped[str] = mapped_column(String(100), nullable=False)
    po_date: Mapped[date] = mapped_column(Date, nullable=False)
    #: Where the customer's signed purchase order is filed.
    po_evidence: Mapped[str] = mapped_column(String(1000), nullable=False)
    deliver_by: Mapped[date | None] = mapped_column(Date, nullable=True)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    state: Mapped[OrderState] = mapped_column(
        str_enum(OrderState), nullable=False, default=OrderState.RECORDED, index=True
    )
    acceptance_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    satisfaction: Mapped[int | None] = mapped_column(Integer, nullable=True)

    account: Mapped["SalesAccount"] = relationship(lazy="joined")
    document: Mapped["SalesDocument"] = relationship(lazy="joined")

    # The same customer cannot send the same purchase order twice.
    __table_args__ = (UniqueConstraint("account_id", "po_number", name="uq_order_account_po"),)


class CompanyCapability(Base, Stamped):
    """Something Aerora can prove about itself, used to match tenders."""

    __tablename__ = "company_capabilities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: e.g. ``registration``, ``certification``, ``capability``, ``turnover``.
    kind: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(300), nullable=False, unique=True)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    verified_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    def holds_on(self, day: date) -> bool:
        """Verified, evidenced, and still valid on a given day."""
        return bool(
            self.verified_at
            and self.evidence
            and (self.valid_until is None or self.valid_until >= day)
        )


class Tender(Base, Stamped, Sourced):
    """A public tender."""

    __tablename__ = "tenders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reference: Mapped[str] = mapped_column(String(200), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    buyer: Mapped[str] = mapped_column(String(300), nullable=False)
    scope: Mapped[str | None] = mapped_column(Text, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    estimated_value: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    #: Earnest money deposit.
    emd_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    tender_fee: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    bid_security: Mapped[str | None] = mapped_column(Text, nullable=True)
    submission_route: Mapped[str | None] = mapped_column(Text, nullable=True)
    clarification_by: Mapped[date | None] = mapped_column(Date, nullable=True)
    closes_on: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    award_information: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[TenderState] = mapped_column(
        str_enum(TenderState), nullable=False, default=TenderState.IDENTIFIED, index=True
    )

    requirements: Mapped[list["TenderRequirement"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="TenderRequirement.id"
    )

    __table_args__ = (UniqueConstraint("buyer", "reference", name="uq_tender_reference"),)


class TenderRequirement(Base):
    """One condition of a tender, and whether Aerora meets it."""

    __tablename__ = "tender_requirements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tender_id: Mapped[int] = mapped_column(
        ForeignKey("tenders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[RequirementKind] = mapped_column(str_enum(RequirementKind), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    is_mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: The capability that satisfies it. Its evidence decides, not a tick-box.
    capability_id: Mapped[int | None] = mapped_column(
        ForeignKey("company_capabilities.id", ondelete="SET NULL"), nullable=True
    )
    #: Set when someone has established that it is *not* met.
    ruled_out: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    capability: Mapped["CompanyCapability | None"] = relationship(lazy="joined")

    def met_on(self, day: date) -> Met:
        if self.ruled_out:
            return Met.NO
        if self.capability is None or not self.capability.verified_at:
            return Met.UNKNOWN
        return Met.YES if self.capability.holds_on(day) else Met.NO
