"""Redraftables engine: redraft one 2026 draft slot, then replay the real season.

The format (a "redraft the draft" special, applied to one league slot):

  1. Take one of the 12 original draft slots.
  2. Walk that slot's real picks, in real overall-pick order, same 16 rounds.
     At each pick the board is every player taken in the real 2026 draft minus
     everyone actually taken at a LOWER overall pick number, sorted by pre-draft
     consensus rank so it reads like a real best-player-available board.
  3. End with a 16-man alternate roster.
  4. Replay that slot's real schedule — same opponents, same week order — scoring
     the alternate roster off each player's REAL actual points that week, against
     what the real opponent really scored.

Fixed timeline (settled design, not a bug): only this team changes. Every other
team's real roster and real weekly score stays exactly as it happened, so an
alternate roster can hold a player who also really played for someone else that
season. That is the convention of the format.

Lineup modeling (a real choice, stated on the page): the alternate roster has no
manager, so each week it is scored with the best legal lineup its 16 players
could have produced from their actual points — a hindsight-optimal lineup.
Real opponents keep the lineup they actually started, warts and all. That tilts
toward the hypothetical team, which is the point of a hindsight tool, but it is
NOT a like-for-like comparison and must not be presented as one.

Null weeks: the export writes null where ESPN has no real weekly stat line for a
player (a bye, or a week he had no NFL game at all). A fantasy team scores 0
from such a player, so nulls score 0.0 here — counted and reported, never hidden.

    python3 tools/redraft.py --slot 2                 # auto-pick best available
    python3 tools/redraft.py --slot 2 --interactive   # pick them yourself
    python3 tools/redraft.py --slot 2 --real          # replay the REAL picks
"""
import argparse
import json
import pathlib

DATA = pathlib.Path(__file__).resolve().parent / "data"

FLEX_ELIGIBLE = {"RB", "WR", "TE"}
DEEP_RANK = 10_000.0          # unranked players sort last, never crash a sort


def load(season=2026):
    return json.loads((DATA / f"{season}-redraft.json").read_text())


# ------------------------------------------------------------------ the board

def board_key(p):
    """Sort order for a best-player-available board: consensus rank, then ADP."""
    cr = p.get("consensus_rank")
    adp = p.get("adp")
    return (cr if cr is not None else DEEP_RANK,
            adp if adp is not None else DEEP_RANK,
            p["overall"])


def available_at(doc, overall, taken=()):
    """Players genuinely still on the board at real overall pick `overall`.

    Strictly: every player drafted in the real 2026 draft, minus everyone taken
    at a LOWER real overall pick number, minus anyone this redraft already used.
    Who takes a player LATER in the real draft is irrelevant — a later real pick
    was still on the board at this moment.
    """
    used = set(taken)
    pool = [p for p in doc["picks"]
            if p["overall"] >= overall and p["player_id"] not in used]
    pool.sort(key=board_key)
    return pool


def slot_pick_numbers(doc, slot):
    """That slot's real overall pick numbers, in real order."""
    return sorted(p["overall"] for p in doc["picks"] if p["slot"] == slot)


def real_roster(doc, slot):
    """The picks the slot's real team actually made, in pick order."""
    return sorted((p for p in doc["picks"] if p["slot"] == slot),
                  key=lambda p: p["overall"])


def slot_info(doc, slot):
    for s in doc["slots"]:
        if s["slot"] == slot:
            return s
    raise SystemExit(f"no draft slot {slot} (expected 1-{len(doc['slots'])})")


def resolved_bye(p):
    """ESPN tags a bye week directly on offensive/K players, but its D/ST
    player field is always null there — so for D/ST, derive it: a real bye is
    the one week a team's defense has no NFL game at all, which shows up as
    exactly one null week in a season that otherwise has none for that
    player. If a player (any position) has more than one null week, that's
    not a single bye and isn't labeled as one here — shown as unknown (None)
    rather than guessed. Single source of truth for both the CLI and
    tools/redraft_page.py — do not re-derive this elsewhere."""
    if p["bye"] is not None:
        return p["bye"]
    null_weeks = [w for w, v in p["weekly"].items() if v is None]
    return null_weeks[0] if len(null_weeks) == 1 else None


# ------------------------------------------------------------------ lineups

def own_average(p):
    """A player's own average actual score, over weeks he has a real stat
    line for. The only use is standing in for a K/D-ST null week below —
    every drafted K/D-ST has at least one non-null week this season, so this
    never needs a further fallback (checked directly against the data, not
    assumed)."""
    vals = [v for v in p["weekly"].values() if v is not None]
    return round(sum(vals) / len(vals), 2) if vals else 0.0


def best_lineup(players, week, starter_slots):
    """Highest-scoring legal lineup from `players` using their actual week points.

    With a single FLEX, filling the fixed positional slots best-first and then
    taking the best remaining flex-eligible player is optimal, so this is exact
    (not a heuristic). Same shape league.py's _optimal uses for projections.
    Returns (total, [rows], n_null_starters).

    K and D/ST are mandatory single-copy slots in this format: the real draft
    pool only ever had 12 of each (one per real team), so there is no bench
    depth to plan a bye around the way every other position has. On a null
    week (a bye, or a week with no real NFL game at all) a K or D/ST scores
    its OWN season average instead of a hard 0 — Peter's call, 2026-12-09.
    Every other position still scores a hard 0 on a null week, same as
    before: bench depth there is normal, and planning around a bye is the
    point of having one.
    """
    rows = []
    for p in players:
        raw = p["weekly"].get(str(week))
        is_null = raw is None
        if is_null and p["pos"] in ("K", "D/ST"):
            pts = own_average(p)
        else:
            pts = 0.0 if is_null else raw
        rows.append({"player": p, "pts": pts, "null": is_null})

    by_pos = {}
    for r in rows:
        by_pos.setdefault(r["player"]["pos"], []).append(r)
    for v in by_pos.values():
        v.sort(key=lambda r: -r["pts"])

    lineup, used = [], set()
    for pos, n in starter_slots.items():
        if pos == "FLEX":
            continue
        for r in by_pos.get(pos, []):
            if len([x for x in lineup if x["slot"] == pos]) >= n:
                break
            if id(r) in used:
                continue
            lineup.append({**r, "slot": pos})
            used.add(id(r))

    flex = sorted((r for r in rows
                   if r["player"]["pos"] in FLEX_ELIGIBLE and id(r) not in used),
                  key=lambda r: -r["pts"])
    for r in flex[:starter_slots.get("FLEX", 0)]:
        lineup.append({**r, "slot": "FLEX"})
        used.add(id(r))

    total = round(sum(r["pts"] for r in lineup), 2)
    return total, lineup, sum(1 for r in lineup if r["null"])


def unfilled_slots(players, starter_slots):
    """Starter slots this roster cannot legally fill (e.g. drafted no kicker)."""
    have = {}
    for p in players:
        have[p["pos"]] = have.get(p["pos"], 0) + 1
    short = {}
    for pos, n in starter_slots.items():
        if pos == "FLEX":
            continue
        if have.get(pos, 0) < n:
            short[pos] = n - have.get(pos, 0)
    flex_pool = sum(have.get(p, 0) for p in FLEX_ELIGIBLE)
    flex_need = sum(n for pos, n in starter_slots.items()
                    if pos in FLEX_ELIGIBLE) + starter_slots.get("FLEX", 0)
    if flex_pool < flex_need:
        short["FLEX"] = flex_need - flex_pool
    return short


# ------------------------------------------------------------------ simulation

def simulate(doc, slot, roster):
    """Replay the slot's real schedule with `roster`. Only this team changes."""
    info = slot_info(doc, slot)
    starter_slots = doc["starter_slots"]
    weeks = []
    for g in info["schedule"]:
        total, lineup, n_null = best_lineup(roster, g["week"], starter_slots)
        zero_null = sum(1 for r in lineup
                         if r["null"] and r["player"]["pos"] not in ("K", "D/ST"))
        avg_null = n_null - zero_null
        weeks.append({
            "week": g["week"],
            "score": total,
            "opponent": g["opponent"],
            "opponent_team": g["opponent_team"],
            "opponent_score": g["opponent_score"],
            "result": ("W" if total > g["opponent_score"]
                       else "L" if total < g["opponent_score"] else "T"),
            "real_score": g["score"],
            "real_result": g["result"],
            "margin": round(total - g["opponent_score"], 2),
            "lineup": lineup,
            "null_starters": n_null,
            "zero_null_starters": zero_null,
            "avg_null_starters": avg_null,
        })

    w = sum(1 for x in weeks if x["result"] == "W")
    l = sum(1 for x in weeks if x["result"] == "L")
    t = sum(1 for x in weeks if x["result"] == "T")
    best = max(weeks, key=lambda x: x["score"])
    worst = min(weeks, key=lambda x: x["score"])
    flipped = [x for x in weeks if x["result"] != x["real_result"]]
    return {
        "slot": slot, "owner": info["owner"], "team": info["team"],
        "record": f"{w}-{l}" + (f"-{t}" if t else ""),
        "wins": w, "losses": l, "ties": t,
        "pf": round(sum(x["score"] for x in weeks), 2),
        "real_record": f'{info["real_wins"]}-{info["real_losses"]}'
                       + (f'-{info["real_ties"]}' if info["real_ties"] else ""),
        "real_wins": info["real_wins"], "real_losses": info["real_losses"],
        "real_pf": info["real_pf"],
        "win_delta": w - info["real_wins"],
        "pf_delta": round(sum(x["score"] for x in weeks) - info["real_pf"], 2),
        "best_week": {"week": best["week"], "score": best["score"]},
        "worst_week": {"week": worst["week"], "score": worst["score"]},
        "flipped": [{"week": x["week"], "from": x["real_result"],
                     "to": x["result"], "opponent": x["opponent"]} for x in flipped],
        "null_starter_weeks": sum(x["null_starters"] for x in weeks),
        "zero_null_starter_weeks": sum(x["zero_null_starters"] for x in weeks),
        "avg_null_starter_weeks": sum(x["avg_null_starters"] for x in weeks),
        "unfilled": unfilled_slots(roster, starter_slots),
        "weeks": weeks,
    }


# ------------------------------------------------------------------ CLI

def auto_roster(doc, slot, strategy="sane"):
    """Fill the slot's picks automatically.

    "bpa"  — pure top-of-the-board every time. Honest to the consensus order but
             it stacks one position and can end up unable to field a lineup; kept
             because that failure mode is worth being able to reproduce.
    "sane" — top of the board subject to positional caps, and it takes a
             mandatory K / D/ST at the last pick where one is still on the
             board. Closer to what a person clicking through the UI will do.
    """
    roster, taken = [], []
    picks = slot_pick_numbers(doc, slot)
    for i, ov in enumerate(picks):
        pool = available_at(doc, ov, taken)
        if not pool:
            # Structural, not a failure: the pool is "drafted players not taken
            # at an earlier real pick". At the very last overall picks only the
            # player really taken there is left, so a redraft that already used
            # him has an empty board and that roster spot stays empty. Only
            # reachable at the end of slot 1 / slot 12. Reported, never filled
            # with someone who was not really available.
            continue
        if strategy == "bpa":
            pick = pool[0]
        else:
            have = {}
            for p in roster:
                have[p["pos"]] = have.get(p["pos"], 0) + 1
            # K and D/ST have no substitute and the real board runs out of both
            # well before the final pick, so "take one when few picks remain" is
            # not enough — slot 2's last two picks are the last chance for BOTH.
            # Decide by feasibility: if passing here would leave no way to still
            # fill every mandatory slot, take the one that expires soonest.
            need = [pos for pos in ("K", "D/ST")
                    if have.get(pos, 0) < doc["starter_slots"].get(pos, 0)]
            urgent = None
            if need and not _can_still_fill(doc, picks[i + 1:], need, taken):
                avail = [pos for pos in need if any(p["pos"] == pos for p in pool)]
                if avail:
                    urgent = min(avail, key=lambda pos: _last_chance(doc, picks[i:],
                                                                     pos, taken))
            if urgent:
                want = {urgent}
            else:
                want = {pos for pos, cap in CAPS.items() if have.get(pos, 0) < cap}
            pick = next((p for p in pool if p["pos"] in want), pool[0])
        roster.append(pick)
        taken.append(pick["player_id"])
    return roster


# Soft positional caps for the "sane" auto-draft: enough depth to cover byes and
# busts, not so much that it hoards one position the way pure board order does.
CAPS = {"QB": 2, "RB": 6, "WR": 6, "TE": 2, "K": 1, "D/ST": 1}


def _last_chance(doc, remaining, pos, taken):
    """Index within `remaining` of the last pick where `pos` is still available."""
    last = -1
    for i, ov in enumerate(remaining):
        if any(p["pos"] == pos for p in available_at(doc, ov, taken)):
            last = i
    return last


def _can_still_fill(doc, remaining, need, taken):
    """Could every position in `need` be taken using only `remaining` picks?

    One pick fills one slot, so this is a bipartite matching. With at most two
    mandatory positions, checking Hall's condition directly is exact and cheap.
    """
    where = {pos: {ov for ov in remaining
                   if any(p["pos"] == pos for p in available_at(doc, ov, taken))}
             for pos in need}
    if any(not v for v in where.values()):
        return False
    if len(need) == 2:
        a, b = where.values()
        return len(a | b) >= 2
    return True


def interactive_roster(doc, slot, show=12):
    roster, taken = [], []
    for ov in slot_pick_numbers(doc, slot):
        pool = available_at(doc, ov, taken)
        rnd = next(p["round"] for p in doc["picks"] if p["overall"] == ov)
        if not pool:
            print(f"\n=== Round {rnd}, overall pick {ov}: board empty, "
                  "this roster spot stays unfilled ===")
            continue
        print(f"\n=== Round {rnd}, overall pick {ov} "
              f"({len(pool)} on the board) ===")
        for i, p in enumerate(pool[:show], 1):
            cr = p["consensus_rank"]
            print(f"  {i:>2}. {p['name']:<24} {p['pos']:<5} {p['pro']:<4} "
                  f"consensus {cr if cr is not None else '—'}")
        while True:
            raw = input(f"pick 1-{min(show, len(pool))} (or a name, blank = 1): ").strip()
            if not raw:
                pick = pool[0]
                break
            if raw.isdigit() and 1 <= int(raw) <= min(show, len(pool)):
                pick = pool[int(raw) - 1]
                break
            hits = [p for p in pool if raw.lower() in p["name"].lower()]
            if len(hits) == 1:
                pick = hits[0]
                break
            print(f"  ? {len(hits)} matches" if hits else "  not on the board")
        print(f"  -> {pick['name']} ({pick['pos']})")
        roster.append(pick)
        taken.append(pick["player_id"])
    return roster


def report(doc, sim, roster):
    print(f"\n{'=' * 68}")
    print(f"REDRAFT — slot {sim['slot']} ({sim['owner']}, {sim['team']})")
    print(f"{'=' * 68}")
    nums = slot_pick_numbers(doc, sim["slot"])
    print(f"\nAlternate roster ({len(roster)} of {len(nums)} picks filled):")
    for p in roster:
        print(f"  {p['name']:<24} {p['pos']:<5} {p['pro']}")
    if len(roster) < len(nums):
        print(f"  !! {len(nums) - len(roster)} pick(s) unfilled: the board was "
              "empty (only the player really taken at that pick was left, and "
              "this redraft had already used him)")
    if sim["unfilled"]:
        print(f"\n  !! roster cannot fill {sim['unfilled']} — "
              "those starter slots score 0 every week")

    print(f"\n{'wk':>3} {'hypo':>7} {'opp':<10} {'opp pts':>8} {'':2} "
          f"{'real':>7} {'':2}")
    for x in sim["weeks"]:
        flag = "*" if x["result"] != x["real_result"] else " "
        print(f"{x['week']:>3} {x['score']:>7.2f} {x['opponent']:<10} "
              f"{x['opponent_score']:>8.2f} {x['result']:>2} "
              f"{x['real_score']:>7.2f} {x['real_result']:>2} {flag}")

    print(f"\nhindsight record  {sim['record']}   (real {sim['real_record']}, "
          f"{sim['win_delta']:+d} wins)")
    print(f"points for        {sim['pf']}   (real {sim['real_pf']}, "
          f"{sim['pf_delta']:+.2f})")
    print(f"best week         wk{sim['best_week']['week']} "
          f"{sim['best_week']['score']}")
    print(f"worst week        wk{sim['worst_week']['week']} "
          f"{sim['worst_week']['score']}")
    print(f"weeks flipped     {len(sim['flipped'])}  "
          f"{[(f['week'], f['from'] + '->' + f['to']) for f in sim['flipped']]}")
    if sim["zero_null_starter_weeks"]:
        print(f"null starters     {sim['zero_null_starter_weeks']} non-K/D-ST "
              "starter-weeks had no ESPN stat line (bye or no NFL game) and "
              "scored 0.0")
    if sim["avg_null_starter_weeks"]:
        print(f"null K/D-ST       {sim['avg_null_starter_weeks']} K/D-ST "
              "starter-weeks had no stat line and scored that player's own "
              "season average instead of 0.0")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slot", type=int, default=2)
    ap.add_argument("--season", type=int, default=2026)
    ap.add_argument("--interactive", action="store_true")
    ap.add_argument("--strategy", choices=("sane", "bpa"), default="sane")
    ap.add_argument("--real", action="store_true",
                    help="replay the slot's REAL picks (control run: should "
                         "reproduce close to the real season)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    doc = load(a.season)
    if a.real:
        roster = real_roster(doc, a.slot)
    elif a.interactive:
        roster = interactive_roster(doc, a.slot)
    else:
        roster = auto_roster(doc, a.slot, a.strategy)

    sim = simulate(doc, a.slot, roster)
    if a.json:
        for x in sim["weeks"]:
            x.pop("lineup", None)
        sim["roster"] = [{"name": p["name"], "pos": p["pos"], "pro": p["pro"],
                          "player_id": p["player_id"], "overall": p["overall"],
                          "bye": resolved_bye(p)}
                         for p in roster]
        print(json.dumps(sim, indent=1))
    else:
        report(doc, sim, roster)


if __name__ == "__main__":
    main()
