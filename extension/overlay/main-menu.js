// Pioneer TV's menus in the overlay (overlay/hud.js draws them, the paper
// card at the right): the quick menu Home opens over any window, and the
// panel the home page (launcher/index.html) asks for: Sök (the on-screen
// keyboard here, then where to search). The home
// page itself, the tiles, is a page of its own; so is the settings page,
// which no menu here opens (the home page does).
window.PioneerTV = window.PioneerTV || {};
(function (M) {
  const b = M.bridge;
  const S = M.services;

  // Sök: the on-screen keyboard here in the overlay, on a field of its own;
  // OK lists the services that can search for it.
  const form = document.createElement('form');
  form.className = 'pioneertv-search-field';
  const field = document.createElement('input');
  field.type = 'search';
  field.placeholder = 'Sök film, serie eller spel…';
  field.autocomplete = 'off';
  form.appendChild(field);
  document.addEventListener('DOMContentLoaded', () => document.body.appendChild(form));
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const q = field.value.trim();
    if (!q) return;
    const menu = M.hud.menu;
    if (!menu.isOpen()) menu.open(targets(q));
    else {
      if (menu.stack[menu.stack.length - 1].search) menu.stack.pop();
      menu.push(targets(q));
    }
  });
  // The keyboard opens over the menu, which has the pad back when it closes.
  function search() {
    field.value = '';
    M.keyboard.open(field);
  }
  function targets(query) {
    const note = document.createElement('div');
    note.className = 'pioneertv-menu-note';
    note.append('efter ');
    const em = document.createElement('em');
    em.textContent = `”${query}”`;
    note.append(em, ' på');
    const items = S.list().filter((s) => s.search_url).map((s, i) => ({
      label: s.name, icon: 'search', primary: i === 0, opens: true,
      run: () => b.navigate(S.resolve(s.search_url.replace('{query}', encodeURIComponent(query)))),
    }));
    items.push({ label: 'Ändra sökningen', icon: 'keyboard', keep: true, run: () => { field.value = query; M.keyboard.open(field); } });
    return { title: 'Sök', note, items, search: true };
  }

  // Wi-Fi, in the menu and from the home page: listening anew, it joins the
  // preferred saved network in range by itself if none is joined (the
  // daemon's /api/wifi/auto), then lists the networks, the one in use
  // first. A known or open one joins at A; a locked one the box does not know asks
  // for its password on the on-screen keyboard (a field of its own, out of
  // sight, as Sök's), then is saved and joined (the settings' /api/wifi).
  const pwForm = document.createElement('form');
  pwForm.className = 'pioneertv-search-field';
  const pw = document.createElement('input');
  pw.type = 'password';
  pw.autocomplete = 'off';
  pwForm.appendChild(pw);
  document.addEventListener('DOMContentLoaded', () => document.body.appendChild(pwForm));
  let joining = null;                     // the network the password is for
  pwForm.addEventListener('submit', (e) => {
    e.preventDefault();
    const ssid = joining;
    joining = null;
    if (ssid && pw.value) join(ssid, '/api/wifi/add', { ssid, password: pw.value, connect: true });
  });
  async function api(path, body) {
    const r = await fetch(path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {});
    return r.json().catch(() => ({}));
  }
  async function join(ssid, path, body) {
    M.hud.toast(`Ansluter till ${ssid}…`, 'wifi', 4000);
    try {
      const r = await api(path, body);
      M.hud.toast(r.ok === false ? `Kunde inte ansluta till ${ssid}` : r.joined === false ? `Sparade ${ssid}, ansluter när det syns` : `Ansluten till ${ssid}`, 'wifi', 3000);
    } catch { M.hud.toast(`Kunde inte ansluta till ${ssid}`, 'wifi', 3000); }
    refresh();
  }
  function note(text) {
    const n = document.createElement('div');
    n.className = 'pioneertv-menu-note';
    n.textContent = text;
    return n;
  }
  let shown = null;                       // the Wi-Fi menu, while it is open
  function wifi() {
    shown = { title: 'Wi-Fi', note: note('Söker nätverk…'), items: [{ label: 'Sök igen', icon: 'reload', keep: true, run: refresh }] };
    refresh();
    return shown;
  }
  async function refresh() {
    const spec = shown;
    if (!spec) return;
    spec.note = note('Söker nätverk…');
    let nets = [];
    try {
      const r = await api('/api/wifi/auto', {});
      nets = r.networks;
      if (r.joined) M.hud.toast(`Ansluten till ${r.joined}`, 'wifi', 3000);
    } catch {}
    if (!Array.isArray(nets)) nets = [];
    spec.note = nets.length ? null : note('Inga nätverk hittades.');
    spec.items = [
      ...nets.map((n) => ({
        label: n.ssid, icon: n.active ? 'check' : 'wifi', keep: true,
        detail: n.active ? 'Ansluten' : `${n.signal} %${n.security && !n.known ? ' · lösenord' : ''}`,
        run: () => {
          if (n.active) return;
          if (n.security && !n.known) { joining = n.ssid; pw.value = ''; M.keyboard.open(pw); return; }
          join(n.ssid, '/api/wifi/connect', { ssid: n.ssid });
        },
      })),
      { label: 'Sök igen', icon: 'reload', keep: true, run: refresh },
    ];
    const menu = M.hud.menu;
    if (menu.isOpen() && menu.stack[menu.stack.length - 1] === spec) { spec.at = menu.index; menu.render(); }
  }
  M.bridge.on('menu:close', () => { shown = null; });

  // The quick menu: what Home opens over any window, the paper card at the
  // right. Most used first; the detail is the button that does the same
  // without the menu. The box's status at the foot. leave: from a game's or
  // a film's panel (Mer…), what goes to another page first ends what plays
  // there (leave(go) does both).
  function spec({ leave, inPanel = !!leave } = {}) {
    const tv = b.state.daemonConnected;
    const away = (go) => (leave ? () => leave(go) : go);
    return {
      title: 'Meny',
      status: true,
      items: [
        // From a panel (Mer…) the panel has its own way out: Sluta titta, Sluta spela.
        ...(inPanel ? [] : [{ label: 'Tillbaka', icon: 'back', detail: 'håll B', run: () => b.back() }]),
        { label: 'Hem', icon: 'home', run: away(() => b.home()) },
        M.hud.volumeItem({ disabled: !tv }),
        { label: 'Tangentbord', icon: 'keyboard', detail: 'Y', run: () => b.keyboard() },
        { label: 'Ladda om sidan', icon: 'reload', run: away(() => b.reload()) },
        { label: 'Wi-Fi', icon: 'wifi', sub: wifi },
        { label: 'Stäng av TV:n', icon: 'power', run: () => b.cec('tv_off'), disabled: !tv },
      ],
    };
  }

  // A panel alone, as the home page asks for it (its Sök).
  function panel(name) {
    if (name === 'search') search();
    if (name === 'wifi') M.hud.menu.open(wifi());
  }

  M.mainMenu = { spec, search, panel };
})(window.PioneerTV);
