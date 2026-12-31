"""Tests for the integrated PGA DFS Lineup Builder (assets/lineup-builder-*)."""
import json
import pathlib
import re
import subprocess

REPO = pathlib.Path(__file__).resolve().parents[1]
CORE_JS = REPO / "assets" / "lineup-builder-core.js"
UI_JS = REPO / "assets" / "lineup-builder.js"
CSS_FILE = REPO / "assets" / "lineup-builder.css"
INDEX_HTML = REPO / "index.html"


def _run_node(script: str) -> dict:
    proc = subprocess.run(
        ["node", "-e", script],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(REPO),
    )
    return json.loads(proc.stdout.strip())


def test_js_syntax_and_assets_exist():
    for path in (CORE_JS, UI_JS, CSS_FILE):
        assert path.exists(), f"Missing {path}"
    for js in (CORE_JS, UI_JS):
        proc = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True)
        assert proc.returncode == 0, f"node --check failed for {js.name}: {proc.stderr}"


def test_index_lazy_loader_and_mount():
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert 'id="pga-lb-root"' in html
    assert "assets/lineup-builder-core.js" in html
    assert "assets/lineup-builder.js" in html
    assert "assets/lineup-builder.css" in html
    assert "window.pgaLbAdd" in html
    assert "window.pgaLbBoost" in html


def test_strict_white_label():
    forbidden = [r"data\s*golf", r"datagolf", r"open-?meteo", r"\bespn\b", r"wikipedia"]
    for path in (CORE_JS, UI_JS, CSS_FILE):
        text = path.read_text(encoding="utf-8")
        cleaned = re.sub(r"dg_[a-z_]+\.csv|dg_id", "", text)
        for pat in forbidden:
            assert not re.search(pat, cleaned, flags=re.IGNORECASE), f"Forbidden term {pat} in {path.name}"


def test_variance_multipliers_and_ceiling_floor():
    out = _run_node("""
const C = require('./assets/lineup-builder-core.js');
const pFresh = C.computeVarianceProfile({ projectedFP: 80, stdDev: 20, layoffWeeks: 2, streakStarts: 1 }, 20);
const pLayoff = C.computeVarianceProfile({ projectedFP: 80, stdDev: 20, layoffWeeks: 12, streakStarts: 1 }, 20);
const pStreak = C.computeVarianceProfile({ projectedFP: 80, stdDev: 20, layoffWeeks: 1, streakStarts: 5 }, 20);
console.log(JSON.stringify({
  l1: C.layoffMultiplier(2), l5: C.layoffMultiplier(5), l8: C.layoffMultiplier(8), l12: C.layoffMultiplier(12),
  s1: C.streakMultiplier(1), s3: C.streakMultiplier(3), s5: C.streakMultiplier(5),
  pFresh, pLayoff, pStreak
}));
""")
    assert out["l1"] == 1.00 and out["l5"] == 1.04 and out["l8"] == 1.08 and out["l12"] == 1.11
    assert out["s1"] == 1.00 and out["s3"] == 0.97 and out["s5"] == 0.96
    assert out["pLayoff"]["projCeiling"] > out["pFresh"]["projCeiling"]
    assert out["pLayoff"]["projFloor"] < out["pFresh"]["projFloor"]
    assert out["pStreak"]["effectiveSd"] < out["pFresh"]["effectiveSd"]


def test_optimizer_constraints_and_150_lineup_perf():
    out = _run_node("""
const C = require('./assets/lineup-builder-core.js');
const pool = Array.from({ length: 80 }, (_, i) => {
  const sal = Math.max(6000, Math.round((11800 - i * 70) / 100) * 100);
  const fp = Math.round((95 - i * 0.45 + (i % 5) * 1.4) * 10) / 10;
  const own = Math.round(Math.max(1.5, 32 - i * 0.38 + (i % 7) * 1.4) * 10) / 10;
  const lev = Math.round(((i % 3 === 0 ? 7.0 : -2.0) + (i % 4)) * 10) / 10;
  const p = {
    key: 'p' + i, baseName: 'Golfer ' + (i + 1), displayName: 'Golfer ' + (i + 1) + ' ($' + sal + ')',
    salary: sal, projectedFP: fp, ownership: own, leverage: lev,
    madeCut: 0.72, wave: i % 2 === 0 ? 'AM' : 'PM', teetime: i % 2 === 0 ? '8:15 AM' : '1:15 PM',
    draftableId: String(45162800 + i), stdDev: 18 + (i % 6), layoffWeeks: i % 4 === 0 ? 9 : 2, streakStarts: i % 5 === 0 ? 4 : 1,
    minExposure: 0, maxExposure: 100, locked: false, excluded: false, boosted: false
  };
  return Object.assign(p, C.computeVarianceProfile(p, 20));
});
const t0 = Date.now();
const res = C.generateLineups(pool, {
  numLineups: 150, minSalary: 46000, maxSalary: 50000, maxTotalOwnership: 180,
  globalMaxExposure: 50, minUnique: 2, minLeveragePlayers: 2, optMode: 'ceiling', seed: 123
});
const ms = Date.now() - t0;
let badRoster = 0, badSal = 0, badOwn = 0, badLev = 0, badUniq = 0, badExp = 0;
const counts = {};
for (let i = 0; i < res.lineups.length; i++) {
  const lu = res.lineups[i];
  if (lu.golfers.length !== 6) badRoster++;
  if (lu.totalSalary > 50000 || lu.totalSalary < 40000) badSal++;
  if (lu.totalOwnership > 180) badOwn++;
  if (lu.golfers.filter(g => g.leverage >= 3.0).length < 2) badLev++;
  lu.golfers.forEach(g => { counts[g.displayName] = (counts[g.displayName] || 0) + 1; });
  const setA = new Set(lu.golfers.map(g => g.key));
  for (let j = i + 1; j < res.lineups.length; j++) {
    const ov = res.lineups[j].golfers.filter(g => setA.has(g.key)).length;
    if (ov > 4) badUniq++;
  }
}
Object.values(counts).forEach(c => { if (c > 75) badExp++; });
const nl = String.fromCharCode(10);
const dkCsv = C.buildDkUploadCsv(res.lineups.slice(0, 3));
const lsCsv = C.buildLateSwapCsv(res.lineups.slice(0, 2));
const exp = C.computeExposureSummary(res.lineups, pool);
console.log(JSON.stringify({
  count: res.lineups.length, ms, badRoster, badSal, badOwn, badLev, badUniq, badExp,
  dkHeader: dkCsv.split(nl)[0], dkRow1: dkCsv.split(nl)[1],
  lsHeader: lsCsv.split(nl)[0], expRows: exp.rows.length
}));
""")
    assert out["count"] == 150
    assert out["ms"] < 2500
    assert out["badRoster"] == 0 and out["badSal"] == 0 and out["badOwn"] == 0
    assert out["badLev"] == 0 and out["badUniq"] == 0 and out["badExp"] == 0
    assert out["dkHeader"] == "G,G,G,G,G,G"
    assert "(451628" in out["dkRow1"]
    assert "Entry ID" in out["lsHeader"]
    assert out["expRows"] > 10


def test_wave_stacking_groups_gpp_tiers_and_variations():
    out = _run_node("""
const C = require('./assets/lineup-builder-core.js');
const pool = Array.from({ length: 48 }, (_, i) => {
  const sal = Math.max(5800, Math.round((11500 - i * 115) / 100) * 100);
  const p = {
    key: 'p' + i, baseName: 'Player ' + (i + 1), displayName: 'Player ' + (i + 1) + ' ($' + sal + ')',
    salary: sal, projectedFP: Math.round((92 - i * 0.7) * 10) / 10, ownership: Math.max(2, 28 - i * 0.4),
    leverage: i % 2 === 0 ? 5.0 : -3.0, madeCut: 0.7, wave: i % 2 === 0 ? 'AM' : 'PM',
    teetime: i % 2 === 0 ? '7:50 AM' : '1:05 PM', draftableId: String(45000000 + i),
    minExposure: 0, maxExposure: 100, locked: false, excluded: false, boosted: false
  };
  return Object.assign(p, C.computeVarianceProfile(p, 19.5));
});
const waveRes = C.generateLineups(pool, { numLineups: 10, waveRule: 'same_wave', seed: 7 });
const allSameWave = waveRes.lineups.every(lu => lu.amCount === 6 || lu.pmCount === 6);
const condGrp = { conditionPlayer: pool[0].displayName, type: 'min', numPlayers: 1, players: pool.slice(9, 15).map(p => p.displayName), percentage: 100 };
const poolLocked = pool.map((p, idx) => idx === 0 ? { ...p, locked: true } : p);
const grpRes = C.generateLineups(poolLocked, { numLineups: 8, groups: [condGrp], seed: 9 });
const condSet = new Set(condGrp.players);
const grpOk = grpRes.lineups.length === 8 && grpRes.lineups.every(lu => lu.golfers.some(g => g.displayName === pool[0].displayName) && lu.golfers.some(g => condSet.has(g.displayName)));
const gppRes = C.generateGPPTieredLineups(pool, { numLineups: 10, leaveMoney: 500, seed: 11 });
const gppSalOk = gppRes.lineups.length === 10 && gppRes.lineups.every(lu => lu.totalSalary <= 49500);
const base = gppRes.lineups[0].golfers;
const pivotMap = { [base[0].displayName]: [pool[2].displayName, pool[3].displayName] };
const varRes = C.generateVariations(base, pool, { numVariations: 12, numSwaps: 1, salaryTolerance: 2000, pivotMap, pivotOnly: false, seed: 13 });
const varOk = varRes.variations.length > 0 && varRes.variations.every(v => v.totalSalary <= 50000 && v.golfers.length === 6);
console.log(JSON.stringify({ waveCount: waveRes.lineups.length, allSameWave, grpOk, gppSalOk, varCount: varRes.variations.length, varOk }));
""")
    assert out["waveCount"] == 10 and out["allSameWave"] is True
    assert out["grpOk"] is True
    assert out["gppSalOk"] is True
    assert out["varCount"] >= 5 and out["varOk"] is True


def test_custom_model_import_matching():
    out = _run_node("""
const C = require('./assets/lineup-builder-core.js');
const slate = [
  { baseName: 'Ludvig \u00c5berg', displayName: 'Ludvig \u00c5berg ($9800)' },
  { baseName: 'Scottie Scheffler', displayName: 'Scottie Scheffler ($14200)' },
  { baseName: 'J.J. Spaun', displayName: 'J.J. Spaun ($8500)' },
];
const idx = C.buildSlateNameIndex(slate);
const m1 = C.matchImportNameToSlate('Aberg, Ludvig', idx);
const m2 = C.matchImportNameToSlate('Scheffler, Scottie (45162893)', idx);
const m3 = C.matchImportNameToSlate('JJ Spaun', idx);
const nl = String.fromCharCode(10);
const stripped = C.stripCmMetaLines(['# 925 Custom Model export', '# comment', 'Player Name,Proj FP', 'Scottie Scheffler,108.5'].join(nl));
const ext = C.extractProjectionFromRow({ 'Proj FTPS': '$104.2' }, 100);
console.log(JSON.stringify({ m1: m1 && m1.baseName, m2: m2 && m2.baseName, m3: m3 && m3.baseName, strippedFirst: stripped.split(nl)[0], extFp: ext && ext.fp }));
""")
    assert out["m1"] == "Ludvig Åberg"
    assert out["m2"] == "Scottie Scheffler"
    assert out["m3"] == "J.J. Spaun"
    assert out["strippedFirst"] == "Player Name,Proj FP"
    assert out["extFp"] == 104.2


def test_real_hub_slate_20_lineup_gpp_build():
    out = _run_node("""
const fs = require('fs');
const C = require('./assets/lineup-builder-core.js');
const nl = String.fromCharCode(10);
const raw = fs.readFileSync('data/dg_dfs_projections.csv', 'utf8').split(String.fromCharCode(13)).join('').trim().split(nl);
const hdr = raw[0].split(',');
function splitLine(line) {
  const out = []; let cur = ''; let q = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (ch === '"') q = !q;
    else if (ch === ',' && !q) { out.push(cur); cur = ''; }
    else cur += ch;
  }
  out.push(cur); return out;
}
const players = raw.slice(1).map(l => {
  const vals = splitLine(l); const r = {}; hdr.forEach((h, i) => { r[h] = vals[i] || ''; });
  const baseName = C.displayName(r.player_name); const sal = Number(r.salary);
  const sid = (r.site_name_id || '').match(/\\((\\d+)\\)$/);
  const p = {
    key: C.cmNameKey(baseName), baseName, displayName: baseName + ' ($' + sal + ')',
    salary: sal, projectedFP: Number(r.proj_points_total), ownership: Number(r.proj_ownership),
    stdDev: Number(r.std_dev), madeCut: 0.78, wave: C.inferWave(r.early_late_wave, r.r1_teetime),
    teetime: r.r1_teetime, draftableId: sid ? sid[1] : '', siteNameId: r.site_name_id,
    leverage: 0, minExposure: 0, maxExposure: 100, locked: false, excluded: false, boosted: false
  };
  return Object.assign(p, C.computeVarianceProfile(p, 19.8));
});
const res = C.generateLineups(players, {
  numLineups: 20, maxSalary: 50000, minSalary: 45000, globalMaxExposure: 65, minUnique: 1, optMode: 'ceiling', seed: 2026
});
const exp = C.computeExposureSummary(res.lineups, players);
console.log(JSON.stringify({
  poolSize: players.length, built: res.lineups.length,
  allValid: res.lineups.every(lu => lu.golfers.length === 6 && lu.totalSalary <= 50000),
  topLineup: res.lineups[0] ? { golfers: res.lineups[0].golfers.map(g => g.baseName), salary: res.lineups[0].totalSalary, points: res.lineups[0].totalPoints, ceiling: res.lineups[0].totalCeiling, own: res.lineups[0].totalOwnership, waves: res.lineups[0].waveSplit } : null,
  topExposures: exp.rows.slice(0, 6).map(r => ({ name: r.baseName, exp: r.exposurePct, field: r.fieldOwnership, delta: r.leverageDelta }))
}));
""")
    assert out["poolSize"] >= 18
    assert out["built"] == 20
    assert out["allValid"] is True
    assert out["topLineup"]["salary"] <= 50000
