"""Tests du scraper sur des pages Clubee enregistrées.

Quand Clubee change son site et que le scraper casse :
  1. enregistre la nouvelle page (clic droit > Enregistrer sous) dans tests/fixtures/ ;
  2. lance `python -m pytest` : les tests qui échouent montrent ce qui a changé ;
  3. corrige scraper.py jusqu'à ce que tout repasse au vert.
"""
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

import scraper

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def d1m_matches():
    html = (FIXTURES / "clubee_d1m_resultats.html").read_text(encoding="utf-8")
    return scraper.parse_matches(BeautifulSoup(html, "html.parser"))


# --- lecture des matchs -------------------------------------------------------

def test_trouve_toute_la_saison(d1m_matches):
    # 10 équipes, aller-retour : 18 journées de 5 matchs
    assert len(d1m_matches) == 90
    gamedays = {m.gameday for m in d1m_matches}
    assert gamedays == set(range(1, 19))
    for gd in gamedays:
        assert sum(m.gameday == gd for m in d1m_matches) == 5


def test_statuts(d1m_matches):
    statuses = [m.status for m in d1m_matches]
    assert statuses.count("FT") == 64
    assert statuses.count("SCHED") == 26


def test_match_joue(d1m_matches):
    m = next(m for m in d1m_matches if m.game_id == 2848993)
    assert (m.gameday, m.home, m.away) == (1, "Derdaele Sp. Pelt", "Hubo")
    assert (m.home_score, m.away_score, m.status) == (39, 32, "FT")
    assert (m.date, m.time) == ("05.09.2026", "18:00")


def test_match_a_venir(d1m_matches):
    m = next(m for m in d1m_matches if m.game_id == 2849010)
    assert (m.home, m.away, m.status) == ("Estudiantes Tournai", "Derdaele Sp. Pelt", "SCHED")
    assert (m.home_score, m.away_score) == (None, None)
    assert (m.date, m.time) == ("20.03.2027", "20:30")


def test_forfait(d1m_matches):
    m = next(m for m in d1m_matches if m.game_id == 2849048)
    assert (m.home_score, m.away_score, m.note) == (0, 10, "Forfait")


def test_aucun_nom_vide_ni_suffixe(d1m_matches):
    for m in d1m_matches:
        for name in (m.home, m.away):
            assert name and "(" not in name and " D1" not in name


# --- noms et sigles des équipes -------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("Derdaele Sp. Pelt D1 M (Senior M)", "Derdaele Sp. Pelt"),
    ("Renaissance Montegnée  D1 M", "Renaissance Montegnée"),
    ("Kraainem D1 W LFH", "Kraainem"),
    ("Jeunesse Jemeppe D1 M LFH 1", "Jeunesse Jemeppe 1"),
    ("Union Beynoise D1 W LFH R", "Union Beynoise (R)"),
    ("Perwez Promo BH R", "Perwez (R)"),
    ("Hubo D1 WR", "Hubo (R)"),
    ("DHC Overpelt D1 WR (Senior F)", "DHC Overpelt (R)"),
    ("H. Bilzen D1 W R", "H. Bilzen (R)"),
    ("AtomiX D1WR", "AtomiX (R)"),
    ("Sprimont D1 W2", "Sprimont 2"),
    ("Eupen U10 Lg", "Eupen"),
    ("Eupen U10 Lg R", "Eupen (R)"),
    ("Kraainem B18 LFH", "Kraainem"),
    ("Tubize G14 LFH", "Tubize"),
    ("Union Beynoise G14 LFH R", "Union Beynoise (R)"),
    ("Waterloo U16 BH R", "Waterloo (R)"),
    ("Charleroi-Ransart U14 BH R", "Charleroi-Ransart (R)"),
    ("Eynatten-Raeren Promo Lg 2", "Eynatten-Raeren 2"),
    ("Hubo", "Hubo"),
])
def test_clean_team_name(raw, expected):
    assert scraper.clean_team_name(raw) == expected


def test_equipe_1_seule_perd_son_numero():
    names = ["Jeunesse Jemeppe 1", "Eynatten-Raeren 1", "Eynatten-Raeren 2"]
    assert scraper.drop_lonely_team_one(names) == {"Jeunesse Jemeppe 1": "Jeunesse Jemeppe"}


def test_sigles_uniques_et_lisibles(monkeypatch):
    names = ["Union Beynoise", "United Brussels", "Perwez", "Perwez (R)",
             "Eynatten-Raeren 1", "Eynatten-Raeren 2", "Entente du Centre"]
    standings = [dict(club=n, mj=0, v=0, n=0, d=0, gs=0, ga=0, pts=0) for n in names]
    match = scraper.Match(1, 1, "Perwez", "Perwez (R)", "01.01.2027", "20:00", None, None, "SCHED")
    monkeypatch.setattr(scraper, "scrape_division", lambda *a: ([match], standings))

    data = scraper.build_division("site", 1, 1)

    codes = [row[0] for row in data["standings"]]
    assert len(set(codes)) == len(codes)
    by_name = {t["n"]: code for code, t in data["teams"].items()}
    assert by_name["Perwez"] == "PER" and by_name["Perwez (R)"] == "PERR"
    assert by_name["Eynatten-Raeren 2"] == "EYR2"
    assert by_name["Entente du Centre"] == "EDC"
    assert all(len(c) <= 5 for c in codes)


# --- liste des clubs (club favori) ------------------------------------------------

def test_club_of():
    assert scraper.club_of("Eynatten-Raeren 2", {}) == "Eynatten-Raeren"
    assert scraper.club_of("Perwez (R)", {}) == "Perwez"
    assert scraper.club_of("Visé BM", {"Visé BM": "Visé"}) == "Visé"


def test_build_clubs_index(tmp_path):
    import json
    (tmp_path / "d1h.json").write_text(json.dumps({"teams": {
        "KRA": {"n": "Kraainem", "c": "#fff"}, "EYR": {"n": "Eynatten-Raeren", "c": "#fff"}}}))
    (tmp_path / "pbh.json").write_text(json.dumps({"teams": {
        "KRAR": {"n": "Kraainem (R)", "c": "#fff"}, "PER": {"n": "Perwez", "c": "#fff"}}}))
    manifest = {"competitions": [
        {"key": "urbh", "divisions": [{"key": "d1h", "label": "D1 Hommes"}]},
        {"key": "lfh", "divisions": [{"key": "pbh", "label": "Promo BH"}, {"key": "absent", "label": "X"}]},
    ]}

    clubs = scraper.build_clubs_index(manifest, tmp_path, {})["clubs"]

    assert [c["name"] for c in clubs] == ["Eynatten-Raeren", "Kraainem", "Perwez"]
    kraainem = clubs[1]["teams"]
    assert [(t["div"], t["code"], t["team"]) for t in kraainem] == [
        ("d1h", "KRA", "Kraainem"), ("pbh", "KRAR", "Kraainem (R)")]


def test_division_sans_classement(monkeypatch):
    calls = []
    match = scraper.Match(1, 1, "Visé BM", "Herstal", "01.01.2027", "10:00", 12, 8, "FT")

    def fake_scrape(site, league_id, season_id, with_standings=True):
        calls.append(with_standings)
        return [match], []

    monkeypatch.setattr(scraper, "scrape_division", fake_scrape)
    data = scraper.build_division("site", 1, 1, with_standings=False)

    assert calls == [False]
    assert data["standings"] == [] and len(data["teams"]) == 2
