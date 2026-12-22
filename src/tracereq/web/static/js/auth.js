'use strict';

window.TraceReqAuth = {
  draftGuards: [],
  leaving: false,
  protectDraft(dirty, saving = () => false) {
    this.draftGuards.push({dirty, saving});
  },
  async fetch(url, options = {}) {
    const headers = new Headers(options.headers);
    const method = (options.method || 'GET').toUpperCase();
    const target = new URL(url, window.location.href);
    const local = target.origin === window.location.origin;
    if (local && !['GET', 'HEAD', 'OPTIONS'].includes(method)) {
      headers.set('X-CSRF-Token', document.querySelector('meta[name="csrf-token"]').content);
    }
    const started = Date.now();
    const response = await fetch(url, { ...options, headers });
    if (local && response.status === 401) {
      this.expired?.();
      throw new Error('Сеанс завершён. Войдите снова и повторите действие.');
    }
    if (local && response.status === 403) this.checkSession?.();
    if (local && response.ok) this.observe?.(response, started);
    return response;
  }
};

window.addEventListener('beforeunload', event => {
  if (window.TraceReqAuth.leaving || !window.TraceReqAuth.draftGuards.some(guard => guard.dirty() || guard.saving())) return;
  event.preventDefault();
  event.returnValue = '';
});

function watchSession(notice, auth) {
  const text = notice.querySelector('[data-session-text]');
  const check = notice.querySelector('[data-session-check]');
  const login = notice.querySelector('[data-session-login]');
  const csrf = document.querySelector('meta[name="csrf-token"]');
  const user = document.body.dataset.currentUser;
  let warning, expiry, pending = false, lastContact = 0;

  function show(message, signIn) {
    // A modal dialog makes everything outside it inert, including the sign-in link.
    const dialog = document.querySelector('dialog[open]');
    if (dialog && !dialog.contains(notice)) {
      dialog.append(notice);
      dialog.addEventListener('close', () => document.body.append(notice), {once: true});
    } else if (!notice.isConnected) {
      document.body.append(notice);
    }
    text.textContent = message;
    login.hidden = !signIn;
    check.textContent = signIn ? 'Проверить вход' : 'Продолжить';
    notice.hidden = false;
  }

  auth.expired = () => {
    lastContact = Date.now();
    clearTimeout(warning);
    clearTimeout(expiry);
    show('Сеанс завершён. Войдите под той же учётной записью и вернитесь сюда. Введённые данные останутся в этой вкладке.', true);
  };

  function schedule(remaining, absolute, started) {
    if (started < lastContact) return;
    lastContact = started;
    clearTimeout(warning);
    clearTimeout(expiry);
    notice.hidden = true;
    const delay = Math.max(0, started + remaining * 1000 - Date.now());
    const final = remaining >= absolute;
    warning = setTimeout(() => show(final
      ? 'Сеанс скоро завершится. Сохраните изменения или войдите снова в новой вкладке.'
      : 'Сеанс скоро завершится из-за бездействия. Продолжить работу?', final),
      Math.max(0, delay - 300000));
    expiry = setTimeout(auth.expired, delay);
  }

  auth.observe = (response, started) => {
    const remaining = response.headers.get('X-Session-Remaining');
    const absolute = response.headers.get('X-Session-Absolute');
    if (remaining !== null && absolute !== null) schedule(Number(remaining), Number(absolute), started);
  };

  auth.checkSession = async () => {
    if (pending || auth.leaving) return;
    pending = true;
    check.disabled = true;
    const started = Date.now();
    try {
      const response = await fetch('/auth/me', {cache: 'no-store'});
      if (response.status === 401) return auth.expired();
      if (!response.ok) throw new Error();
      const account = await response.json();
      if (String(account.id) !== user) {
        lastContact = started;
        show('Вход выполнен под другой учётной записью. Чтобы продолжить, вернитесь в исходную учётную запись.', true);
        return;
      }
      csrf.content = account.csrf_token;
      auth.observe(response, started);
    } catch {
      show('Не удалось проверить сеанс. Проверьте соединение и повторите попытку.', false);
      lastContact = started;
    } finally {
      pending = false;
      check.disabled = false;
    }
  };

  check.addEventListener('click', auth.checkSession);
  window.addEventListener('focus', () => {
    if (!notice.hidden || Date.now() - lastContact >= 60000) auth.checkSession();
  });
  // Typing a long draft counts as activity. An untouched tab sends no heartbeats.
  for (const event of ['keydown', 'input', 'pointerdown', 'wheel']) {
    document.addEventListener(event, eventInfo => {
      if (!document.hidden && !notice.contains(eventInfo.target) && Date.now() - lastContact >= 60000) {
        auth.checkSession();
      }
    }, {passive: true});
  }
  schedule(Number(notice.dataset.remaining), Number(notice.dataset.absolute), Date.now());
}

document.addEventListener('DOMContentLoaded', () => {
  const notice = document.querySelector('[data-session-notice]');
  if (notice) watchSession(notice, window.TraceReqAuth);
  document.querySelectorAll('[data-logout]').forEach(button => {
    button.addEventListener('click', async () => {
      const guards = window.TraceReqAuth.draftGuards;
      if (guards.some(guard => guard.saving())) {
        const message = document.querySelector('[data-session-error]');
        message.textContent = 'Дождитесь завершения сохранения.';
        message.hidden = false;
        return;
      }
      if (guards.some(guard => guard.dirty()) && !window.confirm('Выйти и отбросить несохранённые изменения?')) return;
      button.disabled = true;
      try {
        const response = await window.TraceReqAuth.fetch('/auth/logout', { method: 'POST' });
        if (!response.ok) throw new Error('Не удалось завершить сеанс. Повторите попытку.');
        const result = await response.json();
        window.TraceReqAuth.leaving = true;
        window.location.assign(result.redirect_url);
      } catch (error) {
        const message = document.querySelector('[data-session-error]');
        message.textContent = error.message;
        message.hidden = false;
        button.disabled = false;
      }
    });
  });
});
