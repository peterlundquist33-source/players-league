#!/usr/bin/env python3
"""Generate Players League matchup pages.

  python3 tools/main.py preview            # this week, force preview
  python3 tools/main.py recap  --week 10 --season 2025
  python3 tools/main.py auto               # detect phase from ESPN state
  python3 tools/main.py auto  --dry        # no AI calls, placeholder copy
  python3 tools/main.py madness            # Monday pre-MNF board + group-chat post
"""
import argparse, datetime, json, os, sys
from lib import ROOT, load_env
import league as L
import render as R
import homepage as HP
import analytics as AN
import facts as FA
import records as RC
import opening as OP


def _opening(season):
    """Rebuild the root index.html board; never let it break a run."""
    try:
        OP.build(season)
        print("rebuilt index.html")
    except Exception as e:
        print(f"opening page skipped: {e}")

DATA = ROOT / "tools" / "data"


def _update_trades(season):
    """Refresh trades.html; never let it break a recap run."""
    try:
        import trades as TR
        graded = TR.grade_trades(season)
        (DATA / f"{season}-trades.json").write_text(json.dumps(graded, indent=1))
        R.trades_page(graded)
        print(f"wrote trades.html ({len(graded)} trades)")
    except Exception as e:
        print(f"trades page skipped: {e}")


def _placeholder(m, phase):
    a, h = m["away"]["owner"], m["home"]["owner"]
    return {"headline": f"{a} at {h}",
            "body": f"[dry run — {phase} copy not generated]\n"
                    f"Projected {m['away']['projected']}-{m['home']['projected']}."
                    if phase == "preview"
                    else f"[dry run]\nFinal {m['away']['actual']}-{m['home']['actual']}."}


def _build_context(season, week, phase, data=None):
    """Season form + power rank + real NFL lines, fetched once and shared by every
    matchup in the run. Any piece that fails just goes missing from the fact block."""
    ctx = {"season": season, "week": week}
    # every rostered player in the league -> their manager, so the fact-checker can
    # catch copy that hands one manager's player to another
    if data:
        pool = {}
        for mm in data.get("matchups", []):
            for side in (mm["away"], mm["home"]):
                for p in side.get("players", []):
                    pool[p["name"]] = side["owner"]
        ctx["all_players"] = pool
    # form through the last completed week (a preview shouldn't see this week's scores)
    through = week - 1 if phase == "preview" else week
    try:
        import power as PW
        ctx["results"] = PW.results_context(season, through)
        ctx["power"] = PW.latest_board(season)
    except Exception as e:
        print(f"  season context unavailable: {e}")
    if phase == "preview":
        try:
            import nfl as NF
            ctx["nfl"] = NF.games(season, week)
            print(f'  NFL lines: {len(ctx["nfl"])} teams')
        except Exception as e:
            print(f"  NFL lines unavailable: {e}")
    return ctx


def _attach_picks(season, week, matchups):
    """Hand each recap the pick its own preview made, so it can own the call."""
    f = DATA / f"{season}-week-{week:02d}-preview.json"
    if not f.exists():                       # pre-split runs kept one file per week
        f = DATA / f"{season}-week-{week:02d}.json"
    if not f.exists():
        return
    try:
        prev = json.loads(f.read_text())
    except Exception:
        return
    if prev.get("phase") != "preview":
        return
    by_pair = {}
    for mm, cc in zip(prev.get("data", {}).get("matchups", []), prev.get("copies", [])):
        if cc.get("pick"):
            by_pair[frozenset((mm["away"]["owner"], mm["home"]["owner"]))] = cc["pick"]
    for m in matchups:
        p = by_pair.get(frozenset((m["away"]["owner"], m["home"]["owner"])))
        if p:
            m["predicted"] = p
            m["week"] = week


def run(phase_arg, season, week, dry, force=False):
    load_env()
    phase = None if phase_arg == "auto" else phase_arg

    # A recap with no explicit week targets the week that just finished, not the
    # current one (ESPN rolls currentMatchupPeriod forward right after MNF).
    if phase == "recap" and week is None:
        probe = L.build(season, None, None)
        week = max(1, probe["current_week"] - (0 if probe["phase"] == "recap" else 1))

    data = L.build(season, week, phase)
    wk, phase = data["week"], data["phase"]
    print(f"season {season} · week {wk} · phase {phase} · {len(data['matchups'])} matchups")

    # cheap, no-AI: refresh standings + expected-wins + weekly-scoring records
    # every run, even if the matchup page itself is skipped below
    HP.update(season)
    AN.update(season)
    RC.update(season)

    # Teams-page fun facts: a few AI calls, so only on the weekly recap run (and
    # self-skips if team-facts.js is still fresh).
    if phase == "recap":
        FA.update(season)
        _update_trades(season)

    if not data["matchups"]:
        print("no matchups for this week — nothing to do"); return None

    out = ROOT / "matchups" / f"{season}-week-{wk:02d}-preview.html"
    if phase == "preview" and out.exists() and not force:
        print(f"{out.name} preview already exists — skipping (use --force to rebuild)")
        return None
    if phase == "recap" and not all(m["played"] for m in data["matchups"]) and not force:
        print("recap requested but not all games are final — skipping"); return None

    if dry:
        copies = [_placeholder(m, phase) for m in data["matchups"]]
        intro = f"[dry run] Week {wk} {phase}."
    else:
        import write as W
        ctx = _build_context(season, wk, phase, data)
        if phase == "recap":
            _attach_picks(season, wk, data["matchups"])
        copies = []
        for i, m in enumerate(data["matchups"], 1):
            print(f"  writing {i}/{len(data['matchups'])}: "
                  f"{m['away']['owner']} at {m['home']['owner']}")
            copies.append(W.write_matchup(m, wk, phase, ctx))
        intro = W.write_intro(data, wk, phase)

    page = R.week_page(data, copies, intro)
    R.index_page(season)
    _opening(season)

    if phase == "preview" and not dry:
        try:
            import podcast as PC
            PC.build_csv(season, wk)
        except Exception as e:
            print(f"podcast prep skipped: {e}")

    DATA.mkdir(parents=True, exist_ok=True)
    stem = f"{season}-week-{wk:02d}" + ("-preview" if phase == "preview" else "")
    (DATA / f"{stem}.json").write_text(json.dumps(
        {"generated": datetime.datetime.now().isoformat(timespec="seconds"),
         "phase": phase, "data": data, "copies": copies, "intro": intro}, indent=2))
    print(f"wrote {page.relative_to(ROOT)}")

    # Tuesday recap doubles as the weekly power-rankings and odds refresh.
    if phase == "recap":
        try:
            run_power(season, wk, dry)
        except Exception as e:
            print(f"power rankings skipped: {e}")
        try:
            run_odds(season)
        except Exception as e:
            print(f"odds skipped: {e}")
    return page


def render_rankings(season):
    """rankings.html = latest power board (with its saved copy) + latest odds, as tabs."""
    import odds as O
    when = lambda d: (d.get("generated") or "")[:10] or None
    boards = sorted(DATA.glob(f"{season}-power-week-*.json"))
    if not boards:
        return None
    d = json.loads(boards[-1].read_text())
    oh = O.history(season)
    odds = (oh[-1], oh, None) if oh else None
    page = R.power_page(d["board"], d["copies"], d["intro"], stamp=when(d), odds=odds)
    R.odds_redirect()
    print("rendered", page.relative_to(ROOT))
    return page


def run_odds(season):
    """Playoff & Dress odds from a Monte Carlo of the remaining schedule; JSON + rankings tab."""
    import odds as O
    import power as PW
    board = None
    try:
        board = PW.latest_board(season)
    except Exception as e:
        print(f"odds: no power board ({e}); using scoring only")
    res = O.run(season, board)
    render_rankings(season)
    return res


def run_power(season, week=None, dry=False):
    """Weekly power rankings — deterministic model board, AI copy, page.

    The displayed power score is the ranking. Copy can explain the board, but
    it must never reorder it; otherwise a lower score can appear above a higher
    one and the page stops being internally trustworthy.
    """
    load_env()
    import power as PW
    board = PW.compute(season, week)
    board_text = PW.board_lines(board)
    print(f'power board through week {board["week"]} '
          f'({board["gp"]} games, {board["w_results"]*100:.0f}% results)')

    if dry:
        copies = [{"headline": f'#{r["rank"]} {r["owner"]}', "body": "[dry run]"}
                  for r in board["rows"]]
        intro = "[dry run] power rankings"
        PW.apply_movement(board, season)
    else:
        import write as W
        PW.apply_movement(board, season)
        copies = []
        for r in board["rows"]:
            print(f'  writing #{r["rank"]} {r["owner"]}')
            copies.append(W.power_team(r, board))
        intro = W.power_intro(board, board_text)

    page = R.power_page(board, copies, intro)   # re-rendered with the odds tab below
    DATA.mkdir(parents=True, exist_ok=True)
    slim = dict(board, rows=[{k: v for k, v in r.items() if k != "players"}
                             for r in board["rows"]])
    (DATA / f'{season}-power-week-{board["week"]:02d}.json').write_text(json.dumps(
        {"generated": datetime.datetime.now().isoformat(timespec="seconds"),
         "board": slim, "copies": copies, "intro": intro},
        indent=2, default=str))
    render_rankings(season)
    print(f"wrote {page.relative_to(ROOT)}")
    _opening(season)
    return page


def run_rankings(season, dry=False):
    load_env()
    # Draft grades are a one-time, accuracy-sensitive page — use the strongest model.
    os.environ.setdefault("ANTHROPIC_MODEL", "claude-opus-5")
    import draft as D
    g = D.build(season)
    print(f"{season} draft grades: " + ", ".join(f'{t["grade"]} {t["owner"]}' for t in g["teams"]))
    if dry:
        copies = [{"headline": f'{t["owner"]}: {t["grade"]}', "body": "[dry run]"} for t in g["teams"]]
        intro = "[dry run] draft grades"
    else:
        import write as W
        copies = []
        for t in g["teams"]:
            print(f"  grading {t['owner']} ({t['grade']})")
            copies.append(W.grade_team(t, season, g.get("extremes")))
        intro = W.grade_intro(g)
    page = R.rankings_page(g, copies, intro)
    HP.update(season)
    AN.update(season)
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / f"{season}-rankings.json").write_text(json.dumps(
        {"generated": datetime.datetime.now().isoformat(timespec="seconds"),
         "mode": g["mode"], "grades": g, "copies": copies, "intro": intro}, indent=2, default=str))
    print(f"wrote {page.relative_to(ROOT)}")
    _opening(season)
    return page


def run_madness(season, week=None, dry=False):
    """Monday Night Madness: where every matchup stands before the Monday night game,
    with the site's own win chances, and the post for the group chat."""
    import madness as MD
    load_env()
    data = L.build(season, week, "recap")   # phase only labels; we want live actuals
    wk = data["week"]
    states = MD.game_states(season, wk)
    if not states:
        print("NFL scoreboard unavailable — treating every game as final")
    MD.compute(data, states)
    alive = [m for m in data["matchups"] if not m["madness"]["final"]]
    print(f"season {season} · week {wk} · {len(alive)} of {len(data['matchups'])} alive")
    post = MD.placeholder(data) if dry else MD.write_post(data)
    page = R.madness_page(data, post)
    R.index_page(season)
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / f"{season}-madness-week-{wk:02d}.json").write_text(json.dumps(
        {"generated": datetime.datetime.now().isoformat(timespec="seconds"),
         "data": data, "post": post}, indent=2))
    print(f"wrote {page.relative_to(ROOT)}")
    return page


def run_probe(season, week=None):
    """Dump the shape of ESPN's live matchup payload (keys only, no roster spam) so we
    can see what the API actually exposes — e.g. whether a win probability is in there."""
    from lib import espn
    load_env()
    d = espn(["mMatchupScore", "mScoreboard", "mLiveScoring", "mMatchup"], season, week)
    cur = d.get("status", {}).get("currentMatchupPeriod")
    print("currentMatchupPeriod", cur)
    hits = set()
    def walk(o, path=""):
        if isinstance(o, dict):
            for k, v in o.items():
                if "prob" in k.lower() or "chance" in k.lower() or "odds" in k.lower():
                    hits.add(f"{path}.{k} = {v!r}"[:160])
                walk(v, f"{path}.{k}")
        elif isinstance(o, list):
            for v in o[:3]:
                walk(v, path + "[]")
    walk(d)
    print("probability-ish keys:", sorted(hits) or "none")
    for s in d.get("schedule", []):
        if s.get("matchupPeriodId") == (week or cur):
            print("schedule entry keys:", sorted(s.keys()))
            h = s.get("home", {})
            print("side keys:", sorted(h.keys()))
            print("side scalars:", {k: v for k, v in h.items() if not isinstance(v, (dict, list))})
            break
    tiers = [s.get("playoffTierType") for s in d.get("schedule", []) if s.get("matchupPeriodId") == (week or cur)]
    print("week", week or cur, "playoffTierType values:", tiers)


def run_render(season):
    """Re-render every generated page from the cached run data — no ESPN, no AI.
    For when render.py changes and the copy shouldn't."""
    when = lambda d: (d.get("generated") or "")[:10] or None   # keep the page's own date
    for f in sorted(list(DATA.glob(f"{season}-week-[0-9][0-9].json"))
                    + list(DATA.glob(f"{season}-week-[0-9][0-9]-preview.json"))):
        d = json.loads(f.read_text())
        print("rendered", R.week_page(d["data"], d["copies"], d["intro"],
                                      stamp=when(d)).relative_to(ROOT))
    R.index_page(season)
    render_rankings(season)
    for f in sorted(DATA.glob(f"{season}-madness-week-[0-9][0-9].json")):
        d = json.loads(f.read_text())
        print("rendered", R.madness_page(d["data"], d["post"], stamp=when(d)).relative_to(ROOT))
    g = DATA / f"{season}-rankings.json"
    if g.exists():
        d = json.loads(g.read_text())
        print("rendered", R.rankings_page(d["grades"], d["copies"], d["intro"],
                                          stamp=when(d)).relative_to(ROOT))
    t = DATA / f"{season}-trades.json"
    if t.exists():
        print("rendered", R.trades_page(json.loads(t.read_text())).relative_to(ROOT))
    _opening(season)
    import podcast_page as PP
    PP.update()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["auto", "preview", "recap", "madness", "rankings", "power",
                                      "site", "facts", "records", "render", "opening", "probe",
                                      "podcast", "odds", "trades"],
                    nargs="?", default="auto")
    ap.add_argument("--season", type=int, default=2026)
    ap.add_argument("--week", type=int, default=None)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if a.phase == "podcast":
        # Podcast prep CSV on its own, without generating the week's preview page.
        # --dry keeps it to facts (rosters, projections, injuries, slots): no AI copy.
        import podcast as PC
        import league as L
        wk = a.week or L.build(a.season, None, "preview")["week"]
        PC.build_csv(a.season, wk, a.dry)
    elif a.phase == "odds":
        run_odds(a.season)
    elif a.phase == "rankings":
        run_rankings(a.season, a.dry)
    elif a.phase == "power":
        run_power(a.season, a.week, a.dry)
    elif a.phase == "site":
        import chrome as SITE
        for pg in SITE.stamp_all():
            print("stamped", pg)
    elif a.phase == "probe":
        run_probe(a.season, a.week)
    elif a.phase == "madness":
        run_madness(a.season, a.week, a.dry)
    elif a.phase == "render":
        run_render(a.season)
    elif a.phase == "facts":
        FA.update(a.season, force=a.force)
    elif a.phase == "records":
        RC.update(a.season)
    elif a.phase == "opening":
        _opening(a.season)
    elif a.phase == "trades":
        _update_trades(a.season)
    else:
        run(a.phase, a.season, a.week, a.dry, a.force)
