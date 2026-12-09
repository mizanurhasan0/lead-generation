"""The board's SQL: which open places are a Google lead, and what that lead then shows.

The rule is "never lose a business or a contact":

* An open place is the same business as a Google lead only when both have the same loose name,
  within about 150 m, or within about 1 km with the same phone. Similar is not the same
  ("Dr. Rahman Dental" and "Dr. Karim Dental" share a building and a reception number), and a
  shared phone alone proves nothing. Empty names match nothing.
* A place that matches more than one Google lead is ambiguous: it fills none of them and stays
  listed, so no business gets another one's contact.
* The Google row fills its gaps (phone, email, own website, social page) from all of its
  matches that pass the confidence filter; an unknown confidence passes.
* A matched open place is hidden only when every contact it has is shown on such a Google row.
  Otherwise it stays listed on its own.

Every value reaching SQL is a bound parameter (``:profile``, ``:min_confidence``); the only
interpolated text is chosen from the constants below.
"""

from typing import Final

from leadatlas.domain import ContactFlag
from leadatlas.storage.tables.open_place import NAME_KEY_SQL

_BNAME: Final = NAME_KEY_SQL.replace("lower(name)", "lower(b.name)")
_NEAR_KM: Final = "abs(o.lat - b.lat) < 0.009 AND abs(o.lng - b.lng) < 0.0098"
_NEAR_BLOCK: Final = "abs(o.lat - b.lat) < 0.00135 AND abs(o.lng - b.lng) < 0.00147"
_SAME_NAME: Final = f"o.name_key <> '' AND o.name_key = {_BNAME}"
_BY_PHONE: Final = f"o.phone_e164 = b.phone_e164 AND {_NEAR_KM} AND {_SAME_NAME}"
_BY_NAME: Final = f"{_SAME_NAME} AND {_NEAR_BLOCK}"

_BEST: Final = "ORDER BY o.confidence DESC NULLS LAST, o.source_id"
_UNUSABLE: Final = ", ".join(f"'{f.value}'" for f in (ContactFlag.MX_FAIL, ContactFlag.DISPOSABLE))


def _first(column: str, present: str) -> str:
    return f"(array_agg(o.{column} {_BEST}) FILTER (WHERE o.{present} IS NOT NULL))[1] AS {column}"


def _same_url(left: str, right: str) -> str:
    """Compare links without scheme, ``www.``, letter case or trailing slash."""
    bare = r"regexp_replace(lower({}), '^https?://(www\.)?|/+$', '', 'g')"
    return f"{bare.format(left)} = {bare.format(right)}"


BOARD: Final = f"""
WITH candidates AS (
    SELECT b.id AS business_id, o.source_id FROM business b JOIN open_place o ON {_BY_PHONE}
    UNION
    SELECT b.id, o.source_id FROM business b JOIN open_place o ON {_BY_NAME}
),
pairs AS (
    SELECT business_id, source_id
    FROM (SELECT *, count(*) OVER (PARTITION BY source_id) AS leads FROM candidates) c
    WHERE leads = 1
),
merged_text AS (
    SELECT p.business_id, string_agg(o.name || ' ' || coalesce(o.address, ''), ' ') AS hidden
    FROM pairs p JOIN open_place o ON o.source_id = p.source_id
    GROUP BY p.business_id
),
fill AS (
    SELECT p.business_id,
        {_first("phone_e164", "phone_e164")},
        {_first("phone_line_type", "phone_e164")},
        {_first("email", "email")},
        {_first("website_url", "website_url")},
        {_first("social_url", "social_url")},
        string_agg(o.category_path, ' ') AS category_path
    FROM pairs p JOIN open_place o ON o.source_id = p.source_id
    WHERE o.confidence IS NULL OR o.confidence >= :min_confidence
    GROUP BY p.business_id
),
google AS (
    SELECT 'google' AS source, b.id::text AS key, b.name, b.primary_category AS category,
        lower(coalesce(b.primary_category, '') || ' ' || array_to_string(b.categories_lc, ' ')
            || ' ' || coalesce(m.category_path, '')) AS category_text,
        b.address_full AS address, b.lat, b.lng,
        coalesce(b.phone_e164, m.phone_e164) AS phone,
        CASE WHEN b.phone_e164 IS NULL THEN m.phone_line_type ELSE b.phone_line_type END
            AS phone_type,
        coalesce(e.value, m.email) AS email,
        CASE WHEN b.website_kind = 'site' THEN b.website_url
            ELSE coalesce(m.website_url, b.website_url) END AS website_url,
        coalesce(b.website_kind = 'site', false) OR m.website_url IS NOT NULL AS has_own_site,
        coalesce(CASE WHEN b.website_kind = 'social_only' THEN b.website_url END, m.social_url)
            AS social_url,
        b.maps_url AS map_url, b.rating, b.review_count, s.total::int AS score,
        s.parts AS score_parts, NULL::float8 AS confidence,
        EXISTS (SELECT 1 FROM pairs p JOIN open_place o ON o.source_id = p.source_id
            WHERE p.business_id = b.id AND o.source = 'overture') AS also_in_overture,
        lower(b.name || ' ' || coalesce(b.address_full, '') || ' ' || coalesce(t.hidden, ''))
            AS search_text,
        EXISTS (SELECT 1 FROM pairs p JOIN open_place o ON o.source_id = p.source_id
            WHERE p.business_id = b.id AND o.source = 'osm') AS also_in_osm
    FROM business b
    LEFT JOIN merged_text t ON t.business_id = b.id
    LEFT JOIN lead_score s ON s.business_id = b.id AND s.profile = :profile
    LEFT JOIN fill m ON m.business_id = b.id
    LEFT JOIN LATERAL (
        SELECT c.value FROM website w JOIN contact c ON c.website_id = w.id
        WHERE w.domain = b.website_domain AND c.kind = 'email' AND c.retired_at IS NULL
            AND NOT c.flags && ARRAY[{_UNUSABLE}]
        ORDER BY c.is_official DESC, c.confidence DESC, c.value LIMIT 1
    ) e ON true
),
shown AS (
    SELECT p.source_id FROM pairs p
    JOIN open_place o ON o.source_id = p.source_id
    JOIN google g ON g.key = p.business_id::text
    WHERE (o.phone_e164 IS NULL OR coalesce(o.phone_e164 = g.phone, false))
        AND (o.email IS NULL OR coalesce(lower(o.email) = lower(g.email), false))
        AND (o.website_url IS NULL
            OR coalesce({_same_url("o.website_url", "g.website_url")}, false))
        AND (o.social_url IS NULL
            OR coalesce({_same_url("o.social_url", "g.social_url")}, false))
),
twins AS (
    SELECT o.source_id AS osm_id
    FROM open_place o
    JOIN open_place t ON t.source = 'overture' AND t.name_key = o.name_key
        AND abs(t.lat - o.lat) < 0.00135 AND abs(t.lng - o.lng) < 0.00147
        AND (o.phone_e164 IS NULL OR t.phone_e164 = o.phone_e164)
        AND (o.email IS NULL OR lower(t.email) = lower(o.email))
        AND (o.website_url IS NULL OR t.website_url = o.website_url)
    WHERE o.source = 'osm' AND o.name_key <> ''
        AND NOT EXISTS (SELECT 1 FROM shown x WHERE x.source_id = t.source_id)
),
board AS (
    SELECT * FROM google
    UNION ALL
    SELECT o.source, o.source_id, o.name, o.category, coalesce(o.category_path, ''),
        o.address, o.lat, o.lng, o.phone_e164, o.phone_line_type, o.email, o.website_url,
        o.website_url IS NOT NULL, o.social_url, NULL, NULL::float8, NULL::int, NULL::int,
        NULL::jsonb, o.confidence, false, lower(o.name || ' ' || coalesce(o.address, '')), false
    FROM open_place o
    WHERE NOT EXISTS (SELECT 1 FROM shown x WHERE x.source_id = o.source_id)
        AND NOT EXISTS (SELECT 1 FROM twins w WHERE w.osm_id = o.source_id)
)
"""  # noqa: S608 - built from this module's constants only
