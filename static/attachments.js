// Shared attachment display and upload/download handling for chat and jobs.
const SHARED_FILE = /^\/api\/(sharing\/[\w%.-]+|shared\/shared-[0-9a-f]{16})\/files\/[\w-]{1,128}$/;

function attachmentIsImage(att) {
    return att.kind === 'image' || (!att.kind && /\.(png|jpe?g|gif|webp|bmp|svg)$/i.test(att.url || ''));
}

/** This server's own uploaded file: only these are links. */
const attachmentIsOwn = att => /^\/uploads\/[a-zA-Z0-9_.-]+$/.test(att?.url || '');

function attachmentSize(size) {
    if (!Number.isFinite(size)) return '';
    if (size < 1024) return `${size} B`;
    if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
    return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function attachmentMarkup(att, pending = false) {
    // Only this server's own file paths are links; filenames and types are untrusted labels.
    const shared = SHARED_FILE.test(att.url || '');
    if (!shared && !attachmentIsOwn(att)) return '';
    const name = escapeHtml(att.name || 'Attachment').replace(/"/g, '&quot;');
    const url = escapeHtml(att.url);
    if (shared && att.kind === 'image') return `<img data-file="${url}" alt="${name}" onclick="openSharedPicture(this)" title="${name}">`;
    if (!shared && attachmentIsImage(att)) {
        return `<img src="${url}" alt="${name}" onclick="openImageModal('${url}')" title="${name}">`;
    }
    const filename = att.name || '';
    if (!pending && filename.endsWith('.wdreview.json')) return ReviewShare.card(att);
    const type = filename.lastIndexOf('.') > 0 ? filename.split('.').pop().toUpperCase() : 'FILE';
    const detail = [type, attachmentSize(att.size)].filter(Boolean).join(' · ');
    const info = `<span class="file-attachment-info">
            <span class="file-attachment-name">${name}</span>
            <span class="file-attachment-detail">${escapeHtml(detail)}</span>
        </span>`;
    if (pending) return `<div class="file-attachment">${info}</div>`;
    return `<a class="file-attachment" href="${url}" data-name="${name}" title="Download ${name}" aria-label="Download ${name}" onclick="downloadAttachment(event, this)">
        ${info}
        <svg class="file-download-icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
            <path d="m7 10 5 5 5-5"/><path d="M12 15V3"/>
        </svg>
    </a>`;
}

function createAttachmentPreview(att, onRemove) {
    const wrap = document.createElement('div');
    wrap.className = 'attachment-preview';
    wrap.innerHTML = attachmentMarkup(att, true);
    loadPictures(wrap);
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'attachment-remove';
    remove.textContent = 'x';
    remove.title = `Remove ${att.name || 'attachment'}`;
    remove.setAttribute('aria-label', remove.title);
    remove.addEventListener('click', onRemove);
    wrap.appendChild(remove);
    return wrap;
}

// Pictures of a shared channel need the page's key, so an <img> cannot ask for them itself. They are fetched when
// they come near the screen and stay in memory while their channel is on the page.
const sharedPictures = new Map();  // path -> object URL
const pictureWatcher = new IntersectionObserver(entries => {
    for (const { isIntersecting, target } of entries) if (isIntersecting) { pictureWatcher.unobserve(target); showSharedPicture(target); }
}, { rootMargin: '300px' });

function loadPictures(root) {
    for (const img of root.querySelectorAll('img[data-file]')) pictureWatcher.observe(img);
}

async function showSharedPicture(img) {
    const path = img.dataset.file;
    try {
        if (!sharedPictures.has(path)) {
            const response = await fetch(path, { headers: { 'X-Session-Token': window.SESSION_TOKEN }, cache: 'no-store' });
            const data = response.ok && await response.blob();
            if (!data || !/^image\/(png|jpeg|gif|webp|bmp)$/.test(data.type)) throw new Error();
            if (!sharedPictures.has(path)) sharedPictures.set(path, URL.createObjectURL(data));
        }
        img.src = sharedPictures.get(path);
        return true;
    } catch (_) {
        img.title = `${img.alt}: can’t be shown right now. Click to try again.`;
        return false;
    }
}

async function openSharedPicture(img) {
    if (img.src || await showSharedPicture(img)) openImageModal(img.src);
}

function forgetPictures(start) {
    for (const [path, url] of sharedPictures) if (path.startsWith(start)) { URL.revokeObjectURL(url); sharedPictures.delete(path); }
}

async function downloadAttachment(event, link) {
    event.preventDefault();
    if (link.getAttribute('aria-busy') === 'true') return;
    link.setAttribute('aria-busy', 'true');
    const done = window.beginActivity('Downloading attachment…');
    try {
        const response = await fetch(link.getAttribute('href'), {
            headers: { 'X-Session-Token': window.SESSION_TOKEN },
        });
        if (!response.ok) throw new Error('Download failed. Refresh the page and try again.');
        const url = URL.createObjectURL(await response.blob());
        const anchor = document.createElement('a');
        anchor.href = url;
        anchor.download = link.dataset.name || 'Attachment';
        anchor.click();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (error) {
        alert(error.message);
    } finally {
        done();
        link.removeAttribute('aria-busy');
    }
}

// Without a channel: a job's file.
async function uploadAttachment(file, channel) {
    const form = new FormData();
    form.append('file', file);
    // Multipart headers percent-escape quotes; keep the original display name.
    form.append('display_name', file.name);
    const path = channel && window.Shared?.uploadPath(channel) || '/api/upload', about = [file.name, file.size, file.lastModified];
    const response = await Once.run(`${path} ${about}`, {}, ({ client_id }) => {
        form.append('client_id', client_id);
        return fetch(path, { method: 'POST', headers: { 'X-Session-Token': window.SESSION_TOKEN }, body: form });
    }, about);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || (typeof data.detail === 'string' && data.detail) || 'Upload failed. Please try again.');
    return data.file ? Shared.file(channel, data.file) : data;
}

async function uploadFiles(files, job = false) {
    const destination = job ? board.openId : activeChannel;
    const errors = [];
    for (const file of files) {
        const error = job ? await uploadJobImage(file, destination) : await uploadImage(file, destination);
        if (error) errors.push(error);
    }
    document.getElementById(job ? 'job-attachment-status' : 'attachment-status').textContent = errors.join(' ');
}

// The paperclip: the same picker for the chat and for a job.
function pickFiles(job = false) {
    const pick = document.getElementById('attach-file');
    pick.onchange = () => {
        const files = [...pick.files];
        pick.value = '';
        if (files.length) uploadFiles(files, job);
        document.getElementById(job ? 'jobs-conv-input-text' : 'input').focus();
    };
    pick.click();
}
