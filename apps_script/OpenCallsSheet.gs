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
 */

var DEFAULT_REPO = 'boazhoek/opencalls-data';

function onOpen() {
  SpreadsheetApp.getUi().createMenu('Open Calls')
    .addItem('Nu bijwerken', 'bijwerken')
    .addItem('Instellen (token)', 'instellen')
    .addToUi();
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
  plan.tabs.forEach(function (tab, i) { paint(ss, tab, i); });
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
