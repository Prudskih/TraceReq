const API_BASE = '/api';

const elGrid = document.getElementById('projectsGrid');
const btnCreate = document.getElementById('btnCreate');

const modalBackdrop = document.getElementById('modalBackdrop');
const modalTitle = document.getElementById('modalTitle');
const btnCloseModal = document.getElementById('btnCloseModal');
const btnCancel = document.getElementById('btnCancel');
const btnSave = document.getElementById('btnSave');

const inputName = document.getElementById('projectName');
const inputDesc = document.getElementById('projectDesc');
const modalError = document.getElementById('modalError');

let mode = 'create';   // create | edit
let editingId = null;
let projectItems = [];
let originalProject = {name: '', description: ''};
TraceReqAuth.protectDraft(
  () => modalBackdrop.getAttribute('aria-hidden') === 'false' && (inputName.value !== originalProject.name || inputDesc.value !== originalProject.description),
  () => modalBackdrop.getAttribute('aria-hidden') === 'false' && btnSave.disabled
);

/* -------------------- helpers -------------------- */

function showError(msg) {
  modalError.textContent = msg || '';
  modalError.hidden = !msg;
}

function openModalCreate() {
  mode = 'create';
  editingId = null;
  modalTitle.textContent = 'Создать проект';
  inputName.value = '';
  inputDesc.value = '';
  originalProject = {name: inputName.value, description: inputDesc.value};
  showError('');
  modalBackdrop.setAttribute('aria-hidden', 'false');
  modalBackdrop.showModal();
  inputName.focus();
}

function openModalEdit(project) {
  mode = 'edit';
  editingId = project.id;
  modalTitle.textContent = 'Редактировать проект';
  inputName.value = project.name || '';
  inputDesc.value = project.description || '';
  originalProject = {name: inputName.value, description: inputDesc.value};
  showError('');
  modalBackdrop.setAttribute('aria-hidden', 'false');
  modalBackdrop.showModal();
  inputName.focus();
}

function closeModal(force = false) {
  if (!force && btnSave.disabled) return;
  const dirty = inputName.value !== originalProject.name || inputDesc.value !== originalProject.description;
  if (!force && dirty && !window.confirm('Отбросить несохранённые изменения?')) return;
  modalBackdrop.setAttribute('aria-hidden', 'true');
  modalBackdrop.close();
}

async function apiJson(url, options = {}) {
  const response = await window.TraceReqAuth.fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });

  let payload = null;
  try {
    payload = await response.json();
  } catch (_) {}

  if (!response.ok) {
    const err = new Error(payload?.error || `HTTP ${response.status}`);
    err.status = response.status;
    err.payload = payload;
    throw err;
  }
  return payload;
}

function escapeHtml(text) {
  return String(text ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

/* -------------------- render -------------------- */

function renderProjects() {
  const search = document.getElementById('projectSearch').value.trim().toLocaleLowerCase('ru');
  const projects = projectItems.filter(project => `${project.name} ${project.description}`.toLocaleLowerCase('ru').includes(search));
  if (!projects.length) {
    const message = search ? 'По этому запросу проектов нет'
      : btnCreate ? 'У вас пока нет проектов. Создайте первый проект.'
      : 'Нет доступных проектов. Обратитесь к администратору за доступом.';
    elGrid.innerHTML = `<p class="trq-list-status">${message}</p>`;
    return;
  }
  const labels = window.PROJECT_ROLE_LABELS || {};
  const canDelete = projects.some(project => project.permissions.includes('delete_project'));
  elGrid.innerHTML = `<table class="trq-table trq-projects-table" aria-label="Доступные проекты"><thead><tr><th>Название</th><th>Описание</th><th>Мои роли</th>${canDelete ? '<th>Действия</th>' : ''}</tr></thead><tbody>${projects.map(project => {
    const roles = (project.roles || []).map(role => labels[role] || role);
    if (window.IS_SYSTEM_ADMIN) roles.unshift('Системный администратор');
    const action = project.permissions.includes('delete_project')
      ? `<button type="button" class="btn btn-danger btn-small" data-action="delete" data-id="${project.id}" aria-label="Удалить проект «${escapeHtml(project.name)}»">Удалить</button>`
      : '—';
    return `<tr><td><a href="/project/${project.id}">${escapeHtml(project.name)}</a></td><td>${escapeHtml(project.description)}</td><td class="trq-role-cell">${roles.map(escapeHtml).join('<br>') || '—'}</td>${canDelete ? `<td>${action}</td>` : ''}</tr>`;
  }).join('')}</tbody></table><p class="trq-list-status">Всего проектов — ${projects.length}</p>`;
}

async function loadProjects() {
  elGrid.innerHTML = '<p class="trq-list-status">Загрузка проектов…</p>';
  projectItems = await apiJson(`${API_BASE}/projects`);
  renderProjects();
}

/* -------------------- actions -------------------- */

async function saveProject() {
  if (btnSave.disabled) return;
  const name = inputName.value.trim();
  const description = inputDesc.value.trim();

  if (!name) {
    showError('Название проекта обязательно');
    return;
  }

  btnSave.disabled = true;
  inputName.disabled = true;
  inputDesc.disabled = true;
  showError('');

  try {
    if (mode === 'create') {
      await apiJson(`${API_BASE}/projects`, {
        method: 'POST',
        body: JSON.stringify({ name, description }),
      });
    } else {
      await apiJson(`${API_BASE}/projects/${editingId}`, {
        method: 'PUT',
        body: JSON.stringify({ name, description }),
      });
    }

    closeModal(true);
    await loadProjects();
  } catch (e) {
    showError(e.payload?.error || 'Ошибка сохранения проекта');
  } finally {
    btnSave.disabled = false;
    inputName.disabled = false;
    inputDesc.disabled = false;
  }
}

async function deleteProject(id) {
  const project = projectItems.find(item => item.id === id);
  if (!project || !confirm(`Удалить проект «${project.name}»? Это действие необратимо.`)) return;

  try {
    await apiJson(`${API_BASE}/projects/${id}`, { method: 'DELETE' });
    await loadProjects();
  } catch (e) {
    alert(e.payload?.details || e.message || 'Ошибка удаления проекта');
  }
}

/* -------------------- events -------------------- */

btnCreate?.addEventListener('click', openModalCreate);
btnCloseModal.addEventListener('click', () => closeModal());
btnCancel.addEventListener('click', () => closeModal());
document.getElementById('projectForm').addEventListener('submit', event => { event.preventDefault(); saveProject(); });
document.getElementById('projectSearch').addEventListener('input', renderProjects);
modalBackdrop.addEventListener('cancel', event => { event.preventDefault(); closeModal(); });

modalBackdrop.addEventListener('click', (e) => {
  if (e.target === modalBackdrop) closeModal();
});

elGrid.addEventListener('click', async (e) => {
  const btn = e.target.closest('button[data-action]');
  if (!btn) return;

  const action = btn.dataset.action;
  const id = Number(btn.dataset.id);

  if (action === 'open') {
    window.location.href = `/project/${id}`;
    return;
  }

  if (action === 'edit') {
    const projects = await apiJson(`${API_BASE}/projects`);
    const project = projects.find(p => p.id === id);
    if (project) openModalEdit(project);
    return;
  }

  if (action === 'delete') {
    await deleteProject(id);
  }
});

/* -------------------- init -------------------- */

loadProjects().catch(err => {
  elGrid.innerHTML = `<p class="trq-list-status" role="alert">${escapeHtml(err.message)}</p>`;
});
