 // Главный JavaScript файл для работы с требованиями

const API_BASE = '/api';

function projectApi(path) {
  const pid = window.CURRENT_PROJECT_ID;
  return `${API_BASE}/projects/${pid}${path}`;
}

let allRequirements = [];
let requirementOffset = 0;
let requirementTotal = 0;
let requirementLoad = 0;
let requirementPageSize = 25;
let requirementTypes = [];
let requirementTypeCounts = {};
let pendingDecisionsOnly = false;
let selectedRequirementId = null;
let restoredRequirementState = {};
const requirementStorageKey = `tracereq:list:${window.CURRENT_USER_ID}:${window.CURRENT_PROJECT_ID}`;
function saveRequirementListState() {
    if (currentView !== 'grid' || window.FULL_REQUIREMENT_PAGE) return;
    try { sessionStorage.setItem(requirementStorageKey, JSON.stringify({
        ...getFilterValues(), search: document.getElementById('requirementSearch').value,
        offset: requirementOffset, size: requirementPageSize, pending: pendingDecisionsOnly,
        scroll: window.scrollY, selectedId: selectedRequirementId,
    })); } catch (_) {}
}

let currentView = 'grid';
function focusRequirementRow(id) {
    const button = id && document.querySelector(`.trq-requirements-table tr[data-requirement-id="${id}"] .trq-requirement-title`);
    (button || document.getElementById('requirementSearch')).focus();
}
// Инициализация при загрузке страницы
const projectPermissions = new Set(window.CURRENT_PROJECT_PERMISSIONS || []);
function canProject(permission) { return projectPermissions.has(permission); }

document.addEventListener('DOMContentLoaded', function() {
    if (window.FULL_REQUIREMENT_PAGE) { setupEventListeners(); return; }
    try { restoredRequirementState = JSON.parse(sessionStorage.getItem(requirementStorageKey) || '{}') || {}; } catch (_) {}
    selectedRequirementId = Number.isSafeInteger(restoredRequirementState.selectedId) ? restoredRequirementState.selectedId : null;
    requirementPageSize = restoredRequirementState.size === 50 ? 50 : 25;
    requirementOffset = Number.isSafeInteger(restoredRequirementState.offset) && restoredRequirementState.offset > 0 ? restoredRequirementState.offset : 0;
    pendingDecisionsOnly = !!restoredRequirementState.pending && canProject('decide_approval');
    document.getElementById('requirementSearch').value = typeof restoredRequirementState.search === 'string' ? restoredRequirementState.search : '';
    document.getElementById('exportMatrixBtn').hidden = true;
    const initialView = new URLSearchParams(window.location.search).get('view');
    loadFilterCatalogs().then(() => {
        if (['matrix', 'mindmap'].includes(initialView)) switchView(initialView);
        else return loadRequirements().then(() => {
            const scroll = restoredRequirementState.scroll;
            if (Number.isFinite(scroll) && scroll >= 0) window.scrollTo(0, scroll);
            if (selectedRequirementId) focusRequirementRow(selectedRequirementId);
        });
    }).catch(error => showListError(error, () => window.location.reload()));
    setupEventListeners();
    window.addEventListener('pagehide', () => saveRequirementListState());
    const pager = document.createElement('div');
    pager.id = 'requirementPager';
    document.getElementById('requirementsGrid').after(pager);
});


// Настройка обработчиков событий
function setupEventListeners() {
    // Кнопка добавления требования
    document.getElementById('addRequirementBtn').addEventListener('click', function() {
        openRequirementModal();
    });
    
    // Кнопки экспорта
    document.getElementById('exportMatrixBtn').addEventListener('click', function() {
        exportMatrixToExcel();
    });

    // Переключение представлений
    document.getElementById('gridViewBtn').addEventListener('click', function() {
        switchView('grid');
    });
    
    document.getElementById('matrixViewBtn').addEventListener('click', function() {
        switchView('matrix');
    });
    
    document.getElementById('mindMapViewBtn').addEventListener('click', function() {
        switchView('mindmap');
    });
    
    let searchTimer;
    document.getElementById('requirementSearch').addEventListener('input', () => {
        clearTimeout(searchTimer); ++requirementLoad; requirementOffset = 0;
        searchTimer = setTimeout(loadRequirements, 250);
    });
    function togglePending() {
        pendingDecisionsOnly = !pendingDecisionsOnly; requirementOffset = 0;
        if (pendingDecisionsOnly) document.getElementById('filterType').value = '';
        loadRequirements();
    }
    document.getElementById('pendingDecisionFilter').addEventListener('click', togglePending);
    document.getElementById('showPendingDecisions').addEventListener('click', togglePending);
    // Фильтры требований
    ['filterType', 'filterStatus', 'filterPriority'].forEach(filterId => {
        const filter = document.getElementById(filterId);
        if (filter) {
            filter.addEventListener('change', function() {
                requirementOffset = 0;
                loadRequirements();
            });
        }
    });

    const resetFiltersBtn = document.getElementById('resetFiltersBtn');
    if (resetFiltersBtn) {
        resetFiltersBtn.addEventListener('click', function() {
            resetFilters();
        });
    }
    
}

// Переключение представлений
function switchView(viewName) {
    if (currentView === 'grid' && viewName !== 'grid' && requirementLoad) saveRequirementListState();
    currentView = viewName;
    document.getElementById('addRequirementBtn').hidden = viewName !== 'grid' || !(canProject('create_requirement') || canProject('suggest_requirement'));
    document.getElementById('workspaceViewTitle').textContent = {grid:'Требования',matrix:'Матрица трассировки',mindmap:'Граф связей'}[viewName];
    document.getElementById('requirementTypeNav').hidden = viewName !== 'grid';
    document.getElementById('exportMatrixBtn').hidden = viewName !== 'matrix' || !canProject('export_matrix');
    document.querySelector('.export-actions').hidden = viewName !== 'matrix' || !canProject('export_matrix');
    const viewUrl = new URL(window.location.href);
    if (viewName === 'grid') viewUrl.searchParams.delete('view');
    else viewUrl.searchParams.set('view', viewName);
    window.history.replaceState(null, '', viewUrl);
    document.querySelectorAll('.trq-nav a').forEach(link => {
        const target = new URL(link.href);
        if (target.pathname === viewUrl.pathname && (target.searchParams.get('view') || 'grid') === viewName) link.setAttribute('aria-current', 'page');
        else link.removeAttribute('aria-current');
    });
    ++requirementLoad;
    
    // Обновление кнопок
    document.querySelectorAll('.btn-view').forEach(btn => btn.classList.remove('active'));
    if (viewName === 'grid') {
        document.getElementById('gridViewBtn').classList.add('active');
    } else if (viewName === 'matrix') {
        document.getElementById('matrixViewBtn').classList.add('active');
    } else if (viewName === 'mindmap') {
        document.getElementById('mindMapViewBtn').classList.add('active');
    }
    
    // Переключение контейнеров
    document.querySelectorAll('.view-container').forEach(container => {
        container.classList.remove('active');
    });
    
    if (viewName === 'grid') {
        document.getElementById('gridView').classList.add('active');
        loadRequirements();
    } else if (viewName === 'matrix') {
        document.getElementById('matrixView').classList.add('active');
        displayMatrix();
    } else if (viewName === 'mindmap') {
        document.getElementById('mindMapView').classList.add('active');
        displayMindMap();
    }
}

function showListError(error, retry) {
    const message = document.getElementById('requirementListError');
    message.textContent = error.message + ' ';
    message.hidden = false;
    document.getElementById('requirementListStatus').textContent = '';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-secondary';
    button.textContent = 'Повторить';
    button.onclick = retry;
    message.append(button);
}

async function loadRequirements() {
    if (window.FULL_REQUIREMENT_PAGE) return;
    if (currentView === 'matrix') return displayMatrix();
    if (currentView === 'mindmap') return displayMindMap();
    const generation = ++requirementLoad;
    const status = document.getElementById('requirementListStatus');
    const grid = document.getElementById('requirementsGrid');
    grid.setAttribute('aria-busy', 'true');
    status.textContent = 'Загрузка требований…';
    try {
        const params = new URLSearchParams({limit: String(requirementPageSize), offset: String(requirementOffset)});
        if (document.getElementById('requirementSearch').value.trim()) params.set('search', document.getElementById('requirementSearch').value.trim());
        if (pendingDecisionsOnly) params.set('pending_decision', 'true');
        saveRequirementListState();
        document.getElementById('requirementListError').hidden = true;
        for (const [field, id] of [['requirement_type_id', 'filterType'], ['status_id', 'filterStatus'], ['priority_id', 'filterPriority']]) {
            const value = document.getElementById(id).value;
            if (value) params.set(field, value);
        }
        const summaryParams = new URLSearchParams(params);
        for (const key of ['limit', 'offset', 'requirement_type_id']) summaryParams.delete(key);
        const [response, summaryResponse] = await Promise.all([
            TraceReqAuth.fetch(projectApi('/requirements?' + params)),
            TraceReqAuth.fetch(projectApi('/requirements/summary?' + summaryParams)),
        ]);
        if (!response.ok || !summaryResponse.ok) throw new Error('Не удалось загрузить список требований.');
        const [items, summary] = await Promise.all([response.json(), summaryResponse.json()]);
        if (generation !== requirementLoad || currentView !== 'grid') return;
        requirementTotal = Number(response.headers.get('X-Total-Count'));
        if (requirementOffset >= requirementTotal && requirementOffset > 0) {
            requirementOffset = Math.max(0, Math.ceil(requirementTotal / requirementPageSize) - 1) * requirementPageSize;
            return loadRequirements();
        }
        requirementTypeCounts = summary.types;
        renderRequirementTypes(summary.total);
        const notice = document.getElementById('pendingDecisionNotice');
        notice.hidden = !summary.pending_count;
        document.getElementById('pendingDecisionCount').textContent = summary.pending_count;
        document.getElementById('showPendingDecisions').textContent = pendingDecisionsOnly ? 'Показать все' : 'Показать';
        document.getElementById('pendingDecisionFilter').setAttribute('aria-pressed', String(pendingDecisionsOnly));
        allRequirements = items;
        renderRequirementPager();
        status.textContent = items.length ? '' : emptyListMessage(summary.total);
        applyFilters();
    } catch (error) {
        if (generation !== requirementLoad || currentView !== 'grid') return;
        grid.replaceChildren();
        document.getElementById('requirementPager')?.replaceChildren();
        showListError(error, loadRequirements);
    } finally {
        if (generation === requirementLoad) grid.setAttribute('aria-busy', 'false');
    }
}

function emptyListMessage(totalAcrossTypes) {
    const {status, priority} = getFilterValues();
    if (document.getElementById('requirementSearch').value.trim() || status || priority || totalAcrossTypes) {
        return 'Требований не найдено. Измените запрос или сбросьте фильтры.';
    }
    if (pendingDecisionsOnly) return 'Сейчас нет требований, ожидающих вашего решения.';
    return canProject('create_requirement') || canProject('suggest_requirement')
        ? 'В проекте пока нет требований. Нажмите «Создать требование», чтобы добавить первое.'
        : 'В проекте пока нет требований.';
}

// Отображение требований в сетке
function displayRequirements(requirements) {
    const grid = document.getElementById('requirementsGrid');
    grid.replaceChildren();
    const selectedType = requirementTypes.find(item => String(item.id) === document.getElementById('filterType').value);
    document.getElementById('requirementListTitle').textContent = selectedType?.name || 'Все требования';
    if (!requirements.length) return;
    const table = document.createElement('table'); table.className = 'trq-table trq-requirements-table'; table.setAttribute('aria-label', 'Требования');
    const head = table.createTHead().insertRow();
    const headers = [...(canProject('decide_approval') ? [''] : []), 'ID', 'Название', 'Статус', 'Приоритет', 'Связи'];
    headers.forEach(text => { const cell = document.createElement('th'); cell.textContent = text; head.append(cell); });
    const body = table.createTBody();
    requirements.forEach(req => {
        const row = body.insertRow(); row.dataset.requirementId = req.id; row.classList.toggle('selected', selectedRequirementId === req.id);
        if (canProject('decide_approval')) ApprovalWorkflow.selectionControl(req, row.insertCell(), true);
        row.insertCell().textContent = `#${req.id}`;
        const title = row.insertCell(); const wrap = document.createElement('div'); wrap.className = 'trq-title-cell'; title.append(wrap);
        const entry = requirementTypes.find(type => type.id === req.requirement_type_id);
        if (entry) { const badge = document.createElement('span'); badge.className = 'trq-type-badge'; badge.textContent = entry.short_label || ''; badge.setAttribute('aria-label', entry.name); if (/^#[0-9a-f]{6}$/i.test(entry.color || '')) badge.style.setProperty('--type-color', entry.color); wrap.append(badge); }
        const open = document.createElement('button'); open.type = 'button'; open.className = 'trq-text-button trq-requirement-title'; open.textContent = req.title; open.title = req.title;
        open.onclick = async () => { if (await viewRequirementDetail(req.id)) selectedRequirementId = req.id; }; wrap.append(open);
        if (req.requires_my_decision) { const pending = document.createElement('button'); pending.type = 'button'; pending.className = 'trq-decision-marker'; pending.textContent = '!'; pending.setAttribute('aria-label', 'Требуется ваше решение'); pending.title = 'Требуется ваше решение'; pending.onclick = () => viewRequirementDetail(req.id, {tab:'approval', pending:true}); wrap.append(pending); }
        if (req.has_open_escalation) { const mark = document.createElement('span'); mark.className = 'trq-escalation-marker'; mark.textContent = 'Эскалация'; wrap.append(mark); }
        row.insertCell().textContent = req.status; row.insertCell().textContent = req.priority;
        const ids = new Set([...req.outgoing_links, ...req.incoming_links].map(link => link.id));
        const count = document.createElement('button'); count.type = 'button'; count.className = 'trq-text-button'; count.textContent = String(ids.size); count.setAttribute('aria-label', `Связи требования #${req.id}: ${ids.size}`);
        count.onclick = () => viewRequirementDetail(req.id, {tab:'links'});
        row.insertCell().append(count);
    });
    grid.append(table);
}
function renderRequirementTypes(total) {
    const nav = document.getElementById('requirementTypeNav'); nav.replaceChildren();
    for (const type of [{id:'',name:'Все требования',short_label:'',color:'#6e8396'}, ...requirementTypes]) {
        const button = document.createElement('button'); button.type = 'button'; button.className = 'trq-type-choice';
        const current = document.getElementById('filterType').value;
        button.setAttribute('aria-pressed', String(current === String(type.id)));
        const dot = document.createElement('span'); dot.className = 'trq-type-dot'; if (/^#[0-9a-f]{6}$/i.test(type.color || '')) dot.style.backgroundColor = type.color;
        const name = document.createElement('span'); name.textContent = type.name + (type.is_active === false ? ' (отключено)' : '');
        const count = document.createElement('span'); count.className = 'trq-type-count'; count.textContent = type.id === '' ? total : (requirementTypeCounts[type.id] || 0);
        button.append(dot, name, count); button.onclick = () => { document.getElementById('filterType').value = type.id; requirementOffset = 0; if (currentView !== 'grid') switchView('grid'); else loadRequirements(); };
        nav.append(button);
    }
}

function getFilterValues() {
    return {
        type: document.getElementById('filterType')?.value || '',
        status: document.getElementById('filterStatus')?.value || '',
        priority: document.getElementById('filterPriority')?.value || ''
    };
}

async function loadFilterCatalogs() {
    await Promise.all([['requirement_type', 'filterType'], ['status', 'filterStatus'], ['priority', 'filterPriority']].map(async ([kind, id]) => {
        const response = await TraceReqAuth.fetch(projectApi(`/catalogs/${kind}`));
        if (!response.ok) throw new Error('Ошибка справочника');
        const items = await response.json();
        const select = document.getElementById(id);
        select.replaceChildren(new Option('Все', ''));
        items.forEach(item => select.add(new Option(item.name + (item.is_active ? '' : ' (отключено)'), item.id)));
        if (kind === 'requirement_type') requirementTypes = items;
        const key = {requirement_type:'type',status:'status',priority:'priority'}[kind];
        const saved = restoredRequirementState[key];
        if ([...select.options].some(option => option.value === String(saved))) select.value = String(saved);
        else if (kind === 'requirement_type' && saved === undefined) select.value = String(items.find(item => item.is_active)?.id || '');
    }));
}
function renderRequirementPager() {
    const pager = document.getElementById('requirementPager');
    if (!pager) return;
    pager.replaceChildren();
    const previous = document.createElement('button'); previous.textContent = 'Назад'; previous.disabled = requirementOffset === 0;
    const next = document.createElement('button'); next.textContent = 'Далее'; next.disabled = requirementOffset + requirementPageSize >= requirementTotal;
    previous.onclick = () => { requirementOffset = Math.max(0, requirementOffset - requirementPageSize); loadRequirements(); };
    next.onclick = () => { requirementOffset += requirementPageSize; loadRequirements(); };
    const label = document.createElement('span'); label.textContent = ` ${requirementTotal ? requirementOffset + 1 : 0}–${Math.min(requirementOffset + requirementPageSize, requirementTotal)} из ${requirementTotal} · Страница ${Math.floor(requirementOffset / requirementPageSize) + 1} из ${Math.max(1, Math.ceil(requirementTotal / requirementPageSize))} `;
    const size = document.createElement('select'); size.setAttribute('aria-label', 'Требований на странице'); [25, 50].forEach(value => size.add(new Option(String(value), value, false, value === requirementPageSize))); size.onchange = () => { requirementPageSize = Number(size.value); requirementOffset = 0; loadRequirements(); };
    pager.append(previous, label, next, document.createTextNode(' На странице: '), size);
}
function applyFilters() {
    displayRequirements(allRequirements);
}

function resetFilters() {
    const filterType = document.getElementById('filterType');
    const filterStatus = document.getElementById('filterStatus');
    const filterPriority = document.getElementById('filterPriority');

    if (filterType) filterType.value = '';
    if (filterStatus) filterStatus.value = '';
    if (filterPriority) filterPriority.value = '';
    document.getElementById('requirementSearch').value = '';
    pendingDecisionsOnly = false;

    requirementOffset = 0;
    loadRequirements();
}

// Просмотр деталей требования
async function viewRequirementDetail(requirementId, options = {}) {
    return RequirementWorkspace.open(requirementId, options);
}
function showRequirementDescription(requirementId) { return viewRequirementDetail(requirementId); }
function showDescriptionModal(requirement) { return viewRequirementDetail(requirement.id); }

function displayMindMap() {
    return TraceabilityGraph.show(Number(new URLSearchParams(window.location.search).get('requirement')) || selectedRequirementId);
}

// Открытие модального окна для создания/редактирования требования
function openRequirementModal(requirementId = null) { return requirementId ? RequirementWorkspace.open(requirementId, {edit:true}) : RequirementWorkspace.create(); }


// Редактирование требования
function editRequirement(requirementId) {
    openRequirementModal(requirementId);
}

// Удаление требования
async function deleteRequirement(requirementId) {
    if (!confirm('Вы уверены, что хотите удалить это требование?')) {
        return;
    }
    
    try {
        const response = await window.TraceReqAuth.fetch(projectApi(`/requirements/${requirementId}`), {
            method: 'DELETE'
        });
        
        if (response.ok) {
            loadRequirements();
        } else {
            alert('Ошибка удаления требования');
        }
    } catch (error) {
        console.error('Ошибка удаления требования:', error);
        alert('Ошибка удаления требования');
    }
}

// Просмотр истории изменений
async function viewHistory(requirementId) { return RequirementWorkspace.open(requirementId, {tab:'history'}); }

// Экспорт в Excel
// Экспорт матрицы в Excel
function exportMatrixToExcel() {
    return TraceabilityMatrix.exportXlsx();
}

// Вспомогательные функции
function escapeHtml(text) {
    if (!text) return '';
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

function formatDate(dateString) {
    if (!dateString) return '';
    const date = new Date(dateString);
    return date.toLocaleString('ru-RU');
}
