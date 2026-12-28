#!/usr/bin/env python3
"""
Turn a pasted ranking post into a source file.

    python import_list.py post.txt --date 2026-12-27           # look only
    python import_list.py post.txt --date 2026-12-27 --write   # and save it

For a list nobody can fetch: Kyle's main MLB source is a monthly post behind a
login, a paragraph on every player rather than a table. He pastes the whole post
and this keeps the ranks and names and drops the words.

A rank is only believed when a known player's name follows it on the line (or
stands alone on the next), so "2. More on that below", a menu or a numbered
comment does not become a ranking. Everything doubtful is printed: ranks with
nobody, ranks with two people, players listed twice. --write refuses while any
of that is open, unless --force.

Writes imports/<sport>/<source>.csv, which sources_<sport>.py reads. NEVER commit
that file while the repo is public: it is paid content. See README.
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import date, datetime
from email import message_from_bytes
from pathlib import Path

from bs4 import BeautifulSoup

from common import (HERE, LASTGOOD_DIR, build_resolver, load_aliases,
                    normalize_name, prepare_authority, read_csv, write_csv)

# "12.", "12)", "#12", "12 -", "12:", "**12.** ", "No. 12"
_RANK = re.compile(r"^[\s*_#>\-\u2022]*(?:no\.?\s*)?(\d{1,4})\s*[.):\-\u2013\u2014|\]]*[\s*_]*(.*)$", re.I)
_BREAK = re.compile(r"\s*[,(\[|:;/\u2013\u2014]\s*|\s+-+\s+|\t+|\s{2,}|[.!?]\s")
_LINK = re.compile(r"\[([^\]]+)\]\([^)\s]*\)")          # a pasted link: [name](address)
_TEAM = re.compile(r"\b[A-Z]{2,3}\b")
_POS = {"C", "1B", "2B", "3B", "SS", "OF", "LF", "CF", "RF", "SP", "RP", "UT", "DH"}
# What the post calls them -> what the player pool does.
_SAME = {"RHP": "SP", "LHP": "SP", "CLOSER": "RP", "KCR": "KC", "TBR": "TB", "SDP": "SD",
         "SFG": "SF", "SAC": "ATH", "CWS": "CHW", "WAS": "WSH", "AZ": "ARI"}


def _hints(text: str) -> tuple[str, str]:
    """Club and position codes near a name, to tell two of one name apart."""
    words = re.findall(r"\b(?:[A-Z0-9]{1,3}|Closer)\b", text[:60])
    words = [_SAME.get(w.upper(), w) for w in words]
    pos = [w for w in words if w in _POS]
    pos += ["OF"] if {"LF", "CF", "RF"} & set(pos) else []
    team = [w for w in words if _TEAM.fullmatch(w) and w not in _POS]
    return ",".join(team), ",".join(pos)


def build_finder(sport: str):
    """(text) -> (name, team, pos, uid) for the player a line opens with."""
    aliases = load_aliases(HERE / f"aliases-{sport}.csv")
    auth = prepare_authority(read_csv(LASTGOOD_DIR / f"{sport}_authority.csv"), aliases)
    resolve = build_resolver(auth)
    shared = {}
    for uid, row in auth.items():
        shared.setdefault(row["key"], []).append(uid)
    # Of two players with one name, the one another source ranks is meant.
    # Somebody the player pool does not have yet is kept under the name that
    # source uses; the board leaves him out until the pool has him.
    ranked, outside = set(), {}
    for path in LASTGOOD_DIR.glob(f"{sport}_*.csv"):
        if path.stem.split("_", 1)[1] in ("authority", "current"):
            continue
        for r in read_csv(path):
            k = normalize_name(r.get("name"))
            uid = resolve(aliases.get(k, k), r.get("team"), r.get("pos"))
            ranked.add(uid)
            if uid is None and k not in shared:
                outside[k] = (r["name"], r.get("team"), r.get("pos"), k)

    def find(text: str):
        text = re.sub(r"[*_]{1,3}", "", text).strip()
        if not text:
            return None
        team, pos = _hints(text)
        first = _BREAK.split(text, maxsplit=1)[0]
        tries = [first] + [" ".join(text.split()[:n]) for n in (5, 4, 3, 2)]
        for name in tries:
            k = normalize_name(name)
            k = aliases.get(k, k)
            if " " not in k:
                continue
            uid = resolve(k, team, pos)
            if uid is None and k in shared:
                hit = [u for u in shared[k] if u in ranked]
                uid = hit[0] if len(hit) == 1 else None
            if uid is not None:
                row = auth[uid]
                return row["name"], row.get("team"), row.get("pos"), uid
            if k in outside:
                return outside[k]
        return None

    return find


def parse(text: str, find) -> tuple[dict, dict, list]:
    """{rank: player}, {rank: other players claiming it}, [lines with no player]."""
    lines = [_LINK.sub(r"\1", ln.replace("\xa0", " ")).strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    got, clash, unknown = {}, {}, []
    for i, line in enumerate(lines):
        m = _RANK.match(line)
        if not m:
            continue
        rank, rest = int(m.group(1)), m.group(2).strip()
        # The number can stand on a line of its own, with the name below it.
        player = find(rest or (lines[i + 1] if i + 1 < len(lines) else ""))
        if player is None:
            unknown.append((rank, line[:90]))
        elif rank not in got:
            got[rank] = player
        elif got[rank][3] != player[3]:
            clash.setdefault(rank, []).append(player[0])
    return got, clash, unknown


def read_post(path: Path) -> str:
    """The post's text, from a pasted .txt or a page saved in the browser (Ctrl+S)."""
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if path.suffix.lower() not in (".html", ".htm", ".mhtml"):
        return text
    if path.suffix.lower() == ".mhtml":
        msg = message_from_bytes(path.read_bytes())
        text = next(p.get_payload(decode=True).decode("utf-8", "replace")
                    for p in msg.walk() if p.get_content_type() == "text/html")
    soup = BeautifulSoup(text, "lxml")
    blocks = ["p", "li", "div", "h1", "h2", "h3", "h4", "h5", "h6"]
    for br in soup.find_all("br"):
        br.replace_with("\n")
    return "\n".join(b.get_text() for b in soup.find_all(blocks) if not b.find(blocks))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("post", help="the whole post: a .txt, or the page saved as .html / .mhtml")
    ap.add_argument("--sport", default="mlb")
    ap.add_argument("--source", default="ibw")
    ap.add_argument("--date", default=date.today().isoformat(),
                    help="the day the post went up, YYYY-MM-DD")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--force", action="store_true", help="write despite open problems")
    args = ap.parse_args()
    posted = datetime.strptime(args.date, "%Y-%m-%d").date().isoformat()

    got, clash, unknown = parse(read_post(Path(args.post)), build_finder(args.sport))
    if not got:
        print("!! no ranked players found")
        return 1
    last = max(got)
    missing = [n for n in range(1, last + 1) if n not in got]
    twice = {}
    for rank, p in sorted(got.items()):
        twice.setdefault(p[3], []).append(rank)
    twice = {got[r[0]][0]: r for r in twice.values() if len(r) > 1}

    print(f"{len(got)} players, ranks {min(got)} to {last}, posted {posted}")
    for rank in missing:
        seen = [line for r, line in unknown if r == rank]
        print(f"  #{rank}: no player" + (f" -- {seen[0]!r}" if seen else ""))
    for rank, names in sorted(clash.items()):
        print(f"  #{rank}: {got[rank][0]}, but also {', '.join(names)}")
    for name, ranks in twice.items():
        print(f"  {name} is listed twice: {ranks}")

    out = HERE / "imports" / args.sport / f"{args.source}.csv"
    if out.exists():
        before = read_csv(out)
        old, new = {r["name"] for r in before}, {p[0] for p in got.values()}
        print(f"last list: {len(before)} players, {before[0]['posted']}; "
              f"{len(new - old)} new, {len(old - new)} gone")
    if not args.write:
        return 0
    if (missing or clash or twice) and not args.force:
        print("!! not written: settle the lines above first, or --force")
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    write_csv(out, [{"rank": r, "name": p[0], "team": p[1], "pos": p[2], "posted": posted}
                    for r, p in sorted(got.items())])
    print(f"written: {out.relative_to(HERE)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
