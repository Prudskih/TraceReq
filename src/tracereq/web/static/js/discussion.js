window.RequirementDiscussion = {
    async mount(parent, requirementId) {
        const root = document.createElement('section');
        root.className = 'discussion-panel';
        root.innerHTML = '<h3>Комментарии</h3><button type="button">Ранее</button><div class="comments"></div><form><label>Комментарий<textarea required></textarea></label><button>Опубликовать</button><p role="status"></p></form>';
        parent.append(root);
        const list = root.querySelector('.comments');
        const older = root.querySelector('button');
        older.className = 'btn btn-secondary';
        const form = root.querySelector('form');
        form.querySelector('button').className = 'btn btn-primary';
        const status = form.querySelector('[role=status]');
        const url = `/api/projects/${window.CURRENT_PROJECT_ID}/requirements/${requirementId}/comments`;
        let cursor = null;
        const shown = new Set();
        function render(items, prepend) {
            const fragment = document.createDocumentFragment();
            for (const comment of items) {
                if (shown.has(comment.id)) continue;
                shown.add(comment.id);
                const article = document.createElement('article');
                const author = document.createElement('strong');
                const timestamp = /(?:Z|[+-]\d\d:\d\d)$/.test(comment.created_at) ? comment.created_at : comment.created_at + 'Z';
                author.textContent = `${comment.author_name} · ${new Date(timestamp).toLocaleString()}`;
                const text = document.createElement('p');
                text.textContent = comment.text;
                text.style.whiteSpace = 'pre-wrap';
                article.append(author, text);
                fragment.append(article);
            }
            if (prepend) list.prepend(fragment); else list.append(fragment);
        }
        async function load() {
            const response = await TraceReqAuth.fetch(url + (cursor ? `?before_id=${cursor}` : ''));
            const data = await response.json();
            if (!response.ok) throw new Error(data.error);
            render(data.items, true);
            cursor = data.next_before_id;
            older.hidden = !cursor;
        }
        older.onclick = () => load().catch(error => { status.textContent = error.message; });
        form.hidden = !window.CURRENT_PROJECT_PERMISSIONS.includes('comment_requirement');
        form.onsubmit = async event => {
            event.preventDefault();
            const button = form.querySelector('button');
            button.disabled = true;
            try {
                const response = await TraceReqAuth.fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({text: form.querySelector('textarea').value})});
                const data = await response.json();
                if (!response.ok) throw new Error(data.error);
                render([data], false);
                form.reset();
                status.textContent = '';
            } catch (error) { status.textContent = error.message; }
            finally { button.disabled = false; }
        };
        await load();
    }
};
