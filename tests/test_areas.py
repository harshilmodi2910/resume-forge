"""Areas in "Cities or states you can work in": Northern Virginia and the Washington DC metro."""
import pytest

from resume_forge.scoring.match import _place_match, hard_flags, scan_hard_requirements
from resume_forge.scoring.profile import Profile

MINE = ["Ashburn, VA", "Northern Virginia", "Washington DC metro"]


@pytest.mark.parametrize("place,mine,ok", [
    ("Herndon, VA", "Northern Virginia", True), ("Reston, Virginia", "NoVA", True), ("Reston", "Northern Virginia", True),
    ("Tysons Corner, VA", "northern virginia area", True), ("Richmond, VA", "Northern Virginia", False),
    ("Washington, DC", "Northern Virginia", False), ("Washington, D.C", "Washington DC metro", True), ("Washington, DC", "Washington, DC metro area", True),
    ("Bethesda, MD", "DC metro", True), ("Baltimore, MD", "Washington DC metro", False), ("Herndon, VA", "Washington DC metro", True),
    ("Arlington, TX", "Northern Virginia", False), ("Arlington", "Northern Virginia", False), ("Springfield, IL", "Northern Virginia", False),
    ("Northern Virginia", "Washington DC metro", True), ("Washington DC Metro Area", "Northern Virginia", True),
    ("Richmond, VA", "Virginia", True), ("Ashburn, VA", "Ashburn", True)])
def test_places_and_areas(place, mine, ok):
    assert _place_match(place, mine) is ok


@pytest.mark.parametrize("where,status", [("Herndon, VA", "pass"), ("Reston, VA (Hybrid)", "pass"), ("Richmond, VA", "fail")])
def test_the_location_flag_knows_areas(where, status):
    text = f"SOC Analyst\nLocation: {where}\n"
    flag = next(f for f in hard_flags(scan_hard_requirements(text, {}), Profile(locations=MINE, willing_to_relocate=False)) if f.name == "Location")
    assert flag.status == status
