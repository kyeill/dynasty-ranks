"""
NBA sources: Hashtag Basketball dynasty + keeper, Yahoo names, FantasyPros ECR.
"""
from __future__ import annotations

import re

from common import (PUBLISHED, Fetcher, fantasypros, grid_to_rows, html_tables,
                    is_player, page_text, pick_seasonal_window, sheet_grid, to_num,
                    yahoo_player_list)
from roster_readers import absent_from_paste

POS = r"(?:PG|SG|SF|PF|C)"

# The dynasty page is a card layout. Anchor on the Dynasty#<n> block at the end
# of each card and read backwards to the header.
#
# The cards are raggeder than they look. Three shapes have to survive:
#   veteran -> "1 Victor Wembanyama PF C SA 22.6yo <stats> Dynasty #1 ..."
#   rookie  -> "245 (NEW) Henri Veesaar ATL 22.4yo <no stats> Dynasty #245 ..."
#   oddball -> "290 46 Moussa Cisse C DAL yo <stats> Dynasty #290 ..."
#
# So position, age and the trailing keeper fields are ALL optional. Requiring
# position and keeper cost 57 rookies (incl. Cameron Boozer at dynasty #10);
# requiring age cost Moussa Cisse, whose age is simply blank. Only the name,
# team, the "yo" marker and Dynasty#<n> are load-bearing.
CARD_RE = re.compile(
    r"(?P<rank>\d{1,3})\s+"
    r"(?:\(NEW\)\s+)?"
    r"(?P<name>[A-Za-zÀ-ɏ][A-Za-zÀ-ɏ.'’\- ]{2,38}?)\s+"
    rf"(?:(?P<pos>{POS}(?:(?:\s*[,/]\s*|\s+){POS})*)\s+)?"
    r"(?P<team>[A-Z]{2,3})\s+"
    r"(?:(?P<age>\d{1,2}\.\d)\s*)?yo"
    r".{0,1500}?"
    r"Dynasty\s*#\s*(?P<dyn>\d+)",
    re.S,
)


def _parse_dynasty(html: str) -> list[dict]:
    text = page_text(html)
    seen, rows = set(), []
    for m in CARD_RE.finditer(text):
        rank = int(m.group("dyn"))
        if rank in seen:
            continue
        seen.add(rank)
        rows.append({"name": m.group("name").strip(),
                     "team": m.group("team"),
                     "pos": (m.group("pos") or "").replace(" ", ","),
                     "rank": rank})
    rows.sort(key=lambda r: r["rank"])

    # The page states its own count -- if we matched fewer, say so rather than
    # silently shipping a short board.
    claimed = len(re.findall(r"Dynasty\s*#\s*\d+", text))
    if claimed and len(rows) < claimed:
        print(f"[warn] dynasty: matched {len(rows)} of {claimed} cards "
              f"({claimed - len(rows)} unparsed -- run --inspect)")
    return rows


def _parse_keeper(html: str) -> list[dict]:
    """Keeper page is a normal ASP.NET GridView: # / PLAYER / TEAM / POS / AGE / VALUE."""
    best = None
    for grid in html_tables(html):
        head = {h.strip().upper() for h in grid[0]}
        if {"PLAYER", "VALUE"} <= head and (best is None or len(grid) > len(best)):
            best = grid
    if not best:
        return []

    rows = []
    for r in grid_to_rows(best):
        r = {str(k).strip().upper(): v for k, v in r.items()}
        name = str(r.get("PLAYER", "")).strip()
        if not name or name.upper() == "PLAYER":   # repeated header rows
            continue
        if not is_player(name):
            continue
        rank = to_num(r.get("#"))
        if rank is None:
            continue
        rows.append({"name": name, "team": r.get("TEAM"),
                     "pos": r.get("POS"), "rank": int(rank)})
    return rows


# ------------------------------------------------------------ interface ----


def rank_sources(cfg: dict, fetch: Fetcher) -> dict:
    src = cfg["sources"]
    return {
        "dynasty": _parse_dynasty(fetch(src["dynasty"]["url"])),
        "keeper": _parse_keeper(fetch(src["keeper"]["url"])),
    }


def name_authority(cfg: dict, fetch: Fetcher) -> list[dict]:
    # No position cleaner: NBA dual eligibility ("G,F") is the useful part,
    # unlike NFL where Kyle asked for one position. See sources_nfl._one_position.
    rows = yahoo_player_list(cfg["name_authority"], fetch)
    return rows + absent_from_paste(rows, cfg, fetch, "nba")


def current_rank(cfg: dict, fetch: Fetcher) -> list[dict]:
    """FantasyPros by categories, which is how his league scores (2026-12-28).

    The points list stands in while the categories page is empty, as it was in
    August 2026.
    """
    win = pick_seasonal_window(cfg["current"])
    rows = fantasypros(win["url"], fetch, win.get("expect"), name="current")
    if len(rows) < int(win.get("min_rows", 1)) and win.get("fallback_url"):
        print(f"[warn] current: {len(rows)} players by categories -- using the points list")
        rows = fantasypros(win["fallback_url"], fetch, name="current")
    return rows


def played_ranks(cfg: dict, fetch: Fetcher) -> list[dict]:
    """Where each player's own play this season ranks on Yahoo, by the league's
    categories: `average` a game, `overall` in all. The league app's daily sync
    writes them to the Sheet; rankings.blend_played folds them into Current.
    """
    pcfg = pick_seasonal_window(cfg["current"]).get("played")
    if not pcfg:
        return []
    grid = sheet_grid(cfg["rosters"]["sheet_id"], pcfg["tab"], fetch,
                      expect={"Player", "Games", "Average", "Overall", "Read"})
    rows = []
    for r in grid_to_rows(grid) if grid else []:
        games = to_num(r.get("Games"))
        if not str(r.get("Player") or "").strip() or not games:
            continue
        rows.append({"name": r["Player"].strip(), "team": r.get("Team"),
                     "pos": r.get("Pos"), "games": int(games),
                     "average": to_num(r.get("Average")),
                     "overall": to_num(r.get("Overall"))})
        m = re.search(r"\d{4}-\d\d-\d\d", str(r.get("Read") or ""))
        if m:
            PUBLISHED["yahoo_stats"] = m[0]
    return rows


def inspect(cfg: dict, fetch: Fetcher) -> None:
    """Dump page structure when a parser stops matching."""
    html = fetch(cfg["sources"]["dynasty"]["url"])
    text = page_text(html)
    print(f"dynasty page text: {len(text):,} chars")
    print(f"card-regex matches : {len(list(CARD_RE.finditer(text)))}")
    print(f"'Dynasty #' seen   : {len(re.findall(r'Dynasty\s*#\s*\d+', text))}")
    i = text.find("Dynasty #")
    print("\n--- 700 chars around the first 'Dynasty #' ---")
    print(text[max(0, i - 500): i + 200] if i != -1 else text[:700])
    keeper = _parse_keeper(fetch(cfg["sources"]["keeper"]["url"]))
    print(f"\nkeeper rows: {len(keeper)}")
    print(keeper[:3])
