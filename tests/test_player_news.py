import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_player_news as fpn  # noqa: E402

NOW = datetime(2026, 12, 28, 3, 0, tzinfo=timezone.utc)

ROSTER = {
    "justinthomas": "Justin Thomas",
    "henrikstenson": "Henrik Stenson",
    "tigerwoods": "Tiger Woods",
    "scottiescheffler": "Scottie Scheffler",
    "joaquinniemann": "Joaquin Niemann",
    "rorymcilroy": "Rory McIlroy",
    "seamuspower": "Seamus Power",
}

ESPN_JSON = json.dumps({
    "articles": [
        {
            "headline": "Justin Thomas withdraws from PNC Championship with back injury",
            "description": "Justin Thomas has pulled out of the PNC Championship because of a back injury. (AP)",
            "published": "2026-12-09T18:43:47Z",
            "categories": [
                {"type": "athlete", "description": "Justin Thomas"},
                {"type": "athlete", "description": "Henrik Stenson"},
            ],
        },
        {
            "headline": "Scottie Scheffler learned this season | ESPN",
            "description": "Scottie Scheffler spoke with ESPN about next year.",
            "published": "2026-12-16T19:06:24Z",
            "categories": [{"type": "athlete", "description": "Scottie Scheffler"}],
        },
    ]
}).encode()

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Golf</title>
<item><title>Woods wants to play majors in 2027 after 'long journey'</title>
<description>Tiger Woods is working on his return.</description>
<pubDate>Sun, 27 Dec 2026 22:11:59 GMT</pubDate></item>
<item><title>Joaqu&#237;n Niemann switches to a new putter ahead of 2027 - Golf Channel</title>
<description>The Chilean changed putters. The post Joaquin Niemann switches appeared first on Golf Channel.</description>
<pubDate>Sat, 26 Dec 2026 10:00:00 +0000</pubDate></item>
<item><title>Justin Thomas withdraws from PNC Championship with back injury</title>
<description>Duplicate story from another outlet.</description>
<pubDate>Wed, 09 Dec 2026 19:00:00 +0000</pubDate></item>
<item><title>Rory McIlroy opens up about health after long season</title>
<description>Rory McIlroy discussed his health.</description>
<pubDate>Fri, 25 Dec 2026 10:00:00 +0000</pubDate></item>
<item><title>Stock market rallies as tech leads</title>
<description>No golfers here.</description>
<pubDate>Fri, 25 Dec 2026 10:00:00 +0000</pubDate></item>
</channel></rss>"""


def test_parse_espn_json():
    items = fpn.parse_espn_json(ESPN_JSON)
    assert len(items) == 2
    assert items[0]["tagged"] == ["Justin Thomas", "Henrik Stenson"]
    assert items[0]["published"].date().isoformat() == "2026-12-09"


def test_parse_rss_gmt_dates_and_entities():
    items = fpn.parse_rss(RSS)
    assert len(items) == 5
    assert items[0]["published"].date().isoformat() == "2026-12-27"
    assert "Joaquín Niemann" in items[1]["headline"]


def test_parse_rss_rejects_html():
    blob = b"<!DOCTYPE html><html><body>blocked</body></html>"
    try:
        items = fpn.parse_rss(blob)
    except Exception:
        items = []
    assert items == []  # block pages never count as a successful feed


def test_name_key_handles_accents_and_last_first():
    assert fpn.name_key("Joaquín Niemann") == fpn.name_key("Niemann, Joaquin") == "joaquinniemann"
    assert fpn.name_key("Scheffler, Scottie") == "scottiescheffler"
    assert fpn.display_name_from_dg("Capan III, Frankie") == "Frankie Capan III"


def test_matching_full_names_tags_and_headline_surname():
    m = fpn.Matcher(ROSTER)
    assert sorted(m.match("Justin Thomas withdraws; Henrik Stenson comments")) == ["henrikstenson", "justinthomas"]
    assert "joaquinniemann" in m.match("Joaquín Niemann wins")
    assert m.match("Woods wants to play majors") == ["tigerwoods"]
    # Tag only trusted when the golfer is named in the text
    assert m.match("Justin Thomas withdraws", ["Henrik Stenson"]) == ["justinthomas"]
    # Common-word surnames are not matched on their own
    assert "seamuspower" not in m.match("Power rankings for the week")


CLASSIFY_CASES = [
    ("Justin Thomas withdraws from PNC Championship with back injury", "", "wd"),
    ("Player pulls out of event", "", "wd"),
    ("Golfer ruled out with wrist surgery", "", "injury"),
    ("Star recovering from knee injury", "", "injury"),
    ("Golfer sidelined by illness", "", "injury"),
    ("Player switches to a new putter", "", "equipment"),
    ("Pro splits with caddie", "", "equipment"),
    ("McIlroy nearly holes 150-yarder with a putter", "", "news"),
    ("Former grocery delivery driver earns card", "", "news"),
    ("Niemann stretches lead; McIlroy 9 back", "", "news"),
    ("Check donated to fire victims; blaze injured 115", "", "news"),
    ("25-foot birdie putt on the last hole", "", "news"),
]


@pytest.mark.parametrize("head,summ,expected", CLASSIFY_CASES)
def test_classification(head, summ, expected):
    assert fpn.classify(head, summ) == expected


def test_white_label_stripping():
    cases = {
        "Justin Thomas withdraws (AP)": "Justin Thomas withdraws",
        "Scottie Scheffler learned this season | ESPN": "Scottie Scheffler learned this season",
        "Rory speaks - Golf Channel": "Rory speaks",
        "CBS Sports: Tiger returns": "Tiger returns",
        "Tiger spoke with ESPN about it": "Tiger spoke about it",
        "News via RotoWire today": "News today",
        "Story here. The post Story here appeared first on HEAVY.": "Story here.",
        "See https://www.espn.com/golf for more": "See for more",
        "Data Golf model likes him": "model likes him",
    }
    for raw, _ in cases.items():
        out = fpn.clean_text(raw)
        assert not fpn.provider_leak(out), (raw, out)
        for bad in ["ESPN", "AP)", "Golf Channel", "CBS", "RotoWire", "HEAVY", "Data Golf", "http"]:
            assert bad not in out, (raw, out)


def _build(existing=None):
    results = {"espn": fpn.parse_espn_json(ESPN_JSON), "rss": fpn.parse_rss(RSS)}
    wd = [{"player": "Chris Kirk", "date": "2026-12-13", "category": "wd",
           "headline": "Withdrew from Q-School", "summary": "Listed as withdrawn (WD)."}]
    return fpn.build(results, dict(ROSTER), wd, existing, now=NOW)


def test_build_structure_status_and_subject():
    doc = _build()
    assert doc["updated_at"].endswith("Z")
    players = doc["players"]
    jt = players["justinthomas"]
    assert jt["status"] == "WD"
    # duplicate headline across feeds collapsed
    assert sum(1 for it in jt["items"] if "withdraws" in it["headline"]) == 1
    # mentioned, but not the subject, so not a WD for Stenson
    assert "henrikstenson" not in players or all(it["category"] != "wd" for it in players["henrikstenson"]["items"])
    assert players["chriskirk"]["status"] == "WD"
    assert players["rorymcilroy"]["status"] == "Injury Watch"
    assert players["joaquinniemann"]["items"][0]["category"] == "equipment"
    assert players["tigerwoods"]["status"] == "Recent Note"
    for p in players.values():
        for it in p["items"]:
            assert set(it) == {"date", "category", "headline", "summary"}
            assert it["category"] in {"wd", "injury", "equipment", "news"}
    blob = json.dumps(doc)
    for bad in ["ESPN", "Golf Channel", "RotoWire", "CBS", "Yahoo", "BBC", "Sky Sports", "Data Golf", "source"]:
        assert bad not in blob, bad
    cats = {a["category"] for a in doc["recent_alerts"]}
    assert cats <= {"wd", "injury"}
    assert doc["summary"]["wd_alerts"] == 2
    assert doc["summary"]["injury_watch"] == 1


def test_history_carried_forward_and_deduped():
    first = _build()
    existing = json.loads(json.dumps(first))
    existing["players"]["scottiescheffler"]["items"].append(
        {"date": "2026-12-01", "category": "news", "headline": "Older Scheffler note", "summary": ""})
    existing["players"]["scottiescheffler"]["items"].append(
        {"date": "2026-06-01", "category": "news", "headline": "Ancient note", "summary": ""})
    second = fpn.build({}, dict(ROSTER), [], existing, now=NOW)
    heads = [it["headline"] for it in second["players"]["scottiescheffler"]["items"]]
    assert "Older Scheffler note" in heads
    assert "Ancient note" not in heads  # older than KEEP_DAYS
    assert len(heads) == len(set(heads))


def test_transient_failure_preserves_existing(tmp_path, monkeypatch):
    data = tmp_path
    (data / "player_info.csv").write_text("Player's Name\nJustin Thomas\n", encoding="utf-8")
    out = data / "player_news.json"
    original = json.dumps({"updated_at": "x", "summary": {}, "players": {"a": {"name": "A", "items": []}}, "recent_alerts": []})
    out.write_text(original, encoding="utf-8")
    monkeypatch.setattr(fpn, "fetch_url", lambda url, timeout=25: None)
    assert fpn.run(data, out, now=NOW) == 0
    assert out.read_text(encoding="utf-8") == original


def test_offline_fixtures_write_output(tmp_path):
    (tmp_path / "player_info.csv").write_text("Player's Name\nJustin Thomas\nTiger Woods\n", encoding="utf-8")
    out = tmp_path / "player_news.json"
    fixtures = {name: None for name, _, _ in fpn.FEEDS}
    fixtures["espn_pga"] = ESPN_JSON
    fixtures["bbc_golf"] = RSS
    fpn.run(tmp_path, out, offline_fixtures=fixtures, now=NOW)
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert "justinthomas" in doc["players"]
    assert "tigerwoods" in doc["players"]


def test_committed_output_is_white_label():
    p = ROOT / "data" / "player_news.json"
    if not p.exists():
        pytest.skip("no committed player_news.json")
    doc = json.loads(p.read_text(encoding="utf-8"))
    assert {"updated_at", "summary", "players", "recent_alerts"} <= set(doc)
    blob = json.dumps(doc, ensure_ascii=False)
    for bad in ["ESPN", "RotoWire", "Rotowire", "CBS Sports", "NBC", "Golf Channel", "Data Golf", "DataGolf", "Yahoo", "BBC", "Sky Sports"]:
        assert bad not in blob, bad


def test_index_html_has_news_section():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert "player_news.json" in html
    assert html.count("playerNewsSectionHtml(name)") >= 2
    assert "modal-player-news-badge" in html
    assert "No recent injury reports or news updates on file." in html
