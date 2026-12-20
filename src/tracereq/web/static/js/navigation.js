'use strict';

(() => {
  const menu = document.querySelector('.trq-menu-toggle');
  if (menu) {
    const sidebar = document.getElementById(menu.getAttribute('aria-controls'));
    const setOpen = open => menu.setAttribute('aria-expanded', String(open));
    menu.addEventListener('click', () => setOpen(menu.getAttribute('aria-expanded') !== 'true'));
    sidebar.addEventListener('click', event => {
      if (menu.getAttribute('aria-expanded') === 'true' && event.target.closest('.trq-type-choice')) {
        setOpen(false);
        document.getElementById('workspaceContent').focus();
      }
    });
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && menu.getAttribute('aria-expanded') === 'true') {
        setOpen(false);
        menu.focus();
      }
    });
  }
})();
