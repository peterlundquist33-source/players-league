/* Redraftables — phase 1.

   A hindsight "what if I drafted differently" run against one 2026 draft slot.
   Walk that slot's real picks in real order, pick off the board that genuinely
   existed at each real pick number, then replay the slot's real schedule with
   the alternate roster and the players' real weekly scores.

   This mirrors tools/redraft.py deliberately — same pool rule, same lineup
   rule, same null handling. tools/verify_redraft.py verifies the Python; the
   two are kept in step by hand, so any change here needs the same change there.

   Data is baked in by tools/redraft_page.py as window.REDRAFT. No backend, no
   shared state: this is a single-player tool you run against yourself. */
(function () {
  "use strict";

  var R = window.REDRAFT;
  if (!R) return;

  var FLEX_OK = { RB: 1, WR: 1, TE: 1 };
  var DEEP = 1e4;
  var byId = {};
  R.picks.forEach(function (p) { byId[p.id] = p; });

  var state = { slot: null, picks: [], roster: [], step: 0 };

  function el(id) { return document.getElementById(id); }
  function fmt(n) { return n.toFixed(2); }

  /* ---------------------------------------------------------------- the board

     Available at real overall pick `ov`: every player taken in the real draft
     whose real pick number is >= ov, minus anyone this redraft already took.
     A player really taken LATER than ov was still on the board at ov, so he
     belongs in the pool — who takes him later is irrelevant. */
  function availableAt(ov, taken) {
    var used = {};
    taken.forEach(function (id) { used[id] = 1; });
    return R.picks
      .filter(function (p) { return p.ov >= ov && !used[p.id]; })
      .sort(function (a, b) {
        var ar = a.cr === null ? DEEP : a.cr, br = b.cr === null ? DEEP : b.cr;
        return ar - br || a.ov - b.ov;
      });
  }

  /* ------------------------------------------------------------- the lineup

     Best legal lineup from the roster using actual points. With one FLEX,
     filling the fixed slots best-first then taking the best remaining
     flex-eligible player is exactly optimal (verified against brute force in
     tools/verify_redraft.py). A week with no stat line scores 0 and is
     marked — except K/D-ST, which have no realistic bench depth in this
     format (the real draft pool only ever had 12 of each) and score their
     own season average on a null week instead. Peter's call, 2026-12-09;
     must stay identical to own_average()/best_lineup() in tools/redraft.py. */
  var KDST = { K: 1, "D/ST": 1 };
  function ownAverage(p) {
    var sum = 0, n = 0;
    p.wk.forEach(function (v) { if (v !== null) { sum += v; n++; } });
    return n ? Math.round((sum / n) * 100) / 100 : 0;
  }
  function bestLineup(roster, wi) {
    var rows = roster.map(function (p) {
      var raw = p.wk[wi], isNull = raw === null;
      var pts = isNull ? (KDST[p.pos] ? ownAverage(p) : 0) : raw;
      return { p: p, pts: pts, isNull: isNull };
    });
    var byPos = {};
    rows.forEach(function (r) {
      (byPos[r.p.pos] = byPos[r.p.pos] || []).push(r);
    });
    Object.keys(byPos).forEach(function (k) {
      byPos[k].sort(function (a, b) { return b.pts - a.pts; });
    });

    var lineup = [], used = {};
    Object.keys(R.starterSlots).forEach(function (pos) {
      if (pos === "FLEX") return;
      var pool = byPos[pos] || [], n = R.starterSlots[pos];
      for (var i = 0; i < pool.length && n > 0; i++) {
        if (used[pool[i].p.id]) continue;
        lineup.push({ slot: pos, r: pool[i] });
        used[pool[i].p.id] = 1;
        n--;
      }
    });
    var flex = rows.filter(function (r) {
      return FLEX_OK[r.p.pos] && !used[r.p.id];
    }).sort(function (a, b) { return b.pts - a.pts; });
    for (var j = 0; j < (R.starterSlots.FLEX || 0) && j < flex.length; j++) {
      lineup.push({ slot: "FLEX", r: flex[j] });
      used[flex[j].p.id] = 1;
    }
    var total = lineup.reduce(function (s, x) { return s + x.r.pts; }, 0);
    return { total: Math.round(total * 100) / 100, lineup: lineup };
  }

  /* Draft-order starting lineup vs. bench, for the in-progress sidebar only —
     NOT how weekly scoring works (that re-optimizes per week off actual
     points in bestLineup() above, regardless of draft order). This is purely
     "have you filled your required slots yet" while picking. Fixed slots take
     the first-drafted player at that position up to the required count;
     leftover RB/WR/TE fill FLEX in draft order; everything else is bench. */
  function draftProgress(roster) {
    var have = {}, starters = [], flexPool = [], bench = [];
    roster.forEach(function (p) {
      var cap = R.starterSlots[p.pos] || 0;
      if ((have[p.pos] || 0) < cap) {
        starters.push({ p: p, slot: p.pos });
        have[p.pos] = (have[p.pos] || 0) + 1;
      } else if (FLEX_OK[p.pos]) {
        flexPool.push(p);
      } else {
        bench.push(p);
      }
    });
    var flexCap = R.starterSlots.FLEX || 0;
    flexPool.forEach(function (p, i) {
      if (i < flexCap) starters.push({ p: p, slot: "FLEX" });
      else bench.push(p);
    });
    var order = { QB: 0, RB: 1, WR: 2, TE: 3, FLEX: 4, "D/ST": 5, K: 6 };
    starters.sort(function (a, b) { return order[a.slot] - order[b.slot]; });
    return { starters: starters, bench: bench };
  }

  function unfilled(roster) {
    var have = {};
    roster.forEach(function (p) { have[p.pos] = (have[p.pos] || 0) + 1; });
    var short = [];
    Object.keys(R.starterSlots).forEach(function (pos) {
      if (pos === "FLEX") return;
      if ((have[pos] || 0) < R.starterSlots[pos]) short.push(pos);
    });
    return short;
  }

  /* ---------------------------------------------------------- the simulation

     Only this team changes. Opponents and their scores are the real ones,
     exactly as they happened — never recomputed. */
  function simulate(slot, roster) {
    var info = R.slots.filter(function (s) { return s.slot === slot; })[0];
    var weeks = info.sched.map(function (g, wi) {
      var b = bestLineup(roster, wi);
      return {
        week: g.w, score: b.total, lineup: b.lineup,
        opp: g.opp, oppTeam: g.oppTeam, oppPts: g.oppPts,
        res: b.total > g.oppPts ? "W" : b.total < g.oppPts ? "L" : "T",
        realScore: g.own, realRes: g.res
      };
    });
    var w = 0, l = 0, t = 0, pf = 0;
    weeks.forEach(function (x) {
      if (x.res === "W") w++; else if (x.res === "L") l++; else t++;
      pf += x.score;
    });
    var scores = weeks.map(function (x) { return x.score; });
    return {
      info: info, weeks: weeks, wins: w, losses: l, ties: t,
      pf: Math.round(pf * 100) / 100,
      record: w + "-" + l + (t ? "-" + t : ""),
      realRecord: info.realW + "-" + info.realL,
      winDelta: w - info.realW,
      pfDelta: Math.round((pf - info.realPF) * 100) / 100,
      best: weeks[scores.indexOf(Math.max.apply(null, scores))],
      worst: weeks[scores.indexOf(Math.min.apply(null, scores))],
      flipped: weeks.filter(function (x) { return x.res !== x.realRes; }),
      nullStarters: weeks.reduce(function (s, x) {
        return s + x.lineup.filter(function (y) { return y.r.isNull; }).length;
      }, 0),
      zeroNullStarters: weeks.reduce(function (s, x) {
        return s + x.lineup.filter(function (y) {
          return y.r.isNull && !KDST[y.r.p.pos];
        }).length;
      }, 0),
      avgNullStarters: weeks.reduce(function (s, x) {
        return s + x.lineup.filter(function (y) {
          return y.r.isNull && KDST[y.r.p.pos];
        }).length;
      }, 0),
      unfilled: unfilled(roster)
    };
  }

  /* --------------------------------------------------------------- rendering */

  function startSlot(slot) {
    state.slot = slot;
    state.picks = R.picks.filter(function (p) { return p.slot === slot; })
      .map(function (p) { return p.ov; }).sort(function (a, b) { return a - b; });
    state.roster = [];
    state.step = 0;
    el("rd-setup").hidden = true;
    el("rd-draft").hidden = false;
    el("rd-result").hidden = true;
    renderStep();
  }

  function renderStep() {
    var taken = state.roster.map(function (p) { return p.id; });
    // skip any pick whose board is empty — only reachable at the very end of
    // the draft, where the one player not taken earlier is already on our roster
    while (state.step < state.picks.length
           && availableAt(state.picks[state.step], taken).length === 0) {
      state.step++;
    }
    if (state.step >= state.picks.length) return finish();

    var ov = state.picks[state.step];
    var meta = R.picks.filter(function (p) { return p.ov === ov; })[0];
    var pool = availableAt(ov, taken);

    el("rd-progress").textContent =
      "Pick " + (state.step + 1) + " of " + state.picks.length;
    el("rd-pickhdr").textContent =
      "Round " + meta.rd + ", overall " + ov;
    el("rd-poolcount").textContent = pool.length + " still on the board";

    var q = (el("rd-search").value || "").toLowerCase();
    var shown = pool.filter(function (p) {
      return !q || p.n.toLowerCase().indexOf(q) >= 0
          || p.pos.toLowerCase() === q || p.pro.toLowerCase() === q;
    }).slice(0, 60);

    var rows = shown.map(function (p) {
      return '<tr><td><button class="rd-take" data-id="' + p.id + '">take</button></td>'
        + "<td>" + p.n + "</td><td>" + p.pos + "</td><td>" + p.pro + "</td>"
        + "<td>" + (p.cr === null ? "—" : p.cr.toFixed(1)) + "</td>"
        + "<td>" + (p.bye || "—") + "</td>"
        + "<td>" + p.ov + "</td></tr>";
    }).join("");
    el("rd-pool").innerHTML = rows
      || '<tr><td colspan="7" class="empty">nobody matches that</td></tr>';

    if (state.roster.length) {
      var prog = draftProgress(state.roster);
      var li = function (p, slot) {
        return "<li><b>" + p.n + "</b> <span>" + (slot || p.pos) + " · " + p.pro
             + " · bye " + (p.bye === null ? "—" : p.bye) + "</span></li>";
      };
      el("rd-roster").innerHTML =
        '<li class="rd-roster-heading">Starting Lineup</li>'
        + (prog.starters.length
           ? prog.starters.map(function (x) { return li(x.p, x.slot); }).join("")
           : "<li class='empty'>none yet — still filling required slots</li>")
        + '<li class="rd-roster-heading">Bench</li>'
        + (prog.bench.length
           ? prog.bench.map(function (p) { return li(p); }).join("")
           : "<li class='empty'>none yet</li>");
    } else {
      el("rd-roster").innerHTML = "<li class='empty'>no picks yet</li>";
    }
  }

  function take(id) {
    state.roster.push(byId[id]);
    state.step++;
    el("rd-search").value = "";
    renderStep();
  }

  /* Soft positional caps, and the mandatory-slot rule. Must stay identical to
     CAPS / _can_still_fill / _last_chance in tools/redraft.py — the page is
     checked against the Python pick for pick by tools/verify_redraft_page.mjs. */
  var CAPS = { QB: 2, RB: 6, WR: 6, TE: 2, K: 1, "D/ST": 1 };

  function hasPos(ov, taken, pos) {
    return availableAt(ov, taken).some(function (p) { return p.pos === pos; });
  }

  function lastChance(remaining, pos, taken) {
    var last = -1;
    remaining.forEach(function (ov, i) {
      if (hasPos(ov, taken, pos)) last = i;
    });
    return last;
  }

  /* Could every position in `need` still be taken using only `remaining`
     picks? One pick fills one slot, so it is a matching; with at most two
     mandatory positions, Hall's condition checked directly is exact. */
  function canStillFill(remaining, need, taken) {
    var where = need.map(function (pos) {
      return remaining.filter(function (ov) { return hasPos(ov, taken, pos); });
    });
    if (where.some(function (w) { return !w.length; })) return false;
    if (need.length === 2) {
      var union = {};
      where.forEach(function (w) { w.forEach(function (ov) { union[ov] = 1; }); });
      return Object.keys(union).length >= 2;
    }
    return true;
  }

  function autoRest() {
    while (state.step < state.picks.length) {
      var taken = state.roster.map(function (p) { return p.id; });
      var pool = availableAt(state.picks[state.step], taken);
      if (!pool.length) { state.step++; continue; }

      var have = {};
      state.roster.forEach(function (p) { have[p.pos] = (have[p.pos] || 0) + 1; });

      // K and D/ST have no substitute and the board runs out of both before the
      // final pick, so decide by feasibility rather than by picks remaining.
      var need = ["K", "D/ST"].filter(function (pos) {
        return (have[pos] || 0) < (R.starterSlots[pos] || 0);
      });
      var rest = state.picks.slice(state.step + 1);
      var urgent = null;
      if (need.length && !canStillFill(rest, need, taken)) {
        var avail = need.filter(function (pos) {
          return pool.some(function (p) { return p.pos === pos; });
        });
        if (avail.length) {
          var from = state.picks.slice(state.step);
          urgent = avail.slice().sort(function (a, b) {
            return lastChance(from, a, taken) - lastChance(from, b, taken);
          })[0];
        }
      }

      var pick;
      if (urgent) {
        pick = pool.filter(function (p) { return p.pos === urgent; })[0];
      } else {
        pick = pool.filter(function (p) {
          return (have[p.pos] || 0) < (CAPS[p.pos] || 0);
        })[0] || pool[0];
      }
      state.roster.push(pick);
      state.step++;
    }
    renderStep();
  }

  function finish() {
    var sim = simulate(state.slot, state.roster);
    el("rd-draft").hidden = true;
    el("rd-result").hidden = false;

    var sign = sim.winDelta > 0 ? "+" : "";
    el("rd-headline").innerHTML =
      '<div class="rd-big">' + sim.record + "</div>"
      + "<p>Hindsight record for the slot "
      + sim.info.owner + " really drafted from. "
      + sim.info.owner + " actually went <b>" + sim.realRecord + "</b> — "
      + "<b>" + sign + sim.winDelta + "</b> win"
      + (Math.abs(sim.winDelta) === 1 ? "" : "s") + ".</p>";

    el("rd-stats").innerHTML = [
      ["Points for", fmt(sim.pf) + " <span>(real " + fmt(sim.info.realPF)
        + ", " + (sim.pfDelta >= 0 ? "+" : "") + fmt(sim.pfDelta) + ")</span>"],
      ["Best week", "Week " + sim.best.week + " — " + fmt(sim.best.score)],
      ["Worst week", "Week " + sim.worst.week + " — " + fmt(sim.worst.score)],
      ["Results flipped", sim.flipped.length + " of " + sim.weeks.length]
    ].map(function (s) {
      return '<div class="cd"><div class="cd-lbl">' + s[0]
        + '</div><div class="cd-val">' + s[1] + "</div></div>";
    }).join("");

    el("rd-weeks").innerHTML = sim.weeks.map(function (x) {
      var flip = x.res !== x.realRes;
      return "<tr" + (flip ? ' class="rd-flip"' : "") + ">"
        + "<td>" + x.week + "</td>"
        + "<td><b>" + fmt(x.score) + "</b></td>"
        + "<td>" + x.opp + "</td>"
        + "<td>" + fmt(x.oppPts) + "</td>"
        + '<td class="' + (x.res === "W" ? "gold" : "") + '">' + x.res + "</td>"
        + "<td>" + fmt(x.realScore) + "</td>"
        + "<td>" + x.realRes + "</td>"
        + "<td>" + (flip ? x.realRes + " → " + x.res : "") + "</td></tr>";
    }).join("");

    el("rd-final").innerHTML = state.roster.map(function (p) {
      return "<li><b>" + p.n + "</b> <span>" + p.pos + " · " + p.pro
        + " · bye " + (p.bye === null ? "—" : p.bye) + "</span></li>";
    }).join("");

    var notes = [];
    if (sim.unfilled.length) {
      notes.push("This roster has no " + sim.unfilled.join(" and ")
        + ", so that starting slot scored 0 every week.");
    }
    if (state.roster.length < state.picks.length) {
      notes.push((state.picks.length - state.roster.length) + " pick(s) went "
        + "unfilled: at the very last pick numbers the only player still "
        + "available was one this redraft had already taken.");
    }
    if (sim.zeroNullStarters) {
      notes.push(sim.zeroNullStarters + " non-K/D-ST starter-week(s) had no "
        + "NFL game at all (a bye, or a player who was not on an NFL roster) "
        + "and scored 0.0.");
    }
    if (sim.avgNullStarters) {
      notes.push(sim.avgNullStarters + " K/D-ST starter-week(s) had no NFL "
        + "game at all — scored that player's own season average instead "
        + "of 0.0, since there's no realistic bench depth to plan a K/D-ST "
        + "bye around in this format (only 12 of each were ever drafted).");
    }
    el("rd-notes").innerHTML = notes.length
      ? "<ul>" + notes.map(function (n) { return "<li>" + n + "</li>"; }).join("")
        + "</ul>"
      : "";
  }

  /* ------------------------------------------------------------------- wiring */

  el("rd-slot").innerHTML = R.slots.map(function (s) {
    return '<option value="' + s.slot + '">Slot ' + s.slot + " — "
      + s.owner + " (" + s.team + "), real " + s.realW + "-" + s.realL
      + "</option>";
  }).join("");

  el("rd-start").addEventListener("click", function () {
    startSlot(parseInt(el("rd-slot").value, 10));
  });
  el("rd-pool").addEventListener("click", function (e) {
    var b = e.target.closest ? e.target.closest(".rd-take") : null;
    if (b) take(parseInt(b.getAttribute("data-id"), 10));
  });
  el("rd-search").addEventListener("input", renderStep);
  el("rd-auto").addEventListener("click", autoRest);
  el("rd-restart").addEventListener("click", function () {
    el("rd-result").hidden = true;
    el("rd-setup").hidden = false;
  });
  el("rd-generated").textContent = R.generated.replace("T", " ") + " UTC";
  el("rd-weekcount").textContent = R.weeks.length;
})();
