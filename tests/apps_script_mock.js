const fs = require('fs');
const log = [];
function rangeObj(r, c, nr, nc) {
  const R = new Proxy({}, { get: (_, name) => (...args) => {
    if (['setNumberFormats','setValues','setBackgrounds','setFontColors','setFontWeights','setFontStyles','setHorizontalAlignments','setFontSizes'].includes(name)) {
      const a = args[0];
      if (!Array.isArray(a) || a.length !== nr || a.some(row => row.length !== nc)) throw new Error(`${name}: bad shape ${a.length}x${a[0]&&a[0].length} vs ${nr}x${nc}`);
      if (name === 'setBackgrounds' || name === 'setFontColors') a.flat().forEach(x => { if (!/^#[0-9A-Fa-f]{6}$/.test(x)) throw new Error(name + ' bad colour ' + x); });
      if (name === 'setHorizontalAlignments') a.flat().forEach(x => { if (!['left','center','right'].includes(x)) throw new Error('bad align ' + x); });
    }
    if (name === 'createFilter') return { setColumnFilterCriteria: (c, v) => { if (!Array.isArray(v)) throw new Error('criteria'); log.push('filterHide'); } };
    if (name === 'setNotes' && (args[0].length !== nr)) throw new Error('notes shape');
    if (name === 'setBorder') { if (args.length !== 8) throw new Error('setBorder args'); if (r + nr - 1 > 1000) throw new Error('border out of range'); }
    log.push(name); return R; } });
  return R;
}
const sheet = new Proxy({}, { get: (_, name) => {
  if (name === 'getRange') return (r, c, nr = 1, nc = 1) => { if (r < 1 || c < 1 || nr < 1 || nc < 1) throw new Error(`bad range ${r},${c},${nr},${nc}`); return rangeObj(r, c, nr, nc); };
  if (name === 'getMaxRows') return () => 1000; if (name === 'getMaxColumns') return () => 26;
  if (name === 'getFilter') return () => null;
  if (name === 'getRowGroup') return () => ({ collapse: () => log.push('collapse') });
  return (...a) => { log.push(name); return sheet; };
}});
global.SpreadsheetApp = { newFilterCriteria: () => ({ setHiddenValues: v => ({ build: () => v }) }), BorderStyle: { SOLID: 'solid' }, WrapStrategy: { CLIP: 'clip' }, GroupControlTogglePosition: { BEFORE: 'b' },
  getActive: () => ({ getSheetByName: () => null, insertSheet: () => sheet }) };
global.PropertiesService = { getScriptProperties: () => ({ getProperty: k => k === 'GITHUB_TOKEN' ? 'tok' : null, setProperty: () => {}, deleteProperty: () => {} }) };
let fetched = null;
global.UrlFetchApp = { fetch: (url, opt) => { fetched = [url, opt]; return { getResponseCode: () => 200, getContentText: () => fs.readFileSync(process.argv[1], 'utf8') }; } };
eval(fs.readFileSync(process.argv[2], 'utf8'));
bijwerken();
console.log('ok', fetched[0], log.filter(x => x === 'setBorder').length, 'borders,', log.filter(x => x === 'collapse').length, 'collapsed,', log.filter(x=>x==='merge').length, 'merges');
