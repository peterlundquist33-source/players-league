"""DIAGNOSTIC 2: what does ESPN actually put in player.stats, and under what filter?

Probe 1 proved kona_playercard/kona_player_info return the right PLAYERS (192/192
drafted ids, including dropped ones) but zero weekly actual stat lines, so the
filter has to ask for weekly splits explicitly. This dumps the raw stats array
shape for a handful of players under several request variants instead of guessing.

Prints raw structure only. Writes nothing.

    python3 tools/redraft_probe2.py [season]
"""
import collections
import json
import sys

from lib import espn, load_env

# players to inspect: a never-dropped star, and dropped-for-a-stretch guys.
WANT = ["Jahmyr Gibbs", "Puka Nacua", "Jalen Hurts", "De'Von Achane"]


def shape(players, label):
    """Summarize the stats arrays we got back."""
    print(f"\n### {label}")
    if not players:
        print("  no players returned")
        return
    combos = collections.Counter()
    for p in players.values():
        for s in p.get("stats", []):
            combos[(s.get("statSourceId"), s.get("statSplitTypeId"),
                    s.get("scoringPeriodId"), bool(s.get("appliedTotal") is not None),
                    s.get("seasonId"))] += 1
    print(f"  {len(players)} players; {len(combos)} distinct "
          "(statSourceId, statSplitTypeId, scoringPeriodId, hasApplied, seasonId) combos")
    for k, n in sorted(combos.items(), key=lambda kv: str(kv[0]))[:28]:
        print(f"    srcId={k[0]} splitType={k[1]} period={k[2]} applied={k[3]} season={k[4]}  x{n}")
    for p in players.values():
        if p.get("fullName") in WANT:
            st = p.get("stats", [])
            print(f"  -- {p['fullName']}: {len(st)} stat lines")
            for s in st[:8]:
                print(f"       {json.dumps({k: s.get(k) for k in ('scoringPeriodId','statSourceId','statSplitTypeId','seasonId','appliedTotal','externalId')})}")


def ids_for(season):
    d = espn(["mDraftDetail"], season)
    return [pk["playerId"] for pk in d["draftDetail"]["picks"]]


def rows(d, keep):
    return {r["id"]: r["player"] for r in d.get("players", [])
            if r.get("player") and r["id"] in keep}


def main():
    season = int(sys.argv[1]) if len(sys.argv) > 1 else 2026
    load_env()
    ids = ids_for(season)
    keep = set(ids)
    weeks = list(range(1, 15))
    print(f"{len(ids)} drafted ids")

    # A: playercard + explicit weekly-split request (espn-api's shape)
    try:
        flt = {"players": {
            "filterIds": {"value": ids},
            "filterStatsForTopScoringPeriodIds": {
                "value": weeks,
                "additionalValue": [f"00{season}", f"10{season}"]},
        }}
        shape(rows(espn(["kona_playercard"], season, fantasy_filter=flt), keep),
              "A playercard + filterStatsForTopScoringPeriodIds")
    except SystemExit as e:
        print(f"\n### A FAILED: {e}")

    # B: player_info pinned to one scoring period (proven filter shape + scoringPeriodId)
    try:
        flt = {"players": {"limit": 1000,
                           "sortDraftRanks": {"sortPriority": 1, "sortAsc": True,
                                              "value": "PPR"}}}
        shape(rows(espn(["kona_player_info"], season, scoring_period=5,
                        fantasy_filter=flt), keep),
              "B player_info + scoringPeriodId=5")
    except SystemExit as e:
        print(f"\n### B FAILED: {e}")

    # C: the roster view we know carries stats, for reference on shape
    try:
        d = espn(["mRoster"], season, scoring_period=5)
        ps = {}
        for t in d.get("teams", []):
            for e in t.get("roster", {}).get("entries", []):
                p = e["playerPoolEntry"]["player"]
                ps[p["id"]] = p
        shape(ps, "C mRoster + scoringPeriodId=5 (reference shape)")
    except SystemExit as e:
        print(f"\n### C FAILED: {e}")


if __name__ == "__main__":
    main()
