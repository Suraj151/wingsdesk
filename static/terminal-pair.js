// The owner opens a fresh local PTY only after approval and a live, ordered WebRTC connection.
// The room transports SDP. It never receives terminal input or output.
(() => {
    'use strict';
    // An optional SDP attribute survives old signalling servers. Older WebRTC
    // peers ignore unknown attributes and use one unnumbered shell per grant.
    const tabAttribute = 'a=x-wingsdesk-terminal:tabs';
    const supportsTabs = sdp => sdp?.split(/\r?\n/).includes(tabAttribute);
    const sessions = new Map();
    const updates = new EventTarget();
    function changed(channel) {
        updates.dispatchEvent(new Event('change'));
        window.SideLists?.draw();
        window.WorkspaceUse?.changed(channel);
    }
    function active(channel, workspace, member) {
        return [...sessions.values()].filter(s => s.channel === channel && s.workspace === workspace &&
            (member ? !s.hosting && s.member === member : s.hosting) && s.live());
    }
    function revoke(s) {
        return action(s.name + (s.count() ? ' using terminal' : ' · terminal access') + ' · End access',
            () => s.end(), 'review-plain terminal-revoke');
    }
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
    /** With full system access nothing is asked: the owner allowed it before, and the owner's server has just checked that
     * (`standing`, which never comes from the other person). The member's own click on Terminal starts it (`quiet`). */
    function start(info, hosting) {
        const {channel, workspace, member, id, name, project} = info;
        if (sessions.has(id)) return;
        const standing = hosting && Number.isInteger(info.standing?.minutes) && info.standing.minutes >= 1 ? info.standing.minutes : 0;
        const quiet = !!standing || !hosting && !!info.quiet;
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
        const tabs = new Map();
        let live = false;
        let legacy = hosting && !supportsTabs(info.sdp);
        let earlyOutput = '', legacyReady = false;
        const single = crypto.randomUUID();
        let pc, pipe, timer, ready = false, approved = false, closed = false, waiting = hosting && !quiet;
        const signal = async (step, sdp = '') => {
            const response = await fetch('/api/workspace-use/terminal-pair', {
                method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN},
                body: JSON.stringify({channel, workspace, member, id, step, sdp, minutes: step === 'answer' ? minutes : undefined, offer: step === 'answer' ? info.sdp : undefined})
            });
            if (standing && step === 'answer' && !response.ok) return end(undefined, false);  // another window of this app answered, or the access ended
            if (response.status === 403) throw Error('Check access and use a channel hosted by you or the other person.');
            if (!response.ok) throw Error('Terminal request unavailable. Check membership and update both apps.');
        };
        const approvalNotice = new AbortController();
        function end(reason, tell = true) {
            if (closed) return;
            closed = true;
            clearTimeout(timer);
            approvalNotice.abort();
            sessions.delete(id);
            for (const socket of [...tabs.values()]) socket.close();
            tabs.clear();
            earlyOutput = '';
            pipe?.close();
            pc?.close();

            d.close();
            d.remove();
            window.updateNeeds?.();
            if (quiet && !live) updates.dispatchEvent(new Event('change'));  // its Terminal button can be used again
            if (live) {
                changed(channel);
                if (!hosting) WorkspaceTerminal.forget(channel, workspace, member);
            }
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
            if (legacy && message.type !== 'open' && message.tab !== undefined) delete message.tab;
            try { pipe.send(JSON.stringify(message)); } catch (e) { fail(e); }
        }
        function sendText(type, tab, data) {
            // Each message is encoded separately. Never split a UTF-16 pair.
            for (let i = 0; i < data.length;) {
                let end = Math.min(i + 8192, data.length);
                if (end < data.length && data.codePointAt(end - 1) > 0xffff) end--;
                send({type, tab, data:data.slice(i, end)});
                i = end;
            }
        }
        function launch() {
            if (!approved || !ready || closed || live) return;
            if (Date.now() >= deadline) return end('Terminal approval expired.');
            timeout(deadline - Date.now());
            live = true;
            if (hosting && legacy) hostTab(single);
            if (closed) return;
            d.onclose = null;
            d.close();
            d.remove();
            changed(channel);
            if (standing) window.showToast?.(name + ' is connected to the terminal of this computer (full system access).', 'info', approvalNotice.signal);
            else if (!quiet) window.showToast?.(hosting ? name + ' has terminal access to ' + project + '. End access in the workspace or its card.' :
                'Terminal access approved. Open Terminal in ' + project + '.', 'info', approvalNotice.signal);
        }
        function openTab() {
            if (!live || hosting || closed || Date.now() >= deadline) return null;
            if (legacy && tabs.size) {
                window.showToast?.('Update the other computer for multiple terminal tabs.', 'info');
                return null;
            }
            if (tabs.size >= 8) { window.showToast?.('Close a terminal tab first.', 'info'); return null; }
            approvalNotice.abort();
            const tab = legacy ? single : crypto.randomUUID();
            const socket = {
                readyState: 0,
                send(text) {
                    const m = JSON.parse(text);
                    if (m.type === 'input') {
                        sendText(m.type, tab, m.data);
                    } else send({...m, tab});
                },
                close(tell = true) {
                    if (!tabs.delete(tab)) return;
                    socket.readyState = 3;
                    if (tell && legacy) queueMicrotask(() => end());
                    else if (tell) send({type:'close', tab});
                    socket.onclose?.();
                }
            };
            tabs.set(tab, socket);
            if (!legacy || !legacyReady) send({type:'open', tab});
            else if (legacyReady) queueMicrotask(() => attachSingle(socket));
            return socket;
        }
        function attachSingle(socket) {
            if (closed || tabs.get(single) !== socket || socket.readyState !== 0) return;
            socket.readyState = WebSocket.OPEN;
            socket.onopen?.();
            if (earlyOutput) {
                socket.onmessage?.({data:JSON.stringify({type:'output', data:earlyOutput})});
                earlyOutput = '';
            }
        }
        function hostTab(tab) {
            if (tabs.has(tab) || tabs.size >= 8) return send({type:'close', tab});
            const url = new URL('/api/terminal', location.href);
            url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
            url.search = new URLSearchParams({channel, workspace, owner:'me', pair:id});
            const socket = sessionSocket(url);
            if (!socket) return end('Session expired. Reload the page.');
            tabs.set(tab, socket);
            changed(channel);
            socket.onopen = () => send({type:'ready', tab});
            socket.onclose = () => {
                if (tabs.get(tab) !== socket) return;
                tabs.delete(tab);
                if (legacy) return end('The terminal closed.');
                send({type:'close', tab});
                changed(channel);
            };
            socket.onmessage = e => {
                if (closed || tabs.get(tab) !== socket) return;
                const m = JSON.parse(e.data);
                if (m.type !== 'output') return send({...m, tab});
                sendText(m.type, tab, m.data);
            };
        }
        function receive(event) {
            if (closed || !live || typeof event.data !== 'string' || event.data.length > 65536) return;
            if (Date.now() >= deadline) return end('Terminal access expired.');
            try {
                const {tab:wireTab, ...m} = JSON.parse(event.data);
                // The first tabbed release did not advertise its capability.
                if (legacy && hosting && m.type === 'open' && typeof wireTab === 'string' && wireTab.length === 36) {
                    const old = tabs.get(single);
                    tabs.delete(single);
                    old?.close();
                    legacy = false;
                }
                if (legacy && !hosting && !legacyReady && wireTab === single && tabs.has(single)
                        && (m.type === 'ready' || m.type === 'close')) legacy = false;
                if (legacy && wireTab !== undefined) return;
                const tab = legacy ? single : wireTab;
                if (!legacy && (typeof tab !== 'string' || tab.length !== 36)) return;
                if (legacy && !hosting) {
                    const target = tabs.get(single);
                    if (m.type === 'ready') {
                        legacyReady = true;
                        if (target) attachSingle(target);
                        return;
                    }
                    if (m.type !== 'output' || typeof m.data !== 'string') return;
                    if (target?.readyState !== WebSocket.OPEN) {
                        // The host applies backpressure until xterm acknowledges rendering.
                        if (earlyOutput.length + m.data.length > 1048576) return end('Terminal output limit exceeded.');
                        earlyOutput += m.data;
                        return;
                    }
                }
                if (hosting && m.type === 'open') return hostTab(tab);
                const socket = tabs.get(tab);
                if (!socket) return;
                if (m.type === 'close') {
                    if (!hosting) return socket.close(false);
                    tabs.delete(tab);
                    socket.close();
                    changed(channel);
                } else if (hosting) {
                    if (socket.readyState === WebSocket.OPEN && ['input', 'resize', 'ack'].includes(m.type))
                        socket.send(JSON.stringify(m));
                } else if (m.type === 'ready') {
                    socket.readyState = WebSocket.OPEN;
                    socket.onopen?.();
                } else if (['output','exit','error'].includes(m.type)) socket.onmessage?.({data:JSON.stringify(m)});
            } catch (e) { fail(e); }
        }
        async function connect() {
            if (hosting) {
                if (!standing && !field.reportValidity()) return;
                minutes = standing || field.valueAsNumber;
                deadline = Date.now() + minutes * 60000;
                duration.remove();
            }
            approve.remove();
            waiting = false;
            window.updateNeeds?.();
            state.textContent = 'Connecting…';
            exit.textContent = 'Cancel';
            if (!window.RTCPeerConnection) throw Error('This desktop does not support direct terminal connections.');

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
            await signal(hosting ? 'answer' : 'offer', pc.localDescription.sdp.trimEnd() + '\r\n' + tabAttribute + '\r\n');
            if (closed) { signal('end').catch(() => {}); return; }
            if (hosting) { approved = true; timeout(30000); launch(); }
        }
        sessions.set(id, {channel, workspace, hosting, name, member, id, quiet, standing: !!standing, openTab, count: () => tabs.size, live: () => live && !closed && Date.now() < deadline, waiting: () => waiting, end, handle(reply) {
            if (channel !== reply.channel || member !== reply.member || workspace !== reply.workspace) return;
            if (reply.step === 'end') {
                const again = hosting || quiet ? '' : ' Select Ask for terminal access to try again.';
                return end((approved ? 'The terminal session ended.' :
                    hosting ? 'The terminal request was cancelled.' : 'Terminal access was not granted.') + again, false);
            }
            if (!hosting && reply.step === 'answer' && pc && !approved) {
                legacy = !supportsTabs(reply.sdp);
                minutes = reply.minutes;
                if (!Number.isInteger(minutes) || minutes < 1 || minutes > 1440) return end('Invalid session length.');
                deadline = Date.now() + minutes * 60000;
                state.textContent = 'Approved. Connecting…';
                approved = true;
                timeout(30000);
                pc.setRemoteDescription({type:'answer', sdp:reply.sdp}).catch(fail);
            }
        }});
        if (quiet && !hosting) {
            clearTimeout(timer);
            timer = setTimeout(() => end(name + '’s WingsDesk does not answer. It must be open on that computer. Then click Terminal again.'), 30000);
        } else timeout(Math.min(180, info.seconds || 180) * 1000);  // a request that waited while no page was open has less left
        d.oncancel = e => { e.preventDefault(); end(); };
        d.onclose = () => end();
        if (hosting) state.textContent = 'Only ' + name + ' can use this session. They can run programs as you on this computer and access files outside this folder. End access disconnects them but cannot undo changes or stop detached programs.';
        if (quiet) return void connect().catch(fail);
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
        active, revoke,
        /** Access was given or ended: the open workspace shows its Terminal button accordingly. */
        refresh: () => updates.dispatchEvent(new Event('change')),
        mount({main, corner, channel, w, c, onChange}) {
            let shell, previous, controls = [], wanted = false;
            const system = () => !c.own && window.WorkspaceUse?.systemOf?.(channel, w.id, c.member);
            const connecting = () => [...sessions.values()].some(s => s.quiet && !s.hosting && !s.live() &&
                s.channel === channel && s.workspace === w.id && s.member === c.member);
            function connect() {
                if (connecting() || active(channel, w.id, c.member).length) return;
                wanted = true;
                start({channel, workspace:w.id, member:c.member, name:c.name, project:w.name, quiet:true,
                    id:crypto.randomUUID().replaceAll('-', '')}, false);
                draw();
            }
            // The same button and key as in an own workspace. The connection is made with the first click.
            function terminal() {
                const b = action(connecting() ? 'Connecting…' : 'Terminal', connect, 'review-plain workspace-terminal-button');
                b.disabled = connecting();
                b.title = 'Open a terminal on ' + c.name + '’s computer (Ctrl+`)';
                b.setAttribute('aria-pressed', 'false');
                return b;
            }
            const keys = e => {
                if (!e.isTrusted || !e.ctrlKey || e.shiftKey || e.altKey || e.code !== 'Backquote' || main.closest('[inert]')
                    || !system() || active(channel, w.id, c.member).length) return;
                e.preventDefault();
                e.stopPropagation();
                connect();
            };
            function draw() {
                controls.forEach(b => b.remove());
                controls = [];
                if (c.own) {
                    controls = [...(window.WorkspaceUse?.systemGrants?.(channel, w.id) || []).map(g =>
                        action(g.name + ' · Full system access · End access', () => g.end(), 'review-plain terminal-revoke')),
                        ...active(channel, w.id).filter(s => !s.standing).map(revoke)];
                } else {
                    const [grant] = active(channel, w.id, c.member);
                    if (previous !== grant) {
                        shell?.destroy();
                        if (previous) WorkspaceTerminal.forget(channel, w.id, c.member);
                        previous = grant;
                        shell = grant && WorkspaceTerminal.attach({main, corner,
                            where:{channel, workspace:w.id, owner:c.member}, name:w.name,
                            link:grant.id, connect:grant.openTab});
                    }
                    if (!grant) controls.push(system() ? terminal() : TerminalPair.button(channel, w, c));
                    if (grant && wanted) { wanted = false; shell.toggle(); }
                    else if (!grant && !connecting()) wanted = false;
                }
                corner.prepend(...controls);
                onChange?.();
            }
            updates.addEventListener('change', draw);
            document.addEventListener('keydown', keys, true);
            draw();
            return () => {
                document.removeEventListener('keydown', keys, true);
                updates.removeEventListener('change', draw);
                controls.forEach(b => b.remove());
                shell?.destroy();
            };
        },
        button(channel, w, c) {
            return action('Ask for terminal access', () => start({channel, workspace:w.id, member:c.member,
                name:c.name, project:w.name, id:crypto.randomUUID().replaceAll('-', '')}, false));
        },
        waits(channel) {
            return [...sessions.values()].some(s => s.channel === channel && s.waiting()) ? ['Terminal access requested'] : [];
        }
    };
})();
