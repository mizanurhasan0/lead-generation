"""Storage settings (01-contracts.md section 7.5, 05-storage.md section 17)."""

from pydantic import BaseModel, Field, PositiveInt, SecretStr


class StorageSettings(BaseModel):
    """Tunables of the ``storage`` module."""

    db_pool_size: PositiveInt = 10
    db_max_overflow: int = Field(default=5, ge=0)
    db_statement_timeout_ms: PositiveInt = 15_000
    db_lock_timeout_ms: PositiveInt = 5_000
    db_retry_attempts: int = Field(default=3, ge=0)
    db_connect_timeout_s: float = Field(default=10.0, gt=0, le=300)
    db_stream_chunk_rows: PositiveInt = 500
    lead_count_cap: PositiveInt = 10_000
    retired_contact_retention_days: PositiveInt = 90
    audit_retention_days: PositiveInt | None = Field(default=365, description="None = keep")
    secret_key_previous: tuple[SecretStr, ...] = ()
