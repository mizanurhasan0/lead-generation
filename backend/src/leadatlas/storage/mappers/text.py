"""Text normalisation applied by every mapper before a write (05-storage.md section 1)."""

NAME_MAX = 300
DESCRIPTION_MAX = 5_000
URL_MAX = 2_048
ERROR_MAX = 1_000
TEXT_MAX = 500


def clip(value: str, limit: int) -> str:
    """Truncate ``value`` to ``limit`` characters."""
    return value[:limit]


def opt_text(value: str | None, limit: int = TEXT_MAX) -> str | None:
    """Optional text: empty or whitespace becomes ``None``; longer input is truncated."""
    if value is None or not value.strip():
        return None
    return value[:limit]


def opt_url(value: str | None) -> str | None:
    """Optional URL capped at 2 048 characters."""
    return opt_text(value, URL_MAX)
