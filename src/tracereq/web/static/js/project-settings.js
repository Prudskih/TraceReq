'use strict';

(() => {
  const form = document.getElementById('projectSettingsForm');
  const read = document.getElementById('projectSettingsRead');
  const edit = document.getElementById('editProjectSettings');
  const name = document.getElementById('settingsName');
  const description = document.getElementById('settingsDescription');
  const error = document.getElementById('settingsError');
  const saved = document.getElementById('settingsSaved');
  let original = {name: name.value, description: description.value};
  let saving = false;
  const dirty = () => !form.hidden && (name.value !== original.name || description.value !== original.description);
  function showRead() {
    form.hidden = true;
    read.hidden = false;
    edit.hidden = false;
  }
  edit.addEventListener('click', () => {
    form.hidden = false;
    read.hidden = true;
    edit.hidden = true;
    saved.hidden = true;
    name.focus();
  });
  document.getElementById('cancelProjectSettings').addEventListener('click', () => {
    if (saving || (dirty() && !window.confirm('Отбросить несохранённые изменения?'))) return;
    name.value = original.name;
    description.value = original.description;
    error.hidden = true;
    showRead();
  });
  TraceReqAuth.protectDraft(dirty, () => saving);
  form.addEventListener('input', () => { error.hidden = true; });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (saving) return;
    if (!name.value.trim()) {
      error.textContent = 'Введите название проекта.';
      error.hidden = false;
      return;
    }
    saving = true;
    name.disabled = true;
    description.disabled = true;
    form.querySelectorAll('button').forEach(button => { button.disabled = true; });
    error.hidden = true;
    const draft = {name: name.value.trim(), description: description.value.trim()};
    try {
      const response = await TraceReqAuth.fetch(`/api/projects/${window.SETTINGS_PROJECT_ID}`, {
        method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(draft),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'Не удалось сохранить настройки проекта.');
      original = {name: result.name, description: result.description};
      name.value = result.name;
      description.value = result.description;
      document.getElementById('projectSettingsName').textContent = result.name;
      document.getElementById('projectSettingsDescription').textContent = result.description || 'Описание не задано';
      document.querySelectorAll('[data-project-name]').forEach(node => { node.textContent = result.name; });
      showRead();
      saved.hidden = false;
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      saving = false;
      name.disabled = false;
      description.disabled = false;
      form.querySelectorAll('button').forEach(button => { button.disabled = false; });
    }
  });
})();
