#!/usr/bin/env python3
"""Re-derive every claim the Redraftables pipeline makes, from source data.

Nothing here trusts tools/data/2026-redraft.json's own summaries. Each check
rebuilds the number from an independent source and compares:

  * draft structure        vs tools/data/2026-draft-board.json, which a
                              different script (draft_board.py) wrote from a
                              different ESPN view
  * weekly player actuals  vs tools/data/2026-week-NN.json, which league.py
                              built from the roster/matchup views — every cell
                              both files have must agree, which is also what
                              pins "scoringPeriodId == week"
  * real records and PF    vs ESPN's own standings block in the week-13 recap
  * available-pool logic    recomputed from the raw pick list, plus spot checks
                              against named players at named pick numbers
  * lineup optimality      vs brute force over every legal lineup
  * fixed timeline         opponent scores in a simulation must be byte-identical
                              to the real ones

Exits non-zero on the first failing claim.

    python3 tools/verify_redraft.py
"""
import collections
import itertools
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import redraft                                            # noqa: E402

DATA = pathlib.Path(__file__).resolve().parent / "data"
SEASON = 2026

fails, checks = [], 0


def ck(label, got, want, tol=0.005):
    """Compare a re-derived value against the claim."""
    global checks
    checks += 1
    if isinstance(want, (int, float)) and isinstance(got, (int, float)) \
            and not isinstance(want, bool) and not isinstance(got, bool):
        ok = abs(got - want) <= tol
    else:
        ok = got == want
    if not ok:
        fails.append(f"{label}: derived {got!r}, expected {want!r}")
    print(f"  {'ok  ' if ok else 'FAIL'} {label}: {got!r}")


def section(t):
    print(f"\n{t}\n{'-' * len(t)}")


doc = redraft.load(SEASON)
picks = doc["picks"]
weeks = doc["weeks"]
by_overall = {p["overall"]: p for p in picks}


# ------------------------------------------------------------ draft structure
section("Draft structure (vs 2026-draft-board.json, written by a different script)")

board = json.loads((DATA / f"{SEASON}-draft-board.json").read_text())["picks"]
ck("pick count matches the independent draft board", len(picks), len(board))
ck("overall pick numbers are 1..N with no gaps",
   sorted(p["overall"] for p in picks), list(range(1, len(picks) + 1)))
ck("rounds", doc["rounds"], 16)
ck("teams", len({p["team_id"] for p in picks}), 12)
ck("every pick carries a draft slot", sum(1 for p in picks if p["slot"] is None), 0)
ck("16 picks per slot",
   sorted(collections.Counter(p["slot"] for p in picks).values()), [16] * 12)

bb = {p["overall"]: p for p in board}
mismatch = [(ov, by_overall[ov]["name"], bb[ov]["name"]) for ov in bb
            if by_overall[ov]["name"] != bb[ov]["name"]]
ck("every pick's player name matches the independent draft board",
   mismatch, [])
owner_mismatch = [(ov, by_overall[ov]["owner"], bb[ov]["owner"]) for ov in bb
                  if by_overall[ov]["owner"] != bb[ov]["owner"]]
ck("every pick's owner matches the independent draft board", owner_mismatch, [])

# a snake draft: round 2 is round 1 reversed, round 3 repeats round 1
def order(rnd):
    return [p["owner"] for p in sorted((p for p in picks if p["round"] == rnd),
                                       key=lambda p: p["overall"])]
ck("round 2 order is round 1 reversed (snake)", order(2), order(1)[::-1])
ck("round 3 order equals round 1 (snake)", order(3), order(1))
ck("draft slot == position in the round-1 order",
   [by_overall[ov]["slot"] for ov in range(1, 13)], list(range(1, 13)))


# ------------------------------------------------------- available pool at pick
section("Available pool at a pick (recomputed from the raw pick list)")

all_ids = {p["player_id"] for p in picks}
ck("no player was drafted twice", len(all_ids), len(picks))

for ov in (1, 2, 50, 100, 167, 192):
    pool = redraft.available_at(doc, ov)
    taken_earlier = {p["player_id"] for p in picks if p["overall"] < ov}
    expect = all_ids - taken_earlier
    ck(f"pool size at overall pick {ov}", len(pool), len(expect))
    ck(f"pool at pick {ov} is exactly 'drafted minus taken earlier'",
       {p["player_id"] for p in pool} == expect, True)

# spot checks with named players, so the rule is legible and not just set algebra
p23, p50, p100 = by_overall[23], by_overall[50], by_overall[100]
pool50 = {p["player_id"] for p in redraft.available_at(doc, 50)}
ck(f"{p23['name']} (really taken at 23) is NOT on the board at pick 50",
   p23["player_id"] in pool50, False)
ck(f"{p50['name']} (really taken at 50) IS on the board at pick 50",
   p50["player_id"] in pool50, True)
ck(f"{p100['name']} (really taken at 100, i.e. LATER) IS on the board at pick 50",
   p100["player_id"] in pool50, True)
ck("pool at pick 50 excludes exactly the 49 earlier picks",
   len(pool50), len(picks) - 49)

# the board must read best-player-available: non-decreasing consensus rank
pool = redraft.available_at(doc, 1)
ranks = [p["consensus_rank"] for p in pool if p["consensus_rank"] is not None]
ck("board is sorted by consensus rank, not alphabetically",
   ranks == sorted(ranks), True)
ck("every drafted player has a consensus rank",
   sum(1 for p in picks if p["consensus_rank"] is None), 0)
ck("top of the full board is the best consensus rank in the draft",
   pool[0]["consensus_rank"], min(p["consensus_rank"] for p in picks))

# a redraft never reuses a player it already took
r = redraft.auto_roster(doc, 2)
ck("an auto redraft takes 16 distinct players",
   len({p["player_id"] for p in r}), 16)
ck("each auto pick was legally on the board at that pick number",
   all(p["overall"] >= ov for p, ov in
       zip(r, redraft.slot_pick_numbers(doc, 2))), True)


# ------------------------------------------- weekly actuals vs the weekly cache
section("Weekly player actuals (vs the roster-derived weekly cache)")

cache = {}
for w in weeks:
    d = json.loads((DATA / f"{SEASON}-week-{w:02d}.json").read_text())["data"]
    for m in d["matchups"]:
        for side in ("home", "away"):
            for pl in m[side]["players"]:
                cache[(pl["name"], w)] = pl.get("actual")

dupe_names = [n for n, c in collections.Counter(p["name"] for p in picks).items()
              if c > 1]
ck("drafted player names are unique, so a name join is safe", dupe_names, [])

compared, disagree = 0, []
for p in picks:
    for w in weeks:
        c = cache.get((p["name"], w))
        mine = p["weekly"][str(w)]
        if c is None or mine is None:
            continue
        compared += 1
        if abs(c - mine) > 0.02:
            disagree.append((w, p["name"], c, mine))
print(f"  ({compared} cells present in both sources)")
ck("overlapping cells compared is a meaningful sample", compared > 1800, True)
ck("every cell both sources have agrees "
   "(this is also what pins scoringPeriodId == week)", disagree[:10], [])

# a player the weekly cache cannot cover at all, which is why the export exists
puka = next(p for p in picks if p["name"] == "Puka Nacua")
ck("Puka Nacua is absent from the weekly cache in week 12",
   ("Puka Nacua", 12) in cache, False)
ck("...but the export has his real week-12 number",
   isinstance(puka["weekly"]["12"], float), True)
hurts = next(p for p in picks if p["name"] == "Jalen Hurts")
ck("Jalen Hurts is absent from the weekly cache in week 9",
   ("Jalen Hurts", 9) in cache, False)
ck("...but the export has his real week-9 number",
   isinstance(hurts["weekly"]["9"], float), True)


# --------------------------------------------------------- null-cell accounting
section("Null weekly cells: every one must be explained, none silently zeroed")


def as_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# derive each pro team's bye from its own drafted players' listed byes, so D/ST
# entries (FantasyPros gives them no bye) can still be classified from data.
team_byes = {}
for pro in {p["pro"] for p in picks}:
    bs = [as_int(p["bye"]) for p in picks
          if p["pro"] == pro and p["pos"] != "D/ST" and as_int(p["bye"])]
    if bs:
        team_byes[pro] = collections.Counter(bs).most_common(1)[0][0]

kinds = collections.Counter()
unexplained = []
for p in picks:
    for w in weeks:
        if p["weekly"][str(w)] is not None:
            continue
        if as_int(p["bye"]) == w:
            kinds["listed bye"] += 1
        elif team_byes.get(p["pro"]) == w:
            kinds["pro team's bye (derived)"] += 1
        else:
            kinds["no NFL game"] += 1
            unexplained.append((p["overall"], p["name"], p["pos"], p["pro"], w))

total_null = sum(kinds.values())
print(f"  null cells by cause: {dict(kinds)}")
ck("total null cells", total_null, 189)
ck("nulls explained by a bye (listed or derived for the pro team)",
   kinds["listed bye"] + kinds["pro team's bye (derived)"], 176)
ck("every D/ST null falls on that team's derived bye week",
   [u for u in unexplained if u[2] == "D/ST"], [])

# The residue is players with no NFL game that week at all (released, inactive,
# or out of the league). Pinned by name so a future export change is caught
# rather than silently absorbed.
ck("remaining nulls are 13 known no-NFL-game cells",
   kinds["no NFL game"], 13)
ck("...and they are exactly these players",
   sorted({u[1] for u in unexplained}),
   ["Brian Robinson Jr.", "Daniel Jones", "Harrison Mevis",
    "J.K. Dobbins", "Jauan Jennings"])
ck("Harrison Mevis (a free-agent kicker) accounts for 8 of them",
   sum(1 for u in unexplained if u[1] == "Harrison Mevis"), 8)
# "no stat line" and "played and scored nothing" are different facts and the
# export must not collapse them: a bye is null, a real 0.0 game stays 0.0.
gibbs = next(p for p in picks if p["name"] == "Jahmyr Gibbs")
ck("Jahmyr Gibbs' week-6 bye is null, not 0.0", gibbs["weekly"]["6"], None)
ck("...and his listed bye really is week 6", as_int(gibbs["bye"]), 6)
real_zeros = [(p["name"], w) for p in picks for w in weeks
              if p["weekly"][str(w)] == 0.0]
ck("genuine 0.0 games are kept as 0.0, distinct from null", len(real_zeros) > 50, True)
achane = next(p for p in picks if p["name"] == "De'Von Achane")
ck("De'Von Achane week 5: played, scored 0.0, stored as 0.0 not null",
   achane["weekly"]["5"], 0.0)


# ------------------------------------------------- real schedule and real record
section("Real schedules and real records (vs ESPN's own standings block)")

w13 = json.loads((DATA / f"{SEASON}-week-13.json").read_text())["data"]
# ESPN's standings carry raw member names ("Cj Woda", "logan rezac"); canonicalize
# them the same way the rest of the repo does rather than string-slicing.
from lore import owner as canon_owner                     # noqa: E402
standings = {canon_owner(s["owner"]): s for s in w13["standings"]}
ck("standings cover all 12 owners", sorted(standings),
   sorted({p["owner"] for p in picks}))

# rebuild every owner's real season straight from the weekly recaps
real = collections.defaultdict(lambda: {"w": 0, "l": 0, "t": 0, "pf": 0.0, "opp": {}})
for w in weeks:
    d = json.loads((DATA / f"{SEASON}-week-{w:02d}.json").read_text())["data"]
    ck(f"week {w} has 6 matchups", len(d["matchups"]), 6)
    owners = [m[s]["owner"] for m in d["matchups"] for s in ("home", "away")]
    ck(f"week {w} covers all 12 owners exactly once", sorted(owners),
       sorted({p["owner"] for p in picks}))
    for m in d["matchups"]:
        for me, opp in ((m["home"], m["away"]), (m["away"], m["home"])):
            r = real[me["owner"]]
            r["pf"] += me["actual"]
            r["opp"][w] = (opp["owner"], opp["actual"])
            if me["actual"] > opp["actual"]:
                r["w"] += 1
            elif me["actual"] < opp["actual"]:
                r["l"] += 1
            else:
                r["t"] += 1

for s in doc["slots"]:
    o = s["owner"]
    ck(f"{o}: real record re-derived from the recaps matches the export",
       (s["real_wins"], s["real_losses"]), (real[o]["w"], real[o]["l"]))
    ck(f"{o}: real record matches ESPN's standings",
       f'{real[o]["w"]}-{real[o]["l"]}', standings[o]["record"])
    ck(f"{o}: real points-for matches ESPN's standings",
       round(real[o]["pf"], 2), standings[o]["pf"], tol=0.05)
    ck(f"{o}: schedule covers every completed week",
       [g["week"] for g in s["schedule"]], weeks)
    ck(f"{o}: opponents and opponent scores match the recaps",
       [(g["opponent"], g["opponent_score"]) for g in s["schedule"]],
       [real[o]["opp"][w] for w in weeks])


# ------------------------------------------------------------ lineup optimality
section("Lineup construction (vs brute force over every legal lineup)")

slots = doc["starter_slots"]
ck("starter slots sum to 9", sum(slots.values()), 9)
ck("starter slot shape", slots,
   {"QB": 1, "RB": 2, "WR": 2, "TE": 1, "D/ST": 1, "K": 1, "FLEX": 1})


def brute_force_best(roster, week):
    """Max score over every legal lineup. Exponential but tiny at 16 players.

    Must apply the same K/D-ST null-week substitution as best_lineup(), or
    this stops being an independent check of the same arithmetic."""
    pts = {}
    for p in roster:
        v = p["weekly"].get(str(week))
        if v is None:
            pts[p["player_id"]] = (redraft.own_average(p)
                                    if p["pos"] in ("K", "D/ST") else 0.0)
        else:
            pts[p["player_id"]] = v
    by_pos = collections.defaultdict(list)
    for p in roster:
        by_pos[p["pos"]].append(p)
    fixed = [pos for pos in slots if pos != "FLEX"]
    combos = []
    for pos in fixed:
        n = slots[pos]
        avail = by_pos.get(pos, [])
        if len(avail) < n:
            return None                       # cannot field a legal lineup
        combos.append(list(itertools.combinations(avail, n)))
    best = -1.0
    for choice in itertools.product(*combos):
        used = {p["player_id"] for grp in choice for p in grp}
        total = sum(pts[pid] for pid in used)
        flex_pool = [p for p in roster if p["pos"] in redraft.FLEX_ELIGIBLE
                     and p["player_id"] not in used]
        for nf in range(slots.get("FLEX", 0) + 1):
            if nf == 0:
                best = max(best, total)
                continue
            if len(flex_pool) < nf:
                continue
            for fx in itertools.combinations(flex_pool, nf):
                best = max(best, total + sum(pts[p["player_id"]] for p in fx))
    return round(best, 2)


roster = redraft.auto_roster(doc, 2)
for w in (1, 6, 8, 13):
    mine, lineup, _ = redraft.best_lineup(roster, w, slots)
    ck(f"week {w}: best_lineup equals the brute-force optimum",
       mine, brute_force_best(roster, w))
    ck(f"week {w}: lineup is exactly 9 starters", len(lineup), 9)
    ck(f"week {w}: no player starts twice",
       len({r["player"]["player_id"] for r in lineup}), 9)
    filled = collections.Counter(r["slot"] for r in lineup)
    ck(f"week {w}: slot counts are legal", dict(filled), slots)
    ck(f"week {w}: every FLEX starter is RB/WR/TE",
       all(r["player"]["pos"] in redraft.FLEX_ELIGIBLE
           for r in lineup if r["slot"] == "FLEX"), True)
    ck(f"week {w}: non-FLEX starters sit in their own position's slot",
       all(r["slot"] == r["player"]["pos"]
           for r in lineup if r["slot"] != "FLEX"), True)
    ck(f"week {w}: lineup total is the sum of its starters' actuals",
       mine, round(sum(r["pts"] for r in lineup), 2))
    ck(f"week {w}: a non-K/D-ST null week scored 0.0, not dropped",
       all(r["pts"] == 0.0 for r in lineup
           if r["null"] and r["player"]["pos"] not in ("K", "D/ST")), True)
    ck(f"week {w}: a K/D-ST null week scored that player's own average, not 0.0",
       all(r["pts"] == redraft.own_average(r["player"]) for r in lineup
           if r["null"] and r["player"]["pos"] in ("K", "D/ST")), True)

# Independently re-derive one specific K's own average from raw weekly data
# (not by calling own_average again) and confirm it matches, and that his
# actual null week was scored with it.
_kicker = next(p for p in roster if p["pos"] == "K")
_vals = [v for v in _kicker["weekly"].values() if v is not None]
_expected_avg = round(sum(_vals) / len(_vals), 2)
ck(f"{_kicker['name']}'s own-average is independently reproducible",
   redraft.own_average(_kicker), _expected_avg)
_null_week = next((w for w, v in _kicker["weekly"].items() if v is None), None)
if _null_week is not None:
    _, _lineup, _ = redraft.best_lineup(roster, int(_null_week), slots)
    _row = next(r for r in _lineup if r["player"]["player_id"] == _kicker["player_id"])
    ck(f"{_kicker['name']}'s null week {_null_week} scored his own average in the lineup",
       _row["pts"], _expected_avg)
else:
    print(f"  (skipped: {_kicker['name']} has no null week in this roster's schedule)")


# -------------------------------------------------------------- the simulation
section("Simulation (fixed timeline, record arithmetic)")

sim = redraft.simulate(doc, 2, roster)
info = redraft.slot_info(doc, 2)

ck("simulation covers every completed week", [x["week"] for x in sim["weeks"]], weeks)
ck("opponent scores are the REAL ones, untouched",
   [x["opponent_score"] for x in sim["weeks"]],
   [real[info["owner"]]["opp"][w][1] for w in weeks])
ck("opponents are the REAL ones, in the real week order",
   [x["opponent"] for x in sim["weeks"]],
   [real[info["owner"]]["opp"][w][0] for w in weeks])
ck("each week's result follows from the two scores",
   all((x["result"] == "W") == (x["score"] > x["opponent_score"])
       for x in sim["weeks"]), True)
ck("record equals the week-by-week results",
   (sim["wins"], sim["losses"]),
   (sum(1 for x in sim["weeks"] if x["result"] == "W"),
    sum(1 for x in sim["weeks"] if x["result"] == "L")))
ck("wins + losses + ties == weeks played",
   sim["wins"] + sim["losses"] + sim["ties"], len(weeks))
ck("points for is the sum of the weekly scores",
   sim["pf"], round(sum(x["score"] for x in sim["weeks"]), 2))
ck("each week's score is that week's best lineup",
   [x["score"] for x in sim["weeks"]],
   [redraft.best_lineup(roster, w, slots)[0] for w in weeks])
ck("win delta is hindsight wins minus real wins",
   sim["win_delta"], sim["wins"] - info["real_wins"])
ck("real record carried through matches ESPN's standings",
   sim["real_record"], standings[info["owner"]]["record"])
ck("best week is the highest weekly score",
   sim["best_week"]["score"], max(x["score"] for x in sim["weeks"]))
ck("worst week is the lowest weekly score",
   sim["worst_week"]["score"], min(x["score"] for x in sim["weeks"]))
ck("flipped weeks are exactly those whose result differs from the real one",
   [f["week"] for f in sim["flipped"]],
   [x["week"] for x in sim["weeks"] if x["result"] != x["real_result"]])
ck("real weekly scores carried through match the recaps",
   [x["real_score"] for x in sim["weeks"]],
   [round(real[info["owner"]]["pf"] and
          json.loads((DATA / f"{SEASON}-week-{w:02d}.json").read_text())["data"]
          and next(m[s]["actual"]
                   for m in json.loads((DATA / f"{SEASON}-week-{w:02d}.json")
                                       .read_text())["data"]["matchups"]
                   for s in ("home", "away") if m[s]["owner"] == info["owner"]), 2)
    for w in weeks])

# The control run: replaying the slot's REAL picks must reproduce the real
# season's shape. It will NOT reproduce real points — the real team also started
# in-season waiver and trade adds, which a draft-only roster cannot have, and
# this simulator always sets the optimal lineup.
control = redraft.simulate(doc, 2, redraft.real_roster(doc, 2))
ck("control run (real picks) reproduces the real record",
   control["record"], standings[info["owner"]]["record"])
ck("control run's points-for exceeds the real total "
   "(hindsight-optimal lineups, same players)",
   control["pf"] > info["real_pf"], True)

# Every slot must simulate without error, for both auto strategies.
section("All 12 slots simulate cleanly")
short = {}
for s in doc["slots"]:
    for strat in ("sane", "bpa"):
        rr = redraft.auto_roster(doc, s["slot"], strat)
        sm = redraft.simulate(doc, s["slot"], rr)
        bad = [x for x in sm["weeks"] if x["score"] < 0]
        if len(rr) < 16:
            short[(s["slot"], strat)] = len(rr)
        ok = (len({p["player_id"] for p in rr}) == len(rr)
              and all(p["overall"] >= ov for p, ov in
                      zip(rr, redraft.slot_pick_numbers(doc, s["slot"])))
              and sm["wins"] + sm["losses"] + sm["ties"] == len(weeks) and not bad)
        ck(f"slot {s['slot']:>2} ({s['owner']}, {strat}): "
           f"{sm['record']} vs real {sm['real_record']}", ok, True)

# An empty board is only reachable at the very end of the draft, where the only
# player still "available" is the one really taken at that pick. Pinned so a
# change to the pool rule shows up as a diff instead of passing quietly.
ck("the only rosters that cannot be filled to 16 are the documented end-of-draft "
   "cases", short, {(1, "bpa"): 15})
ck("every 'sane' strategy roster fills all 16 picks",
   [k for k in short if k[1] == "sane"], [])


# -------------------------------------------------------------------- summary
print(f"\n{'=' * 64}")
if fails:
    print(f"{len(fails)} FAILED of {checks} checks\n")
    for f in fails:
        print(f"  - {f}")
    sys.exit(1)
print(f"all {checks} checks passed")
