/* Additional connections of a service (Settings and setup).
   mountInstances(node, {state, kind, changed}): state is wizard.state().instances,
   kind limits it to server | requests | app, changed(wizardState) runs after a save. */
/* What turning a service on lets MediaMailer do. */
function unlockList(items) {
  if (!items || !items.length) return null;
  const box = document.createElement('div'), title = document.createElement('p'), list = document.createElement('ul');
  box.className = 'unlocks'; title.textContent = 'Turning this on lets MediaMailer:';
  items.forEach(t => { const li = document.createElement('li'); li.textContent = t; list.append(li); });
  box.append(title, list); return box;
}
function mountInstances(root, opts) {
  const KINDS = { server: 'Media server', requests: 'Request app', app: 'Other app' };
  let S = opts.state, form = null;
  const uid = 'i' + Math.random().toString(36).slice(2, 7);
  function el(tag, props, ...kids) {
    const e = document.createElement(tag);
    Object.entries(props || {}).forEach(([k, v]) => {
      if (k === 'class') e.className = v; else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
      else if (k in e) e[k] = v; else e.setAttribute(k, v);
    });
    e.append(...kids.filter(k => k !== null && k !== undefined));
    return e;
  }
  async function post(action, body) {
    try {
      const r = await fetch('/api/instances/' + action, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      return await r.json();
    } catch (e) { return { ok: false, message: 'Request failed. Is MediaMailer still running?' }; }
  }
  const option = () => S.options[form.kind].find(o => o.id === form.option);
  const hist = () => form.kind === 'server' ? (S.history[form.option] || []) : [];
  const hook = i => location.origin + '/webhook/' + (i.option === 'ombi' ? 'ombi' : 'overseerr') + '/' + i.id;
  function done(d) {
    if (d.wizard) { S = d.wizard.instances; form = null; draw(); if (opts.changed) opts.changed(d.wizard); }
    if (window.toast) toast(d.ok !== false, d.message);
  }
  function select(label, value, items, change) {
    const id = uid + label.replace(/\W/g, '');
    return el('div', {}, el('label', { htmlFor: id }, label), el('select', { id, onchange: e => change(e.target.value) },
      ...items.map(([v, l]) => el('option', { value: v, selected: v === value }, l))));
  }
  function field(f) {
    const id = uid + f.path.replace('.', '-'), saved = (form.saved || []).includes(f.path);
    if (f.kind === 'checkbox') return el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: !!form.values[f.path],
      onchange: e => { form.values[f.path] = e.target.checked; } }), ' ' + f.label);
    return el('div', {}, el('label', { htmlFor: id }, f.label + (saved ? ' (saved)' : '')),
      el('input', { id, type: f.kind, value: form.values[f.path] ?? '', placeholder: saved ? 'leave blank to keep' : (f.placeholder || ''),
                    autocomplete: f.kind === 'password' ? 'new-password' : 'off', oninput: e => { form.values[f.path] = e.target.value; } }));
  }
  function start(item) {
    const kind = item ? item.kind : (opts.kind || 'server'), first = S.options[kind][0].id;
    form = item ? { ...item, values: { ...item.values } } : { kind, option: first, name: '', link: '', history: '', values: {} };
    if (kind === 'server' && !form.history) form.history = ((S.history[form.option] || [])[0] || {}).id;
    draw(); const s = root.querySelector('select, input'); if (s) s.focus();
  }
  function setOption(v) {
    form.option = v; form.saved = [];
    if (form.kind === 'server') form.history = ((S.history[v] || [])[0] || {}).id;
    draw();
  }
  function drawForm() {
    const o = option(), h = hist().find(x => x.id === form.history), res = el('div', { class: 'result', role: 'status' });
    const body = () => ({ id: form.id, kind: form.kind, option: form.option, name: form.name, link: form.link, history: form.history, values: form.values });
    const say = d => { res.className = 'result ' + (d.ok !== false ? 'ok' : 'err'); res.textContent = d.message || ''; };
    const run = (action, then) => async e => { const b = e.currentTarget; b.disabled = true; const d = await post(action, body()); b.disabled = false; then(d); };
    // The {hook} address is only known once it's saved, so leave that sentence out here.
    const help = [o, h].map(x => x && x.help && x.help.split(/(?<=\.) /).filter(t => !t.includes('{hook}')).join(' ')).filter(Boolean);
    return el('div', { class: 'inst-form' },
      el('div', { class: 'inst-grid' },
        opts.kind || form.id ? null : select('Type', form.kind, Object.entries(KINDS), v => { form.kind = v; setOption(S.options[v][0].id); }),
        form.id ? null : select('Service', form.option, S.options[form.kind].map(x => [x.id, x.label]), setOption),
        el('div', {}, el('label', { htmlFor: uid + 'name' }, 'Name (optional)'), el('input', { id: uid + 'name', type: 'text', value: form.name,
          placeholder: o.label + ' 2', oninput: e => { form.name = e.target.value; } })),
        form.kind === 'requests' && S.servers.length > 1 ? select('Adds titles to', form.link, S.servers.map(s => [s.id, s.label]), v => { form.link = v; }) : null),
      ...help.map(t => el('p', { class: 'muted small' }, t)),
      unlockList([...new Set([...(o.unlocks || []), ...((h || {}).unlocks || [])])]),
      el('div', { class: 'inst-grid' }, ...o.fields.map(field)),
      hist().length ? el('div', { class: 'inst-grid' }, select('Watch history', form.history, hist().map(x => [x.id, x.label]), v => { form.history = v; draw(); }),
        ...(h ? h.fields.map(field) : [])) : null,
      res, el('div', { class: 'inst-actions' },
        el('button', { type: 'button', class: 'btn small', onclick: run('save', d => d.ok === false ? say(d) : done(d)) }, form.id ? 'Save changes' : 'Add'),
        el('button', { type: 'button', class: 'btn secondary small', onclick: run('test', say) }, 'Test connection'),
        el('button', { type: 'button', class: 'btn secondary small', onclick: () => { form = null; draw(); } }, 'Cancel')));
  }
  function draw() {
    const items = S.items.filter(i => !opts.kind || i.kind === opts.kind);
    root.className = 'instances';
    root.onkeydown = e => { if (e.key === 'Enter' && e.target.tagName === 'INPUT') e.preventDefault(); };   // don't submit the settings form
    root.replaceChildren(...items.map(i => el('div', { class: 'inst' },
      el('div', { class: 'inst-text' }, el('b', {}, i.name), i.name === i.label ? null : el('span', { class: 'muted small' }, ' ' + i.label),
        i.kind === 'requests' ? el('div', { class: 'muted small' }, 'Webhook URL: ', el('code', {}, hook(i))) : null),
      el('button', { type: 'button', class: 'btn secondary small', 'aria-label': 'Edit ' + i.name, onclick: () => start(i) }, 'Edit'),
      el('button', { type: 'button', class: 'btn secondary small', 'aria-label': 'Remove ' + i.name, onclick: async e => {
        const b = e.currentTarget;    // second press confirms
        if (b.dataset.sure) return done(await post('delete', { id: i.id }));
        b.dataset.sure = 1; b.textContent = 'Remove it?'; setTimeout(() => { delete b.dataset.sure; b.textContent = 'Remove'; }, 4000);
      } }, 'Remove'))),
      form ? drawForm() : el('button', { type: 'button', class: 'btn secondary small', onclick: () => start() }, 'Add another'));
  }
  draw();
}
