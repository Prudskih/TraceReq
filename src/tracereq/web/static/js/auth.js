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
    if (target.origin === window.location.origin && !['GET', 'HEAD', 'OPTIONS'].includes(method)) {
      headers.set('X-CSRF-Token', document.querySelector('meta[name="csrf-token"]').content);
    }
    const response = await fetch(url, { ...options, headers });
    if (response.status === 401) {
      window.location.assign('/');
      throw new Error('Сеанс завершён. Войдите снова.');
    }
    return response;
  }
};

window.addEventListener('beforeunload', event => {
  if (window.TraceReqAuth.leaving || !window.TraceReqAuth.draftGuards.some(guard => guard.dirty() || guard.saving())) return;
  event.preventDefault();
  event.returnValue = '';
});

document.addEventListener('DOMContentLoaded', () => {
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
