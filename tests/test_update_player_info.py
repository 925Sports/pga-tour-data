"""Tests for scripts/update_player_info.py (player_info.csv / player_ties.csv automation)."""
from __future__ import annotations

import csv
import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import update_player_info as upi  # noqa: E402

INFO_HEADER = ["Player's Name", "Height", "Weight", "Birthplace City", "Birthplace State", "College",
               "College City", "College State", "Plays From", "Plays From State", "Birth Date",
               "Exempt Status", "Combined States", "Birthplace City and State", "College City and State",
               "Plays From City and State", "Headshot Link", "", ""]
TIES_HEADER = ["PLAYER", "LOCATION", "Latitude", "Longitude", "DISTANCE (miles)", "COMBINE", "Local Ties",
               "TOURNAMENT LOCATION", "Latitude Tournament", "Longitude Tournament", "TYPE"]


def _csv_bytes(header, rows, trailing_newline=False):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for r in rows:
        w.writerow(r)
    text = buf.getvalue()
    if not trailing_newline:
        text = text[:-2]
    return text.encode("utf-8")


@pytest.fixture
def data_dir(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    info_rows = [
        ["Scottie Scheffler", "6'3\"", "200", "Dallas", "Texas", "University of Texas", "Austin", "Texas",
         "Dallas, TX", "Texas", "6/21/1996", "Top 125 FedExCup 2024", "Texas-Texas-Texas", "Dallas, Texas",
         "Austin, Texas", "Dallas, Texas", "https://example.com/46046.png", "", ""],
        ["Joseph Dean", "N/A", "N/A", "Leeds", "England", "None", "None", "None", "Leeds, England", "England",
         "1/1/1995", "N/A", "England-None-England", "Leeds, England", "N/A", "Leeds, England", "", "", ""],
        ["M.J. Daffue", "N/A", "N/A", "Pretoria", "South Africa", "None", "None", "None", "Pretoria, South Africa",
         "South Africa", "1/13/1989", "N/A", "South Africa-None-South Africa", "Pretoria, South Africa", "N/A",
         "Pretoria, South Africa", "", "", ""],
        ["Nicolai Højgaard", "6'2\"", "193", "Billund", "Denmark", "None", "None", "None", "Aarhus, Denmark",
         "Denmark", "3/12/2001", "N/A", "Denmark-None-Denmark", "Billund, Denmark", "N/A", "Aarhus, Denmark", "", "", ""],
        ["", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", ""],
    ]
    (d / "player_info.csv").write_bytes(_csv_bytes(INFO_HEADER, info_rows))
    ties_rows = [
        ["Scottie Scheffler", "Dallas, Texas", "32.7767° N", "96.7970° W", "499.9730235",
         "Scottie SchefflerNot Likely", "Not Likely", "Detroit, MI", "42.4263°N", "83.1262°W", "BIRTH LOCATION"],
        ["Scottie Scheffler", "Austin, Texas", "30.2672° N", "97.7431° W", "600.1",
         "Scottie SchefflerNot Likely", "Not Likely", "Detroit, MI", "42.4263°N", "83.1262°W", "COLLEGE"],
        ["Nicolai Højgaard", "Billund, Denmark", "55.7247° N", "9.1196° E", "100",
         "Nicolai HøjgaardNot Likely", "Not Likely", "Detroit, MI", "42.4263°N", "83.1262°W", "BIRTH LOCATION"],
        ["Adam Long", "St. Louis, Missouri", "38.6270° N", "90.1994° W", "300",
         "Adam LongNot Likely", "Not Likely", "Detroit, MI", "42.4263°N", "83.1262°W", "BIRTH LOCATION"],
        ["Adam Long", "Jupiter, Florida", "26.9342° N", "80.0942° W", "900",
         "Adam LongNot Likely", "Not Likely", "Detroit, MI", "42.4263°N", "83.1262°W", "RECIDENCE"],
        ["", "", "", "", "", "Not Likely", "Not Likely", "Detroit, MI", "42.4263°N", "83.1262°W", "RECIDENCE"],
    ]
    (d / "player_ties.csv").write_bytes(_csv_bytes(TIES_HEADER, ties_rows))
    field_header = ["tour", "event_name", "course_name", "date_start", "country", "dg_id", "player_name", "player_num", "am"]
    (d / "dg_field.csv").write_bytes(_csv_bytes(field_header, [
        ["pga", "Old Event", "Old Course", "2026-12-10", "USA", "1", "Scheffler, Scottie", "46046", "0"],
        ["pga", "Old Event", "Old Course", "2026-12-10", "USA", "2", "Woods, Tiger", "8793", "0"],
        ["pga", "Old Event", "Old Course", "2026-12-10", "ENG", "3", "Dean, Joe", "111", "0"],
        ["pga", "Old Event", "Old Course", "2026-12-10", "RSA", "4", "Daffue, MJ", "222", "0"],
        ["pga", "Old Event", "Old Course", "2026-12-10", "DEN", "5", "Hojgaard, Nicolai", "333", "0"],
        ["pga", "Old Event", "Old Course", "2026-12-10", "USA", "6", "Long, Adam", "35449", "0"],
    ]))
    (d / "upcoming_field.csv").write_bytes(_csv_bytes(field_header, [
        ["pga", "Old Event", "Old Course", "2026-12-03", "ESP", "7", "Hidalgo, Angel", "444", "0"],
        ["pga", "Old Event", "Old Course", "2026-12-03", "USA", "8", "Bryant, Davis", "555", "0"],
    ]))
    (d / "dg_skill_ratings.csv").write_bytes(_csv_bytes(["dg_id", "player_name"], [["2", "Woods, Tiger"]]))
    (d / "pga_tour_player_logs_2026_PGA.csv").write_bytes(_csv_bytes(
        ["player_name", "dg_id"], [["Woods, Tiger", "2"], ["Hidalgo Portillo, Angel", "7"], ["Nobody, New", "9"]]))
    (d / "dg_schedule.csv").write_bytes(_csv_bytes(
        ["tour", "event_name", "location", "latitude", "longitude", "start_date", "course"],
        [["pga", "The American Express", "La Quinta, CA", "33.643", "-116.267", "2026-01-22", "Pete Dye Stadium Course"]]))
    (d / "upcoming_event_previews.json").write_text(json.dumps({"events": [
        {"event_name": "The American Express", "start_date": "2027-01-21", "course": "Pete Dye Stadium Course",
         "location": "California"}]}))
    return d


def _run(data_dir, *extra):
    return upi.main(["--data-dir", str(data_dir), "--today", "2026-12-27", *extra])


# ---------------------------------------------------------------------------
# Labels / haversine
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("miles,label", [
    (None, "Not Listed"), ("", "Not Listed"),
    (0, "Extremely Likely"), (14.999, "Extremely Likely"),
    (15, "Very Likely"), (29.99, "Very Likely"),
    (30, "Likely"), (59.9, "Likely"),
    (60, "Possible"), (99.99, "Possible"),
    (100, "Not Likely"), (2500, "Not Likely"),
])
def test_local_ties_label_thresholds(miles, label):
    assert upi.local_ties_label(miles) == label


def test_haversine_matches_known_distance():
    # Dallas -> Detroit is ~1000 miles; Los Angeles -> New York ~2446 miles
    d = upi.haversine_miles(32.7767, -96.7970, 42.4263, -83.1262)
    assert 990 < d < 1010
    d2 = upi.haversine_miles(34.0522, -118.2437, 40.7128, -74.0060)
    assert 2430 < d2 < 2460
    assert upi.haversine_miles(10, 10, 10, 10) == 0


def test_parse_latlon_hemispheres():
    assert upi.parse_latlon("32.7767° N") == pytest.approx(32.7767)
    assert upi.parse_latlon("96.7970° W") == pytest.approx(-96.7970)
    assert upi.parse_latlon("42.4263°N") == pytest.approx(42.4263)
    assert upi.parse_latlon("5.8398° W") == pytest.approx(-5.8398)
    assert upi.parse_latlon("33.9° S") == pytest.approx(-33.9)
    assert upi.parse_latlon("") is None


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------

def test_name_keys_match_hub_conventions():
    assert upi.name_key("Hojgaard, Nicolai") == upi.name_key("Nicolai Højgaard")
    assert upi.name_key("Howell III, Charles") == upi.name_key("Charles Howell III")
    assert upi.name_key("Potter, Jr., Ted") == upi.name_key("Ted Potter Jr.")
    assert upi.display_name_from_dg("Card III, Jay") == "Jay Card III"
    assert upi.display_name_from_dg("Potter, Jr., Ted") == "Ted Potter Jr."
    assert upi.display_name_from_dg("Woods, Tiger") == "Tiger Woods"


def test_alias_matching_is_conservative():
    assert upi.names_equivalent("Dean, Joe", "Joseph Dean")
    assert upi.names_equivalent("Daffue, MJ", "M.J. Daffue")
    assert upi.names_equivalent("Elvira Mijares, Ignacio", "Nacho Elvira")
    assert not upi.names_equivalent("Kim, Minkyu", "Michael Kim")
    assert not upi.names_equivalent("Brown, Blades", "Barclay Brown")
    idx = upi.NameIndex(["Sang-hee Lee", "Seungtaek Lee", "Tom Kim"])
    # ambiguous initial -> not matched
    assert idx.find("Lee, S.T.") is None
    # unique initial -> matched
    assert idx.find("Kim, T.K.") == "Tom Kim"


# ---------------------------------------------------------------------------
# Wikipedia parsing
# ---------------------------------------------------------------------------

WIKI_DAVIS = """{{Infobox golfer
| name              = Davis Bryant
| birth_date        = {{birth date and age|2000|1|7}}
| birth_place       = [[Aurora, Colorado]], U.S.
| height            = 6 ft 1 in
| weight            = 180 lb
| residence         = [[Denver]], Colorado<br>[[Orlando, Florida]]
| college           = [[University of California, Berkeley]]<br>[[Oklahoma State University]]
| year_pro          = 2023
}}
'''Davis Bryant''' is an American golfer.
"""


def test_enrichment_parsing_infobox():
    f = upi.parse_infobox(WIKI_DAVIS)
    assert upi._strip_wiki_markup(f["birth_place"]) == "Aurora, Colorado, U.S."
    assert upi.split_place(upi._strip_wiki_markup(f["birth_place"])) == ("Aurora", "Colorado")
    assert upi._strip_wiki_markup(f["residence"]) == "Denver, Colorado"
    assert upi.parse_birth_date(f["birth_date"]) == "1/7/2000"
    assert upi.parse_height(f["height"]) == "6'1\""
    assert upi.parse_weight(f["weight"]) == "180 lb".split()[0]
    colleges = [c.strip() for c in f["college"].split("<br>")]
    assert upi._strip_wiki_markup(colleges[0]) == "University of California, Berkeley"
    assert upi._strip_wiki_markup('[[Northwestern University]]<ref name="web.archive.org"/>') == "Northwestern University"


def test_golfer_page_detection_rejects_non_golfers():
    archaeologist = "{{Short description|British archaeologist}}\n{{for|the golfer|Miles Russell (golfer)}}\n'''Miles Russell''' is a British archaeologist."
    assert not upi._is_golfer_page("Miles Russell", archaeologist)
    assert upi._hatnote_golfer(archaeologist) == "Miles Russell (golfer)"
    assert upi._is_golfer_page("Davis Bryant", WIKI_DAVIS)
    assert upi._is_golfer_page("X", "'''X''' is a Spanish professional golfer.")


def test_build_info_row_schema_and_conventions():
    bio = {"birth_place": "Aurora, Colorado, U.S.", "college": "Colorado State University",
           "college_city": "Fort Collins", "college_state": "Colorado", "residence": "",
           "height": "6'1\"", "weight": "180", "birth_date": "1/7/2000"}
    row = upi.build_info_row(INFO_HEADER, "Davis Bryant", bio, {"player_num": "555"})
    assert len(row) == len(INFO_HEADER)
    rec = dict(zip(INFO_HEADER[:17], row[:17]))
    assert rec["Player's Name"] == "Davis Bryant"
    assert rec["Birthplace City"] == "Aurora" and rec["Birthplace State"] == "Colorado"
    assert rec["Plays From"] == "Aurora, CO"
    assert rec["Combined States"] == "Colorado-Colorado-Colorado"
    assert rec["College City and State"] == "Fort Collins, Colorado"
    assert rec["Headshot Link"].endswith("headshots_555.png")
    blank = upi.build_info_row(INFO_HEADER, "No Bio", {}, {})
    assert blank[1] == "N/A" and blank[5] == "None" and blank[13] == "N/A"


# ---------------------------------------------------------------------------
# End-to-end: preservation, detection, graceful failures
# ---------------------------------------------------------------------------

def test_dry_run_detects_missing_without_writing(data_dir, capsys):
    before_info = (data_dir / "player_info.csv").read_bytes()
    before_ties = (data_dir / "player_ties.csv").read_bytes()
    assert _run(data_dir, "--dry-run", "--offline") == 0
    out = capsys.readouterr().out
    # Tiger Woods, Angel Hidalgo (+ Portillo variant merged by dg_id), Davis Bryant, New Nobody, Adam Long
    assert "Missing from player_info.csv: 5" in out
    assert (data_dir / "player_info.csv").read_bytes() == before_info
    assert (data_dir / "player_ties.csv").read_bytes() == before_ties


def test_existing_curated_rows_preserved_and_new_players_appended(data_dir, monkeypatch):
    before_info = (data_dir / "player_info.csv").read_bytes()
    before_ties = (data_dir / "player_ties.csv").read_bytes()

    bios = {
        "Tiger Woods": {"wiki_title": "Tiger Woods", "birth_place": "Cypress, California, U.S.",
                        "residence": "Jupiter Island, Florida, U.S.", "college": "Stanford University",
                        "college_city": "Stanford", "college_state": "California",
                        "height": "6'1\"", "weight": "185", "birth_date": "12/30/1975"},
        "Davis Bryant": {"wiki_title": "Davis Bryant", "birth_place": "Aurora, Colorado, U.S.",
                         "residence": "", "college": "Colorado State University",
                         "college_city": "Fort Collins", "college_state": "Colorado",
                         "height": "", "weight": "", "birth_date": "1/7/2000"},
    }
    monkeypatch.setattr(upi.Wikipedia, "golfer_bio", lambda self, name: bios.get(name))
    geo = {
        "cypress california": (33.8248, -118.0399),
        "stanford california": (37.4241, -122.1661),
        "jupiter island florida": (27.0342, -80.1036),
        "aurora colorado": (39.7294, -104.8319),
        "fort collins colorado": (40.5853, -105.0844),
    }
    monkeypatch.setattr(upi.Geocoder, "lookup",
                        lambda self, place, allow_network=True: self.local.get(upi.location_key(place)) or geo.get(upi.location_key(place)))

    assert _run(data_dir) == 0
    after_info = (data_dir / "player_info.csv").read_bytes()
    after_ties = (data_dir / "player_ties.csv").read_bytes()
    assert after_info.startswith(before_info)
    assert after_ties.startswith(before_ties)

    info = list(csv.reader(io.StringIO(after_info.decode(), newline="")))
    assert info[0] == INFO_HEADER
    assert all(len(r) == len(INFO_HEADER) for r in info)
    names = [r[0] for r in info[1:]]
    for added in ["Tiger Woods", "Davis Bryant", "Adam Long", "New Nobody"]:
        assert names.count(added) == 1
    # existing players under alternate spellings are not duplicated
    assert "Joe Dean" not in names and "MJ Daffue" not in names and "Nicolai Hojgaard" not in names
    tiger = next(r for r in info if r[0] == "Tiger Woods")
    assert tiger[3:5] == ["Cypress", "California"]
    assert tiger[8] == "Jupiter Island, FL"
    # Adam Long already had curated ties rows -> bio reused from them
    adam = next(r for r in info if r[0] == "Adam Long")
    assert adam[13] == "St. Louis, Missouri"
    assert adam[15] == "Jupiter, Florida"

    ties = list(csv.reader(io.StringIO(after_ties.decode(), newline="")))
    assert ties[0] == TIES_HEADER
    assert all(len(r) == len(TIES_HEADER) for r in ties)
    new_ties = ties[1 + before_ties.decode().count("\r\n"):]
    tw = [r for r in ties if r[0] == "Tiger Woods"]
    assert {r[10] for r in tw} == {"BIRTH LOCATION", "COLLEGE", "PLAYS FROM", "RECIDENCE"}
    for r in tw:
        assert r[7] == "La Quinta, CA"
        miles = float(r[4])
        assert r[6] == upi.local_ties_label(miles)
        assert r[5] == r[0] + r[6]
        lat, lon = upi.parse_latlon(r[2]), upi.parse_latlon(r[3])
        expect = upi.haversine_miles(lat, lon, 33.643, -116.267)
        assert abs(expect - miles) < 1e-6
    # Adam Long already in ties -> no new ties rows for him
    assert not any(r[0] == "Adam Long" for r in new_ties)
    # existing Scottie rows untouched (still Detroit)
    assert all(r[7] == "Detroit, MI" for r in ties if r[0] == "Scottie Scheffler")

    # idempotent: second run appends nothing
    assert _run(data_dir, "--offline") == 0
    assert (data_dir / "player_info.csv").read_bytes() == after_info
    assert (data_dir / "player_ties.csv").read_bytes() == after_ties


def test_graceful_when_wikipedia_and_geocode_missing(data_dir, monkeypatch):
    before_info = (data_dir / "player_info.csv").read_bytes()

    def boom(self, name):
        raise RuntimeError("network down")

    monkeypatch.setattr(upi.Wikipedia, "golfer_bio", boom)
    monkeypatch.setattr(upi.HttpClient, "get_json", lambda self, url, retries=3: None)
    assert _run(data_dir) == 0
    after = (data_dir / "player_info.csv").read_bytes()
    assert after.startswith(before_info)
    info = list(csv.reader(io.StringIO(after.decode(), newline="")))
    tiger = next(r for r in info if r[0] == "Tiger Woods")
    assert tiger[3] == "N/A" and tiger[5] == "None"
    # no locations -> no ties rows, and nothing crashes
    ties = list(csv.reader(io.StringIO((data_dir / "player_ties.csv").read_text(), newline="")))
    assert not any(r[0] == "Tiger Woods" for r in ties)


def test_geocoder_handles_nominatim_miss_and_failure(tmp_path):
    class FakeHttp:
        offline = False

        def __init__(self, payload):
            self.payload = payload

        def get_json(self, url, retries=3):
            return self.payload

    g = upi.Geocoder(tmp_path / "geocode_cache.json", FakeHttp([]))
    assert g.lookup("Nowhere Special, ZZ") is None
    g.save()
    saved = json.loads((tmp_path / "geocode_cache.json").read_text())
    assert saved[upi.location_key("Nowhere Special, ZZ")]["lat"] is None

    g2 = upi.Geocoder(tmp_path / "cache2.json", FakeHttp(None))  # network failure
    assert g2.lookup("Somewhere, TX") is None
    assert upi.location_key("Somewhere, TX") not in g2.cache  # failures are not cached as misses

    g3 = upi.Geocoder(tmp_path / "cache3.json", FakeHttp([{"lat": "30.1", "lon": "-97.7", "display_name": "Austin"}]))
    assert g3.lookup("Austin, Texas") == (30.1, -97.7)
    # seeded from existing ties sheet, no network needed
    g3.seed_from_ties([{"LOCATION": "Dallas, Texas", "Latitude": "32.7767° N", "Longitude": "96.7970° W"}])
    assert g3.lookup("Dallas, TX", allow_network=False) == (32.7767, -96.7970)


def test_backfill_only_fills_blank_cells(data_dir):
    path = data_dir / "player_info.csv"
    rows = list(csv.reader(io.StringIO(path.read_text(), newline="")))
    rows[1][1] = "N/A"  # Scottie height blank-ish
    path.write_bytes(_csv_bytes(rows[0], rows[1:]))
    before = list(csv.reader(io.StringIO(path.read_text(), newline="")))
    n = upi.backfill_info(path, {"Scottie Scheffler": {"height": "6'3\"", "birth_place": "Houston, Texas"}})
    after = list(csv.reader(io.StringIO(path.read_text(), newline="")))
    assert n == 1
    assert after[1][1] == "6'3\""
    assert after[1][3] == "Dallas"  # non-blank curated value untouched
    assert after[2:] == before[2:]


def test_repo_files_keep_schema():
    info_header, info_rows = upi.read_csv_rows(ROOT / "data" / "player_info.csv")
    ties_header, ties_rows = upi.read_csv_rows(ROOT / "data" / "player_ties.csv")
    assert info_header == INFO_HEADER
    assert ties_header == TIES_HEADER
    assert all(len(r) == len(INFO_HEADER) for r in info_rows)
    assert all(len(r) == len(TIES_HEADER) for r in ties_rows)
