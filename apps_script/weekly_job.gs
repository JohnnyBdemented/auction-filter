/**
 * Auction Filter: the whole weekly job, run inside John's Google account.
 *
 * Every Monday (weeklyJob):
 *   1. makeWeeklyCopy: copy the Rain City Capital auction list into Auction-Folder as
 *      "Auction List - YYYY-MM-DD".
 *   2. runFilter: read every spreadsheet in Auction-Folder, merge them (latest SALE DATE wins
 *      per property), drop old sales, fill missing ARV values, apply the equity rule, and
 *      replace the contents of the output sheet (the one Serendipity reads through the API).
 *
 * SAFETY: the Rain City original is only ever COPIED (makeCopy). It is never opened for editing.
 * The only spreadsheet this script writes to is OUTPUT_ID, and runFilter refuses to run if
 * that is also a source or a protected sheet.
 *
 * This is a standalone Apps Script project ("Auction Weekly Copy" at script.google.com),
 * NOT attached to any spreadsheet. Source of truth: apps_script/weekly_job.gs in the
 * auction-filter GitHub repo. The Python program in the repo applies the same rules and is
 * used to check this script (tests/apps_script_check.js).
 *
 * Setup (once): run installWeeklyTrigger. To run everything right now: run weeklyJob.
 */

// ===================== Settings =====================

// The live original (owned by Rain City Capital). Copied, never edited.
const SOURCE_ID = '1gYq48WHE2h-vrOl6iE4CgjD15kqdmtBXBuBMReNDpqM';

// Auction-Folder in John's Drive: the weekly copies (and any sheets added by hand).
const FOLDER_ID = '173Gmt5OdcQ6W7i9AFEbBhhXrASQzRMFQ';

// The results sheet: "Auction Filter - Investor List". Replaced in place each run,
// so its ID never changes. Keep it OUTSIDE Auction-Folder.
const OUTPUT_ID = '1e-IZOQ0akKa14N2Yl-d0o2cL9qh-jHk-sq3Tg8i3k3s';

// Spreadsheets this script must never write to.
const PROTECTED_IDS = [SOURCE_ID];

// When the weekly job runs (the script project's time zone).
const RUN_DAY = ScriptApp.WeekDay.MONDAY;
const RUN_HOUR = 6; // 6 AM

// The rules. Every tab listed in TABS below uses these same rules.
const RULES = {
  debtColumn: 'DEBT',
  arvColumn: 'ARV HIGH',
  minSpread: 60000,           // keep homes where ARV HIGH - DEBT is at least this much
  missingData: 'include',     // homes missing DEBT or ARV: 'include' (flagged NEEDS DATA) or 'exclude'
  maxSaleAgeMonths: 8,        // drop sales more than this many months ago (blank dates are kept)
  dedupe: { enabled: true, keyColumns: ['ADDRESS', 'ZIP'], dateColumn: 'SALE DATE' },
  arvFill: {
    enabled: true,
    lowColumn: 'ARV LOW',
    zillowColumn: 'ZILLOW',
    markup: 0.02,             // ARV HIGH = ARV LOW (or ZILLOW) + 2%
    sourceColumn: 'ARV SOURCE',
    labelExisting: 'WP',
    labelFromLow: 'WP',
    labelZillow: 'ZILLOW',
  },
};

// The tabs to process, read from every copy in Auction-Folder. Each becomes its own tab
// (same name) in the output sheet.
const TAB_NAMES = ['CANCELED', 'PENDING/UNKNOWN'];
const TABS = TAB_NAMES.map(function (name) { return Object.assign({ name: name }, RULES); });

// ===================== Jobs =====================

function weeklyJob() {
  makeWeeklyCopy();
  runFilter();
}

function makeWeeklyCopy() {
  const source = DriveApp.getFileById(SOURCE_ID);
  const folder = DriveApp.getFolderById(FOLDER_ID);
  const stamp = Utilities.formatDate(new Date(), Session.getScriptTimeZone(), 'yyyy-MM-dd');
  const name = 'Auction List - ' + stamp;

  // Don't make a second copy if one for today already exists.
  if (folder.getFilesByName(name).hasNext()) {
    Logger.log('A copy named "' + name + '" already exists. Skipping the copy.');
    return;
  }
  const copy = source.makeCopy(name, folder);
  Logger.log('Made copy "' + copy.getName() + '" ' + copy.getUrl());
}

function runFilter() {
  const started = Date.now();
  const files = folderSheetsOldestFirst_();
  checkOutputIsSafe_(files.map(function (f) { return f.getId(); }));
  Logger.log('Auction-Folder: ' + files.length + ' spreadsheet(s)');

  const today = parseDate(Utilities.formatDate(new Date(), Session.getScriptTimeZone(), 'yyyy-MM-dd'));
  const results = TABS.map(function (tab) {
    const tables = [];
    files.forEach(function (f) {
      const table = readTab_(f, tab.name);
      if (table) {
        Logger.log("  '" + f.getName() + "': " + (table.length - 1) + ' rows');
        tables.push(table);
      }
    });
    if (!tables.length) throw new Error("No data found for tab '" + tab.name + "' in Auction-Folder.");
    const res = filterTab(tables, tab, today);
    Logger.log(summary(res, tab));
    return res;
  });

  writeOutput_(results);
  Logger.log('Updated the output sheet https://docs.google.com/spreadsheets/d/' + OUTPUT_ID +
             ' in ' + Math.round((Date.now() - started) / 1000) + ' s');
}

function installWeeklyTrigger() {
  // Remove earlier triggers for this project's jobs so there is only ever one.
  ScriptApp.getProjectTriggers()
    .filter(function (t) {
      const fn = t.getHandlerFunction();
      return fn === 'weeklyJob' || fn === 'makeWeeklyCopy';
    })
    .forEach(function (t) { ScriptApp.deleteTrigger(t); });

  ScriptApp.newTrigger('weeklyJob')
    .timeBased()
    .onWeekDay(RUN_DAY)
    .atHour(RUN_HOUR)
    .create();
  Logger.log('Weekly job (copy + filter) scheduled.');
}

// ===================== Google helpers =====================

/** Google Sheets in Auction-Folder, oldest first: by the date in the name, then by creation time.
 *  Later files win when two rows for the same property have the same sale date. */
function folderSheetsOldestFirst_() {
  const it = DriveApp.getFolderById(FOLDER_ID).getFiles();
  const files = [];
  while (it.hasNext()) {
    const f = it.next();
    if (f.getMimeType() === MimeType.GOOGLE_SHEETS) {
      files.push(f);
    } else {
      Logger.log("  WARNING: skipped '" + f.getName() + "' (not a Google Sheet)");
    }
  }
  return files
    .map(function (f) { return { f: f, d: nameDateKey(f.getName()), c: f.getDateCreated().getTime() }; })
    .sort(function (a, b) { return a.d < b.d ? -1 : a.d > b.d ? 1 : a.c - b.c; })
    .map(function (x) { return x.f; });
}

/** One tab as rows of text exactly as displayed, or null (with a warning) if the file has no such tab. */
function readTab_(file, tabName) {
  const ss = SpreadsheetApp.openById(file.getId());
  const want = tabName.trim().toUpperCase();
  const sheet = ss.getSheets().filter(function (s) { return s.getName().trim().toUpperCase() === want; })[0];
  if (!sheet) {
    Logger.log("  WARNING: skipped '" + file.getName() + "': no tab named '" + tabName + "'");
    return null;
  }
  return trimTable(sheet.getDataRange().getDisplayValues());
}

function checkOutputIsSafe_(sourceIds) {
  if (sourceIds.indexOf(OUTPUT_ID) >= 0 || PROTECTED_IDS.indexOf(OUTPUT_ID) >= 0) {
    throw new Error('OUTPUT_ID is a source or protected spreadsheet. Refusing to write to it.');
  }
}

/** Replace each tab's contents in the output sheet without ever leaving it empty part-way. */
function writeOutput_(results) {
  const ss = SpreadsheetApp.openById(OUTPUT_ID);
  results.forEach(function (res) {
    const values = outputValues(res);
    const nRows = values.length;
    const nCols = res.header.length;
    let sh = ss.getSheetByName(res.name);
    if (!sh) sh = ss.insertSheet(res.name);

    // Grow to fit.
    if (sh.getMaxRows() < nRows) sh.insertRowsAfter(sh.getMaxRows(), nRows - sh.getMaxRows());
    if (sh.getMaxColumns() < nCols) sh.insertColumnsAfter(sh.getMaxColumns(), nCols - sh.getMaxColumns());

    // Formats first, so text such as ZIP codes and dates is stored exactly as in the original.
    const money = moneyColumns(res.header);
    for (let c = 0; c < nCols; c++) {
      sh.getRange(1, c + 1, nRows, 1).setNumberFormat(money[c] ? '"$"#,##0.00' : '@');
    }
    sh.getRange(1, 1, 1, nCols).setNumberFormat('@');
    sh.getRange(1, 1, nRows, nCols).setValues(values);

    // Trim last week's leftovers.
    if (sh.getMaxRows() > nRows) sh.deleteRows(nRows + 1, sh.getMaxRows() - nRows);
    if (sh.getMaxColumns() > nCols) sh.deleteColumns(nCols + 1, sh.getMaxColumns() - nCols);

    sh.getRange(1, 1, 1, nCols).setFontWeight('bold');
    sh.setFrozenRows(1);
  });

  // A new spreadsheet starts with an empty "Sheet1"; remove it once our tabs exist.
  const blank = ss.getSheetByName('Sheet1');
  const ours = results.map(function (r) { return r.name; });
  if (blank && ours.indexOf('Sheet1') < 0 && ss.getSheets().length > 1 && blank.getLastRow() === 0) {
    ss.deleteSheet(blank);
  }
  SpreadsheetApp.flush();
}

// ===================== Filtering rules (plain JavaScript, no Google services) =====================

const QUALIFIED = 'QUALIFIED';
const NEEDS_DATA = 'NEEDS DATA';
const FAILED = 'FAILED';
const MONEY_HINTS = ['DEBT', 'BID', 'PRICE', 'ZILLOW', 'ARV', 'SPREAD'];
const MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'];

/** Merge the tables (oldest first), dedupe, drop old sales, fill ARV and apply the equity rule. */
function filterTab(tables, tab, today) {
  const merged = combine(tables);
  let rows = merged.rows;
  const dd = tab.dedupe || {};
  const dateCol = dd.dateColumn || 'SALE DATE';
  const info = { duplicatesRemoved: 0, oldDropped: 0, undatedKept: 0, cutoff: null };
  if (dd.enabled !== false) {
    const d = dedupe(rows, dd.keyColumns || ['ADDRESS', 'ZIP'], dateCol);
    rows = d.rows;
    info.duplicatesRemoved = d.removed;
  }
  if (tab.maxSaleAgeMonths) {
    info.cutoff = monthsBefore(today, tab.maxSaleAgeMonths);
    const o = dropOld(rows, dateCol, info.cutoff);
    rows = o.rows;
    info.oldDropped = o.dropped;
    info.undatedKept = o.undated;
  }
  const table = [merged.header].concat(rows.map(function (r) {
    return merged.header.map(function (h) { return Object.prototype.hasOwnProperty.call(r, h) ? r[h] : ''; });
  }));
  const res = processTab(tab.name, table, tab);
  res.info = info;
  return res;
}

function processTab(name, table, tab) {
  const header = table[0].map(normHeader);
  findColumn(header, tab.debtColumn);
  const arvIdx = findColumn(header, tab.arvColumn);
  const debtCol = normHeader(tab.debtColumn);
  const arvCol = normHeader(tab.arvColumn);
  const missing = tab.missingData || 'include';
  if (missing !== 'include' && missing !== 'exclude') {
    throw new Error("missingData must be 'include' or 'exclude', got '" + missing + "'");
  }
  const fill = tab.arvFill && tab.arvFill.enabled !== false ? normFill(tab.arvColumn, tab.arvFill) : null;
  if (fill) { findColumn(header, fill.low); findColumn(header, fill.zillow); }

  const outHeader = header.slice();
  if (fill) outHeader.splice(arvIdx + 1, 0, fill.source);
  const res = { name: name, header: outHeader.concat(['SPREAD', 'SPREAD CHECK']), kept: [], counts: {}, arvSources: {} };
  res.counts[QUALIFIED] = 0; res.counts[NEEDS_DATA] = 0; res.counts[FAILED] = 0;
  const colPos = {};
  header.forEach(function (h, i) { if (h) colPos[h] = i; }); // a repeated name maps to its last column

  for (let r = 1; r < table.length; r++) {
    const raw = table[r];
    if (!raw.some(function (c) { return String(c).trim(); })) continue;
    const out = raw.slice();
    const row = {};
    header.forEach(function (h, i) { row[h] = i < raw.length ? raw[i] : ''; });
    let source = null;
    if (fill) {
      const ch = applyFill(fill, row);
      source = ch.source;
      ch.changes.forEach(function (c) {
        out[colPos[c[0]]] = c[1];
        row[c[0]] = String(c[1]);
      });
      const label = source || '(none)';
      res.arvSources[label] = (res.arvSources[label] || 0) + 1;
    }
    const ev = evaluate(row, debtCol, arvCol, tab.minSpread);
    res.counts[ev.status] += 1;
    if (fill) out.splice(arvIdx + 1, 0, source);
    out.push(ev.spread, ev.status);
    if (ev.status === QUALIFIED || (ev.status === NEEDS_DATA && missing === 'include')) {
      res.kept.push(out);
    }
  }
  return res;
}

function normFill(highColumn, cfg) {
  return {
    high: normHeader(highColumn),
    low: normHeader(cfg.lowColumn || 'ARV LOW'),
    zillow: normHeader(cfg.zillowColumn || 'ZILLOW'),
    markup: cfg.markup == null ? 0.02 : Number(cfg.markup),
    source: normHeader(cfg.sourceColumn || 'ARV SOURCE'),
    labelExisting: cfg.labelExisting == null ? 'WP' : cfg.labelExisting,
    labelFromLow: cfg.labelFromLow == null ? 'WP' : cfg.labelFromLow,
    labelZillow: cfg.labelZillow == null ? 'ZILLOW' : cfg.labelZillow,
  };
}

/** ARV HIGH present -> keep; else ARV LOW + markup; else ZILLOW as ARV LOW, + markup; else blank. */
function applyFill(fill, row) {
  const high = toNumber(row[fill.high]);
  const low = toNumber(row[fill.low]);
  const zillow = toNumber(row[fill.zillow]);
  if (high !== null) return { source: fill.labelExisting, changes: [] };
  if (low !== null) return { source: fill.labelFromLow, changes: [[fill.high, markUp(low, fill.markup)]] };
  if (zillow !== null) {
    return { source: fill.labelZillow, changes: [[fill.low, zillow], [fill.high, markUp(zillow, fill.markup)]] };
  }
  return { source: '', changes: [] };
}

function markUp(value, markup) {
  return Number((value * (1 + markup)).toFixed(2));
}

function evaluate(row, debtCol, arvCol, minSpread) {
  const debt = toNumber(row[debtCol]);
  const arv = toNumber(row[arvCol]);
  if (debt === null || arv === null) return { status: NEEDS_DATA, spread: null };
  const spread = arv - debt;
  return { status: spread >= minSpread ? QUALIFIED : FAILED, spread: spread };
}

/** '$1,234.56' -> 1234.56, '(500)' -> -500. Blank or not a number -> null. */
function toNumber(value) {
  let s = String(value == null ? '' : value).replace(/[$,\s]/g, '');
  if (s.length >= 2 && s.charAt(0) === '(' && s.charAt(s.length - 1) === ')') s = '-' + s.slice(1, -1);
  if (!/^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/.test(s)) return null;
  return parseFloat(s);
}

function normHeader(h) {
  return String(h == null ? '' : h).split(/\s+/).filter(Boolean).join(' ').toUpperCase();
}

function findColumn(header, name) {
  const want = normHeader(name);
  for (let i = 0; i < header.length; i++) if (normHeader(header[i]) === want) return i;
  throw new Error("Column '" + name + "' not found. Available: " + header.filter(Boolean).join(', '));
}

/** Merge tables that may have different or reordered columns. Unnamed columns are dropped. */
function combine(tables) {
  const header = [];
  const rows = [];
  tables.forEach(function (table) {
    if (!table || !table.length) return;
    const names = table[0].map(normHeader);
    names.forEach(function (n) { if (n && header.indexOf(n) < 0) header.push(n); });
    for (let r = 1; r < table.length; r++) {
      const raw = table[r];
      if (!raw.some(function (c) { return String(c).trim(); })) continue;
      const row = {};
      const n = Math.min(names.length, raw.length);
      for (let i = 0; i < n; i++) if (names[i]) row[names[i]] = raw[i];
      rows.push(row);
    }
  });
  return { header: header, rows: rows };
}

function keyPart(column, value) {
  const v = String(value == null ? '' : value).toUpperCase();
  if (column.indexOf('ZIP') >= 0) {
    const m = v.match(/\d{5}/);
    return m ? m[0] : '';
  }
  return v.replace(/[^\p{L}\p{N}_\s]/gu, ' ').split(/\s+/).filter(Boolean).join(' ');
}

/** Same property (ADDRESS + ZIP) -> keep the row with the latest SALE DATE; ties go to the later row. */
function dedupe(rows, keyColumns, dateColumn) {
  const keys = keyColumns.map(normHeader);
  const dateCol = normHeader(dateColumn);
  const winners = {};
  const order = [];
  rows.forEach(function (row) {
    const parts = keys.map(function (c) { return keyPart(c, row[c]); });
    let key;
    if (!parts[0]) {
      // No address: only an exact copy of the whole row counts as a duplicate.
      const pairs = Object.keys(row)
        .map(function (k) { return [k, String(row[k]).trim()]; })
        .filter(function (p) { return p[1]; })
        .sort(function (a, b) { return a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : 0; });
      key = 'X' + JSON.stringify(pairs);
    } else {
      key = 'K' + JSON.stringify(parts);
    }
    const current = winners[key];
    if (current === undefined) {
      winners[key] = row;
      order.push(key);
      return;
    }
    const newD = parseDate(row[dateCol]);
    const curD = parseDate(current[dateCol]);
    if (curD === null || (newD !== null && newD >= curD)) winners[key] = row;
  });
  return { rows: order.map(function (k) { return winners[k]; }), removed: rows.length - order.length };
}

/** Keep rows dated on/after cutoff, plus rows without a readable date. */
function dropOld(rows, dateColumn, cutoff) {
  const dateCol = normHeader(dateColumn);
  const kept = [];
  let dropped = 0, undated = 0;
  rows.forEach(function (row) {
    const d = parseDate(row[dateCol]);
    if (d === null) { undated++; kept.push(row); }
    else if (d < cutoff) dropped++;
    else kept.push(row);
  });
  return { rows: kept, dropped: dropped, undated: undated };
}

// Dates are handled as 'YYYY-MM-DD' strings, which compare correctly as text.

function ymd(y, m, d) {
  if (y < 1 || m < 1 || m > 12 || d < 1 || d > daysInMonth(y, m)) return null;
  return String(y).padStart(4, '0') + '-' + String(m).padStart(2, '0') + '-' + String(d).padStart(2, '0');
}

function daysInMonth(y, m) {
  const leap = (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
  return [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1];
}

function twoDigitYear(yy) {
  return yy <= 68 ? 2000 + yy : 1900 + yy;
}

/** Accepts 5-Nov-26, 5-Nov-2026, 11/5/2026, 11/5/26, 2026-11-05, 2026-11-05 13:45:00. Else null. */
function parseDate(value) {
  const v = String(value == null ? '' : value).split(/\s+/).filter(Boolean).join(' ');
  let m = v.match(/^(\d{1,2})-([A-Za-z]{3})-(\d{2}|\d{4})$/);
  if (m) {
    const mon = MONTHS.indexOf(m[2].toUpperCase()) + 1;
    if (!mon) return null;
    const y = m[3].length === 2 ? twoDigitYear(Number(m[3])) : Number(m[3]);
    return ymd(y, mon, Number(m[1]));
  }
  m = v.match(/^(\d{1,2})\/(\d{1,2})\/(\d{2}|\d{4})$/);
  if (m) {
    const y = m[3].length === 2 ? twoDigitYear(Number(m[3])) : Number(m[3]);
    return ymd(y, Number(m[1]), Number(m[2]));
  }
  m = v.match(/^(\d{4})-(\d{1,2})-(\d{1,2})( (\d{1,2}):(\d{1,2}):(\d{1,2}))?$/);
  if (m) {
    if (m[4] && (Number(m[5]) > 23 || Number(m[6]) > 59 || Number(m[7]) > 61)) return null;
    return ymd(Number(m[1]), Number(m[2]), Number(m[3]));
  }
  return null;
}

/** Same calendar day N months earlier, clamped to the month's end (Oct 31 - 8 months = Feb 28/29). */
function monthsBefore(day, months) {
  const p = day.split('-').map(Number);
  const total = p[0] * 12 + (p[1] - 1) - months;
  const y = Math.floor(total / 12);
  const m = total - y * 12 + 1;
  return ymd(y, m, Math.min(p[2], daysInMonth(y, m)));
}

/** Sort key for a file name: its YYYY-MM-DD date, or '0000-00-00' (oldest) if it has none. */
function nameDateKey(name) {
  const m = String(name).match(/(\d{4})-(\d{2})-(\d{2})/);
  const d = m ? ymd(Number(m[1]), Number(m[2]), Number(m[3])) : null;
  return d || '0000-00-00';
}

/** Drop trailing empty columns (sheets are often padded). */
function trimTable(rows) {
  let width = 0;
  rows.forEach(function (r) {
    for (let i = r.length - 1; i >= 0; i--) {
      if (String(r[i]).trim()) { width = Math.max(width, i + 1); break; }
    }
  });
  return rows.map(function (r) {
    const out = r.slice(0, width).map(function (c) { return c == null ? '' : String(c); });
    while (out.length < width) out.push('');
    return out;
  });
}

function moneyColumns(header) {
  return header.map(function (h) {
    const u = String(h).toUpperCase();
    return u.indexOf('SOURCE') < 0 && MONEY_HINTS.some(function (k) { return u.indexOf(k) >= 0; });
  });
}

/** Header + rows as cell values: dollar text becomes a number, blanks become ''. */
function outputValues(res) {
  const money = moneyColumns(res.header);
  const width = res.header.length;
  const rows = res.kept.map(function (row) {
    const out = [];
    for (let i = 0; i < width; i++) {
      let v = i < row.length ? row[i] : '';
      if (v === null || v === undefined) v = '';
      if (money[i] && typeof v === 'string') {
        const n = toNumber(v);
        if (n !== null) v = n;
      }
      out.push(v);
    }
    return out;
  });
  return [res.header.slice()].concat(rows);
}

function summary(res, tab) {
  const c = res.counts;
  const total = c[QUALIFIED] + c[FAILED] + c[NEEDS_DATA];
  const i = res.info || {};
  const src = Object.keys(res.arvSources)
    .sort(function (a, b) { return res.arvSources[b] - res.arvSources[a]; })
    .map(function (k) { return k + ' ' + res.arvSources[k]; }).join(', ');
  return "'" + res.name + "': " + i.duplicatesRemoved + ' duplicates removed, ' +
    i.oldDropped + ' sold before ' + i.cutoff + ' dropped' +
    (i.undatedKept ? ' (' + i.undatedKept + ' without a readable sale date kept)' : '') + '. ' +
    total + ' homes: ' + c[QUALIFIED] + ' qualified, ' + c[FAILED] + ' below $' + tab.minSpread +
    ' (dropped), ' + c[NEEDS_DATA] + ' missing data (' + (tab.missingData || 'include') + '). ' +
    'ARV source: ' + src + '. Output rows: ' + res.kept.length;
}
