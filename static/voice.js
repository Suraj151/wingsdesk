// Explicit host dictation. Never send audio to an agent or publish a transcript.
window.HostVoice = (() => {
    let run = null;
    const mic = () => document.getElementById('mic');
    const input = () => document.getElementById('input');
    function status(text) {
        const note = document.getElementById('voice-status');
        note.textContent = text;
        note.hidden = !text;
    }
    function release(r) {
        clearTimeout(r.timer);
        r.stream?.getTracks().forEach(t => t.stop());
        r.node?.disconnect();
        r.context?.close().catch(() => {});
        r.context = null;
    }
    function cancel(text = '') {
        if (!run) return;
        const old = run;
        run = null;
        old.abort.abort();
        release(old);
        mic().classList.remove('recording');
        mic().setAttribute('aria-pressed', 'false');
        status(text);
    }
    async function finish() {
        const r = run;
        if (!r) return;
        if (!r.samples || r.pending) return cancel();
        r.pending = true;
        release(r);
        mic().classList.remove('recording');
        mic().setAttribute('aria-pressed', 'false');
        status('Writing down what you said… Tap the mic to cancel.');
        r.timer = setTimeout(() => cancel('Transcription timed out. Try a shorter recording.'), 45000);
        try {
            const response = await fetch('/api/voice', {
                method: 'POST', body: new Blob(r.parts), signal: r.abort.signal,
                headers: {'Content-Type': 'application/octet-stream', 'X-Session-Token': window.__SESSION_TOKEN__}
            });
            const data = await response.json();
            if (run !== r) return;
            if (!response.ok || data.error) return cancel(data.error || 'Voice request failed. Reload the room.');
            if (!data.text) return cancel('No speech detected. Check your microphone and retry.');
            const field = input();
            if (field.value !== r.draft) return cancel('Draft changed. Dictation discarded.');
            const before = r.draft.slice(0, r.start), after = r.draft.slice(r.end);
            const text = (/\S$/.test(before) ? ' ' : '') + data.text + (/^\w/.test(after) ? ' ' : '');
            cancel();
            field.setRangeText(text, r.start, r.end, 'end');
            field.dispatchEvent(new Event('input', {bubbles: true}));
            field.focus();
        } catch {
            if (run === r) cancel('Voice request failed. Check the connection to the room.');
        }
    }
    async function start() {
        if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia)
            return status('The microphone only works on the room’s own computer or a secure (https) address. You can also use keyboard dictation.');
        if (!sessionStorage.getItem('voice-host-ok')) {
            if (!confirm('Send up to 60 seconds of microphone audio to ' + location.host +
                ' for English transcription? Audio is processed in memory. Review the draft before sending.')) return;
            sessionStorage.setItem('voice-host-ok', '1');
        }
        const field = input();
        const r = run = {abort:new AbortController(), draft:field.value, start:field.selectionStart,
            end:field.selectionEnd, parts:[], samples:0};
        status('Allow microphone access or tap mic to cancel.');
        try {
            r.context = new AudioContext({sampleRate:16000});
            await r.context.resume();
            if (run !== r) return;
            r.stream = await navigator.mediaDevices.getUserMedia({audio:true});
            if (run !== r) return release(r);
            const source = r.context.createMediaStreamSource(r.stream);
            if (r.context.sampleRate !== 16000) throw Error('Unsupported sample rate');
            r.node = r.context.createScriptProcessor(2048, 1, 1);
            r.node.onaudioprocess = e => {
                if (run !== r || r.pending) return;
                const src = e.inputBuffer.getChannelData(0);
                const pcm = new Int16Array(Math.min(src.length, 960000 - r.samples));
                for (let i = 0; i < pcm.length; i++)
                    pcm[i] = Math.max(-1, Math.min(1, src[i])) * 32767;
                r.parts.push(pcm);
                r.samples += pcm.length;
                if (r.samples >= 960000) finish();
            };
            source.connect(r.node);
            r.node.connect(r.context.destination);
            r.timer = setTimeout(finish, 60000);
            mic().classList.add('recording');
            mic().setAttribute('aria-pressed', 'true');
            status('Listening · English · Tap mic to transcribe · Esc to discard · 60 s max');
        } catch (e) {
            if (run === r) cancel(e.name === 'NotAllowedError' ? 'Allow microphone access for this room and retry.'
                : 'Cannot start microphone. Check the input device or use keyboard dictation.');
        }
    }
    window.addEventListener('pagehide', () => cancel());
    document.addEventListener('keydown', e => { if (e.key === 'Escape') cancel(); });
    input().addEventListener('input', () => cancel('Draft edited. Recording cancelled.'));
    return {active: () => !!run, start, finish, cancel, status};
})();
