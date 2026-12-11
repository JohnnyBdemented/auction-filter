// Check that apps_script/weekly_job.gs filters exactly like the Python program.
//
//   node tools/apps_script_check.js DUMP.json
//
// DUMP.json comes from tools/dump_for_js_check.py (the same folder data, plus Python's result).
// The .gs file is loaded with stand-ins for the Google services, which the rules never touch.
// Exits 1 on the first difference, so it can't pass by accident.
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const dump = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const code = fs.readFileSync(path.join(__dirname, '..', 'apps_script', 'weekly_job.gs'), 'utf8');
const ctx = { ScriptApp: { WeekDay: { MONDAY: 'MONDAY' } } };
vm.createContext(ctx);
vm.runInContext(code + '\n;this.__api = { filterTab, outputValues, trimTable, summary, ' +
  'parseDate, monthsBefore, toNumber, nameDateKey, TABS };', ctx);
const api = ctx.__api;

// The script's own rules (TABS) must equal config.toml's, tab for tab, or the comparison below
// would test rules that aren't the ones running live.
function canon(x) {
  if (Array.isArray(x)) return x.map(canon);
  if (x && typeof x === 'object') {
    const o = {};
    Object.keys(x).sort().forEach(function (k) { if (x[k] !== null && x[k] !== undefined) o[k] = canon(x[k]); });
    return o;
  }
  return x;
}
const scriptTabs = JSON.stringify(canon(JSON.parse(JSON.stringify(api.TABS))));
const configTabs = JSON.stringify(canon(dump.tabs));
if (scriptTabs !== configTabs) {
  console.error('The rules in weekly_job.gs (TABS) differ from config.toml:\n  script: ' + scriptTabs +
                '\n  config: ' + configTabs);
  process.exit(1);
}
console.log('script rules match config.toml for: ' + dump.tabs.map(function (t) { return t.name; }).join(', '));

function same(a, b) {
  if (typeof a === 'number' && typeof b === 'number') return a === b || Math.abs(a - b) < 1e-9;
  return a === b;
}

// A few fixed cases, so the date and number rules are pinned even without live data.
const unit = [
  [api.parseDate('5-Nov-26'), '2026-11-05'], [api.parseDate('5-nov-2026'), '2026-11-05'],
  [api.parseDate('11/5/2026'), '2026-11-05'], [api.parseDate('11/5/26'), '2026-11-05'],
  [api.parseDate('2026-11-05 13:45:00'), '2026-11-05'], [api.parseDate('30-Feb-26'), null],
  [api.parseDate(''), null], [api.parseDate('TBD'), null], [api.parseDate('1-Sept-26'), null],
  [api.monthsBefore('2026-10-31', 8), '2026-02-28'], [api.monthsBefore('2026-12-10', 8), '2026-04-10'],
  [api.monthsBefore('2026-03-15', 15), '2024-12-15'],
  [api.toNumber('$1,234.56'), 1234.56], [api.toNumber('(500)'), -500], [api.toNumber('$44-ISH'), null],
  [api.toNumber(''), null], [api.toNumber('NO EST'), null],
  [api.nameDateKey('Auction List - 2026-12-15'), '2026-12-15'], [api.nameDateKey('Copy of X'), '0000-00-00'],
];
unit.forEach(function (u, i) {
  if (u[0] !== u[1]) { console.error('unit case ' + i + ': got ' + u[0] + ', expected ' + u[1]); process.exit(1); }
});
console.log('unit cases: ' + unit.length + ' OK');

let failed = false;
dump.tabs.forEach(function (tab) {
  const tables = dump.sources[tab.name].map(function (s) { return api.trimTable(s.rows); });
  const res = api.filterTab(tables, tab, dump.today);
  const got = api.outputValues(res);
  const want = dump.expected[tab.name].values;
  console.log(api.summary(res, tab));
  ['QUALIFIED', 'FAILED', 'NEEDS DATA'].forEach(function (k) {
    if (res.counts[k] !== dump.expected[tab.name].counts[k]) {
      console.error(tab.name + ' count ' + k + ': JS ' + res.counts[k] + ' vs Python ' + dump.expected[tab.name].counts[k]);
      failed = true;
    }
  });
  if (got.length !== want.length) {
    console.error(tab.name + ': JS has ' + got.length + ' rows, Python ' + want.length);
    failed = true;
    return;
  }
  let cells = 0;
  for (let r = 0; r < want.length; r++) {
    if (got[r].length !== want[r].length) {
      console.error(tab.name + ' row ' + r + ': width ' + got[r].length + ' vs ' + want[r].length);
      failed = true;
      return;
    }
    for (let c = 0; c < want[r].length; c++) {
      cells++;
      if (!same(got[r][c], want[r][c])) {
        console.error(tab.name + ' row ' + r + ' col ' + want[0][c] + ': JS ' + JSON.stringify(got[r][c]) +
                      ' vs Python ' + JSON.stringify(want[r][c]));
        failed = true;
        return;
      }
    }
  }
  console.log(tab.name + ': ' + (want.length - 1) + ' rows, ' + cells + ' cells identical to Python');
});
process.exit(failed ? 1 : 0);
