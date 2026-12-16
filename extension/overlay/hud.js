// Pioneer TV HUD, the overlay's part: every toast and every menu, drawn
// over whatever window is below (Chromium, RetroArch, mpv). The pages send their toasts here (content/hud.js).
//
// The menu is one panel with a stack: the quick menu (overlay/main-menu.js),
// the panels the home page asks for (Live, Sök) and the pause panels of a
// game or a film. B goes one step back, the last step closes it.
window.PioneerTV = window.PioneerTV || {};
(function (M) {
  const hud = M.hud;

  // ------------------------------------------------------------ toast
  hud.toastEl = null;
  hud.toastTimer = null;
  hud.toast = function (text, icon = '', ms = 1800) {
    const first = !this.toastEl;
    this.toastEl = M.toastCard(text, icon, this.toastEl);
    if (first) {
      this.toastEl.setAttribute('data-pioneertv-overlay', '');
      M.bridge.mount(this.toastEl);
    }
    this.toastEl.classList.add('pioneertv-toast-show');
    clearTimeout(this.toastTimer);
    this.toastTimer = setTimeout(() => this.toastEl.classList.remove('pioneertv-toast-show'), ms);
  };

  // ------------------------------------------------------------ menu
  // A menu: { title, head, note, items, status, onHighlight }. head: an
  // element in the title's place (the media panel's). An item: { label,
  // icon, detail, primary, disabled, run, keep (stays open after run), opens
  // (a page: holes are punched on it until that page has loaded), volume
  // (left and right step the TV's volume), hint (the detail while the row
  // is marked: what its keys do), step (left and right do this:
  // step(-1 or 1, held)), sub (a function giving the submenu), render (its
  // own element instead of a row), row (items with the same row stand side
  // by side; the d-pad goes between them by where they are) }.
  // TV-volym, the same in every menu: L1 and R1 step it anywhere; marked,
  // left and right step it and A mutes.
  hud.volumeItem = (more = {}) => ({ label: 'TV-volym', icon: 'volume', detail: 'L1 R1', hint: 'A ljud av · ◀ ▶',
    volume: true, keep: true, run: () => M.bridge.cec('mute'), ...more });

  hud.menu = {
    root: null, stack: [], index: 0, items: [],
    isOpen() { return !!(this.root && this.root.isConnected); },
    // Home: the quick menu, or away with whatever is open.
    toggle() { this.isOpen() ? this.close() : this.open(M.mainMenu.spec()); },
    open(spec) {
      this.stack = [spec];
      this.render();
    },
    push(spec) {
      this.stack[this.stack.length - 1].at = this.index;
      this.stack.push(spec);
      this.render();
    },
    back() {
      if (this.stack.length > 1) { this.stack.pop(); this.render(); }
      else this.close();
    },
    close() {
      if (this.punching) this.punching();
      const was = this.isOpen();
      if (this.root) M.bridge.unmount(this.root);
      this.root = null;
      this.stack = [];
      if (M.nav.captured === this) M.nav.captured = null;
      if (was) M.bridge.emit('menu:close');
    },
    // Draws the menu on top of the stack, in place of the one before.
    render() {
      if (this.punching) this.punching();
      const spec = this.stack[this.stack.length - 1];
      const was = this.isOpen();
      const root = document.createElement('div');
      root.className = 'pioneertv-menu';
      root.setAttribute('data-pioneertv-overlay', '');
      this.items = spec.items;
      const panel = this.panel(spec);
      this.items.forEach((it, i) => {
        it.el.addEventListener('click', () => { this.index = i; this.highlight(); this.activate(); });
        // The pointer over a row marks it, so the d-pad goes on from there.
        it.el.addEventListener('mouseover', () => {
          if (it.disabled || i === this.index || !(M.cursor && M.cursor.active())) return;
          this.index = i;
          this.highlight();
        });
      });
      root.appendChild(panel);
      if (this.root) M.bridge.unmount(this.root);
      M.bridge.mount(root, { modal: true });
      this.root = root;
      this.index = Math.min(spec.at || 0, this.items.length - 1);
      if (this.items[this.index] && this.items[this.index].disabled) this.index = Math.max(0, this.items.findIndex((it) => !it.disabled));
      this.highlight();
      M.nav.captured = this;
      if (!was) M.bridge.emit('menu:open');
    },
    // The card: a title, a note, the items in groups, the status.
    panel(spec) {
      const b = M.bridge;
      const panel = document.createElement('div');
      panel.className = 'pioneertv-menu-panel';
      if (spec.head) panel.append(spec.head);
      else {
        const title = document.createElement('div');
        title.className = 'pioneertv-menu-title';
        title.textContent = spec.title || 'Meny';
        panel.append(title);
      }
      if (spec.note) panel.appendChild(spec.note);
      const group = document.createElement('div');
      group.className = 'pioneertv-menu-items pioneertv-menu-list';
      let row = null;
      spec.items.forEach((it) => {
        const el = this.item(it);
        if (!it.row) { row = null; group.appendChild(el); return; }
        if (!row || row.dataset.row !== it.row) {
          row = document.createElement('div');
          row.className = `pioneertv-menu-row pioneertv-menu-row--${it.row}`;
          row.dataset.row = it.row;
          group.appendChild(row);
        }
        row.appendChild(el);
      });
      panel.appendChild(group);
      if (spec.status) panel.appendChild(this.statusBlock(b.state.status, b.state.daemonConnected));
      return panel;
    },
    // One choice as a row: its icon, its name and a detail at the right.
    item(it) {
      if (it.render) {
        const own = it.render();
        own.classList.toggle('pioneertv-menu-disabled', !!it.disabled);
        it.el = own;
        return own;
      }
      const el = document.createElement('div');
      el.className = 'pioneertv-menu-item' + (it.primary ? ' pioneertv-menu-primary' : '') + (it.disabled ? ' pioneertv-menu-disabled' : '') + (it.pill ? ' pioneertv-menu-pill' : '');
      el.innerHTML = `<span class="pioneertv-menu-icon">${M.icons.html(it.icon)}</span>`;
      const name = document.createElement('span'); name.className = 'pioneertv-menu-label'; name.textContent = it.label; el.appendChild(name);
      // The filled row is X's, wherever the mark is (onKeyDown): it says so
      // (the media panel's round play button does not need to). A row
      // opening a menu shows ›, unless it says otherwise (detail '').
      const detail = it.primary ? 'X' : 'detail' in it ? it.detail : it.sub ? '›' : '';
      if (detail) { const d = document.createElement('span'); d.className = 'pioneertv-menu-detail'; d.textContent = detail; el.appendChild(d); }
      it.el = el;
      return el;
    },
    // Compact status rows at the foot: the network, pads, temperature.
    statusBlock(s, connected) {
      const box = document.createElement('div');
      box.className = 'pioneertv-menu-status';
      const row = (cls, text) => {
        const r = document.createElement('div');
        r.className = 'pioneertv-menu-statusrow';
        r.innerHTML = `<span class="pioneertv-menu-dot ${cls}"></span><span></span>`;
        r.lastElementChild.textContent = text;
        box.appendChild(r);
      };
      if (!connected || !s) { row('bad', connected ? 'Väntar på status…' : 'Ingen daemon (designläge)'); return box; }
      const w = s.wifi || {}, sys = s.system || {};
      const eth = (s.interfaces || []).find((i) => i.name.startsWith('e') && i.addresses.length);
      if (w.state === 'connected') row('ok', `${w.ssid}${w.signal != null ? ` ${w.signal}%` : ''}`);
      else if (eth) row('ok', `Ethernet ${eth.addresses[0]}`);
      else row('bad', 'Inget nätverk');
      const pads = s.gamepads || [];
      // One pad: its name (and battery). Several: just how many, since two
      // of the same model would only repeat one long name.
      const padText = pads.length === 2 ? 'Båda handkontrollerna anslutna' : pads.length > 2 ? `${pads.length} handkontroller anslutna`
        : pads.length ? pads[0].name + (pads[0].battery != null ? ` ${pads[0].battery}%` : '')
        : 'Ingen handkontroll';
      row(pads.length ? 'ok' : 'warn', padText);
      row(sys.throttled_now ? 'bad' : sys.throttled_ever ? 'warn' : 'ok', `${sys.temp_c != null ? sys.temp_c + ' °C' : '–'}${sys.throttled_now ? ' · underspänning' : ''}`);
      return box;
    },
    highlight() {
      this.items.forEach((it, i) => {
        it.el.classList.toggle('pioneertv-menu-active', i === this.index);
        const d = it.hint && it.el.querySelector('.pioneertv-menu-detail');
        if (d) d.textContent = i === this.index ? it.hint : it.detail;
      });
      const spec = this.stack[this.stack.length - 1];
      if (spec && spec.onHighlight) spec.onHighlight(this.items[this.index]);
    },
    activate() {
      const it = this.items[this.index];
      if (!it || it.disabled || this.punching) return;
      if (it.sub) { this.push(it.sub()); return; }
      // A choice that opens a page keeps the menu and punches the row of
      // holes on it until that page has loaded ("loaded", overlay.js).
      if (it.opens) { this.punch(it.el); it.run(); return; }
      if (!it.keep) this.close();
      it.run();
    },
    // The row of holes on a choice that opens a page (tiles.js); a page
    // that never says it has loaded: the menu goes anyway.
    punch(el) {
      const stop = M.tiles.punch(el, () => { this.punching = null; this.close(); });
      this.punching = () => { stop(); this.punching = null; };
    },
    // The d-pad moves to the nearest item that way on screen, so a grid of
    // cards and a list are walked alike; a plain list wraps round.
    move(key) {
      const from = this.items[this.index];
      if (!from) return;
      const a = from.el.getBoundingClientRect();
      const ax = a.left + a.width / 2, ay = a.top + a.height / 2;
      let best = -1, bestScore = Infinity;
      this.items.forEach((it, i) => {
        if (i === this.index || it.disabled) return;
        const r = it.el.getBoundingClientRect();
        const x = r.left + r.width / 2, y = r.top + r.height / 2;
        const along = { ArrowUp: ay - y, ArrowDown: y - ay, ArrowLeft: ax - x, ArrowRight: x - ax }[key];
        const across = key === 'ArrowUp' || key === 'ArrowDown' ? Math.abs(x - ax) : Math.abs(y - ay);
        if (along < 4) return;
        const score = along + across * 2;
        if (score < bestScore) { bestScore = score; best = i; }
      });
      if (best < 0 && (key === 'ArrowUp' || key === 'ArrowDown')) {
        // Round from the last to the first, as the list always did.
        const order = this.items.map((it, i) => i).filter((i) => !this.items[i].disabled);
        best = key === 'ArrowDown' ? order[0] : order[order.length - 1];
      }
      if (best >= 0) { this.index = best; this.highlight(); if (M.sound) M.sound.tick(key); }
    },
    onKeyDown(e) {
      const handled = ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Enter', 'Escape', ' '];
      if (!handled.includes(e.key)) return;
      e.preventDefault(); e.stopImmediatePropagation();
      // X: the filled row (Spara läge, the media's play, the first place to
      // search), wherever the highlight is; a menu without one has no X.
      if (e.key === ' ') {
        const i = this.items.findIndex((it) => it.primary && !it.disabled);
        if (i >= 0 && !e.repeat) { this.index = i; this.highlight(); this.activate(); }
        return;
      }
      const it = this.items[this.index];
      if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && it && it.volume && !it.disabled) {
        M.bridge.cec(e.key === 'ArrowLeft' ? 'volume_down' : 'volume_up');
      } else if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && it && it.step && !it.disabled) {
        it.step(e.key === 'ArrowLeft' ? -1 : 1, e.repeat);
      } else if (e.key.startsWith('Arrow')) this.move(e.key);
      else if (e.key === 'Enter') this.activate();
      else this.back();
    },
  };

  // ------------------------------------------------------------ the daemon's notes
  // Toasts from the daemon and the pages, a pad or a keyboard coming and
  // going, the volume, the screensaver (saver.js) and the pad's colours.
  hud.listen = function (b) {
    b.on('toast', (e) => hud.toast(e.text, e.icon || '', e.ms || 1800));
    b.on('saver', (e) => (e.show ? M.saver.show(e.kind) : M.saver.hide()));
    b.on('rest', (e) => M.saver.rest(!!e.on));
    // A pad come is told; one gone is not (they switch themselves off).
    b.on('gamepad', (e) => { if (e.connected) hud.toast(`${e.label || 'Handkontroll'} ansluten`, 'gamepad'); });
    b.on('keyboard_present', (e) => hud.toast(e.present ? 'Tangentbord anslutet' : 'Tangentbord frånkopplat', 'keyboard'));
    // Off by default: the TV draws its own volume bar (Settings → TV).
    b.on('volume', (e) => {
      const ui = (b.state.config && b.state.config.ui) || {};
      if (!ui.volume_toast) return;
      hud.toast(e.direction === 'up' ? 'Volym +' : e.direction === 'down' ? 'Volym −' : 'Ljud av', e.direction === 'mute' ? 'mute' : 'volume');
    });
    hud.followPad(b);
  };
})(window.PioneerTV);
