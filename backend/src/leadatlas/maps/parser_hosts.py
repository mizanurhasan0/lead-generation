"""Host checks for URLs found in Google payloads (02-maps.md section 2.6).

Hosts are judged by their registrable domain, never by substring. Without a public-suffix
library in this module, Google's own search domains are an explicit list of the public
suffixes Google registers ``google.<suffix>`` under. The list is maintained by hand;
a missing suffix only means a Google link could slip through as a website, which the
``enrich`` website classifier still sees.
"""

import re

MAX_HOST_CHARS = 253
_LDH_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")

_GOOGLE_SUFFIX_LIST = """
com ad ae al am as at az ba be bf bg bi bj bs bt by ca cat cd cf cg ch ci cl cm cn cv cz
de dj dk dm dz ee es fi fm fr ga ge gg gl gm gr gy hn hr ht hu ie im iq is it je jo kg ki
kz la li lk lt lu lv md me mg mk ml mn mu mv mw ne nl no nr nu pl pn ps pt ro rs ru rw sc
se sh si sk sm sn so sr st td tg tl tm tn to tt vu ws
com.af com.ag com.ar com.au com.bd com.bh com.bn com.bo com.br com.bz com.co com.cu
com.cy com.do com.ec com.eg com.et com.fj com.gh com.gi com.gt com.hk com.jm com.kh
com.kw com.lb com.ly com.mm com.mt com.mx com.my com.na com.ng com.ni com.np com.om
com.pa com.pe com.pg com.ph com.pk com.pr com.py com.qa com.sa com.sb com.sg com.sl
com.sv com.tj com.tr com.tw com.ua com.uy com.vc com.vn
co.ao co.bw co.ck co.cr co.id co.il co.in co.jp co.ke co.kr co.ls co.ma co.mz co.nz
co.th co.tz co.ug co.uk co.uz co.ve co.vi co.za co.zm co.zw
"""
GOOGLE_SUFFIXES = frozenset(_GOOGLE_SUFFIX_LIST.split())
"""Public suffixes ``s`` for which ``google.<s>`` is a Google search domain."""

BLOCKED_DOMAINS = frozenset(
    {"googleusercontent.com", "gstatic.com", "googleadservices.com", "doubleclick.net", "goo.gl"}
)
"""Other Google-owned content and ad registrable domains."""

GOOGLE_LABEL = "google"


def host_ok(host: str) -> bool:
    """A host name made of LDH labels (after IDNA encoding), with at least one dot."""
    if not host or len(host) > MAX_HOST_CHARS:
        return False
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return False
    labels = ascii_host.split(".")
    return len(labels) > 1 and all(_LDH_LABEL.match(label) for label in labels)


def is_google_or_ad_host(host: str) -> bool:
    """True when the registrable domain is ``google.<Google suffix>`` or a blocked domain."""
    host = host.lower().rstrip(".")
    if any(host == d or host.endswith("." + d) for d in BLOCKED_DOMAINS):
        return True
    labels = host.split(".")
    for index, label in enumerate(labels):
        if label == GOOGLE_LABEL and ".".join(labels[index + 1 :]) in GOOGLE_SUFFIXES:
            return True
    return False
