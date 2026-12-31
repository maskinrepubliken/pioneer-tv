// Pioneer TV home page: the box's services as big tiles, the live TV
// channels as small ones in a column beside them, its status and a few
// buttons at the left (launcher/shared/tiles.js). A tile opens its service
// or channel, Inställningar the settings page; Sök is a panel the overlay
// draws over this page (the daemon passes the ask on). The screensaver is not this page: the
// overlay draws it over everything when no pad is connected (idle.py).
(function (M) {
  const b = M.bridge;
  const S = M.services;
  M.launcherUrl = location.href;

  const panel = (name) => () => b.relay('menu', { panel: name });
  let opening = null;              // the tile on its way to its page
  function open(it) {
    if (opening) return;
    opening = M.tiles.punch(it.el, () => { opening = null; });
    // A channel: the overlay covers the screen until it plays, in full.
    if (it.channel) b.relay('cover', { text: it.label });
    // A service goes back to where one was on it (a film's page on
    // Cineasterna), a channel to its channel.
    b.navigate(S.resolve(it.url), { resume: !it.channel });
  }

  // What is on the channels (the daemon reads SVT's schedule), by the
  // channel its tile opens: /kanaler/svt1 -> svt1. Asked again each minute.
  const slug = (url) => ((url || '').match(/\/kanaler\/([a-z0-9-]+)/) || [])[1];
  let onAir = {};
  function showOnAir() {
    for (const it of live) { const s = slug(it.url); if (s) M.tiles.onAir(it, onAir[s]); }
  }
  const online = () => !b.state.status || b.state.status.online !== false;
  async function askOnAir() {
    if (!online() || !live.some((it) => slug(it.url))) return;
    // The box's page is the extension's (the background asks the daemon);
    // in the simulator the daemon serves the page itself.
    const ext = globalThis.chrome && chrome.runtime && chrome.runtime.id;
    try { onAir = (await (ext ? b.api('GET', '/api/channels') : fetch('/api/channels').then((r) => r.json()))) || {}; } catch { return; }
    showOnAir();
  }
  setInterval(askOnAir, 60000);
  // Back on a page kept in the back/forward cache: no tile is opening.
  window.addEventListener('pageshow', (e) => { if (e.persisted && opening) { opening(); opening = null; } });

  let sheet = null;
  let live = [];
  let drawnFor = '';
  function draw() {
    const { first, second, channels } = S.rows();
    const key = JSON.stringify([first, second, channels]);
    if (sheet && key === drawnFor) return;
    drawnFor = key;
    const focused = document.activeElement && document.activeElement.dataset.key;
    const service = (s) => ({ key: `tile:${s.id}`, label: s.name, art: S.art(s), color: s.color, url: s.url });
    // The services, all the same size, in two rows (services.js places
    // them); the channels small, in their column.
    const rows = [first.map(service), second.map(service)];
    live = channels.map((s) => ({ key: `channel:${s.id}`, label: s.name, url: s.url, channel: true }));
    // The column at the left, top to bottom.
    const side = [
      { key: 'search', label: 'Sök', icon: 'search', round: true, run: panel('search') },
      // What Home on the pad opens, with its button's mark.
      { key: 'menu', label: 'Snabbmenyn', icon: 'padHome', round: true, run: () => b.relay('menu') },
      // Wi-Fi: Meny's list of the networks, which listens anew and joins a
      // saved one in range at once (overlay/main-menu.js).
      { key: 'wifi', label: 'Wi-Fi', icon: 'wifi', round: true, run: panel('wifi') },
      { key: 'settings', label: 'Inställningar', icon: 'gear', round: true, run: () => b.settings() },
      { key: 'tv-off', label: 'Stäng av TV:n', icon: 'power', round: true, run: () => b.cec('tv_off') },
    ];
    const next = M.tiles.sheet({ side, channels: live, rows, legend: [[['arrows'], 'navigera'], [['A'], 'välj'], [['Y'], 'tangentbord']] });
    for (const it of [...rows.flat(), ...live]) it.el.addEventListener('click', () => open(it));
    for (const it of side) it.el.addEventListener('click', it.run);
    if (sheet) sheet.replaceWith(next); else document.body.appendChild(next);
    sheet = next;
    M.tiles.fitNames(sheet);
    M.art.fit(sheet);
    showOnAir();
    if (document.fonts) document.fonts.ready.then(() => M.tiles.fitNames(sheet));
    const again = (focused && sheet.querySelector(`[data-key="${CSS.escape(focused)}"]`)) || sheet.querySelector('.tiles-tile');
    requestAnimationFrame(() => M.nav.focus(again, { scroll: false }));
  }

  // The services come with the daemon's config; the status pills and the
  // network follow it. With no network the tiles say so, and the channels
  // show nothing of what is on (asked again when it is back).
  let wasOnline = true;
  b.on('state', () => {
    draw();
    const pills = sheet.querySelector('.tiles-pills');
    if (pills) pills.replaceWith(M.tiles.pills());
    const net = sheet.querySelector('.tiles-net');
    if (net) net.replaceWith(M.tiles.net());
    const now = online();
    sheet.classList.toggle('offline', !now);
    if (!now) onAir = {};
    if (now && !wasOnline) askOnAir();
    wasOnline = now;
  });
  window.addEventListener('resize', () => sheet && M.tiles.fitNames(sheet));

  draw();
  askOnAir();
})(window.PioneerTV);
