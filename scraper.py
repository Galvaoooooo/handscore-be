"""
Scraper générique pour clubee.com — pilote par competitions.json.

Pour AJOUTER une compétition ou une division : n'ouvre pas ce fichier,
édite competitions.json (voir son champ "_comment"). Ce script lit ce
fichier et scrape automatiquement tout ce qui y est listé.

Usage :
    pip install requests beautifulsoup4
    python scraper.py

Sortie :
    data/manifest.json          -> liste des compétitions/divisions (pour le menu)
    data/<division_key>.json    -> matchs + classement de cette division
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional

import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "fr-BE,fr;q=0.9,en;q=0.8",
}
REQUEST_DELAY = 1.0
DATA_DIR = Path("data")

# Palette de couleurs assignée automatiquement aux équipes, dans l'ordre
# où elles apparaissent (pas besoin de les définir à la main).
PALETTE = ["#FF6B6B", "#FFC93C", "#4D9DFF", "#17E3A6", "#FF9F4D",
           "#B98CFF", "#2FD4C8", "#6C7BFF", "#FF4F81", "#8A93A6",
           "#5CD6E8", "#E8C15C"]


@dataclass
class Match:
    gameday: int
    game_id: int
    home: str
    away: str
    date: str
    time: Optional[str]
    home_score: Optional[int]
    away_score: Optional[int]
    status: str  # 'FT' | 'LIVE' | 'SCHED' | 'CANC'
    note: Optional[str] = None  # ex. "Forfait"


_RESERVE = " (R)"


def team_code_candidates(name: str) -> list[str]:
    """Sigles possibles (3 lettres), puis "2" pour l'équipe 2 et "R" pour la réserve."""
    suffix = ""
    if name.endswith(_RESERVE):
        name, suffix = name[: -len(_RESERVE)], "R"
    m = re.search(r"\s(\d)$", name)
    if m:
        name, suffix = name[: m.start()], m[1] + suffix
    words = [w.strip(".") for w in re.split(r"[\s-]+", name) if w.strip(".").isalpha()]
    if not words:
        words = [name or "TBD"]
    cands = []
    if len(words) >= 3:
        cands.append("".join(w[0] for w in words[:3]))
    if len(words) >= 2:
        cands += [words[0][:2] + words[1][0], words[0][0] + words[1][:2]]
    cands.append(words[0][:3])
    return [c.upper() + suffix for c in dict.fromkeys(cands)]


def team_code(name: str) -> str:
    return team_code_candidates(name)[0]


# Suffixes de catégorie ajoutés par Clubee après le nom du club :
#   "Derdaele Sp. Pelt D1 M (Senior M)", "Kraainem D1 W LFH", "Jeunesse Jemeppe D1 M LFH 1",
#   "Hubo D1 WR" (réserve collée à la catégorie), "Perwez Promo BH R", "Eynatten-Raeren Promo Lg 2"
#   Jeunes : "Eupen U10 Lg R", "Kraainem B18 LFH", "Tubize G14 LFH", "Waterloo U16 BH R"
_CATEGORY_RE = re.compile(
    r"^(?P<club>.+?)\s+(?:"
    r"D\d+(?:\s*(?P<cat>[MWFHR]{1,2}))?(?:\s*(?P<num>\d))?(?:\s+LFH)?"
    r"|Promo(?:\s+[A-Za-z]{1,3})?"
    r"|[UGB]\d{1,2}(?:\s+[A-Za-z]{2,3})?"
    r")(?P<tail>(?:\s+(?:\d|R))*)$"
)


def clean_team_name(raw: str) -> str:
    """Nom du club sans la catégorie ; garde "2" (équipe 2) et "(R)" (réserve)."""
    name = re.sub(r"\s+", " ", raw).strip()
    name = re.sub(r"\s*\([^()]*\)\s*$", "", name)  # "(Senior M)"
    m = _CATEGORY_RE.match(name)
    if not m:
        return name
    club = m["club"].strip()
    tail = m["tail"].split()
    number = m["num"] or next((t for t in tail if t.isdigit()), None)
    if number:
        club += f" {number}"
    if "R" in tail or "R" in (m["cat"] or ""):
        club += _RESERVE
    return club


def drop_lonely_team_one(names: list[str]) -> dict[str, str]:
    """"Jeunesse Jemeppe 1" devient "Jeunesse Jemeppe" s'il n'y a pas de "Jeunesse Jemeppe 2"."""
    renamed = {}
    for n in names:
        m = re.match(r"^(?P<club>.+) 1(?P<res> \(R\))?$", n)
        if m and not any(o != n and o.startswith(m["club"] + " ") and re.search(r" [2-9]( \(R\))?$", o) for o in names):
            renamed[n] = m["club"] + (m["res"] or "")
    return renamed


def get_soup(url: str) -> BeautifulSoup:
    resp = requests.get(url, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    time.sleep(REQUEST_DELAY)
    return BeautifulSoup(resp.text, "html.parser")


_GAMEDAY_RE = re.compile(r"Gameday\s+(\d+)", re.IGNORECASE)
_DATE_RE = re.compile(r"(\d{2})[/.](\d{2})[/.](\d{4})")
_TIME_RE = re.compile(r"\b(\d{1,2}:\d{2})\b")
_NUM_RE = re.compile(r"^\d{1,3}$")


def _text_by_id(soup: BeautifulSoup, el_id: str) -> str:
    el = soup.find(id=el_id)
    return el.get_text(" ", strip=True) if el else ""


def parse_match_link(soup: BeautifulSoup, a_tag, gameday: int) -> Optional[Match]:
    """Lit une ligne de match Clubee.

    Depuis la refonte de Clubee, le lien <a href=".../games/ID"> est vide :
    il recouvre la ligne, et son attribut aria-labelledby donne les id des
    éléments "équipe domicile", "milieu" (score ou heure) et "équipe extérieure".
    On s'appuie là-dessus plutôt que sur les classes CSS, qui sont générées
    automatiquement et changent à chaque mise à jour du site.
    """
    m_id = re.search(r"/games/(\d+)", a_tag.get("href", ""))
    if not m_id:
        return None
    gid = int(m_id.group(1))

    ids = a_tag.get("aria-labelledby", "").split()
    if len(ids) != 3:
        return None
    home = clean_team_name(_text_by_id(soup, ids[0]))
    away = clean_team_name(_text_by_id(soup, ids[2]))
    mid_el = soup.find(id=ids[1])
    if not home or not away or mid_el is None:
        return None

    row = a_tag.parent
    row_text = row.get_text(" ", strip=True) if row else ""
    d = _DATE_RE.search(row_text)
    date = f"{d[1]}.{d[2]}.{d[3]}" if d else ""
    t = _TIME_RE.search(row_text)
    kickoff = t[1] if t else None

    mid_text = mid_el.get_text(" ", strip=True)
    lowered = (row_text + " " + " ".join(mid_el.get("class", []))).lower()
    note = "Forfait" if "forfeit" in lowered else None

    if "cancel" in lowered or "postpon" in lowered or "annul" in lowered:
        return Match(gameday, gid, home, away, date, kickoff, None, None, "CANC", note)

    # Un score = deux nombres dans des éléments séparés ("39" ":" "32").
    # Une heure de coup d'envoi = un seul élément "20:15".
    numbers = [s.get_text(strip=True) for s in mid_el.find_all(True)
               if not s.find(True) and _NUM_RE.match(s.get_text(strip=True))]
    is_live = "live" in lowered.split() or "live" in " ".join(mid_el.get("class", [])).lower()

    if len(numbers) == 2:
        status = "LIVE" if is_live else "FT"
        return Match(gameday, gid, home, away, date, kickoff, int(numbers[0]), int(numbers[1]), status, note)

    if is_live:
        return Match(gameday, gid, home, away, date, kickoff, None, None, "LIVE", note)

    t_mid = _TIME_RE.search(mid_text)
    return Match(gameday, gid, home, away, date, t_mid[1] if t_mid else kickoff, None, None, "SCHED", note)


def parse_matches(soup: BeautifulSoup) -> list[Match]:
    matches: list[Match] = []
    seen: set[int] = set()
    for a in soup.find_all("a", href=re.compile(r"/games/\d+")):
        heading = a.find_previous(string=_GAMEDAY_RE)
        gameday = int(_GAMEDAY_RE.search(heading)[1]) if heading else 0
        m = parse_match_link(soup, a, gameday)
        if m and m.game_id not in seen:
            seen.add(m.game_id)
            matches.append(m)
    return matches


def scrape_division(site: str, league_id: int, season_id: int, with_standings: bool = True) -> tuple[list[Match], list[dict]]:
    base = f"https://www.clubee.com/{site}"

    # --- résultats + calendrier (une seule page pour toute la saison) ---
    results_url = f"{base}/games-371075v4/leagues/{league_id}/seasons/{season_id}"
    unique_matches = parse_matches(get_soup(results_url))

    # --- classement ---
    if not with_standings:
        # Catégories sans classement officiel (ex. U12 et moins) : on n'a que les matchs.
        return unique_matches, []

    standings_url = f"{base}/standings-371073v4/leagues/{league_id}/seasons/{season_id}"
    soup2 = get_soup(standings_url)
    table = soup2.find("table")
    standings: list[dict] = []
    if table:
        for tr in table.find_all("tr")[1:]:
            cells = [td.get_text(strip=True) for td in tr.find_all("td")]
            if len(cells) < 9:
                continue
            standings.append({
                "club": clean_team_name(cells[1]),
                "mj": int(cells[2]), "v": int(cells[3]), "n": int(cells[4]), "d": int(cells[5]),
                "gs": int(cells[6]), "ga": int(cells[7]),
                "pts": int(re.sub(r"\D", "", cells[9])) if len(cells) > 9 else 0,
            })

    return unique_matches, standings


def build_division(site: str, league_id: int, season_id: int, with_standings: bool = True) -> dict:
    matches, standings = scrape_division(site, league_id, season_id, with_standings)

    all_names = [s["club"] for s in standings] + [x for m in matches for x in (m.home, m.away)]
    renamed = drop_lonely_team_one(list(dict.fromkeys(all_names)))
    if renamed:
        for s in standings:
            s["club"] = renamed.get(s["club"], s["club"])
        for m in matches:
            m.home = renamed.get(m.home, m.home)
            m.away = renamed.get(m.away, m.away)

    # équipes -> code + couleur, assignés automatiquement et de façon stable
    team_names = []
    for n in [s["club"] for s in standings] + [x for m in matches for x in (m.home, m.away)]:
        if n not in team_names:
            team_names.append(n)
    codes: dict[str, str] = {}
    used_codes = set()
    for name in team_names:
        cands = team_code_candidates(name)
        code = next((c for c in cands if c not in used_codes), None)
        i = 2
        while code is None or code in used_codes:
            code = f"{cands[0]}{i}"
            i += 1
        used_codes.add(code)
        codes[name] = code
    teams = {codes[n]: {"n": n, "c": PALETTE[i % len(PALETTE)]} for i, n in enumerate(team_names)}

    by_gameday: dict[int, list] = {}
    for m in matches:
        by_gameday.setdefault(m.gameday, []).append([
            codes[m.home], codes[m.away], m.home_score, m.away_score, m.date, m.time, m.status, m.note
        ])

    standings_rows = [
        [codes[s["club"]], s["mj"], s["v"], s["n"], s["d"], s["gs"], s["ga"], s["pts"]]
        for s in standings
    ]

    return {
        "teams": teams,
        "gamedays": [by_gameday[g] for g in sorted(by_gameday)],
        "standings": standings_rows,
    }


def club_of(team_name: str, aliases: dict[str, str]) -> str:
    """Club d'une équipe : "Eynatten-Raeren 2" et "Perwez (R)" -> "Eynatten-Raeren", "Perwez"."""
    base = re.sub(r"( \d)?( \(R\))?$", "", team_name)
    return aliases.get(base, base)


def build_clubs_index(manifest: dict, data_dir: Path, aliases: dict[str, str]) -> dict:
    """Regroupe les équipes de toutes les divisions par club (pour le choix du club favori)."""
    clubs: dict[str, list[dict]] = {}
    for comp in manifest["competitions"]:
        for div in comp["divisions"]:
            path = data_dir / f"{div['key']}.json"
            if not path.exists():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            for code, team in data["teams"].items():
                clubs.setdefault(club_of(team["n"], aliases), []).append({
                    "comp": comp["key"], "div": div["key"], "label": div["label"],
                    "code": code, "team": team["n"],
                })
    return {"clubs": [{"name": name, "teams": teams}
                      for name, teams in sorted(clubs.items(), key=lambda kv: kv[0].casefold())]}


def main():
    config = json.loads(Path("competitions.json").read_text(encoding="utf-8"))
    DATA_DIR.mkdir(exist_ok=True)

    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    manifest = {"generated_at": now, "competitions": []}
    failures: list[str] = []

    for comp in config["competitions"]:
        comp_entry = {"key": comp["key"], "label": comp["label"], "divisions": []}
        for div in comp["divisions"]:
            print(f"Scraping {comp['label']} / {div['label']}...")
            out = DATA_DIR / f"{div['key']}.json"
            try:
                with_standings = div.get("standings", True)
                data = build_division(comp["site"], div["league_id"], div["season_id"], with_standings)
                n_matches = sum(len(g) for g in data["gamedays"])
                if n_matches == 0 or (with_standings and not data["standings"]):
                    # On garde l'ancien fichier plutôt que de publier une division vide.
                    raise ValueError(f"{n_matches} matchs et {len(data['standings'])} lignes de classement trouvés")
                data["label"] = div["label"]
                data["qual_zone"] = div.get("qual_zone", 0) if with_standings else 0
                data["has_standings"] = with_standings
                data["updated_at"] = now
                out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"  OK -> {out} ({n_matches} matchs)")
            except Exception as e:
                failures.append(div["label"])
                print(f"  ECHEC pour {div['label']} : {e}")
            if out.exists():
                comp_entry["divisions"].append({"key": div["key"], "label": div["label"]})
        manifest["competitions"].append(comp_entry)

    (DATA_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    clubs = build_clubs_index(manifest, DATA_DIR, config.get("club_aliases", {}))
    # Signale les noms que clean_team_name n'a pas su nettoyer (nouveau format Clubee ?)
    for c in clubs["clubs"]:
        if re.search(r"\s(D\d|[UGB]\d{1,2}\b|Promo\b|LFH\b|Lg\b|BH\b)", c["name"]):
            print(f"::warning::Nom de club mal nettoyé : {c['name']!r} ({', '.join(t['div'] for t in c['teams'])})")
    (DATA_DIR / "clubs.json").write_text(json.dumps(clubs, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Terminé -> data/manifest.json, data/clubs.json ({len(clubs['clubs'])} clubs)")
    print("Clubs : " + " | ".join(c["name"] for c in clubs["clubs"]))
    if failures:
        # Fait passer le workflow GitHub au rouge : tu reçois un e-mail au lieu d'un site vide.
        raise SystemExit(f"Divisions en échec : {', '.join(failures)}")


if __name__ == "__main__":
    main()
