"""Where a board lead is: in a named area, and how far from a point.

A lead is in an area when its name or address names the area ("Road 11, Gulshan 2", "মিরপুর ১০"),
or, when it does not, when it lies within the area's radius of the area's centre. Distances are
straight lines on a flat map: at city scale the error is far below a street's width. No GIS
extension is needed. Every value is a bound parameter; the SQL text uses only these constants.
"""

import math
import re
from typing import Final

from leadatlas.domain import Area

_KM_PER_DEGREE_LAT: Final = 110.574
_KM_PER_DEGREE_LNG_AT_EQUATOR: Final = 111.320
_BANGLA_DIGIT: Final = {str(d): chr(0x09E6 + d) for d in range(10)}
# What addresses put between the words of one name: "Mirpur-10", "Gulshan, 2", "Sher-e-Bangla".
_GAP: Final = r"[[:space:],./#()-]*"


def _km_per_degree_lng(lat: float) -> float:
    return _KM_PER_DEGREE_LNG_AT_EQUATOR * math.cos(math.radians(lat))


def _word(word: str) -> str:
    return "".join(f"[{c}{_BANGLA_DIGIT[c]}]" if c in _BANGLA_DIGIT else re.escape(c) for c in word)


def alias_pattern(alias: tuple[str, ...]) -> str:
    """A regular expression for one way of writing an area, with its digits in either script.

    A Latin name must end where a word ends ("wari" is not "warish"); a number must too
    ("Mirpur 1" is not "Mirpur 10"). A Bangla name may carry an ending ("গুলশানে").
    """
    last = alias[-1]
    if last.isdigit():
        end = "(?![0-9\u09e6-\u09ef])"
    elif last.isascii():
        end = "(?![a-z0-9])"
    else:
        end = ""
    return _GAP.join(map(_word, alias)) + end


def distance_sql(name: str, lat: float, lng: float, params: dict[str, object]) -> str:
    """Kilometres from the board row's position to (``lat``, ``lng``); NULL without a position."""
    params |= {f"{name}_lat": lat, f"{name}_lng": lng, f"{name}_kx": _km_per_degree_lng(lat)}
    return (
        f"sqrt(power((lat - :{name}_lat) * {_KM_PER_DEGREE_LAT}, 2)"
        f" + power((lng - :{name}_lng) * :{name}_kx, 2))"
    )


def _within(name: str, area: Area, params: dict[str, object]) -> str:
    d_lat = area.radius_km / _KM_PER_DEGREE_LAT
    d_lng = area.radius_km / _km_per_degree_lng(area.lat)
    params |= {
        f"{name}_s": area.lat - d_lat,
        f"{name}_n": area.lat + d_lat,
        f"{name}_w": area.lng - d_lng,
        f"{name}_e": area.lng + d_lng,
        f"{name}_km": area.radius_km,
    }
    distance = distance_sql(name, area.lat, area.lng, params)
    return (
        f"(lat BETWEEN :{name}_s AND :{name}_n AND lng BETWEEN :{name}_w AND :{name}_e"
        f" AND {distance} <= :{name}_km)"
    )


def areas_sql(areas: tuple[Area, ...], params: dict[str, object]) -> str:
    """The clause for "in any of ``areas``"; ``false`` when there are none."""
    clauses = []
    for i, area in enumerate(areas):
        name = f"area_{i}"
        params[f"{name}_text"] = r"\m(?:" + "|".join(map(alias_pattern, area.aliases)) + ")"
        clauses.append(f"(search_text ~ :{name}_text OR {_within(name, area, params)})")
    return "(" + " OR ".join(clauses) + ")" if clauses else "false"
