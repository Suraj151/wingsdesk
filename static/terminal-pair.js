// The owner opens a fresh local PTY only after approval and a live, ordered WebRTC connection.
// The room transports SDP. It never receives terminal input or output.
(() => {
    'use strict';
    const sessions = new Map();
    const node = (tag, label, cls) => {
        const n = document.createElement(tag);
        n.textContent = label || '';
        n.className = cls || '';
        return n;
    };
    function action(label, fn, cls = 'review-plain') {
        const b = node('button', label, cls);
        b.type = 'button';
        b.onclick = e => { if (e.isTrusted) fn(); };
        return b;
    }
    function start(info, hosting) {
        const {channel, workspace, member, id, name, project} = info;
        if (sessions.has(id)) return;
        const d = node('dialog', '', 'review-share terminal-request');
        const title = node('h2', hosting ? name + ' requests terminal access' : 'Terminal on ' + name + '’s computer');
        const state = node('p');
        state.setAttribute('role', 'status');
        const bar = node('div', '', 'review-share-row');
        const exit = action(hosting ? 'Decline' : 'Cancel', () => end());
        let minutes, deadline;
        const duration = node('label', 'Session length in minutes ');
        const field = Object.assign(node('input'), {type:'number', min:'1', max:'1440', step:'1', required:true, value:'15'});
        duration.append(field);
        const approve = action('Allow session', () => connect().catch(fail), 'review-main');
        bar.append(exit);
        if (hosting) bar.append(approve);
        d.setAttribute('aria-label', title.textContent);
        d.append(title, node('p', '#' + (window.Shared?.label?.(channel) || channel) + ' · ' + project), state, bar);
        const warning = node('p', hosting
            ? 'This person can also commit and push from this computer using your Git identity and saved credentials.'
            : 'Terminal access can also let you commit and push using the other person’s Git identity and saved credentials.');
        d.insertBefore(warning, bar);
        if (hosting) d.insertBefore(duration, bar);
        document.body.append(d);
        let pc, pipe, socket, term, timer, ready = false, approved = false, closed = false, waiting = hosting;
        const signal = async (step, sdp = '') => {
            const response = await fetch('/api/workspace-use/terminal-pair', {
                method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN},
                body: JSON.stringify({channel, workspace, member, id, step, sdp, minutes: step === 'answer' ? minutes : undefined, offer: step === 'answer' ? info.sdp : undefined})
            });
            if (response.status === 403) throw Error('Check access and use a channel hosted by you or the other person.');
            if (!response.ok) throw Error('Terminal request unavailable. Check membership and update both apps.');
        };
        function end(reason, tell = true) {
            if (closed) return;
            closed = true;
            clearTimeout(timer);
            sessions.delete(id);
            socket?.close();
            pipe?.close();
            pc?.close();
            term?.dispose();
            d.close();
            d.remove();
            window.updateNeeds?.();
            if (tell) signal('end').catch(() => {});
            if (reason) window.showToast?.(reason, 'info');
        }
        function fail(error) { end(error?.message || 'Terminal connection ended.'); }
        function timeout(ms) {
            clearTimeout(timer);
            timer = setTimeout(() => end('Terminal request or session expired.'), ms);
        }
        function send(message) {
            if (closed || pipe.readyState !== 'open') return;
            if (pipe.bufferedAmount > 2097152) return end('Terminal connection too slow.');
            try { pipe.send(JSON.stringify(message)); } catch (e) { fail(e); }
        }
        function launch() {
            if (!approved || !ready || closed || term) return;
            if (Date.now() >= deadline) return end('Terminal approval expired.');
            timeout(deadline - Date.now());
            exit.textContent = 'End session';
            warning.remove();
            state.textContent = (hosting ? name + ' controls this terminal' : 'Connected') + ' · ' + minutes + (minutes === 1 ? ' minute' : ' minutes');
            const box = node('div', '', 'paired-shell');
            d.classList.add('sharing-terminal');
            d.insertBefore(box, bar);
            term = new Terminal({disableStdin: hosting, theme: WorkspaceTerminal.colors(), fontSize: 13, scrollback: 2000});
            const fit = new FitAddon.FitAddon();
            term.loadAddon(fit);
            term.open(box);
            fit.fit();
            if (!hosting) {
                term.onData(data => {
                    for (let i = 0; i < data.length; i += 8192) send({type:'input', data:data.slice(i, i + 8192)});
                });
                term.focus();
                return;
            }
            const url = new URL('/api/terminal', location.href);
            url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
            url.search = new URLSearchParams({channel, workspace, owner:'me', pair:id});
            socket = sessionSocket(url);
            if (!socket) return end('Session expired. Reload the page.');
            socket.onopen = () => send({type:'ready'});
            socket.onclose = () => end('The terminal closed.');
            socket.onmessage = e => {
                if (closed) return;
                const m = JSON.parse(e.data);
                if (m.type !== 'output') return end(m.text || 'The shell ended.');
                term.write(m.data);
                for (let i = 0; i < m.data.length; i += 8192) send({type:'output', data:m.data.slice(i, i + 8192)});
            };
        }
        function receive(event) {
            if (closed || !approved || typeof event.data !== 'string' || event.data.length > 65536) return;
            try {
                const m = JSON.parse(event.data);
                if (hosting) {
                    if (socket?.readyState !== WebSocket.OPEN) return;
                    if (['input', 'resize', 'ack'].includes(m.type)) socket.send(event.data);
                } else if (m.type === 'ready') send({type:'resize', cols:term.cols, rows:term.rows});
                else if (m.type === 'output' && typeof m.data === 'string') {
                    term.write(m.data, () => send({type:'ack', size:m.data.length}));
                }
            } catch (e) { fail(e); }
        }
        async function connect() {
            if (hosting) {
                if (!field.reportValidity()) return;
                minutes = field.valueAsNumber;
                deadline = Date.now() + minutes * 60000;
                duration.remove();
            }
            approve.remove();
            waiting = false;
            window.updateNeeds?.();
            state.textContent = 'Connecting…';
            exit.textContent = 'Cancel';
            if (!window.RTCPeerConnection) throw Error('This desktop does not support direct terminal connections.');
            await WorkspaceTerminal.loadXterm();
            if (closed) return;
            pc = new RTCPeerConnection({iceServers:[]});
            pipe = pc.createDataChannel('terminal', {negotiated:true, id:0, ordered:true});
            pipe.onmessage = receive;
            pipe.onopen = () => { ready = true; launch(); };
            pipe.onclose = pipe.onerror = () => end('The terminal connection closed.');
            pc.onconnectionstatechange = () => {
                if (['failed','disconnected','closed'].includes(pc.connectionState)) end('Direct connection lost.');
            };
            if (hosting) await pc.setRemoteDescription({type:'offer', sdp:info.sdp});
            await pc.setLocalDescription(hosting ? await pc.createAnswer() : await pc.createOffer());
            if (pc.iceGatheringState !== 'complete') await new Promise(resolve => {
                const limit = setTimeout(resolve, 8000);
                pc.onicegatheringstatechange = () => {
                    if (pc.iceGatheringState === 'complete') { clearTimeout(limit); resolve(); }
                };
            });
            if (closed) return;
            if (!hosting) state.textContent = 'Waiting for ' + name + ' to approve a session and choose its length. Only you can use it. No code needed.';
            await signal(hosting ? 'answer' : 'offer', pc.localDescription.sdp);
            if (closed) { signal('end').catch(() => {}); return; }
            if (hosting) { approved = true; timeout(30000); launch(); }
        }
        sessions.set(id, {channel, waiting: () => waiting, end, handle(reply) {
            if (channel !== reply.channel || member !== reply.member || workspace !== reply.workspace) return;
            if (reply.step === 'end') return end('The other person declined or ended the session.', false);
            if (!hosting && reply.step === 'answer' && pc && !approved) {
                minutes = reply.minutes;
                if (!Number.isInteger(minutes) || minutes < 1 || minutes > 1440) return end('Invalid session length.');
                deadline = Date.now() + minutes * 60000;
                state.textContent = 'Approved. Connecting…';
                approved = true;
                timeout(30000);
                pc.setRemoteDescription({type:'answer', sdp:reply.sdp}).catch(fail);
            }
        }});
        timeout(180000);
        d.oncancel = e => { e.preventDefault(); end(); };
        d.onclose = () => end();
        if (hosting) state.textContent = 'Only ' + name + ' can use this session. They can run programs as you on this computer and access files outside this folder. End session disconnects them but cannot undo changes or stop detached programs.';
        d.showModal();
        exit.focus();
        window.updateNeeds?.();
        if (!hosting) connect().catch(fail);
    }
    Hub.on('terminal_pair', ({request}) => {
        if (request.step === 'offer') start(request, true);
        else sessions.get(request.id)?.handle(request);
    });
    window.addEventListener('pagehide', () => { for (const s of sessions.values()) s.end(); });
    window.TerminalPair = {
        button(channel, w, c) {
            return action('Ask for terminal access', () => start({channel, workspace:w.id, member:c.member,
                name:c.name, project:w.name, id:crypto.randomUUID().replaceAll('-', '')}, false));
        },
        waits(channel) {
            return [...sessions.values()].some(s => s.channel === channel && s.waiting()) ? ['Terminal access requested'] : [];
        }
    };
})();
