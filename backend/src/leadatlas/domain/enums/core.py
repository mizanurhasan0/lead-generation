"""Core domain enumerations (01-contracts.md section 2). Values are member names in lower case."""

from enum import StrEnum


class CollectMode(StrEnum):
    """How places are collected from Google Maps."""

    FAST = "fast"
    DETAILED = "detailed"
    HYBRID = "hybrid"


class EnrichMode(StrEnum):
    """How deeply business websites are crawled; declaration order is depth order."""

    OFF = "off"
    HOMEPAGE = "homepage"
    KEY_PAGES = "key_pages"
    DEEP = "deep"

    def covers(self, other: "EnrichMode") -> bool:
        """Return whether a crawl at this depth is at least as deep as one at ``other``."""
        order = tuple(EnrichMode)
        return order.index(self) >= order.index(other)


class JobStatus(StrEnum):
    """Lifecycle status of a job."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StopReason(StrEnum):
    """Why a job ended early (``PARTIAL`` or ``CANCELLED``)."""

    MAX_DURATION = "max_duration"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"
    ERROR_BUDGET = "error_budget"
    MAX_RESULTS = "max_results"
    FORMAT_CHANGED = "format_changed"


class JobStage(StrEnum):
    """Pipeline stage a job is in."""

    QUEUED = "queued"
    PLANNING = "planning"
    COLLECTING = "collecting"
    DETAILING = "detailing"
    ENRICHING = "enriching"
    SCORING = "scoring"
    DONE = "done"


class CellStatus(StrEnum):
    """Processing status of one grid cell for one keyword."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    SPLIT = "split"
    BLOCKED = "blocked"
    FAILED = "failed"
    SKIPPED = "skipped"


class PlaceSource(StrEnum):
    """Which Google payload a place was parsed from."""

    FAST_SEARCH = "fast_search"
    SEARCH_STATE = "search_state"
    SEARCH_XHR = "search_xhr"
    PLACE_STATE = "place_state"
    DETAIL_RPC = "detail_rpc"


class WebsiteKind(StrEnum):
    """Classification of a listing's website link."""

    NONE = "none"
    SITE = "site"
    SOCIAL_ONLY = "social_only"
    DIRECTORY = "directory"
    INVALID = "invalid"


class FetchStatus(StrEnum):
    """Outcome of fetching or rendering one URL."""

    HTTP = "http"
    RENDERED = "rendered"
    BLOCKED = "blocked"
    TIMEOUT = "timeout"
    DNS_ERROR = "dns_error"
    SSL_ERROR = "ssl_error"
    TOO_LARGE = "too_large"
    NON_HTML = "non_html"
    UNSAFE_TARGET = "unsafe_target"
    BUDGET_EXHAUSTED = "budget_exhausted"
    ERROR = "error"


class ContactKind(StrEnum):
    """Kind of contact point."""

    EMAIL = "email"
    PHONE = "phone"
    SOCIAL = "social"


class SocialPlatform(StrEnum):
    """Social network of a social contact."""

    LINKEDIN = "linkedin"
    FACEBOOK = "facebook"
    INSTAGRAM = "instagram"
    X = "x"
    YOUTUBE = "youtube"
    TIKTOK = "tiktok"
    PINTEREST = "pinterest"
    WHATSAPP = "whatsapp"
    TELEGRAM = "telegram"
    THREADS = "threads"
    GITHUB = "github"


class ContactFlag(StrEnum):
    """Evidence flags attached to a contact."""

    OWN_DOMAIN = "own_domain"
    ROLE = "role"
    FREE_MAIL = "free_mail"
    DISPOSABLE = "disposable"
    MX_OK = "mx_ok"
    MX_FAIL = "mx_fail"
    FROM_HREF = "from_href"
    IN_FOOTER = "in_footer"
    ON_HOMEPAGE = "on_homepage"
    ON_CONTACT_PAGE = "on_contact_page"
    LISTING_MATCH = "listing_match"


class PhoneLineType(StrEnum):
    """Line type of a normalized phone number."""

    MOBILE = "mobile"
    FIXED_LINE = "fixed_line"
    FIXED_OR_MOBILE = "fixed_or_mobile"
    VOIP = "voip"
    TOLL_FREE = "toll_free"
    PREMIUM_RATE = "premium_rate"
    SHARED_COST = "shared_cost"
    UAN = "uan"
    PAGER = "pager"
    UNKNOWN = "unknown"


class EmailHost(StrEnum):
    """Mail provider behind a domain's MX records."""

    GOOGLE_WORKSPACE = "google_workspace"
    MICROSOFT_365 = "microsoft_365"
    ZOHO = "zoho"
    OTHER = "other"
    NONE = "none"


class BlockKind(StrEnum):
    """Kind of evidence that a target is refusing us."""

    CAPTCHA = "captcha"
    UNUSUAL_TRAFFIC = "unusual_traffic"
    HTTP_429 = "http_429"
    HTTP_403 = "http_403"
    HTTP_5XX = "http_5xx"
    CONSENT_WALL = "consent_wall"
    EMPTY_ANOMALY = "empty_anomaly"
    BOT_WALL = "bot_wall"
    TIMEOUT = "timeout"
    CONNECTION = "connection"


class FailureCause(StrEnum):
    """Cause recorded on a circuit breaker failure; selects the cooldown."""

    CAPTCHA = "captcha"
    UNUSUAL_TRAFFIC = "unusual_traffic"
    HTTP_429 = "http_429"
    HTTP_403 = "http_403"
    HTTP_5XX = "http_5xx"
    BOT_WALL = "bot_wall"
    TIMEOUT = "timeout"
    CONNECTION = "connection"
    EMPTY_HTML = "empty_html"
    OTHER = "other"


class BreakerState(StrEnum):
    """State of a circuit breaker for one target."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class Cms(StrEnum):
    """Detected content management system."""

    WORDPRESS = "wordpress"
    SHOPIFY = "shopify"
    WIX = "wix"
    SQUARESPACE = "squarespace"
    WEBFLOW = "webflow"
    OTHER = "other"


class Pixel(StrEnum):
    """Detected advertising or analytics tag."""

    META = "meta"
    GOOGLE_ADS = "google_ads"
    GOOGLE_ANALYTICS = "google_analytics"
    BING_ADS = "bing_ads"
    LINKEDIN_INSIGHT = "linkedin_insight"
    TIKTOK = "tiktok"


class ExportFormat(StrEnum):
    """File format of an export."""

    CSV = "csv"
    XLSX = "xlsx"
    JSON = "json"


class ExportProfile(StrEnum):
    """Column set of an export."""

    COMPACT = "compact"
    FULL = "full"


class UserRole(StrEnum):
    """Role of an application user."""

    ADMIN = "admin"
    MEMBER = "member"


class Weekday(StrEnum):
    """Day of the week, Monday first."""

    MONDAY = "monday"
    TUESDAY = "tuesday"
    WEDNESDAY = "wednesday"
    THURSDAY = "thursday"
    FRIDAY = "friday"
    SATURDAY = "saturday"
    SUNDAY = "sunday"
