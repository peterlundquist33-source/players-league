"""Redraftables data export -> tools/data/<season>-redraft.json

Everything the Redraftables tool needs, in one offline cache: the real draft
board, each drafted player's REAL actual fantasy points in every week, and each
draft slot's real schedule with its real opponents' real scores.

Why a dedicated export
----------------------
The obvious source for weekly player scores, tools/data/<season>-week-NN.json,
cannot do this job. Those files are built from the matchup/roster views, so a
player only appears in a week if some team was rostering him that week. Against
the real 2026 draft board that leaves big holes:

    only 119 of 192 drafted players appear in all 13 completed weeks
    Puka Nacua  (pick 4,  round 1) absent weeks 11-13
    Jalen Hurts (pick 63, round 6) absent weeks 7-13
    73 of 192 drafted players have at least one missing week

Redraftables hands a player to a hypothetical team for the whole season, so
those holes would become invented 0.0 weeks for players any redrafter would
have kept. tools/redraft_probe.py and tools/redraft_probe2.py established the
fix: kona_player_info pinned to a single scoringPeriodId returns a
statSourceId=0 / statSplitTypeId=1 line with `appliedTotal` for every player in
the pool that week, roster status irrelevant. That is this league's own scoring
(cross-checked against the weekly cache in tools/verify_redraft.py), so it is
the authoritative per-week number here.

Cells ESPN has no stat line for are written as null, never 0.0 — the simulator
decides what to do with a null and says so on the page. Do not silently coerce.

    python3 tools/redraft_export.py [season]       # needs ESPN secrets (CI)
"""
import datetime
import json
import pathlib
import sys

from lib import SLOT, espn, load_env
from lore import owner as owner_name
from sources import consensus

DATA = pathlib.Path(__file__).resolve().parent / "data"

ACTUAL, WEEKLY_SPLIT = 0, 1          # statSourceId / statSplitTypeId
BENCH_SLOTS = {20, 21}               # BE / IR — not starting lineup spots

# The filter shape sources._espn_players already proves against this league.
# Drafted players all sit well inside the top 1000 by PPR draft rank (probe 2
# returned 192/192 of ours out of 1000 rows).
PLAYER_FILTER = {"players": {"limit": 1000,
                             "sortDraftRanks": {"sortPriority": 1, "sortAsc": True,
                                                "value": "PPR"}}}


def completed_weeks(season):
    """Weeks with a committed recap file, i.e. weeks that really finished."""
    return sorted(int(f.stem.split("-")[-1])
                  for f in DATA.glob(f"{season}-week-[0-9][0-9].json"))


def league_core(season):
    """Real picks, team identities and the starting-lineup shape."""
    d = espn(["mDraftDetail", "mRoster", "mTeam", "mSettings"], season)

    teams = {}
    for t in d["teams"]:
        prim = t.get("primaryOwner")
        full = (t.get("name") or "").strip()
        for mem in d.get("members", []):
            if mem.get("id") == prim:
                full = f'{mem.get("firstName", "")} {mem.get("lastName", "")}'.strip()
        teams[t["id"]] = {"team_id": t["id"], "team": (t.get("name") or "").strip(),
                          "owner": owner_name(full), "owner_full": full}

    raw = (d.get("settings", {}).get("rosterSettings", {}) or {}).get("lineupSlotCounts", {})
    slot_counts, bench = {}, 0
    for sid, n in raw.items():
        if not n:
            continue
        sid = int(sid)
        if sid in BENCH_SLOTS:
            bench += n
            continue
        name = SLOT.get(sid, str(sid))
        slot_counts[name] = slot_counts.get(name, 0) + n

    picks = [{"overall": pk.get("overallPickNumber"), "round": pk.get("roundId"),
              "team_id": pk.get("teamId"), "player_id": pk.get("playerId")}
             for pk in d["draftDetail"]["picks"]]
    picks.sort(key=lambda p: p["overall"] or 0)
    return teams, picks, slot_counts, bench


def weekly_actuals(season, weeks):
    """{week: {player_id: actual points}} for the whole player pool.

    One request per week: the weekly split only comes back for the scoringPeriodId
    the request is pinned to. Regular season scoring period == week (same
    assumption league.py makes, and verify_redraft.py checks it).
    """
    out = {}
    for w in weeks:
        d = espn(["kona_player_info"], season, scoring_period=w,
                 fantasy_filter=PLAYER_FILTER)
        got = {}
        for row in d.get("players", []):
            p = row.get("player") or {}
            for s in p.get("stats", []):
                if (s.get("statSourceId") == ACTUAL
                        and s.get("statSplitTypeId") == WEEKLY_SPLIT
                        and s.get("scoringPeriodId") == w
                        and s.get("appliedTotal") is not None):
                    got[p["id"]] = round(s["appliedTotal"], 2)
        out[w] = got
        print(f"  week {w:>2}: {len(got)} players with a real weekly stat line")
    return out


def real_season(season, weeks, teams):
    """Per owner: real week-by-week score, opponent and result, from the recaps."""
    sched = {t["owner"]: {} for t in teams.values()}
    for w in weeks:
        d = json.loads((DATA / f"{season}-week-{w:02d}.json").read_text())["data"]
        for m in d["matchups"]:
            a, h = m["away"], m["home"]
            for me, opp in ((a, h), (h, a)):
                sched.setdefault(me["owner"], {})[w] = {
                    "week": w,
                    "score": me["actual"],
                    "opponent": opp["owner"],
                    "opponent_team": opp["team"],
                    "opponent_score": opp["actual"],
                    "result": ("W" if me["actual"] > opp["actual"]
                               else "L" if me["actual"] < opp["actual"] else "T"),
                }
    return sched


def main():
    season = int(sys.argv[1]) if len(sys.argv) > 1 else 2026
    load_env()
    weeks = completed_weeks(season)
    print(f"season {season}; completed weeks {weeks}")

    teams, picks, slot_counts, bench = league_core(season)
    print(f"{len(picks)} picks, {len(teams)} teams, "
          f"starters {slot_counts} + {bench} bench")

    cons = consensus(season)
    print(f"consensus table: {len(cons)} players")

    print("fetching real weekly actuals for the whole player pool")
    wk = weekly_actuals(season, weeks)

    # draft slot = position in the round-1 order; this is a straight snake.
    slot_of_team = {}
    for p in picks:
        if p["round"] == 1:
            slot_of_team[p["team_id"]] = p["overall"]

    sched = real_season(season, weeks, teams)

    out_picks, nulls = [], []
    for p in picks:
        pid = p["player_id"]
        c = cons.get(pid, {})
        weekly = {}
        for w in weeks:
            v = wk[w].get(pid)
            weekly[str(w)] = v
            if v is None:
                nulls.append((p["overall"], c.get("name", f"id:{pid}"), w, c.get("bye")))
        out_picks.append({
            "overall": p["overall"], "round": p["round"],
            "slot": slot_of_team.get(p["team_id"]),
            "team_id": p["team_id"], "owner": teams[p["team_id"]]["owner"],
            "player_id": pid,
            "name": c.get("name") or f"id:{pid}",
            "pos": c.get("pos") or "?", "pro": c.get("pro", "?"),
            "bye": c.get("bye"),
            "consensus_rank": c.get("consensus_rank"), "adp": c.get("adp"),
            "weekly": weekly,
        })

    unnamed = [p["overall"] for p in out_picks if p["name"].startswith("id:")]
    cells = len(out_picks) * len(weeks)
    print(f"\nweekly coverage: {cells - len(nulls)}/{cells} cells have a real ESPN number")
    if nulls:
        print(f"{len(nulls)} null cells (written as null, NOT 0.0):")
        for ov, name, w, bye in nulls[:40]:
            print(f"    ov{ov:>3} {name:<24} wk{w:<3} (bye wk {bye})")
    if unnamed:
        print(f"picks with no consensus-table name: {unnamed}")

    slots = []
    for tid, t in sorted(teams.items(), key=lambda kv: slot_of_team.get(kv[0], 99)):
        o = t["owner"]
        games = [sched[o][w] for w in weeks if w in sched.get(o, {})]
        slots.append({
            "slot": slot_of_team.get(tid), "team_id": tid,
            "owner": o, "owner_full": t["owner_full"], "team": t["team"],
            "real_wins": sum(1 for g in games if g["result"] == "W"),
            "real_losses": sum(1 for g in games if g["result"] == "L"),
            "real_ties": sum(1 for g in games if g["result"] == "T"),
            "real_pf": round(sum(g["score"] for g in games), 2),
            "schedule": games,
        })

    doc = {
        "season": season,
        "generated": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "weeks": weeks,
        "starter_slots": slot_counts,
        "bench_slots": bench,
        "rounds": max(p["round"] for p in picks),
        "slots": slots,
        "picks": out_picks,
        "notes": {
            "weekly_source": "ESPN kona_player_info pinned to each scoringPeriodId; "
                             "statSourceId=0 / statSplitTypeId=1 appliedTotal. Covers "
                             "players who were on no roster that week, which the "
                             "roster-derived weekly cache does not.",
            "null_weeks": "null = ESPN has no real weekly stat line for that player "
                          "that week. Never coerced to 0.0 here; the consumer decides "
                          "and must disclose it.",
            "fixed_timeline": "Only the hypothetical team changes. Every other team's "
                              "real roster and real weekly score stays exactly as it "
                              "happened, so a hypothetical roster may share a player "
                              "with a real team. That is the format's convention.",
        },
    }
    f = DATA / f"{season}-redraft.json"
    f.write_text(json.dumps(doc, indent=1))
    print(f"\nwrote {f} ({f.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
