// Pioneer TV on-screen keyboard.
//
// A bottom sheet driven by the d-pad. It never takes focus itself: the target
// field keeps focus and its caret, and we write into it in a way React-style
// controlled inputs notice. The sheet often covers the field, so its top row
// shows what the field holds (or its placeholder), with the caret.
window.PioneerTV = window.PioneerTV || {};
(function (M) {
  const LAYERS = {
    letters: [
      ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p', 'å'],
      ['a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l', 'ö', 'ä'],
      [{ k: 'shift', icon: 'shift', w: 1.5 }, 'z', 'x', 'c', 'v', 'b', 'n', 'm', ',', '.', { k: 'backspace', icon: 'backspace', w: 1.5 }],
      [{ k: 'layer:symbols', label: '?123', w: 2 }, { k: 'space', label: 'MELLANSLAG', w: 6 }, { k: 'left', icon: 'arrowLeft', w: 1 }, { k: 'right', icon: 'arrowRight', w: 1 }, { k: 'done', label: 'OK', w: 2, accent: true }],
    ],
    symbols: [
      ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0', '='],
      ['@', '#', '&', '_', '-', '+', '(', ')', '/', "'", '"'],
      [{ k: 'shift', icon: 'shift', w: 1.5 }, '!', '?', ':', ';', '*', '%', '$', '€', '~', { k: 'backspace', icon: 'backspace', w: 1.5 }],
      [{ k: 'layer:letters', label: 'ABC', w: 2 }, { k: 'space', label: 'MELLANSLAG', w: 6 }, { k: 'left', icon: 'arrowLeft', w: 1 }, { k: 'right', icon: 'arrowRight', w: 1 }, { k: 'done', label: 'OK', w: 2, accent: true }],
    ],
  };

  const kb = {
    captureAll: false,   // printable keys from a real keyboard go to the field
    root: null, target: null, layer: 'letters', shift: false, row: 0, col: 0, buttons: [],

    isOpen() { return !!(this.root && this.root.isConnected); },

    open(target) {
      if (!target) return;
      // A field outside the fullscreen element (the site's search, say, while
      // its player fills the TV) cannot be seen while typing: leave fullscreen
      // first, then open over the page.
      const fs = document.fullscreenElement;
      if (fs && !fs.contains(target)) {
        document.exitFullscreen().catch(() => {}).finally(() => this.open(target));
        return;
      }
      if (this.isOpen()) this.close();
      this.target = target;
      this._was = target && !target.isContentEditable ? target.value : null;
      this.layer = 'letters';
      this.shift = false;
      this.build();
      this.row = 1; this.col = 0;
      this.highlight();
      M.nav.captured = this;
      document.documentElement.classList.add('pioneertv-keyboard-open');
      // The d-pad focus stays where it was; only a field out of sight is
      // brought into view, so what is typed can be seen.
      try {
        const r = this.target.getBoundingClientRect();
        if (r.bottom < 0 || r.top > window.innerHeight) this.target.scrollIntoView({ block: 'nearest' });
      } catch {}
      // Typing on a real keyboard goes straight to the field: follow it.
      this._onInput = () => this.showValue();
      target.addEventListener('input', this._onInput);
      target.addEventListener('keyup', this._onInput);
      // A pointer click outside the keyboard closes it (see onOutsidePress).
      this._onOutside = (e) => this.onOutsidePress(e);
      for (const t of ['pointerdown', 'mousedown', 'mouseup', 'click']) window.addEventListener(t, this._onOutside, true);
      M.bridge && M.bridge.emit('keyboard:open');
    },

    close() {
      if (this.root) M.bridge.unmount(this.root);
      this.root = null;
      this.field = null;
      if (this.target && this._onInput) {
        this.target.removeEventListener('input', this._onInput);
        this.target.removeEventListener('keyup', this._onInput);
      }
      this._onInput = null;
      if (M.nav.captured === this) M.nav.captured = null;
      if (this._onOutside) {
        const fn = this._onOutside;
        this._onOutside = null;
        // Keep swallowing the rest of the press that closed us (its mouseup
        // and click), then stop listening.
        setTimeout(() => { for (const t of ['pointerdown', 'mousedown', 'mouseup', 'click']) window.removeEventListener(t, fn, true); }, 400);
      }
      document.documentElement.classList.remove('pioneertv-keyboard-open');
      // Typed into, as a real keyboard's field says when it is left: a page
      // that saves on change (the settings') hears of it.
      const t = this.target;
      if (t && t.isConnected && this._was != null && t.value !== this._was) t.dispatchEvent(new Event('change', { bubbles: true }));
      this._was = null;
      M.bridge && M.bridge.emit('keyboard:close');
    },

    toggle() {
      if (this.isOpen()) return this.close();
      // A text field in a frame of its own (a login form): typed into from here (frames.js).
      if (M.frames && M.frames.type && M.frames.type()) return;
      const active = this.deepActive();
      if (M.nav.isTextField(active)) return this.open(active);
      // A page of ours whose search is a round button types into its own
      // field, out of sight (browse/page.js).
      if (this.searchField && this.searchField.isConnected) return this.open(this.searchField);
      // Type into the page's first text field without moving the d-pad focus
      // there: the ring stays where the person left it.
      const first = this.findTextField();
      if (first) this.open(first);
      else M.hud && M.hud.toast('Inget textfält på sidan', 'keyboard');
    },

    // The focused element, following open shadow roots.
    deepActive() {
      let el = document.activeElement;
      while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement;
      return el;
    },

    // First visible text field on the page, search fields first. Looks into
    // open shadow roots too (Jellyfin and friends build inputs that way).
    findTextField() {
      const SEL = 'input:not([type]), input[type="search"], input[type="text"], input[type="email"], input[type="url"], input[type="number"], input[type="tel"], input[type="password"], textarea, [contenteditable="true"], [role="searchbox"], [role="textbox"]';
      const found = [];
      const walk = (root, depth) => {
        for (const el of root.querySelectorAll(SEL)) if (!el.disabled && !el.readOnly && M.nav.isVisible(el)) found.push(el);
        if (depth > 3) return;
        for (const host of root.querySelectorAll('*')) if (host.shadowRoot) walk(host.shadowRoot, depth + 1);
      };
      walk(document, 0);
      const score = (el) => (el.type === 'search' || /s[öo]k|search/i.test((el.placeholder || '') + (el.getAttribute('aria-label') || '') + (el.name || '') + (el.id || '')) ? 0 : 1);
      found.sort((a, b) => score(a) - score(b));
      return found[0] || null;
    },

    build() {
      const root = document.createElement('div');
      root.className = 'pioneertv-keyboard';
      root.setAttribute('data-pioneertv-overlay', '');
      M.bridge.sealOverlay(root);
      root.addEventListener('mousedown', (e) => e.preventDefault()); // keep focus in the field
      const top = document.createElement('div');
      top.className = 'pioneertv-keytop';
      this.field = document.createElement('div');
      this.field.className = 'pioneertv-keyfield';
      const hint = document.createElement('div');
      hint.className = 'pioneertv-keyhint';
      for (const [k, text] of [['A', 'skriv'], ['X', 'OK'], ['B', 'stäng']]) {
        const part = document.createElement('span');
        part.append(M.icons.key(k), ` ${text}`);
        hint.appendChild(part);
      }
      top.append(this.field, hint);
      root.appendChild(top);
      const rows = LAYERS[this.layer];
      this.buttons = rows.map((row, ri) => row.map((key, ci) => {
        const def = typeof key === 'string' ? { k: key, label: key, w: 1 } : key;
        const b = document.createElement('button');
        b.type = 'button';
        b.tabIndex = -1;
        b.className = 'pioneertv-key pioneertv-card' + (def.accent ? ' pioneertv-key-accent' : '');
        b.style.flexGrow = String(def.w || 1);
        b.style.flexBasis = '0';
        this.setLabel(b, def);
        b.dataset.key = def.k;
        b.addEventListener('click', () => { this.row = ri; this.col = ci; this.highlight(); this.press(def); this.showValue(); });
        // The pointer over a key marks it, so the d-pad goes on from there.
        b.addEventListener('mouseover', () => {
          if (!(M.cursor && M.cursor.active()) || (this.row === ri && this.col === ci)) return;
          this.row = ri; this.col = ci; this.highlight();
        });
        return { def, el: b };
      }));
      for (const row of this.buttons) {
        const r = document.createElement('div');
        r.className = 'pioneertv-keyrow';
        for (const { el } of row) r.appendChild(el);
        root.appendChild(r);
      }
      M.bridge.mount(root, { modal: true });
      this.root = root;
      this.showValue();
    },

    // The field's text in the sheet's top row, the caret where it is; the
    // placeholder in italics while the field is empty. Passwords as dots.
    showValue() {
      const box = this.field, el = this.target;
      if (!box || !el) return;
      box.replaceChildren();
      const editable = el.isContentEditable;
      let value = editable ? (el.textContent || '') : (el.value || '');
      if (!value) {
        const ph = el.getAttribute('placeholder') || el.getAttribute('aria-label') || '';
        box.classList.add('pioneertv-keyfield-empty');
        box.append(this.caret(), document.createTextNode(ph));
        return;
      }
      box.classList.remove('pioneertv-keyfield-empty');
      if (el.type === 'password') value = '•'.repeat(value.length);
      let at = editable || el.selectionStart == null ? value.length : el.selectionStart;
      const caret = this.caret();
      box.append(document.createTextNode(value.slice(0, at)), caret, document.createTextNode(value.slice(at)));
      // Keep the caret in sight in a long text.
      const over = caret.offsetLeft - box.clientWidth + 40;
      box.scrollLeft = over > 0 ? over : 0;
    },
    caret() { const c = document.createElement('span'); c.className = 'pioneertv-keycaret'; return c; },

    displayLabel(def) {
      if (def.k.length === 1 && /[a-zåäö]/i.test(def.k)) return this.shift ? def.k.toUpperCase() : def.k;
      return def.label;
    },

    setLabel(el, def) {
      if (def.icon) el.replaceChildren(M.icons.svg(def.icon));
      else el.textContent = this.displayLabel(def);
    },

    refreshLabels() {
      for (const row of this.buttons) for (const { def, el } of row) this.setLabel(el, def);
    },

    highlight() {
      for (const row of this.buttons) for (const { el } of row) el.classList.remove('pioneertv-key-active');
      const row = this.buttons[this.row];
      this.col = Math.max(0, Math.min(this.col, row.length - 1));
      row[this.col].el.classList.add('pioneertv-key-active');
    },

    // Move between rows by horizontal position so wide keys line up.
    moveRow(delta) {
      const from = this.buttons[this.row][this.col].el.getBoundingClientRect();
      const cx = (from.left + from.right) / 2;
      const nr = (this.row + delta + this.buttons.length) % this.buttons.length;
      let best = 0, bd = Infinity;
      this.buttons[nr].forEach(({ el }, i) => {
        const r = el.getBoundingClientRect();
        const d = Math.abs((r.left + r.right) / 2 - cx);
        if (d < bd) { bd = d; best = i; }
      });
      this.row = nr; this.col = best;
      this.highlight();
    },

    onKeyDown(e) {
      // X on the gamepad arrives as Space: it presses OK. A real keyboard's
      // Space still types one (with one plugged in, the pad's X does too).
      if (e.key === ' ' && !(M.bridge && M.bridge.state.physicalKeyboard)) {
        e.preventDefault(); e.stopImmediatePropagation();
        if (!e.repeat) { M.nav._eaten.add(' '); this.done(); }   // its release is swallowed by the nav
        return;
      }
      const handled = ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Enter', 'Escape'];
      if (!handled.includes(e.key)) return; // real keyboard keys type into the field directly
      e.preventDefault(); e.stopImmediatePropagation();
      switch (e.key) {
        case 'ArrowUp': this.moveRow(-1); if (M.sound) M.sound.tick('up'); break;
        case 'ArrowDown': this.moveRow(1); if (M.sound) M.sound.tick('down'); break;
        case 'ArrowLeft': this.col = (this.col - 1 + this.buttons[this.row].length) % this.buttons[this.row].length; this.highlight(); if (M.sound) M.sound.tick('left'); break;
        case 'ArrowRight': this.col = (this.col + 1) % this.buttons[this.row].length; this.highlight(); if (M.sound) M.sound.tick('right'); break;
        // A types the key it is on (and only that: OK is X's).
        case 'Enter': {
          const def = this.buttons[this.row][this.col].def;
          if (e.repeat && def.k !== 'backspace') break;
          this.press(def); this.showValue();
          break;
        }
        case 'Escape': this.close(); break;
      }
    },

    // A press of the pointer outside the keyboard closes it, and the press
    // itself is swallowed so it does not also click whatever is underneath.
    // The field being typed into is not "outside": clicking it moves nothing.
    onOutsidePress(e) {
      const t = e.target;
      if (this.root && t instanceof Node && this.root.contains(t)) return;
      if (this.target && t instanceof Node && (t === this.target || this.target.contains(t))) return;
      e.preventDefault(); e.stopImmediatePropagation();
      if (this.isOpen() && (e.type === 'pointerdown' || e.type === 'mousedown')) this.close();
    },

    press(def) {
      const k = def.k;
      if (k === 'shift') { this.shift = !this.shift; this.refreshLabels(); return; }
      if (k.startsWith('layer:')) { this.layer = k.slice(6); const r = this.row, c = this.col; M.bridge.unmount(this.root); this.build(); this.row = r; this.col = c; this.highlight(); return; }
      if (k === 'backspace') return this.backspace();
      if (k === 'space') return this.insert(' ');
      if (k === 'left' || k === 'right') return this.moveCaret(k === 'left' ? -1 : 1);
      if (k === 'done') return this.done();
      let ch = k;
      if (this.shift && ch.length === 1) { ch = ch.toUpperCase(); this.shift = false; this.refreshLabels(); }
      this.insert(ch);
    },

    // ------------------------------------------------------------- editing
    setValue(el, value, caret, inputType, data) {
      const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
      setter.call(el, value);
      try { el.setSelectionRange(caret, caret); } catch {}
      el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType, data }));
    },

    insert(text) {
      const el = this.target;
      if (!el || !el.isConnected) return this.close();
      if (el.isContentEditable) { el.focus(); document.execCommand('insertText', false, text); return; }
      let s = el.selectionStart, e = el.selectionEnd;
      if (s == null) { s = e = el.value.length; }
      this.setValue(el, el.value.slice(0, s) + text + el.value.slice(e), s + text.length, 'insertText', text);
    },

    backspace() {
      const el = this.target;
      if (!el || !el.isConnected) return this.close();
      if (el.isContentEditable) { el.focus(); document.execCommand('delete'); return; }
      let s = el.selectionStart, e = el.selectionEnd;
      if (s == null) { s = e = el.value.length; }
      if (s === e && s > 0) s -= 1;
      this.setValue(el, el.value.slice(0, s) + el.value.slice(e), s, 'deleteContentBackward', null);
    },

    moveCaret(delta) {
      const el = this.target;
      if (!el || el.selectionStart == null) return;
      const p = Math.max(0, Math.min(el.value.length, el.selectionStart + delta));
      try { el.setSelectionRange(p, p); } catch {}
    },

    done() {
      const el = this.target;
      this.close();
      if (!el) return;
      el.focus();
      const opts = { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true };
      const down = new KeyboardEvent('keydown', opts);
      el.dispatchEvent(down);
      el.dispatchEvent(new KeyboardEvent('keypress', opts));
      el.dispatchEvent(new KeyboardEvent('keyup', opts));
      if (!down.defaultPrevented && el.form && typeof el.form.requestSubmit === 'function') el.form.requestSubmit();
    },
  };

  M.keyboard = kb;
})(window.PioneerTV);
