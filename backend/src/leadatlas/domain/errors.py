"""Exception hierarchy. Remote conditions are data; exceptions signal programmer errors,
invalid configuration, broken invariants and the few conditions retrying cannot fix."""


class LeadAtlasError(Exception):
    """Base class of every exception raised deliberately by LeadAtlas code."""


class ConfigError(LeadAtlasError):
    """Settings are missing or invalid."""


class InvalidInput(LeadAtlasError):  # noqa: N818 - name fixed by 01-contracts.md section 5
    """Domain validation failed outside Pydantic."""


class LocationNotFound(LeadAtlasError):  # noqa: N818 - name fixed by 01-contracts.md section 5
    """The geocoder found nothing for the requested location."""


class GeocoderUnavailable(LeadAtlasError):  # noqa: N818 - name fixed by 01-contracts.md section 5
    """The geocoder could not be reached or answered unusably; this is not "not found"."""


class OpenDataUnavailable(LeadAtlasError):  # noqa: N818 - mirrors GeocoderUnavailable
    """An open dataset could not be downloaded or read; nothing already stored is changed."""


class FormatChanged(LeadAtlasError):  # noqa: N818 - name fixed by 01-contracts.md section 5
    """A Google payload is no longer parseable at all; retrying cannot help."""


class StorageError(LeadAtlasError):
    """The storage layer failed."""


class QueueError(LeadAtlasError):
    """The task queue failed."""


class SchemaNotCurrentError(LeadAtlasError):
    """The database schema is not at the head migration; run ``leadatlas db migrate``."""


class NotFound(LeadAtlasError):  # noqa: N818 - name fixed by 01-contracts.md section 5
    """The requested entity does not exist."""


class Conflict(LeadAtlasError):  # noqa: N818 - name fixed by 01-contracts.md section 5
    """The operation conflicts with the entity's current state, e.g. cancelling a finished job."""
