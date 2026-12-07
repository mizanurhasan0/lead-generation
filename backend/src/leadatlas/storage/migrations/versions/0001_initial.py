# ruff: noqa: E501, PLR0915 - generated DDL: long enum CHECK literals, one statement per table
"""Initial Phase 1 schema (05-storage.md section 2, Phase 1 tables only).

Creates ``pg_trgm`` and every Phase 1 table with its constraints and indexes. The table classes in
``storage/tables`` must stay identical (``test_models_match_migrations``). Users, sessions, audit,
outreach and webhook tables arrive with their own revisions in Phase 2/3.

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import Text
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the extension, tables and indexes."""
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_table(
        "app_setting",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=Text()), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_app_setting")),
    )
    op.create_table(
        "block_event",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("job_id", sa.UUID(), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('captcha', 'unusual_traffic', 'http_429', 'http_403', 'http_5xx', 'consent_wall', 'empty_anomaly', 'bot_wall', 'timeout', 'connection')",
            name=op.f("ck_block_event_kind"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_block_event")),
    )
    op.create_index(
        op.f("ix_block_event_observed_at"), "block_event", ["observed_at"], unique=False
    )
    op.create_table(
        "breaker_state",
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column(
            "consecutive_failures", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("multiplier", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("last_cause", sa.Text(), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("open_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("trials_started", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("trials_succeeded", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_trial_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "last_cause IN ('captcha', 'unusual_traffic', 'http_429', 'http_403', 'http_5xx', 'bot_wall', 'timeout', 'connection', 'empty_html', 'other')",
            name=op.f("ck_breaker_state_last_cause"),
        ),
        sa.CheckConstraint(
            "state IN ('closed', 'open', 'half_open')", name=op.f("ck_breaker_state_state")
        ),
        sa.CheckConstraint("multiplier >= 1", name=op.f("ck_breaker_state_multiplier_range")),
        sa.PrimaryKeyConstraint("target", name=op.f("pk_breaker_state")),
    )
    op.create_index(
        op.f("ix_breaker_state_updated_at"), "breaker_state", ["updated_at"], unique=False
    )
    op.create_table(
        "business",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("place_id", sa.Text(), nullable=True),
        sa.Column("cid", sa.Text(), nullable=True),
        sa.Column("data_id", sa.Text(), nullable=True),
        sa.Column(
            "prior_ids", postgresql.ARRAY(Text()), server_default=sa.text("'{}'"), nullable=False
        ),
        sa.Column("fingerprint", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("primary_category", sa.Text(), nullable=True),
        sa.Column(
            "categories", postgresql.ARRAY(Text()), server_default=sa.text("'{}'"), nullable=False
        ),
        sa.Column(
            "categories_lc",
            postgresql.ARRAY(Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("address_full", sa.Text(), nullable=True),
        sa.Column("street", sa.Text(), nullable=True),
        sa.Column("city", sa.Text(), nullable=True),
        sa.Column("postal_code", sa.Text(), nullable=True),
        sa.Column("region", sa.Text(), nullable=True),
        sa.Column("country_code", sa.Text(), nullable=True),
        sa.Column("lat", sa.DOUBLE_PRECISION(), nullable=True),
        sa.Column("lng", sa.DOUBLE_PRECISION(), nullable=True),
        sa.Column("phone_raw", sa.Text(), nullable=True),
        sa.Column("phone_e164", sa.Text(), nullable=True),
        sa.Column("phone_national", sa.Text(), nullable=True),
        sa.Column("phone_region", sa.Text(), nullable=True),
        sa.Column("phone_line_type", sa.Text(), nullable=True),
        sa.Column("phone_valid", sa.Boolean(), nullable=True),
        sa.Column("website_url", sa.Text(), nullable=True),
        sa.Column("website_kind", sa.Text(), server_default=sa.text("'none'"), nullable=False),
        sa.Column("website_domain", sa.Text(), nullable=True),
        sa.Column("rating", sa.DOUBLE_PRECISION(), nullable=True),
        sa.Column("review_count", sa.Integer(), nullable=True),
        sa.Column("price_level", sa.Text(), nullable=True),
        sa.Column("status_text", sa.Text(), nullable=True),
        sa.Column("plus_code", sa.Text(), nullable=True),
        sa.Column("timezone", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("maps_url", sa.Text(), nullable=True),
        sa.Column("reservation_url", sa.Text(), nullable=True),
        sa.Column("order_url", sa.Text(), nullable=True),
        sa.Column("menu_url", sa.Text(), nullable=True),
        sa.Column("thumbnail_url", sa.Text(), nullable=True),
        sa.Column("hours", postgresql.JSONB(astext_type=Text()), nullable=True),
        sa.Column(
            "attributes",
            postgresql.JSONB(astext_type=Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("last_source", sa.Text(), nullable=False),
        sa.Column("seen_count", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("detail_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "search_text",
            sa.Text(),
            sa.Computed(
                "lower(name || ' ' || coalesce(address_full, '') || ' ' || coalesce(primary_category, ''))",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.CheckConstraint(
            "country_code ~ '^[A-Z]{2}$'", name=op.f("ck_business_country_code_format")
        ),
        sa.CheckConstraint(
            "last_source IN ('fast_search', 'search_state', 'search_xhr', 'place_state', 'detail_rpc')",
            name=op.f("ck_business_last_source"),
        ),
        sa.CheckConstraint("name <> ''", name=op.f("ck_business_name_not_empty")),
        sa.CheckConstraint(
            "phone_line_type IN ('mobile', 'fixed_line', 'fixed_or_mobile', 'voip', 'toll_free', 'premium_rate', 'shared_cost', 'uan', 'pager', 'unknown')",
            name=op.f("ck_business_phone_line_type"),
        ),
        sa.CheckConstraint(
            "website_domain IS NULL OR website_kind = 'site'",
            name=op.f("ck_business_website_domain_kind"),
        ),
        sa.CheckConstraint(
            "website_kind IN ('none', 'site', 'social_only', 'directory', 'invalid')",
            name=op.f("ck_business_website_kind"),
        ),
        sa.CheckConstraint(
            "(lat IS NULL) = (lng IS NULL) AND lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180",
            name=op.f("ck_business_location"),
        ),
        sa.CheckConstraint(
            "(phone_e164 IS NULL) = (phone_national IS NULL) AND (phone_e164 IS NULL) = (phone_region IS NULL) AND (phone_e164 IS NULL) = (phone_line_type IS NULL) AND (phone_e164 IS NULL) = (phone_valid IS NULL)",
            name=op.f("ck_business_phone_group"),
        ),
        sa.CheckConstraint("first_seen_at <= last_seen_at", name=op.f("ck_business_seen_order")),
        sa.CheckConstraint("rating BETWEEN 0 AND 5", name=op.f("ck_business_rating_range")),
        sa.CheckConstraint("review_count >= 0", name=op.f("ck_business_review_count_range")),
        sa.CheckConstraint(
            "website_domain = lower(website_domain)", name=op.f("ck_business_website_domain_lower")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_business")),
    )
    op.create_index(
        "ix_business_categories_lc",
        "business",
        ["categories_lc"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_business_country_city",
        "business",
        ["country_code", sa.literal_column("lower(city)")],
        unique=False,
    )
    op.create_index(
        "ix_business_fingerprint",
        "business",
        ["fingerprint"],
        unique=False,
        postgresql_where=sa.text("fingerprint IS NOT NULL"),
    )
    op.create_index("ix_business_last_seen", "business", ["last_seen_at", "id"], unique=False)
    op.create_index("ix_business_lat_lng", "business", ["lat", "lng"], unique=False)
    op.create_index(
        "ix_business_name_sort",
        "business",
        [sa.literal_column('lower(name COLLATE "C")'), "id"],
        unique=False,
    )
    op.create_index(
        "ix_business_prior_ids", "business", ["prior_ids"], unique=False, postgresql_using="gin"
    )
    op.create_index(
        "ix_business_rating_sort",
        "business",
        [sa.literal_column("(COALESCE(rating, -1))"), "id"],
        unique=False,
    )
    op.create_index(
        "ix_business_reviews_sort",
        "business",
        [sa.literal_column("(COALESCE(review_count, -1))"), "id"],
        unique=False,
    )
    op.create_index(
        "ix_business_search_trgm",
        "business",
        ["search_text"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"search_text": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_business_website_domain",
        "business",
        ["website_domain"],
        unique=False,
        postgresql_where=sa.text("website_domain IS NOT NULL"),
    )
    op.create_index(
        "uq_business_cid",
        "business",
        ["cid"],
        unique=True,
        postgresql_where=sa.text("cid IS NOT NULL"),
    )
    op.create_index(
        "uq_business_data_id",
        "business",
        ["data_id"],
        unique=True,
        postgresql_where=sa.text("data_id IS NOT NULL"),
    )
    op.create_index(
        "uq_business_fingerprint_idless",
        "business",
        ["fingerprint"],
        unique=True,
        postgresql_where=sa.text("place_id IS NULL AND cid IS NULL AND data_id IS NULL"),
    )
    op.create_index(
        "uq_business_place_id",
        "business",
        ["place_id"],
        unique=True,
        postgresql_where=sa.text("place_id IS NOT NULL"),
    )
    op.create_table(
        "canary_run",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column(
            "reasons", postgresql.ARRAY(Text()), server_default=sa.text("'{}'"), nullable=False
        ),
        sa.Column("places", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "fill_rates",
            postgresql.JSONB(astext_type=Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "fallback_ratios",
            postgresql.JSONB(astext_type=Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("block_kind", sa.Text(), nullable=True),
        sa.Column("format_changed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("next_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "block_kind IN ('captcha', 'unusual_traffic', 'http_429', 'http_403', 'http_5xx', 'consent_wall', 'empty_anomaly', 'bot_wall', 'timeout', 'connection')",
            name=op.f("ck_canary_run_block_kind"),
        ),
        sa.CheckConstraint("mode IN ('fast', 'browser')", name=op.f("ck_canary_run_mode")),
        sa.CheckConstraint(
            "outcome IN ('pass', 'warn', 'fail', 'blocked', 'error', 'skipped')",
            name=op.f("ck_canary_run_outcome"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_canary_run")),
    )
    op.create_index(
        "ix_canary_run_mode_started",
        "canary_run",
        ["mode", sa.literal_column("started_at DESC")],
        unique=False,
    )
    op.create_table(
        "export_file",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("format", sa.Text(), nullable=False),
        sa.Column("profile", sa.Text(), nullable=False),
        sa.Column("filter", postgresql.JSONB(astext_type=Text()), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=True),
        sa.Column("row_count", sa.BigInteger(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("path", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("format IN ('csv', 'xlsx', 'json')", name=op.f("ck_export_file_format")),
        sa.CheckConstraint("profile IN ('compact', 'full')", name=op.f("ck_export_file_profile")),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'ready', 'failed', 'expired')",
            name=op.f("ck_export_file_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_export_file")),
    )
    op.create_index("ix_export_file_created", "export_file", ["created_at", "id"], unique=False)
    op.create_table(
        "geocode_cache",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("center_lat", sa.DOUBLE_PRECISION(), nullable=False),
        sa.Column("center_lng", sa.DOUBLE_PRECISION(), nullable=False),
        sa.Column("min_lat", sa.DOUBLE_PRECISION(), nullable=False),
        sa.Column("min_lng", sa.DOUBLE_PRECISION(), nullable=False),
        sa.Column("max_lat", sa.DOUBLE_PRECISION(), nullable=False),
        sa.Column("max_lng", sa.DOUBLE_PRECISION(), nullable=False),
        sa.Column("country_code", sa.Text(), nullable=True),
        sa.Column("radius_m", sa.Integer(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_geocode_cache")),
    )
    op.create_table(
        "job",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("stage", sa.Text(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("stop_reason", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "cancel_requested", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("spec", postgresql.JSONB(astext_type=Text()), nullable=False),
        sa.Column("spec_version", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("progress", postgresql.JSONB(astext_type=Text()), nullable=False),
        sa.Column("progress_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("area", postgresql.JSONB(astext_type=Text()), nullable=True),
        sa.Column("next_ordinal", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(error IS NOT NULL) = (status = 'failed')", name=op.f("ck_job_error_iff")
        ),
        sa.CheckConstraint(
            "(finished_at IS NOT NULL) = (status IN ('completed', 'partial', 'failed', 'cancelled'))",
            name=op.f("ck_job_finished_at_iff"),
        ),
        sa.CheckConstraint(
            "(stop_reason IS NOT NULL) = (status IN ('partial', 'cancelled'))",
            name=op.f("ck_job_stop_reason_iff"),
        ),
        sa.CheckConstraint(
            "stage IN ('queued', 'planning', 'collecting', 'detailing', 'enriching', 'scoring', 'done')",
            name=op.f("ck_job_stage"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'partial', 'failed', 'cancelled')",
            name=op.f("ck_job_status"),
        ),
        sa.CheckConstraint(
            "stop_reason IN ('max_duration', 'blocked', 'cancelled', 'error_budget', 'max_results', 'format_changed')",
            name=op.f("ck_job_stop_reason"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job")),
    )
    op.create_index("ix_job_created", "job", ["created_at", "id"], unique=False)
    op.create_index(
        "ix_job_unfinished",
        "job",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('pending', 'running')"),
    )
    op.create_table(
        "parser_drift",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("ref_id", sa.Text(), nullable=True),
        sa.Column("stage", sa.Text(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("places", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "fill",
            postgresql.JSONB(astext_type=Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "fallback_hits",
            postgresql.JSONB(astext_type=Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("warnings", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("format_changed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint("source IN ('canary', 'job')", name=op.f("ck_parser_drift_source")),
        sa.CheckConstraint(
            "stage IN ('queued', 'planning', 'collecting', 'detailing', 'enriching', 'scoring', 'done')",
            name=op.f("ck_parser_drift_stage"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_parser_drift")),
    )
    op.create_index(
        op.f("ix_parser_drift_recorded_at"), "parser_drift", ["recorded_at"], unique=False
    )
    op.create_table(
        "task_queue",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("task", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=Text()), nullable=False),
        sa.Column("dedup_key", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_by", sa.Text(), nullable=True),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('ready', 'running', 'done', 'dead')", name=op.f("ck_task_queue_status")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_task_queue")),
    )
    op.create_index("ix_task_queue_status_run_at", "task_queue", ["status", "run_at"], unique=False)
    op.create_index(
        "uq_task_queue_dedup_ready",
        "task_queue",
        ["dedup_key"],
        unique=True,
        postgresql_where=sa.text("status = 'ready'"),
    )
    op.create_index(
        "uq_task_queue_dedup_running",
        "task_queue",
        ["dedup_key"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_table(
        "website",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("domain", sa.Text(), nullable=False),
        sa.Column("start_url", sa.Text(), nullable=False),
        sa.Column("final_url", sa.Text(), nullable=True),
        sa.Column("fetch_status", sa.Text(), nullable=False),
        sa.Column("enrich_mode", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("mismatch", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("crawled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "consecutive_failures", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("pages_crawled", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("cms", sa.Text(), nullable=True),
        sa.Column("pixels", postgresql.ARRAY(Text()), nullable=True),
        sa.Column("mobile_friendly", sa.Boolean(), nullable=True),
        sa.Column("https", sa.Boolean(), nullable=True),
        sa.Column("email_host", sa.Text(), nullable=True),
        sa.Column("email_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "verified_email_count", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("phone_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("social_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "cms IN ('wordpress', 'shopify', 'wix', 'squarespace', 'webflow', 'other')",
            name=op.f("ck_website_cms"),
        ),
        sa.CheckConstraint("domain NOT LIKE 'www.%'", name=op.f("ck_website_domain_no_www")),
        sa.CheckConstraint(
            "email_host IN ('google_workspace', 'microsoft_365', 'zoho', 'other', 'none')",
            name=op.f("ck_website_email_host"),
        ),
        sa.CheckConstraint(
            "enrich_mode IN ('homepage', 'key_pages', 'deep')", name=op.f("ck_website_enrich_mode")
        ),
        sa.CheckConstraint(
            "fetch_status IN ('http', 'rendered', 'blocked', 'timeout', 'dns_error', 'ssl_error', 'too_large', 'non_html', 'unsafe_target', 'budget_exhausted', 'error')",
            name=op.f("ck_website_fetch_status"),
        ),
        sa.CheckConstraint(
            "pixels <@ ARRAY['meta', 'google_ads', 'google_analytics', 'bing_ads', 'linkedin_insight', 'tiktok']::text[]",
            name=op.f("ck_website_pixels"),
        ),
        sa.CheckConstraint("domain = lower(domain)", name=op.f("ck_website_domain_lower")),
        sa.CheckConstraint("pages_crawled >= 0", name=op.f("ck_website_pages_crawled_range")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_website")),
        sa.UniqueConstraint("domain", name="uq_website_domain"),
    )
    op.create_index(
        "ix_website_has_email",
        "website",
        ["domain"],
        unique=False,
        postgresql_where=sa.text("email_count > 0"),
    )
    op.create_index(
        "ix_website_pixels", "website", ["pixels"], unique=False, postgresql_using="gin"
    )
    op.create_table(
        "worker_heartbeat",
        sa.Column("worker_id", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("worker_id", name=op.f("pk_worker_heartbeat")),
    )
    op.create_table(
        "business_merge",
        sa.Column("old_id", sa.UUID(), nullable=False),
        sa.Column("new_id", sa.UUID(), nullable=False),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["new_id"],
            ["business.id"],
            name=op.f("fk_business_merge_new_id_business"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("old_id", name=op.f("pk_business_merge")),
    )
    op.create_index(op.f("ix_business_merge_new_id"), "business_merge", ["new_id"], unique=False)
    op.create_table(
        "contact",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("website_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("platform", sa.Text(), nullable=True),
        sa.Column(
            "mail_domain",
            sa.Text(),
            sa.Computed(
                "CASE WHEN kind = 'email' THEN split_part(value, '@', 2) END", persisted=True
            ),
            nullable=True,
        ),
        sa.Column(
            "sources", postgresql.ARRAY(Text()), server_default=sa.text("'{}'"), nullable=False
        ),
        sa.Column("confidence", sa.DOUBLE_PRECISION(), nullable=False),
        sa.Column("is_official", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "flags", postgresql.ARRAY(Text()), server_default=sa.text("'{}'"), nullable=False
        ),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(kind = 'social') = (platform IS NOT NULL)",
            name=op.f("ck_contact_platform_iff_social"),
        ),
        sa.CheckConstraint(
            "flags <@ ARRAY['own_domain', 'role', 'free_mail', 'disposable', 'mx_ok', 'mx_fail', 'from_href', 'in_footer', 'on_homepage', 'on_contact_page', 'listing_match']::text[]",
            name=op.f("ck_contact_flags"),
        ),
        sa.CheckConstraint(
            "kind <> 'email' OR value = lower(value)", name=op.f("ck_contact_email_lower")
        ),
        sa.CheckConstraint("kind IN ('email', 'phone', 'social')", name=op.f("ck_contact_kind")),
        sa.CheckConstraint(
            "platform IN ('linkedin', 'facebook', 'instagram', 'x', 'youtube', 'tiktok', 'pinterest', 'whatsapp', 'telegram', 'threads', 'github')",
            name=op.f("ck_contact_platform"),
        ),
        sa.CheckConstraint("cardinality(sources) <= 10", name=op.f("ck_contact_sources_max")),
        sa.CheckConstraint("confidence BETWEEN 0 AND 1", name=op.f("ck_contact_confidence_range")),
        sa.ForeignKeyConstraint(
            ["website_id"],
            ["website.id"],
            name=op.f("fk_contact_website_id_website"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contact")),
        sa.UniqueConstraint("website_id", "kind", "value", name="uq_contact_website_kind_value"),
    )
    op.create_index(
        "ix_contact_mail_domain",
        "contact",
        ["mail_domain"],
        unique=False,
        postgresql_where=sa.text("kind = 'email'"),
    )
    op.create_table(
        "job_cell",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("keyword", sa.Text(), nullable=False),
        sa.Column("cell_id", sa.Text(), nullable=False),
        sa.Column("parent_cell_id", sa.Text(), nullable=True),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("zoom", sa.Integer(), nullable=False),
        sa.Column("min_lat", sa.DOUBLE_PRECISION(), nullable=False),
        sa.Column("min_lng", sa.DOUBLE_PRECISION(), nullable=False),
        sa.Column("max_lat", sa.DOUBLE_PRECISION(), nullable=False),
        sa.Column("max_lng", sa.DOUBLE_PRECISION(), nullable=False),
        sa.Column("center_lat", sa.DOUBLE_PRECISION(), nullable=False),
        sa.Column("center_lng", sa.DOUBLE_PRECISION(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("found", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("new_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("truncated_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'done', 'split', 'blocked', 'failed', 'skipped')",
            name=op.f("ck_job_cell_status"),
        ),
        sa.CheckConstraint(
            "truncated_reason IN ('max_depth', 'min_cell_size', 'max_cells')",
            name=op.f("ck_job_cell_truncated_reason"),
        ),
        sa.CheckConstraint("depth >= 0", name=op.f("ck_job_cell_depth_range")),
        sa.CheckConstraint("zoom BETWEEN 1 AND 21", name=op.f("ck_job_cell_zoom_range")),
        sa.ForeignKeyConstraint(
            ["job_id"], ["job.id"], name=op.f("fk_job_cell_job_id_job"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_cell")),
        sa.UniqueConstraint("job_id", "keyword", "cell_id", name="uq_job_cell_job_keyword_cell"),
    )
    op.create_index(
        "ix_job_cell_claim",
        "job_cell",
        ["job_id", "depth", "ordinal"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index("ix_job_cell_job_status", "job_cell", ["job_id", "status"], unique=False)
    op.create_table(
        "job_result",
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("business_id", sa.UUID(), nullable=False),
        sa.Column("distance_m", sa.DOUBLE_PRECISION(), nullable=True),
        sa.Column("in_area", sa.Boolean(), nullable=False),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("distance_m >= 0", name=op.f("ck_job_result_distance_range")),
        sa.ForeignKeyConstraint(
            ["business_id"],
            ["business.id"],
            name=op.f("fk_job_result_business_id_business"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"], ["job.id"], name=op.f("fk_job_result_job_id_job"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("job_id", "business_id", name=op.f("pk_job_result")),
    )
    op.create_index("ix_job_result_business", "job_result", ["business_id"], unique=False)
    op.create_index(
        "ix_job_result_distance",
        "job_result",
        ["job_id", "distance_m", "business_id"],
        unique=False,
    )
    op.create_table(
        "lead_score",
        sa.Column("business_id", sa.UUID(), nullable=False),
        sa.Column("profile", sa.Text(), nullable=False),
        sa.Column("total", sa.SmallInteger(), nullable=False),
        sa.Column("parts", postgresql.JSONB(astext_type=Text()), nullable=False),
        sa.Column("scored_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("total BETWEEN 0 AND 100", name=op.f("ck_lead_score_total_range")),
        sa.ForeignKeyConstraint(
            ["business_id"],
            ["business.id"],
            name=op.f("fk_lead_score_business_id_business"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("business_id", "profile", name=op.f("pk_lead_score")),
    )
    op.create_index(
        "ix_lead_score_profile_total",
        "lead_score",
        ["profile", "total", "business_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop every table of this revision (indexes go with them); ``pg_trgm`` is kept."""
    op.drop_table("lead_score")
    op.drop_table("job_result")
    op.drop_table("job_cell")
    op.drop_table("contact")
    op.drop_table("business_merge")
    op.drop_table("worker_heartbeat")
    op.drop_table("website")
    op.drop_table("task_queue")
    op.drop_table("parser_drift")
    op.drop_table("job")
    op.drop_table("geocode_cache")
    op.drop_table("export_file")
    op.drop_table("canary_run")
    op.drop_table("business")
    op.drop_table("breaker_state")
    op.drop_table("block_event")
    op.drop_table("app_setting")
