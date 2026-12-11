/**
 * Auction Filter: weekly copy of the Rain City Capital auction list.
 *
 * Runs in John's own Google account as a standalone Apps Script project
 * (script.google.com). It is NOT attached to the Rain City spreadsheet.
 *
 * SAFETY: the original is only ever READ. This script calls makeCopy() on it
 * and nothing else. It never opens the spreadsheet for editing. All changes
 * happen to the copy, which lands in Auction-Folder, where the Python program
 * picks it up.
 *
 * Setup (once): run installWeeklyTrigger. To test right away, run makeWeeklyCopy.
 */

// The live original (owned by Rain City Capital). Read-only use.
const SOURCE_ID = '1gYq48WHE2h-vrOl6iE4CgjD15kqdmtBXBuBMReNDpqM';

// Auction-Folder in John's Drive (link-shared, read by the Python program).
const FOLDER_ID = '173Gmt5OdcQ6W7i9AFEbBhhXrASQzRMFQ';

// When the weekly copy runs (the script project's time zone).
const RUN_DAY = ScriptApp.WeekDay.MONDAY;
const RUN_HOUR = 6; // 6 AM

function makeWeeklyCopy() {
  const source = DriveApp.getFileById(SOURCE_ID);
  const folder = DriveApp.getFolderById(FOLDER_ID);
  const stamp = Utilities.formatDate(new Date(), Session.getScriptTimeZone(), 'yyyy-MM-dd');
  const name = 'Auction List - ' + stamp;

  // Don't make a second copy if one for today already exists.
  if (folder.getFilesByName(name).hasNext()) {
    Logger.log('A copy named "' + name + '" already exists. Skipping.');
    return;
  }

  const copy = source.makeCopy(name, folder);
  Logger.log('Made copy "' + copy.getName() + '" ' + copy.getUrl());
}

function installWeeklyTrigger() {
  // Remove any earlier trigger for this job so there is only ever one.
  ScriptApp.getProjectTriggers()
    .filter(function (t) { return t.getHandlerFunction() === 'makeWeeklyCopy'; })
    .forEach(function (t) { ScriptApp.deleteTrigger(t); });

  ScriptApp.newTrigger('makeWeeklyCopy')
    .timeBased()
    .onWeekDay(RUN_DAY)
    .atHour(RUN_HOUR)
    .create();
  Logger.log('Weekly copy scheduled.');
}
