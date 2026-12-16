// Pioneer TV spatial navigation.
//
// Turns arrow keys into TV-style focus movement between links, buttons and
// inputs on any page. Geometric: from the focused element's box, pick the
// candidate in the pressed direction whose box is nearest, preferring ones
// that overlap on the cross axis. Works on pages that never planned for it.
window.PioneerTV = window.PioneerTV || {};
(function (M) {
  if (M.nav) return;                   // run again for the frames (frames.js): the first one stays
  const FOCUSABLE = [
    'a[href]', 'button', 'input', 'select', 'textarea', 'summary', 'video', 'audio',
    '[tabindex]:not([tabindex="-1"])', '[role="button"]', '[role="link"]',
    '[role="menuitem"]', '[role="option"]', '[role="tab"]', '[role="checkbox"]',
    '[role="radio"]', '[role="switch"]', '[role="slider"]', '[contenteditable="true"]',
  ].join(',');
  const TEXT_INPUT = /^(text|search|email|url|number|password|tel)$/;
  const DIRS = { ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right' };
  // Everything the gamepad can produce. While an overlay has the input these
  // must never reach the page: left/right would seek the video behind the
  // menu, space would pause it, tab would move its focus.
  const PAD_KEYS = new Set(['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Enter', 'Escape', 'Tab', 'PageUp', 'PageDown', 'Home', 'End']);
  const FOCUS_CLASS = 'pioneertv-focus';

  const nav = {
    enabled: true,
    current: null,
    // Layers (keyboard, menu) that take over the arrow keys while open.
    captured: null,

    isTextField(el) {
      if (!el) return false;
      if (el.isContentEditable) return true;
      if (el.tagName === 'TEXTAREA') return true;
      const role = el.getAttribute && el.getAttribute('role');
      if (role === 'textbox' || role === 'searchbox') return true;
      return el.tagName === 'INPUT' && TEXT_INPUT.test(el.type || 'text');
    },

    isVisible(el) {
      if (!el.isConnected) return false;
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) return false;
      // Where it is first: it is cheap, and on a long grid (Musik's 1,707
      // albums) nearly everything is far off screen. The style and the
      // ancestors after, for the few left (they took most of each press).
      if (r.bottom < -window.innerHeight || r.top > window.innerHeight * 2) return false; // far off screen
      if (r.right < 0 || r.left > window.innerWidth) return false;
      const st = getComputedStyle(el);
      if (st.visibility === 'hidden' || st.display === 'none' || parseFloat(st.opacity) === 0) return false;
      if (el.closest('[aria-hidden="true"], [inert], [data-pioneertv-overlay]')) return false;
      return true;
    },

    // An open modal (a site's dialog): the d-pad stays in it.
    modal() {
      const open = [...document.querySelectorAll('dialog[open], [aria-modal="true"]')].filter((d) => this.isVisible(d));
      return open[open.length - 1] || null;
    },

    candidates() {
      const out = [];
      const scope = this.modal() || document;
      // A frame of its own large enough to hold something (a login form): its
      // inside is the frame's own (frames.js), so the frame is a stop.
      for (const f of scope.querySelectorAll('iframe')) {
        const r = f.getBoundingClientRect();
        if (r.width >= 150 && r.height >= 100 && this.isVisible(f)) out.push(f);
      }
      for (const el of scope.querySelectorAll(FOCUSABLE)) {
        if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
        if (!this.isVisible(el)) continue;
        // Skip elements wrapped by another focusable (icon inside a button).
        const parent = el.parentElement && el.parentElement.closest(FOCUSABLE);
        if (parent && el.tagName !== 'INPUT' && this.rectContains(parent.getBoundingClientRect(), el.getBoundingClientRect())) continue;
        out.push(el);
      }
      return out;
    },

    rectContains(a, b) { return b.left >= a.left - 1 && b.right <= a.right + 1 && b.top >= a.top - 1 && b.bottom <= a.bottom + 1; },

    // Best next element in direction from rect `from`.
    pick(from, dir, list) {
      let best = null, bestScore = Infinity;
      const fcx = (from.left + from.right) / 2, fcy = (from.top + from.bottom) / 2;
      for (const el of list) {
        const r = el.getBoundingClientRect();
        let main, cross;
        if (dir === 'left') { main = from.left - r.right; cross = this.gap(r.top, r.bottom, from.top, from.bottom); }
        else if (dir === 'right') { main = r.left - from.right; cross = this.gap(r.top, r.bottom, from.top, from.bottom); }
        else if (dir === 'up') { main = from.top - r.bottom; cross = this.gap(r.left, r.right, from.left, from.right); }
        else { main = r.top - from.bottom; cross = this.gap(r.left, r.right, from.left, from.right); }
        // Allow slight overlap on the main axis (rows of cards with padding).
        if (main < -Math.min(from.width, from.height, r.width, r.height) * 0.4) continue;
        const cx = (r.left + r.right) / 2, cy = (r.top + r.bottom) / 2;
        const centerDrift = (dir === 'left' || dir === 'right') ? Math.abs(cy - fcy) : Math.abs(cx - fcx);
        const score = Math.max(main, 0) * 1.0 + cross * 3.0 + centerDrift * 0.4;
        if (score < bestScore) { bestScore = score; best = el; }
      }
      return best;
    },

    gap(a1, a2, b1, b2) { return Math.max(0, Math.max(a1, b1) - Math.min(a2, b2)); },

    // While the pointer is in use (cursor.js) the ring is on what it is
    // over, and put away while it is over nothing one can focus, so only one
    // thing on screen looks selected; the focus itself is kept.
    hovering: false,
    ringShown() { return this.hovering || !document.documentElement.classList.contains('pioneertv-pointer'); },
    ring(show) {
      const el = this.current;
      if (el && el.isConnected) el.classList.toggle(FOCUS_CLASS, show);
    },

    focus(el, opts = {}) {
      if (!el) return;
      const prev = this.current;
      if (prev && prev !== el) prev.classList.remove(FOCUS_CLASS);
      this.current = el;
      el.classList.toggle(FOCUS_CLASS, this.ringShown());
      if (!el.hasAttribute('tabindex') && !el.matches('a[href],button,input,select,textarea,summary,video,audio,[contenteditable="true"]')) {
        el.setAttribute('tabindex', '-1');
      }
      try { el.focus({ preventScroll: true }); } catch { el.focus(); }
      if (el.tagName === 'IFRAME' && M.frames && M.frames.enter) M.frames.enter(el);
      if (opts.scroll !== false) el.scrollIntoView({ block: 'center', inline: 'center', behavior: 'auto' });
      M.bridge && M.bridge.emit('nav:focus', el);
    },

    move(dir) {
      const list = this.candidates();
      if (!list.length) return false;
      let cur = this.current && this.isVisible(this.current) ? this.current : document.activeElement;
      if (!cur || cur === document.body || !this.isVisible(cur)) {
        this.focus(this.initial(list));
        return true;
      }
      const next = this.pick(cur.getBoundingClientRect(), dir, list.filter((e) => e !== cur));
      if (next) { this.focus(next); if (M.sound) M.sound.tick(dir); return true; }
      // Nothing that way: scroll so lazy-loaded rows appear, then try again.
      if (dir === 'down' || dir === 'up') {
        window.scrollBy({ top: (dir === 'down' ? 1 : -1) * window.innerHeight * 0.6, behavior: 'auto' });
        setTimeout(() => {
          const again = this.pick(cur.getBoundingClientRect(), dir, this.candidates().filter((e) => e !== cur));
          if (again) { this.focus(again); if (M.sound) M.sound.tick(dir); }
        }, 120);
      }
      return false;
    },

    initial(list) {
      const marked = document.querySelector('[data-pioneertv-initial], [autofocus]');
      if (marked && this.isVisible(marked)) return marked;
      // Top-most element that is inside the viewport, tie-break left-most.
      let best = null, bs = Infinity;
      for (const el of list) {
        const r = el.getBoundingClientRect();
        if (r.bottom < 0 || r.top > window.innerHeight) continue;
        const s = r.top * 2 + r.left;
        if (s < bs) { bs = s; best = el; }
      }
      return best || list[0];
    },

    // The pointer (the right stick's arrow, or a mouse) moved over t: what
    // one can focus there gets the focus and the ring, as if the d-pad had
    // gone to it, so the arrows go on from it. Over nothing, the ring goes.
    // Only while the arrow is on screen: a mouse at rest is told of what is
    // drawn anew under it, which must not take the focus.
    pointerOver(t) {
      if (this.captured || !(M.cursor && M.cursor.active())) return;
      let el = t && t.closest ? t.closest(FOCUSABLE) : null;
      // An icon inside a button: the button.
      const outer = el && el.parentElement && el.parentElement.closest(FOCUSABLE);
      if (outer && el.tagName !== 'INPUT' && this.rectContains(outer.getBoundingClientRect(), el.getBoundingClientRect())) el = outer;
      if (el && (el.disabled || el.getAttribute('aria-disabled') === 'true' || !this.isVisible(el))) el = null;
      if (!el) {
        if (this.hovering) { this.hovering = false; this.ring(false); }
        return;
      }
      this.hovering = true;
      if (el === this.current) this.ring(true);
      else this.focus(el, { scroll: false });
    },

    // Enter on div-based "buttons" that only react to click.
    activate(el) {
      if (!el) return false;
      if (el.matches('a[href],button,input,select,textarea,summary')) return false;
      el.click();
      return true;
    },

    // Sliders, seek bars, volume bars, selects and media elements swallow the
    // arrow keys. They only get them after A "engages" the control; before
    // that, arrows keep navigating. B or moving away disengages.
    engaged: null,
    isControl(el) {
      if (!el || el === document.body) return false;
      return el.tagName === 'VIDEO' || el.tagName === 'AUDIO' || el.tagName === 'SELECT' || el.type === 'range'
        || el.getAttribute('role') === 'slider' || el.getAttribute('role') === 'spinbutton';
    },
    engage(el) {
      this.engaged = el;
      M.hud && M.hud.toast(el.tagName === 'SELECT' ? 'Upp/ner väljer · B lämnar' : 'Vänster/höger justerar · B lämnar', 'info', 2500);
    },

    onKeyDown(e) {
      // Synthetic events come from our own keyboard; the simulator's pad
      // (dev/sim.js) marks its presses as the pad's.
      if (!e.isTrusted && !e.pioneertvPad) return;
      // In a game the page gets the keys (enabled is off), but an overlay
      // opened over it (the keyboard) still needs the d-pad.
      if (!this.enabled && !this.captured) return;
      // Navigating with the d-pad or the left stick (both arrive as arrow keys)
      // hides the pointer straight away, in the page and in the overlays alike.
      if (DIRS[e.key] && M.cursor && M.cursor.hide) M.cursor.hide();
      // A game page gets every key untouched (the daemon sends none anyway; a
      // real keyboard may be plugged in for the emulator's own shortcuts).
      if (!this.captured && M.bridge && M.bridge.gameMode()) return;
      // While the pointer is on screen A always clicks what is under it, never
      // the focused element: in the page, in our overlays (a key, a menu row)
      // and in a text field alike (a click on one opens the keyboard).
      if (e.key === 'Enter' && M.cursor && M.cursor.active()) {
        this.eat(e);
        M.cursor.click();
        return;
      }
      if (this.captured) {
        // The layer may close itself on this very key (Escape, OK): keep hold
        // of it so the rest of the press is judged by the layer that had it.
        const layer = this.captured;
        layer.onKeyDown(e);
        // A layer only acts on the keys it knows; swallow the rest as well so
        // the page underneath stays untouched. captureAll === false (the
        // on-screen keyboard) still lets a real keyboard type through.
        if (layer.captureAll !== false || PAD_KEYS.has(e.key)) this.eat(e);
        return;
      }
      // A video filling the screen: left and right seek, A pauses (webvideo.js).
      if (M.webvideo && M.webvideo.key(e)) { this.eat(e); return; }
      const active = document.activeElement;
      if (this.engaged && this.engaged !== active) this.engaged = null;
      const dir = DIRS[e.key];
      if (dir) {
        const physical = M.bridge && M.bridge.state.physicalKeyboard;
        // Caret movement only with a real keyboard; the on-screen keyboard has its own caret keys.
        if (this.isTextField(active) && (dir === 'left' || dir === 'right') && physical) return;
        if (this.isControl(active) && this.engaged === active) {
          const horizontal = dir === 'left' || dir === 'right';
          if (active.tagName === 'SELECT' ? !horizontal : horizontal) return; // the control gets it
        }
        this.engaged = null;
        this.eat(e);
        this.move(dir);
        return;
      }
      if (e.key === 'Escape' && this.engaged) {
        this.eat(e);
        this.engaged = null;
        return;
      }
      if (e.key === 'Enter') {
        if (this.isControl(active)) {
          if (active.tagName === 'SELECT') {
            // Enter on a select opens it natively; let that happen, but note it as engaged.
            this.engaged = active;
            return;
          }
          this.eat(e);
          if (this.engaged === active) { this.engaged = null; M.hud && M.hud.toast('Lämnade reglaget', 'info', 1200); }
          else this.engage(active);
          return;
        }
        if (this.isTextField(active)) {
          if (M.bridge && M.bridge.autoKeyboard() && M.keyboard && !M.keyboard.isOpen()) {
            this.eat(e);
            M.keyboard.open(active);
          }
          return;
        }
        if (this.activate(active)) { this.eat(e); }
        return;
      }
      if (e.key === 'Escape' && this.isTextField(active)) {
        // A short B leaves a text field; holding B goes back a page (daemon "back" event).
        active.blur();
        this.focus(active, { scroll: false });
      }
    },

    // Something open over the page that Escape may close: a dialog or a
    // modal layer, shown.
    dialogOpen() {
      return [...document.querySelectorAll('dialog[open], [aria-modal="true"], [role="dialog"], [role="alertdialog"]')]
        .some((d) => this.isVisible(d) && d.getBoundingClientRect().width > 0);
    },

    // Key releases matter too: a page that acts on keyup would otherwise see
    // half of every press we consumed.
    _eaten: new Set(),
    stop(e) { e.preventDefault(); e.stopImmediatePropagation(); },
    // Consume a key press and remember it, so its release is consumed too.
    eat(e) { this.stop(e); this._eaten.add(e.key); },
    onKeyUp(e) {
      if ((!e.isTrusted && !e.pioneertvPad) || (!this.enabled && !this.captured)) return;
      if (this.captured && (this.captured.captureAll !== false || PAD_KEYS.has(e.key))) {
        // The layer sees the release first (the keyboard types on it), then
        // it is swallowed so the page underneath never gets half a press.
        const layer = this.captured;
        this._eaten.delete(e.key);
        this.stop(e);
        if (layer.onKeyUp) layer.onKeyUp(e);
        return;
      }
      if (this._eaten.delete(e.key)) this.stop(e);
    },

    init() {
      // A short B on a site's page (Cineasterna) goes back, as it does on
      // our own, when the page did nothing with it: no field or control
      // left, nothing open that it closes (a dialog seen before the page
      // heard the key), no video's panel (webvideo.js eats it first).
      if (window === window.top) {
        let open = false;
        // Seen before the page and onKeyDown hear the key (a short B leaves a field).
        window.addEventListener('keydown', (e) => {
          if (e.key === 'Escape') open = this.dialogOpen() || !!this.engaged || this.isTextField(document.activeElement);
        }, true);
        window.addEventListener('keydown', (e) => {
          if (e.key !== 'Escape' || e.repeat || e.defaultPrevented || open || !(e.isTrusted || e.pioneertvPad)) return;
          if (document.documentElement.classList.contains('pioneertv-own')) return;
          if (document.fullscreenElement || !M.bridge) return;
          M.bridge.back();
        });
      }
      window.addEventListener('keydown', (e) => this.onKeyDown(e), true);
      window.addEventListener('keyup', (e) => this.onKeyUp(e), true);
      document.addEventListener('focusin', (e) => {
        const el = e.target;
        if (el === this.current || !(el instanceof Element)) return;
        if (this.current) this.current.classList.remove(FOCUS_CLASS);
        this.current = el;
        el.classList.toggle(FOCUS_CLASS, this.ringShown());
      });
      // A mouse's first move says mouseover before the arrow is shown
      // (cursor.js shows it on mousemove), so a move over something new counts too.
      let over = null;
      const seen = (e) => { if (e.type === 'mouseover' || e.target !== over) { over = e.target; this.pointerOver(e.target); } };
      document.addEventListener('mouseover', seen, true);
      document.addEventListener('mousemove', seen, { capture: true, passive: true });
      // Real pointer (right stick) clicks: keep our ring on the clicked thing.
      document.addEventListener('click', (e) => {
        if (M.bridge && M.bridge.autoKeyboard() && this.isTextField(e.target) && M.keyboard && !M.keyboard.isOpen()) M.keyboard.open(e.target);
      }, true);
    },
  };

  M.nav = nav;
})(window.PioneerTV);
