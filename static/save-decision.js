// A local export of the selected message. Never include attachments or neighboring messages.
function saveDecision(button) {
    const row = button.closest('.message');
    const channel = row.dataset.channel;
    const author = [...row.querySelectorAll('.bubble-header :is(.msg-owner, .msg-sender)')]
        .map(e => e.textContent).join('');
    const source = '#' + (window.Shared?.label(channel) || channel) + ' · Message ' + row.dataset.id.split('-').pop() + ' · ' + author;
    const dialog = document.createElement('dialog');
    dialog.id = 'save-decision';
    dialog.className = 'review-share';
    dialog.setAttribute('aria-labelledby', 'save-decision-heading');
    dialog.innerHTML = `
        <form>
            <h2 id="save-decision-heading">Save decision</h2>
            <p></p>
            <label>Decision<textarea name="choice" rows="4" required autofocus></textarea></label>
            <label>Why we chose it<textarea name="reason" rows="3" required></textarea></label>
            <label>Alternatives considered (optional)<textarea name="options" rows="2"></textarea></label>
            <p>Nothing is posted to chat. Close this form after saving.</p>
            <div class="review-share-row">
                <button type="button" class="review-plain">Close</button>
                <button type="submit" class="review-main">Save Markdown</button>
            </div>
        </form>`;
    dialog.querySelector('p').textContent = source;
    const form = dialog.querySelector('form');
    const { choice, reason, options } = form.elements;
    choice.value = row.dataset.rawText || '';
    form.oninput = e => e.target.setCustomValidity('');
    form.querySelector('.review-plain').onclick = () => dialog.close();
    form.onsubmit = e => {
        e.preventDefault();
        for (const field of [choice, reason]) {
            if (!field.value.trim()) {
                field.setCustomValidity('Enter some text.');
                field.reportValidity();
                return;
            }
        }
        // Quote every line as indented code so Markdown viewers treat even remote HTML and images as text.
        const section = (title, text) => '## ' + title + '\n\n' + text.trim().split(/\r\n?|\n/)
            .map(line => '    ' + line).join('\n') + '\n\n';
        const markdown = '# Decision record\n\n' + section('Decision', choice.value)
            + section('Rationale', reason.value)
            + (options.value.trim() ? section('Alternatives', options.value) : '')
            + section('Source', source) + 'Saved ' + new Date().toISOString() + '\n';
        const link = document.createElement('a');
        const url = URL.createObjectURL(new Blob([markdown], {type: 'text/markdown;charset=utf-8'}));
        link.href = url;
        link.download = 'decision-' + row.dataset.id.replace(/[^a-zA-Z0-9_-]/g, '') + '.md';
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
        // A download request cannot tell us if the user cancelled the native picker.
        // Keep the draft until they explicitly close the form.
    };
    dialog.addEventListener('close', () => dialog.remove(), {once: true});
    document.body.append(dialog);
    dialog.showModal();
}
