from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

try:
    from pgvector.sqlalchemy import Vector as _PgVector

    EmbeddingType = _PgVector(384)
except ImportError:
    EmbeddingType = JSONB


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str | None] = mapped_column(String(100), unique=True, nullable=True)
    ai_monthly_budget_usd: Mapped[float | None] = mapped_column(Numeric(12, 4), nullable=True)
    source_retention_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=90, server_default=text("90")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    users: Mapped[list["User"]] = relationship("User", back_populates="tenant")
    suppliers: Mapped[list["Supplier"]] = relationship("Supplier", back_populates="tenant")


UserRole = Enum(
    "tenant_admin",
    "catalogue_manager",
    "supplier_operator",
    "reviewer",
    "analyst",
    "integration_service",
    name="user_role",
)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("tenant_id", "email", name="uq_user_tenant_email"),
        UniqueConstraint("tenant_id", "id", name="uq_users_tenant_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(UserRole, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    token_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="users")
    memberships: Mapped[list["SupplierMembership"]] = relationship(
        "SupplierMembership",
        back_populates="user",
        foreign_keys="[SupplierMembership.user_id]",
    )


class Supplier(Base):
    __tablename__ = "suppliers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "external_code", name="uq_supplier_tenant_code"),
        UniqueConstraint("tenant_id", "id", name="uq_suppliers_tenant_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    external_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="suppliers")
    memberships: Mapped[list["SupplierMembership"]] = relationship(
        "SupplierMembership",
        back_populates="supplier",
        foreign_keys="[SupplierMembership.supplier_id]",
    )
    import_jobs: Mapped[list["ImportJob"]] = relationship(
        "ImportJob",
        back_populates="supplier",
        foreign_keys="[ImportJob.supplier_id]",
    )


class SupplierMembership(Base):
    __tablename__ = "supplier_memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", "supplier_id", name="uq_membership"),
        ForeignKeyConstraint(
            ["tenant_id", "user_id"], ["users.tenant_id", "users.id"], name="fk_membership_tenant_user"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "supplier_id"],
            ["suppliers.tenant_id", "suppliers.id"],
            name="fk_membership_tenant_supplier",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False)
    supplier_id: Mapped[str] = mapped_column(String(36), ForeignKey("suppliers.id"), nullable=False)

    user: Mapped["User"] = relationship(
        "User",
        back_populates="memberships",
        foreign_keys="[SupplierMembership.user_id]",
        overlaps="supplier,memberships",
    )
    supplier: Mapped["Supplier"] = relationship(
        "Supplier",
        back_populates="memberships",
        foreign_keys="[SupplierMembership.supplier_id]",
        overlaps="user,memberships",
    )


ImportStatus = Enum(
    "AWAITING_APPROVAL",
    "QUEUED",
    "PROCESSING",
    "CANCEL_REQUESTED",
    "COMPLETED",
    "PARTIALLY_COMPLETED",
    "CANCELLED",
    "DONE",
    "FAILED",
    name="import_status",
)


class ImportJob(Base):
    __tablename__ = "import_jobs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_import_idempotency"),
        UniqueConstraint("tenant_id", "id", name="uq_import_jobs_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "supplier_id"],
            ["suppliers.tenant_id", "suppliers.id"],
            name="fk_import_job_tenant_supplier",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    supplier_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("suppliers.id"), nullable=True)
    created_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False)

    status: Mapped[str] = mapped_column(ImportStatus, nullable=False, default="QUEUED")
    source_key: Mapped[str] = mapped_column(Text, nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    content_type: Mapped[str] = mapped_column(String(255), nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    mapping_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supplier_decisions: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    missing_supplier_codes: Mapped[list | None] = mapped_column(JSONB, nullable=True)

    # Row counters
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processed_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    valid_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    review_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    fencing_token: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default=text("0"))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    enrichment_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    enrichment_fencing_token: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    enrichment_attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    enrichment_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    enrichment_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    supplier: Mapped["Supplier"] = relationship(
        "Supplier",
        back_populates="import_jobs",
        foreign_keys="[ImportJob.supplier_id]",
    )
    products: Mapped[list["SupplierProduct"]] = relationship(
        "SupplierProduct",
        back_populates="import_job",
        foreign_keys="[SupplierProduct.import_job_id]",
    )


class SupplierMappingProfile(Base):
    __tablename__ = "supplier_mapping_profiles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "supplier_id", "version", name="uq_mapping_version"),
        UniqueConstraint("tenant_id", "id", name="uq_mapping_profiles_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "supplier_id"],
            ["suppliers.tenant_id", "suppliers.id"],
            name="fk_mapping_profile_tenant_supplier",
        ),
        Index(
            "uq_supplier_mapping_profiles_active",
            "tenant_id",
            "supplier_id",
            unique=True,
            postgresql_where=text("is_active IS TRUE"),
        ),
        Index("ix_mapping_profiles_tenant_supplier", "tenant_id", "supplier_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    supplier_id: Mapped[str] = mapped_column(String(36), ForeignKey("suppliers.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    profile_name: Mapped[str] = mapped_column(String(255), nullable=False, default="Default Profile")
    source_schema: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    source_schema_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    fields: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    canonical_schema_version: Mapped[str] = mapped_column(String(64), nullable=False, default="1.0")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="approved")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ImportMappingRun(Base):
    __tablename__ = "import_mapping_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "supplier_id"],
            ["suppliers.tenant_id", "suppliers.id"],
            name="fk_mapping_run_tenant_supplier",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "import_id"],
            ["import_jobs.tenant_id", "import_jobs.id"],
            name="fk_mapping_run_tenant_import",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "profile_id"],
            ["supplier_mapping_profiles.tenant_id", "supplier_mapping_profiles.id"],
            name="fk_mapping_run_tenant_profile",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    supplier_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("suppliers.id"), nullable=True)
    import_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("import_jobs.id"), nullable=True)
    profile_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("supplier_mapping_profiles.id"), nullable=True
    )
    source_schema: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    suggestions: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    warnings: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="review_required")
    reviewed_by: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


SupplierProductStatus = Enum(
    "VALID",
    "REVIEW",
    "FAILED",
    "SKIPPED",
    name="supplier_product_status",
)


class SupplierProduct(Base):
    __tablename__ = "supplier_products"
    __table_args__ = (
        UniqueConstraint("import_job_id", "source_record_key", name="uq_import_source_record"),
        UniqueConstraint("tenant_id", "id", name="uq_supplier_products_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "import_job_id"],
            ["import_jobs.tenant_id", "import_jobs.id"],
            name="fk_supplier_product_tenant_import",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "supplier_id"],
            ["suppliers.tenant_id", "suppliers.id"],
            name="fk_supplier_product_tenant_supplier",
        ),
        Index("ix_supplier_products_job_status", "import_job_id", "status"),
        Index("ix_supplier_products_tenant", "tenant_id"),
        Index("ix_supplier_products_tenant_job", "tenant_id", "import_job_id"),
        Index("ix_supplier_products_tenant_sup_status", "tenant_id", "supplier_id", "status"),
        Index("ix_supplier_products_tenant_supplier_created", "tenant_id", "supplier_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    supplier_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("suppliers.id"), nullable=True)
    import_job_id: Mapped[str] = mapped_column(String(36), ForeignKey("import_jobs.id"), nullable=False)
    source_record_key: Mapped[str] = mapped_column(String(255), nullable=False)
    supplier_sku: Mapped[str | None] = mapped_column(String(150), nullable=True)
    raw_data: Mapped[dict] = mapped_column(JSONB, nullable=False)
    normalized_data: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(SupplierProductStatus, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    import_job: Mapped["ImportJob"] = relationship(
        "ImportJob",
        back_populates="products",
        foreign_keys="[SupplierProduct.import_job_id]",
    )


class CanonicalProduct(Base):
    __tablename__ = "canonical_products"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_canonical_products_tenant_id"),
        Index("ix_canonical_products_tenant", "tenant_id"),
        Index("ix_canonical_products_tenant_brand", "tenant_id", "brand"),
        Index("ix_canonical_products_tenant_model", "tenant_id", "model"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    canonical_title: Mapped[str] = mapped_column(Text, nullable=False)
    family_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    brand: Mapped[str | None] = mapped_column(String(255), nullable=True)
    model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    category_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    attributes: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    embedding: Mapped[list[float] | None] = mapped_column(EmbeddingType, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    embedding_version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    quality_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="NEEDS_REVIEW")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    identifiers: Mapped[list["ProductIdentifier"]] = relationship(
        "ProductIdentifier",
        back_populates="canonical_product",
        foreign_keys="[ProductIdentifier.canonical_product_id]",
    )
    offers: Mapped[list["SupplierOffer"]] = relationship(
        "SupplierOffer",
        back_populates="canonical_product",
        foreign_keys="[SupplierOffer.canonical_product_id]",
    )


class ProductIdentifier(Base):
    __tablename__ = "product_identifiers"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "identifier_type",
            "identifier_value",
            name="uq_tenant_identifier",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "canonical_product_id"],
            ["canonical_products.tenant_id", "canonical_products.id"],
            name="fk_identifier_tenant_canonical",
        ),
        Index("ix_product_identifiers_tenant_val", "tenant_id", "identifier_value"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    canonical_product_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("canonical_products.id"), nullable=False
    )
    identifier_type: Mapped[str] = mapped_column(String(50), nullable=False)
    identifier_value: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    canonical_product: Mapped["CanonicalProduct"] = relationship(
        "CanonicalProduct",
        back_populates="identifiers",
        foreign_keys="[ProductIdentifier.canonical_product_id]",
    )


class SupplierOffer(Base):
    __tablename__ = "supplier_offers"
    __table_args__ = (
        CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'",
            name="supplier_offers_currency_iso",
        ),
        UniqueConstraint("supplier_product_id", name="uq_offer_supplier_product"),
        ForeignKeyConstraint(
            ["tenant_id", "supplier_id"],
            ["suppliers.tenant_id", "suppliers.id"],
            name="fk_offer_tenant_supplier",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "supplier_product_id"],
            ["supplier_products.tenant_id", "supplier_products.id"],
            name="fk_offer_tenant_supplier_product",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "canonical_product_id"],
            ["canonical_products.tenant_id", "canonical_products.id"],
            name="fk_offer_tenant_canonical",
        ),
        Index("ix_supplier_offers_tenant_canonical", "tenant_id", "canonical_product_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    supplier_id: Mapped[str] = mapped_column(String(36), ForeignKey("suppliers.id"), nullable=False)
    supplier_product_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("supplier_products.id"), nullable=False
    )
    canonical_product_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("canonical_products.id"), nullable=True
    )
    supplier_sku: Mapped[str | None] = mapped_column(String(150), nullable=True)
    price: Mapped[float | None] = mapped_column(Numeric(18, 4), nullable=True)
    landed_cost: Mapped[float | None] = mapped_column(Numeric(18, 4), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(10), nullable=True)
    availability: Mapped[str | None] = mapped_column(String(50), nullable=True)
    moq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lead_time_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_preferred: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    canonical_product: Mapped["CanonicalProduct | None"] = relationship(
        "CanonicalProduct",
        back_populates="offers",
        foreign_keys="[SupplierOffer.canonical_product_id]",
    )


class ProductMatch(Base):
    __tablename__ = "product_matches"
    __table_args__ = (
        CheckConstraint(
            "score IS NULL OR (score >= 0 AND score <= 1)",
            name="product_matches_score_range",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "supplier_product_id"],
            ["supplier_products.tenant_id", "supplier_products.id"],
            name="fk_match_tenant_supplier_product",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "canonical_product_id"],
            ["canonical_products.tenant_id", "canonical_products.id"],
            name="fk_match_tenant_canonical",
        ),
        Index(
            "uq_product_matches_current",
            "tenant_id",
            "supplier_product_id",
            unique=True,
            postgresql_where=text("is_current IS TRUE"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    supplier_product_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("supplier_products.id"), nullable=False
    )
    canonical_product_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("canonical_products.id"), nullable=True
    )
    score: Mapped[float | None] = mapped_column(Numeric(5, 4), nullable=True)
    decision: Mapped[str] = mapped_column(String(50), nullable=False)
    evidence: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    feature_scores: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    algorithm_version: Mapped[str] = mapped_column(String(50), nullable=False, default="1.0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class EnrichmentRun(Base):
    __tablename__ = "enrichment_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "supplier_product_id"],
            ["supplier_products.tenant_id", "supplier_products.id"],
            name="fk_enrichment_tenant_supplier_product",
        ),
        Index("ix_enrichment_runs_lookup", "tenant_id", "input_hash", "model_name"),
        Index(
            "ix_enrichment_runs_cache_lookup",
            "tenant_id",
            "input_hash",
            "model_name",
            "prompt_version",
            "schema_version",
            "status",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    supplier_product_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("supplier_products.id"), nullable=False
    )
    model_name: Mapped[str] = mapped_column(String(150), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(50), nullable=True)
    prompt_version: Mapped[str] = mapped_column(String(50), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(50), nullable=False)
    embedding_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    matching_algorithm_version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cached_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    estimated_cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6), nullable=True)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    output: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ReviewTask(Base):
    __tablename__ = "review_tasks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "supplier_product_id"],
            ["supplier_products.tenant_id", "supplier_products.id"],
            name="fk_review_tenant_supplier_product",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "canonical_product_id"],
            ["canonical_products.tenant_id", "canonical_products.id"],
            name="fk_review_tenant_canonical",
        ),
        Index("ix_review_tasks_tenant_status", "tenant_id", "status"),
        Index("ix_review_tasks_tenant_status_created", "tenant_id", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    supplier_product_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("supplier_products.id"), nullable=False
    )
    canonical_product_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("canonical_products.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="PENDING")
    priority: Mapped[str] = mapped_column(String(20), nullable=False, default="NORMAL")
    assigned_to: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id"), nullable=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    decision: Mapped[str | None] = mapped_column(String(50), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id"), nullable=True
    )
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_tenant_created", "tenant_id", "created_at"),
        Index("ix_audit_events_tenant_entity_created", "tenant_id", "entity_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id"), nullable=True
    )
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(36), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    before_data: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    after_data: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ChannelListing(Base):
    __tablename__ = "channel_listings"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "canonical_product_id",
            "channel",
            name="uq_tenant_product_channel",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "canonical_product_id"],
            ["canonical_products.tenant_id", "canonical_products.id"],
            name="fk_listing_tenant_canonical",
        ),
        Index("ix_channel_listings_tenant_status", "tenant_id", "status"),
        Index("ix_channel_listings_tenant_status_updated", "tenant_id", "status", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    canonical_product_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("canonical_products.id"), nullable=False
    )
    channel: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="QUEUED")
    external_listing_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    publish_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    selected_offer_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    fencing_token: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default=text("0"))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    response: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class SupplierFeedSchedule(Base):
    __tablename__ = "supplier_feed_schedules"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "supplier_id"],
            ["suppliers.tenant_id", "suppliers.id"],
            name="fk_feed_schedule_tenant_supplier",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["users.tenant_id", "users.id"],
            name="fk_feed_schedule_tenant_user",
        ),
        Index("ix_feed_schedules_due", "is_enabled", "next_run_at", "claimed_until"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    supplier_id: Mapped[str] = mapped_column(String(36), ForeignKey("suppliers.id"), nullable=False)
    created_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False)
    feed_url: Mapped[str] = mapped_column(Text, nullable=False)
    format: Mapped[str] = mapped_column(String(16), nullable=False, default="csv")
    interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class UserActionToken(Base):
    __tablename__ = "user_action_tokens"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_user_token_tenant_user",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        Index(
            "ix_outbox_events_pending",
            "next_attempt_at",
            "created_at",
            postgresql_where=text("status = 'PENDING'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(50), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(100), nullable=False)
    stream_key: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class TenantBudgetUsage(Base):
    __tablename__ = "tenant_budget_usage"
    __table_args__ = (
        UniqueConstraint("tenant_id", "month_key", name="uq_budget_tenant_month"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    month_key: Mapped[str] = mapped_column(String(7), nullable=False)
    reserved_usd: Mapped[float] = mapped_column(
        Numeric(12, 6), nullable=False, default=0, server_default=text("0")
    )
    spent_usd: Mapped[float] = mapped_column(
        Numeric(12, 6), nullable=False, default=0, server_default=text("0")
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class ProcessedEvent(Base):
    __tablename__ = "processed_events"
    __table_args__ = (
        UniqueConstraint("consumer_group", "event_id", name="uq_processed_consumer_event"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(String(36), ForeignKey("tenants.id"), nullable=False)
    consumer_group: Mapped[str] = mapped_column(String(64), nullable=False)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(50), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
