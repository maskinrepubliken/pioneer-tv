// Pioneer TV: logging in again by itself. Cineasterna logs the box out after
// a couple of weeks; when its login form shows (/sv/auth/login/), the
// account set under Inställningar → Tjänster → Cineasterna is filled in and
// sent, once in a while at most, so a wrong password is not tried over and
// over. The account comes from the daemon through the background worker,
// which gives it to this site's own pages alone (background.js, 'login').
window.PioneerTV = window.PioneerTV || {};
(function (M) {
  if (window !== window.top || M.autologin || typeof chrome === 'undefined' || !chrome.runtime) return;
  M.autologin = true;
  const SITE = 'cineasterna';
  const KEY = 'pioneertv-autologin';
  const AGAIN_MS = 5 * 60 * 1000;     // a try, then none for this long
  const LOOK_MS = 1000;

  const shown = (el) => !!el && el.offsetParent !== null && el.getBoundingClientRect().width > 0;
  // The login form: a password field shown, and the name's field in its form.
  function form() {
    const pw = [...document.querySelectorAll('input[type="password"]')].find(shown);
    const f = pw && pw.form;
    const user = f && [...f.querySelectorAll('input[type="email"], input[type="text"]')].find(shown);
    return user ? { f, user, pw } : null;
  }
  // Typed as a person would, so the page's framework hears it.
  function set(input, value) {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, value);
    input.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText' }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }
  function tried() {
    try { return Date.now() - Number(localStorage.getItem(KEY) || 0) < AGAIN_MS; } catch { return false; }
  }

  let busy = false;
  async function look() {
    const at = form();
    if (!at || busy || tried()) return;
    busy = true;
    try {
      const acct = await chrome.runtime.sendMessage({ type: 'login', site: SITE }).catch(() => null);
      if (!acct || !acct.username || !acct.password) return;
      const now = form();
      if (!now) return;
      try { localStorage.setItem(KEY, String(Date.now())); } catch {}
      set(now.user, acct.username);
      set(now.pw, acct.password);
      if (M.hud && M.hud.toast) M.hud.toast('Loggar in på Cineasterna', 'info', 2500);
      const send = [...now.f.querySelectorAll('button[type="submit"], input[type="submit"]')].find((b) => shown(b) && (b.innerText || b.value || '').trim());
      if (send) send.click(); else now.f.requestSubmit();
    } finally {
      busy = false;
    }
  }
  setInterval(look, LOOK_MS);
  look();
})(window.PioneerTV);
