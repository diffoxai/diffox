var root = document.querySelector('[data-route="operasyon-musteriler"]');
if (!root) return;
var $ = function (s) { return root.querySelector(s); };
var $$ = function (s) { return Array.prototype.slice.call(root.querySelectorAll(s)); };

/* 46 customers: 38 that ran a review in the last 30 days, the 4 approved this week that have not run one yet (fjord,
   sable, pine, quill: İşlem geçmişi's four approvals, each on its $5,00 welcome credit) and 4 waiting for approval
   (sample-data.md). The four waiting come first, then by charged. The 32 smaller customers spread sample-data's "others: 332 reviews · $401,10 /
   $60,78" over seeded weights (so Kârlılık's "Diğer 32 müşteri" row adds up to them). Balance and runway use the last
   14 days' pace. Only northstar has a detail page in the prototype, so only northstar links to one. */
var ACCTS = [
  { n: 'fernway', k: 'Organizasyon', wait: true },
  { n: 'halcyon', k: 'Kişisel hesap', wait: true },
  { n: 'mosaic', k: 'Organizasyon', wait: true },
  { n: 'tidepool', k: 'Organizasyon', wait: true },
  { n: 'northstar', k: 'Organizasyon', r: 412, ch: 478.40, co: 59.80, bal: 386.20, run: 25 },
  { n: 'orbit', k: 'Organizasyon', r: 233, ch: 262.90, co: 32.90, bal: 244.10, run: 28 },
  { n: 'kestrel', k: 'Organizasyon', r: 151, ch: 171.40, co: 21.40, bal: 402.00, run: 69 },
  { n: 'lumen', k: 'Organizasyon', r: 96, ch: 104.30, co: 13.00, bal: 17.90, run: 5 },
  { n: 'acme', k: 'Organizasyon', r: 42, ch: 48.30, co: 6.04, bal: 61.70, run: 38 },
  { n: 'beta', k: 'Organizasyon', r: 18, ch: 19.80, co: 2.48, bal: 2.40, run: 3 },
  { n: 'fjord', k: 'Organizasyon', r: 0, ch: 0, co: 0, bal: 5 },
  { n: 'sable', k: 'Organizasyon', r: 0, ch: 0, co: 0, bal: 5 },
  { n: 'pine', k: 'Kişisel hesap', r: 0, ch: 0, co: 0, bal: 5 },
  { n: 'quill', k: 'Organizasyon', r: 0, ch: 0, co: 0, bal: 5 }
];
(function () {
  var NAMES = ['alder', 'aster', 'basalt', 'birch', 'cinder', 'cobalt', 'delta', 'dune', 'ember', 'elm', 'flint', 'garnet', 'grove', 'harbor',
    'heron', 'iris', 'juniper', 'kite', 'larch', 'maple', 'nimbus', 'opal', 'rowan', 'saffron', 'tern', 'umber', 'vale', 'willow', 'yarrow',
    'zephyr', 'cedar', 'marlow'];
  var W = NAMES.map(function (_, i) { return 32 - i; }), sum = W.reduce(function (a, b) { return a + b; }, 0);
  function spread(total, dec) {
    var f = Math.pow(10, dec), acc = 0;
    return W.map(function (w, i) { var v = i === W.length - 1 ? Math.round((total - acc) * f) / f : Math.round(total * w / sum * f) / f; acc += v; return v; });
  }
  var R = spread(332, 0), CH = spread(401.10, 2), CO = spread(60.78, 2);
  NAMES.forEach(function (n, i) {
    var pace = CH[i] / 30, run = 9 + (i * 7) % 61;
    ACCTS.push({ n: n, k: i % 5 === 3 ? 'Kişisel hesap' : 'Organizasyon', r: R[i], ch: CH[i], co: CO[i], bal: Math.round(pace * run * 100) / 100, run: run });
  });
  var wait = ACCTS.filter(function (a) { return a.wait; }), rest = ACCTS.filter(function (a) { return !a.wait; });
  rest.sort(function (a, b) { return b.ch - a.ch; });
  ACCTS = wait.concat(rest);
})();
/* a table with a known total: the catalogue's numbered pager, 25 a page; a chip or the search resets it to page 1 and
   the range counts the filtered rows (COMPONENTS.md › Pagination) */
var PAGE = 25, page = 0, filter = 'all', query = '';
var LINKED = { northstar: '#operasyon-musteri' };

function nameCell(a) {
  var inner = a.n + '<span class="pr-no"> · ' + a.k + '</span>', href = LINKED[a.n];
  return '<div class="pr-cell">' + (href ? '<a class="pr-link" href="' + href + '">' + inner + '</a>' : '<span class="pr-link">' + inner + '</span>') +
    (a.wait ? ' <span class="pill">Onay bekliyor</span>' : '') + '</div>';
}
var DASH = '<span class="msr-none" aria-hidden="true">—</span>';
function rowHtml(a) {
  var href = LINKED[a.n], tr = '<tr' + (href ? ' data-href="' + href + '"' : '') + '>';
  if (a.wait) {
    /* the same columns as every other row: the figures it does not have yet are a right-aligned "—", and the approve
       action sits in the last cell; narrow rows read "henüz inceleme yok" on line 2 */
    return tr + '<td class="td-pr msr-wait-name">' + nameCell(a) + '</td>' +
      '<td class="td-sh num">' + DASH + '<span class="sh-words" aria-hidden="true">henüz inceleme yok</span><span class="sr">henüz inceleme yok</span></td>' +
      '<td class="num narrow-hide">' + DASH + '</td><td class="num narrow-hide">' + DASH + '</td><td class="num narrow-hide">' + DASH + '</td>' +
      '<td class="td-cost num"><button type="button" class="btn btn-secondary btn-sm" data-approve="' + a.n + '" aria-label="' + a.n + ' hesabını onayla">Onayla</button></td></tr>';
  }
  var mult = a.co ? DX.fmtRatio(a.ch / a.co, 1) : '—';
  var bal = a.run === undefined ? DX.fmtUsd(a.bal)
    : a.run < 7 ? DX.fmtUsd(a.bal) + ' <span class="pill pill-attn">~' + a.run + ' gün<span class="sr">: bakiye bir haftaya yetmiyor</span></span>'
    : DX.fmtUsd(a.bal) + '<span class="bal"> · ~' + a.run + ' gün</span>';
  /* narrow: line 1 is the name and the balance; line 2 "412 inceleme · tahsil $478,40" */
  return tr +
    '<td class="td-pr">' + nameCell(a) + '</td>' +
    '<td class="td-sh num"><span class="sh" aria-hidden="true">' + DX.fmtInt(a.r) + '</span><span class="sh-words" aria-hidden="true">' + DX.fmtInt(a.r) + ' inceleme · tahsil ' + DX.fmtUsd(a.ch) + '</span><span class="sr">' + DX.fmtInt(a.r) + ' inceleme</span></td>' +
    '<td class="num narrow-hide">' + DX.fmtUsd(a.ch) + '</td>' +
    '<td class="num narrow-hide">' + DX.fmtUsd(a.co) + '</td>' +
    '<td class="num narrow-hide">' + mult + '</td>' +
    '<td class="td-cost num ink">' + bal + '</td></tr>';
}
var TEST = {
  all: function () { return true; },
  onay: function (a) { return !!a.wait; },
  azalan: function (a) { return a.run !== undefined && a.run < 7; }
};
function counts() { return { all: ACCTS.length, onay: ACCTS.filter(TEST.onay).length, azalan: ACCTS.filter(TEST.azalan).length }; }
function render() {
  var c = counts();
  $$('#msrChips .fchip').forEach(function (b) {
    var f = b.getAttribute('data-f');
    b.querySelector('.n').textContent = c[f];
    if (f !== 'all') b.hidden = !c[f];
  });
  if (filter !== 'all' && !c[filter]) setFilter('all', true);
  var q = query.trim().toLocaleLowerCase('tr');
  var rows = ACCTS.filter(TEST[filter]).filter(function (a) { return !q || a.n.indexOf(q) >= 0; });
  var pages = Math.max(1, Math.ceil(rows.length / PAGE));
  page = Math.min(page, pages - 1);
  var vis = rows.slice(page * PAGE, page * PAGE + PAGE);
  var tb = $('#msrTable tbody');
  tb.innerHTML = vis.length ? vis.map(rowHtml).join('') :
    '<tr class="tbl-empty"><td colspan="6"><div class="empty"><svg class="i" aria-hidden="true"><use href="#i-search"/></svg><p>Bu aramaya uyan müşteri yok.</p><button type="button" class="btn btn-secondary" id="msrClear">Aramayı temizle</button></div></td></tr>';
  $('#msrCount').closest('.pager').hidden = !rows.length;
  $('#msrCount').textContent = rows.length ? DX.fmtInt(page * PAGE + 1) + '–' + DX.fmtInt(page * PAGE + vis.length) + ' / ' + DX.fmtInt(rows.length) : '';
  $('#msrPrev').disabled = page === 0;
  $('#msrNext').disabled = page >= pages - 1;
}
function setFilter(f, quiet) {
  filter = f; page = 0;
  $$('#msrChips .fchip').forEach(function (b) { b.setAttribute('aria-pressed', String(b.getAttribute('data-f') === f)); });
  if (!quiet) render();
}

$('#msrChips').addEventListener('click', function (e) {
  var b = e.target.closest('.fchip'); if (!b) return;
  setFilter(b.getAttribute('data-f'));
});
$('#msrSearch').addEventListener('input', function () { query = this.value; page = 0; render(); });
function turn(d, btn) {
  page += d; render();
  if (btn.disabled) (d > 0 ? $('#msrPrev') : $('#msrNext')).focus();
}
$('#msrPrev').addEventListener('click', function () { turn(-1, this); });
$('#msrNext').addEventListener('click', function () { turn(1, this); });

root.addEventListener('click', function (e) {
  if (e.target.closest('#msrClear')) { $('#msrSearch').value = ''; query = ''; render(); $('#msrSearch').focus(); return; }
  var ap = e.target.closest('[data-approve]');
  if (ap) {
    var n = ap.getAttribute('data-approve');
    ACCTS.forEach(function (a) { if (a.n === n) { delete a.wait; a.r = 0; a.ch = 0; a.co = 0; a.bal = 5; } });
    render();
    var waiting = ACCTS.filter(TEST.onay);
    DX.setCount('operasyon-musteriler', waiting.length);
    /* Genel bakış and İş kuyruğu name the waiting customers too */
    document.dispatchEvent(new CustomEvent('dx-mus-pending', { detail: waiting.map(function (a) { return a.n; }) }));
    DX.toast(n + ' onaylandı; $5,00 karşılama kredisi verildi');
    /* focus stays in the list (no keyboard pops up on a phone): the next waiting approval, else the status chips */
    var next = $('[data-approve]') || $('#msrChips .fchip[aria-pressed="true"]'); if (next) next.focus();
    return;
  }
});
DX.rowLinks($('#msrTable tbody'));

/* the overview's "Onay bekleyenler" / "Müşterilere git" and the queue's link arrive already filtered */
var pending = false;   // a link that arrives filtered; any other way in opens Tümü
document.addEventListener('dx-mus-filter', function (e) {
  if (TEST[e.detail]) { query = ''; $('#msrSearch').value = ''; setFilter(e.detail); pending = true; }
});
var lastRoute = null;
DX.onRoute(function (r) {
  if (r === 'operasyon-musteriler' && lastRoute !== r && !pending && filter !== 'all') setFilter('all');
  if (r === 'operasyon-musteriler') pending = false;
  lastRoute = r;
});

render();
