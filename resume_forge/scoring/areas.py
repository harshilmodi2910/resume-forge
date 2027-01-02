"""Areas people write instead of a city: Northern Virginia and the Washington DC metro, with the places in them."""
from __future__ import annotations

import re

_NOVA = """alexandria|aldie|annandale|arlington|ashburn|bailey's crossroads|ballston|bristow|broadlands|burke|centreville|clifton
crystal city|dale city|dulles|dumfries|fairfax|fairfax county|fairfax station|falls church|fort belvoir|fort myer|gainesville|great falls
haymarket|herndon|kingstowne|lansdowne|leesburg|lorton|loudoun county|manassas|manassas park|mclean|merrifield|mount vernon|newington|nokesville
oakton|occoquan|pentagon city|prince william county|purcellville|quantico|reston|rosslyn|south riding|springfield|sterling|triangle
tysons|tysons corner|vienna|west falls church|woodbridge"""
_MARYLAND = """adelphi|andrews afb|beltsville|bethesda|bowie|burtonsville|capitol heights|chevy chase|clinton|college park|gaithersburg|germantown
greenbelt|hyattsville|joint base andrews|kensington|lanham|largo|landover|laurel|montgomery county|new carrollton|north bethesda|olney
oxon hill|potomac|prince george's county|riverdale|rockville|silver spring|suitland|takoma park|upper marlboro|wheaton"""


def _towns(text: str, state: str) -> set[tuple[str, str]]:
    return {(x, state) for x in text.replace("\n", "|").split("|")}


NOVA = _towns(_NOVA, "VA")
DC_METRO = NOVA | _towns(_MARYLAND, "MD") | {("washington", "DC")}
# Towns whose name alone could be somewhere else
_COMMON = {"alexandria", "arlington", "ashburn", "burke", "clifton", "clinton", "fairfax", "gainesville", "germantown", "kensington", "largo", "laurel",
           "mount vernon", "riverdale", "springfield", "sterling", "triangle", "vienna", "woodbridge", "washington", "bowie"}
_AREA = re.compile(r"^(?:the )?(?:greater )?(?:(?P<nova>northern virginia|northern va|nova)|"
                   r"(?P<dc>washington,? ?d\.?c\.?,? (?:metro|metropolitan)|d\.?c\.?,? (?:metro|metropolitan)|dmv|national capital region|"
                   r"washington metropolitan|washington metro))(?: (?:area|region))?$", re.I)


def area(text: str) -> set[tuple[str, str]] | None:
    """The (city, state) pairs of an area, or None when the text is not one."""
    m = _AREA.match(" ".join(text.split()).strip(" ."))
    return None if not m else NOVA if m["nova"] else DC_METRO


def has(places: set[tuple[str, str]], city: str | None, state: str | None) -> bool:
    """Is this place in the area? A state alone counts when the area lies in it, as it does for a city of yours."""
    if city and state:
        return (city, state) in places
    if city:
        return city not in _COMMON and any(city == c for c, _ in places)
    return any(state == s for _, s in places)
