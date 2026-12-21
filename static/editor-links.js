// Local chat only. No filesystem lookups during rendering.
(() => {
    const reference = /(?:^|[\s(`"'\[])(?:(\/?[\w.@+-]+(?:\/[\w.@+-]+)*):([1-9]\d{0,7})|([a-f\d]{7,64}))(?=$|[\s),;!?`"'\]]|\.(?=\s|$))/gi;
    const errors = {
        invalid: 'Choose a file inside this agent’s working folder.',
        missing: 'This reference was not found in the working folder.',
        unavailable: 'VS Code did not open. Check that it is installed and that the agent runs on this computer.',
        busy: 'Finish the current editor request first.',
    };

    async function open(event, sender, path, line) {
        event.preventDefault();
        event.stopPropagation();
        if (!event.isTrusted) return;
        const agents = [...document.querySelectorAll('#agent-status .status-pill:not(.pending)')]
            .map(p => p.id.slice(7));
        let name = agents.includes(sender) ? sender : agents[0];
        if (!name) return window.showToast?.('Start a local agent to choose its working folder.');
        if (agents.length > 1 && name !== sender) {
            name = window.prompt('Choose a working folder by agent name (' + agents.join(', ') + ')', name);
            if (!agents.includes(name)) return;
        }
        try {
            const status = await window.pywebview.api.open_in_editor(name, path, line);
            if (errors[status]) window.showToast?.(errors[status]);
        } catch (_) {
            window.showToast?.('Editor request unavailable.');
        }
    }

    window.linkEditorRefs = (root, sender) => {
        if (!root || (!window.pywebview?.api?.open_in_editor &&
            new URLSearchParams(location.search).get('desktop') !== '1')) return;
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
        const nodes = [];
        let budget = 32768;
        for (let n; (n = walker.nextNode());) {
            budget -= n.length;
            if (budget < 0) break;
            if (!n.parentElement.closest('a,button,pre,textarea') && /:|[a-f\d]{7}/i.test(n.data)) nodes.push(n);
        }
        let left = 32;
        for (const node of nodes) {
            let start = 0;
            const frag = document.createDocumentFragment();
            for (const m of node.data.matchAll(reference)) {
                const [, path, number, hash] = m;
                if (hash ? !/[a-f]/i.test(hash) : (!/[./]/.test(path) || path.split('/').includes('..'))) continue;
                const label = hash || path + ':' + number;
                const end = m.index + m[0].length;
                const link = document.createElement('a');
                link.className = 'editor-ref';
                link.href = '#';
                link.textContent = label;
                link.title = hash ? 'View commit summary' : 'Open in VS Code';
                link.onclick = e => open(e, sender, hash ? 'git:' + hash : path, Number(number || 1));
                frag.append(node.data.slice(start, end - label.length), link);
                start = end;
                if (!--left) break;
            }
            if (start) {
                frag.append(node.data.slice(start));
                node.replaceWith(frag);
            }
            if (!left) break;
        }
    };
})();
