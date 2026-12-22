// Use the app's cached channel pictures. Presence events never supply image URLs.
window.LivePeople = (() => {
    function face(person, channel) {
        const node = document.createElement('span');
        node.className = 'live-face';
        const name = String(person.name || '?');
        // In a private channel there is nobody else.
        const team = window.Shared && channel && (Shared.is(channel) || Shared.host(channel)), own = !team || Shared.me(channel) === name;
        const activity = person.comment ? '' : person.writing ? ' · Editing' : ' · Viewing';
        node.dataset.avatarLabel = node.title = (own ? name + ' (you)' : name) + activity;
        node.setAttribute('aria-label', node.title);
        node.setAttribute('role', 'img');
        node.classList.toggle('live-writing', !!person.writing);
        const id = String(person.member || '');
        if (window.People && window.Shared && channel) {
            const api = Shared.is(channel) ? 'shared' : 'sharing';
            const picture = own ? People.OWN
                : '/api/' + api + '/' + encodeURIComponent(channel) + '/avatars/' + encodeURIComponent(id);
            node.style.backgroundColor = People.color(id || name);
            People.avatar({name, picture}, node);
        } else node.textContent = [...name][0].toUpperCase();
        return node;
    }
    function show(element, people, channel = typeof activeChannel === 'string' ? activeChannel : '', limit = 5) {
        const byMember = new Map();
        for (const p of people) {
            const id = p.member || p.client;
            if (!byMember.has(id) || p.writing) byMember.set(id, p);
        }
        const list = [...byMember.values()];
        if (list.length - limit > 9) limit = Math.max(1, limit - 1);  // a two-digit count needs the room of one face
        const nodes = list.slice(0, limit).map(p => face(p, channel));
        if (list.length > limit) {
            const more = document.createElement('span');
            more.className = 'live-face live-extra';
            more.textContent = list.length - limit > 99 ? '99+' : '+' + (list.length - limit);
            more.title = list.slice(limit).map(p => p.name).join(', ');
            nodes.push(more);
        }
        element.classList.add('live-people');
        element.replaceChildren(...nodes);
        element.hidden = !nodes.length;
    }
    return {show};
})();
