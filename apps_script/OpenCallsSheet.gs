/**
 * Open Calls: keeps this Google Sheet up to date.
 *
 * Paste this whole file in the sheet: Extensies > Apps Script, replace what is
 * there, save, then choose the function "instellen" and press Uitvoeren.
 * It asks once for a GitHub token that may only READ your data repository
 * (fine-grained token, repository opencalls-data, permission Contents: Read-only).
 *
 * From then on it looks every hour whether there is a new sheet.json in the
 * data repository (the program writes it after every run and every change in
 * the admin) and repaints the tabs. It only reads; decisions stay in the admin.
 *
 * On "Voor mij" every call has its own fixed row. New calls get a new row; your
 * Stand and Notitie are never touched. A call that is gone disappears, unless
 * you wrote something with it: then the row stays, marked "Voorbij".
 */

var DEFAULT_REPO = 'boazhoek/opencalls-data';

function onOpen() {
  SpreadsheetApp.getUi().createMenu('Open Calls')
    .addItem('Mijn gegevens tonen of verbergen', 'mijnGegevens')
    .addItem('Nu bijwerken', 'bijwerken')
    .addItem('Instellen (token)', 'instellen')
    .addToUi();
}

// "Voor mij": header in row 3, calls from row 4
var VM = { tab: 'Voor mij', data: 'Voor mij data', eerste: 4, kan: 2, deadline: 3, stand: 12, notitie: 13, link: 11,
           volgorde: 14, sleutel: 15, breed: 15 };

function mijnGegevens() {
  var ss = SpreadsheetApp.getActive(), sh = ss.getSheetByName('Mijn gegevens');
  if (sh.isSheetHidden()) { sh.showSheet(); ss.setActiveSheet(sh); } else sh.hideSheet();
}

function sleutels(plan) {
  var t = plan.tabs.filter(function (x) { return x.name === VM.data; })[0];
  return t ? t.values.slice(1).map(function (r) { return String(r[9]); }).filter(String) : [];
}

// before the data is replaced: rows of calls that are gone
function ruimOp(ss, nieuw) {
  var sh = ss.getSheetByName(VM.tab), data = ss.getSheetByName(VM.data);
  if (!sh || !data || !nieuw.length) return;
  var links = {};
  data.getDataRange().getValues().forEach(function (r) { links[r[9]] = r[10]; });
  for (var r = sh.getLastRow(); r >= VM.eerste; r--) {
    var rij = sh.getRange(r, 2, 1, VM.breed), v = rij.getValues()[0];
    var k = String(v[VM.sleutel - 2]);
    if (!k || nieuw.indexOf(k) >= 0) continue;
    if (v[VM.stand - 2] === '' && v[VM.notitie - 2] === '') {
      if (sh.getLastRow() > VM.eerste) sh.deleteRow(r);
      continue;
    }
    v[VM.kan - 2] = 'Voorbij'; v[VM.volgorde - 2] = 4; v[VM.sleutel - 2] = ''; v[VM.breed - 1] = '';
    v[VM.link - 2] = links[k] || '';
    rij.setValues([v]);
  }
}

// after the data is replaced: a row for every new call, then green first
function vulAan(ss, nieuw) {
  var sh = ss.getSheetByName(VM.tab);
  if (!sh || !nieuw.length) return;
  var kolom = function () {
    return sh.getRange(VM.eerste, VM.sleutel, sh.getLastRow() - VM.eerste + 1, 1).getValues().map(function (r) { return String(r[0]); });
  };
  var er = kolom(), extra = nieuw.filter(function (k) { return er.indexOf(k) < 0; });
  if (extra.length && er.some(String)) {
    var laatste = sh.getLastRow();
    sh.insertRowsBefore(laatste, extra.length);          // inside the table, so the filter and the lines grow along
    var bron = VM.eerste + kolom().findIndex(String);
    extra.forEach(function (k, i) {
      var r = laatste + i;
      sh.getRange(bron, 2, 1, VM.breed).copyTo(sh.getRange(r, 2, 1, VM.breed));
      sh.getRange(r, VM.stand, 1, 2).setValues([['', '']]);
      sh.getRange(r, VM.sleutel).setValue(k);
    });
  }
  SpreadsheetApp.flush();
  sh.getRange(VM.eerste, 2, sh.getLastRow() - VM.eerste + 1, VM.breed)
    .sort([{ column: VM.volgorde, ascending: true }, { column: VM.deadline, ascending: true }]);
}

function instellen() {
  var ui = SpreadsheetApp.getUi();
  var props = PropertiesService.getScriptProperties();
  var a = ui.prompt('Open Calls instellen',
    'Plak een GitHub-token dat je data-repository alleen mag LEZEN\n' +
    '(fine-grained, repository opencalls-data, Contents: Read-only).', ui.ButtonSet.OK_CANCEL);
  if (a.getSelectedButton() !== ui.Button.OK) return;
  var token = a.getResponseText().replace(/[\s\u200b\ufeff]/g, '');
  if (!token) return;
  props.setProperty('GITHUB_TOKEN', token);
  if (!props.getProperty('DATA_REPO')) props.setProperty('DATA_REPO', DEFAULT_REPO);
  props.deleteProperty('LAST');
  // one trigger, every hour
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'bijwerken') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('bijwerken').timeBased().everyHours(1).create();
  bijwerken();
  ui.alert('Klaar: de sheet werkt zichzelf elk uur bij.');
}

function bijwerken() {
  var props = PropertiesService.getScriptProperties();
  var token = props.getProperty('GITHUB_TOKEN');
  if (!token) throw new Error('Nog geen token: kies Open Calls > Instellen.');
  var repo = props.getProperty('DATA_REPO') || DEFAULT_REPO;
  var res = UrlFetchApp.fetch('https://api.github.com/repos/' + repo + '/contents/sheet.json', {
    headers: { Authorization: 'Bearer ' + token, Accept: 'application/vnd.github.raw' },
    muteHttpExceptions: true
  });
  var code = res.getResponseCode();
  if (code === 404) throw new Error('sheet.json staat nog niet in ' + repo + ' (komt na de eerstvolgende run), of het token mag die repository niet lezen.');
  if (code === 401 || code === 403) throw new Error('GitHub weigert het token (' + code + '). Maak een nieuw token en kies Open Calls > Instellen.');
  if (code !== 200) throw new Error('GitHub antwoordde ' + code + ': ' + res.getContentText().slice(0, 200));
  var plan = JSON.parse(res.getContentText());
  if (props.getProperty('LAST') === plan.stamp) return;            // nothing changed since last time
  var ss = SpreadsheetApp.getActive();
  var nieuw = sleutels(plan);
  ruimOp(ss, nieuw);
  plan.tabs.forEach(function (tab, i) { paint(ss, tab, i); });
  vulAan(ss, nieuw);
  props.setProperty('LAST', plan.stamp);
}

function paint(ss, t, index) {
  var sh = ss.getSheetByName(t.name);
  if (!sh) sh = ss.insertSheet(t.name, index);
  var R = t.values.length, C = t.widths.length;
  // start clean: groups, merges, values and formats
  try { sh.getRange(1, 1, sh.getMaxRows(), 1).shiftRowGroupDepth(-8); } catch (e) {}
  if (sh.getFilter()) sh.getFilter().remove();
  sh.getRange(1, 1, sh.getMaxRows(), sh.getMaxColumns()).breakApart();
  sh.clear();
  if (sh.getMaxRows() < R + 5) sh.insertRowsAfter(sh.getMaxRows(), R + 5 - sh.getMaxRows());
  if (sh.getMaxColumns() < C) sh.insertColumnsAfter(sh.getMaxColumns(), C - sh.getMaxColumns());
  sh.setFrozenRows(0);
  var rng = sh.getRange(1, 1, R, C);
  // text stays text (dates as written, no guessing), numbers stay numbers, links stay formulas
  rng.setNumberFormats(t.values.map(function (row, r) {
    return row.map(function (v, c) {
      if (t.fmt && t.fmt[r][c]) return t.fmt[r][c];
      return typeof v === 'number' ? '0' : (typeof v === 'string' && v.charAt(0) === '=') ? 'General' : '@';
    });
  }));
  rng.setValues(t.values);
  rng.setBackgrounds(t.bg);
  rng.setFontColors(t.fg);
  rng.setFontWeights(t.bold.map(function (row) { return row.map(function (b) { return b ? 'bold' : 'normal'; }); }));
  if (t.notes) rng.setNotes(t.notes);
  rng.setFontStyles(t.italic.map(function (row) { return row.map(function (b) { return b ? 'italic' : 'normal'; }); }));
  rng.setHorizontalAlignments(t.align);
  rng.setFontSizes(t.size);
  rng.setFontFamily('Arial');
  rng.setVerticalAlignment('middle');
  rng.setWrapStrategy(SpreadsheetApp.WrapStrategy.CLIP);
  t.widths.forEach(function (w, i) { sh.setColumnWidth(i + 1, w); });
  sh.setRowHeightsForced(1, R, 21);
  Object.keys(t.heights).forEach(function (k) { sh.setRowHeightsForced(Number(k) + 1, 1, t.heights[k]); });
  t.merges.forEach(function (m) { sh.getRange(m[0] + 1, m[1] + 1, m[2], m[3]).merge(); });
  var solid = SpreadsheetApp.BorderStyle.SOLID;
  t.borders.forEach(function (b) {
    sh.getRange(b.r + 1, b.c + 1, b.nr, b.nc)
      .setBorder(b.top, b.left, b.bottom, b.right, b.vertical, b.horizontal, b.color, solid);
  });
  sh.setRowGroupControlPosition(SpreadsheetApp.GroupControlTogglePosition.BEFORE);
  t.groups.forEach(function (g) {
    sh.getRange(g.r + 1, 1, g.n, 1).shiftRowGroupDepth(1);
    if (g.collapsed) sh.getRowGroup(g.r + 1, 1).collapse();
  });
  if (sh.getFilter()) sh.getFilter().remove();
  if (t.filter) {
    var f = sh.getRange(t.filter.r + 1, t.filter.c + 1, t.filter.nr, t.filter.nc).createFilter();
    Object.keys(t.filter.hide || {}).forEach(function (col) {
      f.setColumnFilterCriteria(Number(col) + 1,
        SpreadsheetApp.newFilterCriteria().setHiddenValues(t.filter.hide[col]).build());
    });
  }
  sh.setHiddenGridlines(true);
  if (t.freeze) sh.setFrozenRows(t.freeze);
}
