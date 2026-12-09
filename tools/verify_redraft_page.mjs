/* Drive redraftables.html in jsdom and check the page agrees with the Python.

   js/redraft.js reimplements the pool rule, the lineup rule and the season
   replay for the browser. Two implementations of the same arithmetic drift, so
   this loads the real page, clicks through a real redraft, and compares what it
   renders against tools/redraft.py's output for the identical roster.

   There is no browser on this host, so jsdom runs the page. Expects jsdom to be
   resolvable; the sibling chabels-dynasty checkout has it.

     node tools/verify_redraft_page.mjs
*/
import { readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, "..");
const require = createRequire(resolve("/home/red/repos/chabels-dynasty/x.js"));
const { JSDOM } = require("jsdom");

let fails = 0, checks = 0;
const ck = (label, got, want) => {
  checks++;
  const a = JSON.stringify(got), b = JSON.stringify(want);
  const ok = a === b;
  if (!ok) fails++;
  console.log(`  ${ok ? "ok  " : "FAIL"} ${label}: ${a}${ok ? "" : ` (expected ${b})`}`);
};

const html = readFileSync(resolve(ROOT, "redraftables.html"), "utf8");
const dom = new JSDOM(html, {
  runScripts: "outside-only",
  resources: undefined,
  url: "https://example.invalid/redraftables.html",
});
const { window } = dom;

// load the two scripts by hand: jsdom must not fetch anything here
for (const f of ["js/redraft-data.js", "js/redraft.js"]) {
  window.eval(readFileSync(resolve(ROOT, f), "utf8"));
}
const doc = window.document;
const SLOT = 2;

console.log("Page boots and renders the slot picker");
ck("slot picker has 12 options", doc.getElementById("rd-slot").options.length, 12);
ck("generated stamp rendered",
   doc.getElementById("rd-generated").textContent.length > 10, true);

console.log("\nWalking a full redraft in the DOM");
doc.getElementById("rd-slot").value = String(SLOT);
doc.getElementById("rd-start").click();
ck("draft panel is no longer hidden", doc.getElementById("rd-draft").hidden, false);
ck("first pick header", doc.getElementById("rd-pickhdr").textContent,
   "Round 1, overall 2");
ck("board at the first pick shows 191 available",
   doc.getElementById("rd-poolcount").textContent, "191 still on the board");

// take the top of the board at every pick, which is exactly `--strategy bpa`
const picked = [];
for (let i = 0; i < 40; i++) {
  if (!doc.getElementById("rd-draft").hidden === false) break;
  const btn = doc.querySelector("#rd-pool .rd-take");
  if (!btn) break;
  const row = btn.closest("tr");
  picked.push(row.children[1].textContent);
  btn.click();
  if (doc.getElementById("rd-result").hidden === false) break;
}
ck("result panel is no longer hidden (the redraft finished)",
   doc.getElementById("rd-result").hidden, false);
ck("16 picks were taken", picked.length, 16);

// now ask the Python engine for the same roster and compare every number
const py = JSON.parse(execFileSync("python3", [
  resolve(HERE, "redraft.py"), "--slot", String(SLOT), "--strategy", "bpa", "--json",
], { cwd: HERE, encoding: "utf8" }));

console.log("\nPage output vs tools/redraft.py for the same roster");
const headline = doc.getElementById("rd-headline").textContent;
ck("page roster matches the Python bpa roster exactly, in pick order",
   picked, py.roster.map((p) => p.name));
ck("page shows the same hindsight record", headline.includes(py.record), true);
ck("page shows the same real record", headline.includes(py.real_record), true);

// Bye weeks: the final roster list must show each player's real bye, matching
// the Python roster's own bye field (D/ST included — redraft_page.py derives
// theirs since ESPN never tags a D/ST player with one).
const finalText = doc.getElementById("rd-final").textContent;
for (const p of py.roster) {
  const want = p.bye === null ? "bye —" : `bye ${p.bye}`;
  ck(`final roster shows ${p.name}'s bye (${want})`, finalText.includes(want), true);
}

const rows = [...doc.querySelectorAll("#rd-weeks tr")];
ck("one row per completed week", rows.length, py.weeks.length);
const pageWeeks = rows.map((r) => ({
  week: Number(r.children[0].textContent),
  score: Number(r.children[1].textContent),
  opponent: r.children[2].textContent,
  opponent_score: Number(r.children[3].textContent),
  result: r.children[4].textContent,
  real_score: Number(r.children[5].textContent),
}));
ck("week numbers match", pageWeeks.map((x) => x.week), py.weeks.map((x) => x.week));
ck("hypothetical weekly scores match the Python exactly",
   pageWeeks.map((x) => x.score), py.weeks.map((x) => x.score));
ck("opponents match", pageWeeks.map((x) => x.opponent),
   py.weeks.map((x) => x.opponent));
ck("real opponent scores match (fixed timeline)",
   pageWeeks.map((x) => x.opponent_score), py.weeks.map((x) => x.opponent_score));
ck("win/loss per week matches", pageWeeks.map((x) => x.result),
   py.weeks.map((x) => x.result));
ck("real scores shown match", pageWeeks.map((x) => x.real_score),
   py.weeks.map((x) => x.real_score));

const stats = doc.getElementById("rd-stats").textContent;
ck("points-for shown matches the Python total", stats.includes(py.pf.toFixed(2)), true);
ck("best week shown matches",
   stats.includes(`Week ${py.best_week.week} — ${py.best_week.score.toFixed(2)}`), true);
ck("worst week shown matches",
   stats.includes(`Week ${py.worst_week.week} — ${py.worst_week.score.toFixed(2)}`), true);
ck("flipped count shown matches", stats.includes(`${py.flipped.length} of `), true);

const notes = doc.getElementById("rd-notes").textContent;
if (Object.keys(py.unfilled).length) {
  ck("page discloses the unfillable starter slot(s)",
     Object.keys(py.unfilled).every((p) => notes.includes(p)), true);
}
if (py.zero_null_starter_weeks) {
  ck("page discloses the zero-scoring non-K/D-ST no-game starter weeks",
     notes.includes(String(py.zero_null_starter_weeks)), true);
}
if (py.avg_null_starter_weeks) {
  ck("page discloses the K/D-ST no-game starter weeks scored via season average",
     notes.includes(String(py.avg_null_starter_weeks)), true);
}

console.log("\nAuto-pick path");
doc.getElementById("rd-restart").click();
doc.getElementById("rd-slot").value = String(SLOT);
doc.getElementById("rd-start").click();
doc.getElementById("rd-auto").click();
ck("auto-pick reaches the result panel", doc.getElementById("rd-result").hidden, false);
const autoRows = [...doc.querySelectorAll("#rd-weeks tr")];
ck("auto-pick produced a full season", autoRows.length, py.weeks.length);
const pyAuto = JSON.parse(execFileSync("python3", [
  resolve(HERE, "redraft.py"), "--slot", String(SLOT), "--strategy", "sane", "--json",
], { cwd: HERE, encoding: "utf8" }));
ck("auto-pick matches the Python 'sane' strategy week for week",
   autoRows.map((r) => Number(r.children[1].textContent)),
   pyAuto.weeks.map((x) => x.score));

console.log("\n" + "=".repeat(60));
if (fails) {
  console.log(`${fails} FAILED of ${checks} checks`);
  process.exit(1);
}
console.log(`all ${checks} checks passed`);
