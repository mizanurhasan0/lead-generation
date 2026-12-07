"""Column type shorthands shared by the table classes (05-storage.md section 1)."""

from sqlalchemy import Boolean, DateTime, Integer, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, DOUBLE_PRECISION, JSONB, UUID

UUID_PK_DEFAULT = text("gen_random_uuid()")
EMPTY_ARRAY = text("'{}'")
EMPTY_OBJECT = text("'{}'")
ZERO = text("0")
FALSE = text("false")

Uuid = UUID(as_uuid=True)
Ts = DateTime(timezone=True)
Float: DOUBLE_PRECISION[float] = DOUBLE_PRECISION()
TextArray = ARRAY(Text())
Json = JSONB()

__all__ = [
    "EMPTY_ARRAY",
    "EMPTY_OBJECT",
    "FALSE",
    "UUID_PK_DEFAULT",
    "ZERO",
    "Boolean",
    "Float",
    "Integer",
    "Json",
    "Text",
    "TextArray",
    "Ts",
    "Uuid",
]
