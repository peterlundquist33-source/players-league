"""DIAGNOSTIC: can ESPN give us actual weekly points for DROPPED players?

Why this exists
---------------
Redraftables needs, for every player taken in the real 2026 draft, that player's
REAL actual fantasy points in every week of the season — whether or not anyone
in the league happened to be rostering him that week.

The repo's existing weekly cache (tools/data/2026-week-NN.json) cannot supply
that. It is built from the matchup/roster views, so it only contains players who
sat on some team's roster that week. Measured against the real draft board:

    only 119 of 192 drafted players appear in all 13 completed weeks
    Puka Nacua  (pick 4, round 1) is absent weeks 11-13
    Jalen Hurts (pick 63, round 6) is absent weeks 7-13

Scoring those absences as 0.0 would invent fake zeros for players a redrafter
would obviously have kept. So before building anything, this probe checks
whether the kona_player_info view, filtered by player id, returns per-week
actuals regardless of roster status.

Prints diagnostics only. Writes nothing. Run in CI (needs ESPN secrets):

    python3 tools/redraft_probe.py [season]
"""
import json
import pathlib
import sys

from lib import espn, load_env

DATA = pathlib.Path(__file__).resolve().parent / "data"

# statSourceId 0 = real/actual, 1 = projected. statSplitTypeId 1 = single week.
ACTUAL, WEEKLY = 0, 1


def rostered_by_week(season, weeks):
    """{week: {player name}} from the committed weekly cache."""
    out = {}
    for w in weeks:
        f = DATA / f"{season}-week-{w:02d}.json"
        d = json.loads(f.read_text())["data"]
        out[w] = {p["name"] for m in d["matchups"]
                  for side in ("home", "away") for p in m[side]["players"]}
    return out


def draft_player_ids(season):
    """[(overall, round, playerId, name)] for every real pick."""
    d = espn(["mDraftDetail", "mRoster", "mTeam"], season)
    names = {}
    for t in d["teams"]:
        for e in t.get("roster", {}).get("entries", []):
            p = e["playerPoolEntry"]["player"]
            names[p["id"]] = p.get("fullName", "?")
    picks = []
    for pk in d["draftDetail"]["picks"]:
        picks.append((pk.get("overallPickNumber"), pk.get("roundId"),
                      pk.get("playerId"), names.get(pk.get("playerId"), "?")))
    picks.sort(key=lambda p: p[0] or 0)
    return picks


def _rows(d):
    return {r["id"]: r["player"] for r in d.get("players", []) if r.get("player")}


# Candidate filter shapes, cheapest/most-proven first. sources._espn_players
# already proves the limit+sortDraftRanks shape works against this league.
VARIANTS = [
    ("playercard+filterIds", ["kona_playercard"],
     lambda ids: {"players": {"filterIds": {"value": ids}}}),
    ("player_info+sortDraftRanks(1000)", ["kona_player_info"],
     lambda ids: {"players": {"limit": 1000,
                              "sortDraftRanks": {"sortPriority": 1, "sortAsc": True,
                                                 "value": "PPR"}}}),
    ("player_info+filterIds", ["kona_player_info"],
     lambda ids: {"players": {"filterIds": {"value": ids},
                              "limit": len(ids) + 50}}),
]


def probe_variants(season, player_ids, weeks):
    """Try each filter shape; report which returns weekly actuals. -> best {pid: player}"""
    ids = list(player_ids)
    best, best_name, best_cov = {}, None, -1
    for name, views, mk in VARIANTS:
        try:
            d = espn(views, season, fantasy_filter=mk(ids))
        except SystemExit as e:
            print(f"  {name:<34} FAILED: {e}")
            continue
        got = _rows(d)
        mine = {pid: p for pid, p in got.items() if pid in set(ids)}
        cov = sum(1 for pid in ids
                  for w in weeks if w in weekly_actuals(mine.get(pid, {})))
        total = len(ids) * len(weeks)
        print(f"  {name:<34} {len(got):>4} rows, {len(mine):>3}/{len(ids)} mine, "
              f"weekly-actual cells {cov}/{total}")
        if cov > best_cov:
            best, best_name, best_cov = mine, name, cov
    print(f"  -> using: {best_name}")
    return best


def weekly_actuals(player):
    """{scoringPeriodId: appliedTotal} for real single-week stat lines."""
    out = {}
    for s in player.get("stats", []):
        if s.get("statSourceId") == ACTUAL and s.get("statSplitTypeId") == WEEKLY:
            sp = s.get("scoringPeriodId")
            if sp:
                out[sp] = round(s.get("appliedTotal") or 0.0, 2)
    return out


def main():
    season = int(sys.argv[1]) if len(sys.argv) > 1 else 2026
    load_env()
    weeks = sorted(int(f.stem.split("-")[-1])
                   for f in DATA.glob(f"{season}-week-[0-9][0-9].json"))
    print(f"season {season}, completed weeks {weeks}")

    picks = draft_player_ids(season)
    print(f"{len(picks)} real draft picks")

    ids = [p[2] for p in picks]
    print("\n--- filter-shape probe ---")
    players = probe_variants(season, ids, weeks)
    missing_ids = [p for p in picks if p[2] not in players]
    if missing_ids:
        print("  NOT RETURNED:", [(p[0], p[3]) for p in missing_ids])

    rost = rostered_by_week(season, weeks)

    # 1. coverage: does ESPN have a weekly actual for every (drafted player, week)?
    holes = []
    for ov, rnd, pid, name in picks:
        wa = weekly_actuals(players.get(pid, {}))
        for w in weeks:
            if w not in wa:
                holes.append((ov, name, w))
    cells = len(picks) * len(weeks)
    print(f"\nESPN weekly-actual coverage: {cells - len(holes)}/{cells} cells")
    if holes:
        print(f"  {len(holes)} cells with NO espn stat line, first 20:")
        for h in holes[:20]:
            print(f"    ov{h[0]:>3} {h[1]:<24} wk{h[2]}")

    # 2. the point of the probe: for players the weekly cache is missing,
    #    does ESPN have a real number, and is it nonzero?
    print("\n--- gap players: espn actual for weeks the roster cache lacks ---")
    shown = 0
    for ov, rnd, pid, name in picks:
        gaps = [w for w in weeks if name not in rost[w]]
        if not gaps or shown >= 12:
            continue
        wa = weekly_actuals(players.get(pid, {}))
        vals = ", ".join(f"wk{w}={wa.get(w, 'NONE')}" for w in gaps)
        print(f"  ov{ov:>3} R{rnd:<2} {name:<24} {vals}")
        shown += 1

    # 3. agreement: where BOTH sources have a number, do they match?
    #    (if they disagree, one of them is not this league's scoring)
    diffs, checked = [], 0
    for w in weeks:
        d = json.loads((DATA / f"{season}-week-{w:02d}.json").read_text())["data"]
        cache = {}
        for m in d["matchups"]:
            for side in ("home", "away"):
                for p in m[side]["players"]:
                    cache[p["name"]] = p.get("actual")
        for ov, rnd, pid, name in picks:
            if name not in cache:
                continue
            wa = weekly_actuals(players.get(pid, {}))
            if w not in wa:
                continue
            checked += 1
            a, b = cache[name], wa[w]
            if a is not None and abs(a - b) > 0.02:
                diffs.append((w, name, a, b))
    print(f"\ncross-check vs weekly cache: {checked} overlapping cells, "
          f"{len(diffs)} disagreements")
    for d_ in diffs[:20]:
        print(f"    wk{d_[0]:<3} {d_[1]:<24} cache={d_[2]} espn={d_[3]}")

    # 4. name uniqueness — the weekly cache has no player ids, so if we ever
    #    join on name we need to know names are unique across the draft pool.
    seen, dupes = set(), set()
    for ov, rnd, pid, name in picks:
        if name in seen:
            dupes.add(name)
        seen.add(name)
    print(f"\ndrafted-name uniqueness: {len(seen)} unique of {len(picks)} picks; "
          f"dupes={sorted(dupes) or 'none'}")


if __name__ == "__main__":
    main()
