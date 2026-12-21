/* Splits long pages so nothing scrolls forever. Without JavaScript everything just shows.

   Tabs: every element with data-tab="Name" belongs to that tab. <nav data-tabs> lists them, in
   the order of data-order="A|B" if given. The address keeps the tab (#tab-name), and a link to
   anything inside a tab (#its-id) opens it.
   Tables: <table data-paged> shows 20 rows at a time, with a filter box. */
(function () {
  const slug = s => 'tab-' + s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
  const make = (tag, props, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };

  function tabs(nav) {
    const parts = [...document.querySelectorAll('[data-tab]')].filter(e => (e.dataset.tabset || '') === (nav.dataset.tabs || ''));
    const found = [...new Set(parts.map(p => p.dataset.tab))];
    const names = (nav.dataset.order || '').split('|').filter(n => found.includes(n));
    found.forEach(n => { if (!names.includes(n)) names.push(n); });
    if (names.length < 2) return;
    const buttons = names.map(n => make('button', { type: 'button', textContent: n, onclick: () => { show(n); history.replaceState(null, '', '#' + slug(n)); } }));
    const pick = make('select', { ariaLabel: nav.getAttribute('aria-label') || 'Section', onchange: e => buttons[names.indexOf(e.target.value)].click() },
      ...names.map(n => make('option', { value: n, textContent: n })));
    nav.replaceChildren(...buttons, pick);
    nav.classList.add('on');
    let now = '';
    function show(name, stay) {
      now = name;
      parts.forEach(p => { p.classList.toggle('tab-off', p.dataset.tab !== name); });
      buttons.forEach((b, i) => { b.setAttribute('aria-current', names[i] === name ? 'true' : 'false'); });
      pick.value = name;
      if (!stay && nav.getBoundingClientRect().top < 0) nav.scrollIntoView({ block: 'start' });
    }
    function fromHash() {
      const id = decodeURIComponent(location.hash.slice(1));
      if (!id) return false;
      const byName = names.find(n => slug(n) === id);
      if (byName) { show(byName); return true; }
      const el = document.getElementById(id), part = el && parts.find(p => p.contains(el));
      if (!part) return false;
      show(part.dataset.tab, true);
      if (el.tagName === 'DETAILS') el.open = true;
      requestAnimationFrame(() => el.scrollIntoView({ block: 'start' }));
      return true;
    }
    if (!fromHash()) show(names[0], true);
    addEventListener('hashchange', fromHash);
    // A field the browser won't accept may be on another tab: go there, so its message can show.
    let told = false;
    document.addEventListener('invalid', e => {
      const part = !told && parts.find(p => p.contains(e.target));
      if (part) { told = true; show(part.dataset.tab, true); setTimeout(() => { told = false; }, 0); }
    }, true);
    // Come back to the same tab after saving.
    document.addEventListener('submit', e => {
      const f = e.target;
      if (f.method === 'post' && parts.some(p => p.contains(f) || f.contains(p))) f.action = f.action.split('#')[0] + '#' + slug(now);
    });
    nav.showAll = all => { if (all) parts.forEach(p => p.classList.remove('tab-off')); else show(now, true); nav.classList.toggle('all', all); };
  }

  function paged(table) {
    const size = +table.dataset.paged || 20;
    const rows = [...table.querySelectorAll('tr')].filter(r => !r.querySelector('th'));
    if (rows.length <= size) return;
    let page = 0, hits = rows;
    const text = r => (r.textContent + ' ' + [...r.querySelectorAll('input:not([type=hidden])')].map(i => i.value).join(' ')).toLowerCase();
    const count = make('span', { className: 'muted small' }), back = make('button', { type: 'button', className: 'btn secondary small', textContent: 'Previous', onclick: () => go(page - 1) });
    const next = make('button', { type: 'button', className: 'btn secondary small', textContent: 'Next', onclick: () => go(page + 1) });
    const find = make('input', { type: 'search', placeholder: 'Filter ' + rows.length + ' rows', ariaLabel: 'Filter', oninput: () => {
      const words = find.value.toLowerCase().split(/\s+/).filter(Boolean);
      hits = rows.filter(r => { const t = text(r); return words.every(w => t.includes(w)); }); go(0);
    } });
    find.onkeydown = e => { if (e.key === 'Enter') e.preventDefault(); };
    function go(n) {
      const last = Math.max(0, Math.ceil(hits.length / size) - 1);
      page = Math.min(Math.max(0, n), last);
      const on = new Set(hits.slice(page * size, (page + 1) * size));
      rows.forEach(r => { r.hidden = !on.has(r); });
      count.textContent = hits.length ? `${page * size + 1}–${Math.min(hits.length, (page + 1) * size)} of ${hits.length}` : 'No matches';
      back.disabled = page === 0; next.disabled = page === last;
    }
    const box = table.closest('.tbl-wrap') || table;
    box.before(make('div', { className: 'pager top' }, find));
    box.after(make('div', { className: 'pager' }, count, back, next));
    go(0);
  }

  document.querySelectorAll('nav[data-tabs]').forEach(tabs);
  document.querySelectorAll('table[data-paged]').forEach(paged);
  window.pagedTable = paged;      // for tables built later
})();
