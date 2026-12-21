// Desktop mode and appearance preferences.
// - The native window opens /?desktop=1: mark <html> early so desktop.css
//   applies before first paint (remembered for this session).
// - Appearance (theme, accent, density, text size, motion) is stored per
//   device in localStorage and applied before first paint, in any mode.
(function () {
    // Settings saved on this device under the app's former name: take them over once.
    try {
        Object.keys(localStorage).forEach(function (old) {
            if (!/^agentchattr[-.]/.test(old)) return;
            var now = 'wingsdesk' + old.slice(11);
            if (localStorage.getItem(now) === null) localStorage.setItem(now, localStorage.getItem(old));
            localStorage.removeItem(old);
        });
    } catch (e) { /* storage can be switched off */ }
    var KEY = 'wingsdesk.appearance';
    var root = document.documentElement;
    var DEFAULTS = { theme: 'default', accent: 'violet', density: 'comfortable', size: '14', motion: 'system' };
    var OPTIONS = {
        theme: [['default', 'Default dark'], ['vscode', 'VS Code dark'], ['midnight', 'Midnight'], ['dimmed', 'Dimmed grey'],
                ['solarized', 'Solarized dark'], ['nord', 'Nord'], ['light', 'Light'], ['system', 'Follow system']],
        accent: [['violet', 'Violet'], ['blue', 'Blue'], ['teal', 'Teal'], ['green', 'Green'],
                 ['orange', 'Orange'], ['pink', 'Pink'], ['vscode', 'VS Code blue']],
        density: [['comfortable', 'Comfortable'], ['compact', 'Compact'], ['spacious', 'Spacious']],
        size: [['12', '12 px'], ['13', '13 px'], ['14', '14 px'], ['15', '15 px'], ['16', '16 px'], ['18', '18 px']],
        motion: [['system', 'Follow system'], ['reduce', 'Reduced'], ['full', 'Full']],
    };
    var LABELS = { theme: 'Theme', accent: 'Accent', density: 'Spacing', size: 'Text size', motion: 'Animations' };

    function valid(key, value) {
        return OPTIONS[key].some(function (o) { return o[0] === value; });
    }
    function load() {
        var prefs = {};
        try { prefs = JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch (e) { prefs = {}; }
        var out = {};
        for (var k in DEFAULTS) out[k] = valid(k, prefs[k]) ? prefs[k] : DEFAULTS[k];
        return out;
    }
    function save(prefs) {
        try { localStorage.setItem(KEY, JSON.stringify(prefs)); } catch (e) { /* storage off */ }
    }
    var dark = window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;
    function apply(prefs) {
        var theme = prefs.theme === 'system' ? (dark && dark.matches ? 'light' : 'default') : prefs.theme;
        root.dataset.theme = theme;
        root.dataset.accent = prefs.accent;
        root.dataset.density = prefs.density;
        root.dataset.motion = prefs.motion;
        root.style.setProperty('--app-font-size', prefs.size + 'px');
        root.style.colorScheme = theme === 'light' ? 'light' : 'dark';
        window.pywebview?.api?.appearance_changed?.();
    }

    try {
        var on = new URLSearchParams(location.search).get('desktop') === '1' ||
                 sessionStorage.getItem('wingsdesk.desktop') === '1';
        if (on) {
            sessionStorage.setItem('wingsdesk.desktop', '1');
            root.classList.add('desktop');
        }
    } catch (e) { /* storage disabled: browser look */ }

    var prefs = load();
    apply(prefs);
    if (dark && dark.addEventListener)
        dark.addEventListener('change', function () { if (prefs.theme === 'system') apply(prefs); });
    // Keep several open windows/tabs in step.
    window.addEventListener('storage', function (e) {
        if (e.key !== KEY) return;
        prefs = load(); apply(prefs); sync();
    });

    function sync() {
        for (var k in LABELS) {
            var el = document.getElementById('appearance-' + k);
            if (el) el.value = prefs[k];
        }
    }
    function build() {
        var bar = document.getElementById('settings-bar');
        if (!bar || document.getElementById('appearance-theme')) return;
        var anchor = bar.querySelector('.settings-divider');
        var frag = document.createDocumentFragment();
        Object.keys(LABELS).forEach(function (k) {
            var field = document.createElement('div');
            field.className = 'settings-field';
            var label = document.createElement('label');
            label.htmlFor = 'appearance-' + k;
            label.textContent = LABELS[k];
            var select = document.createElement('select');
            select.id = 'appearance-' + k;
            OPTIONS[k].forEach(function (o) {
                var opt = document.createElement('option');
                opt.value = o[0]; opt.textContent = o[1];
                select.appendChild(opt);
            });
            select.value = prefs[k];
            select.addEventListener('change', function () {
                prefs[k] = valid(k, select.value) ? select.value : DEFAULTS[k];
                // This theme brings its own accent, and takes it away again. An accent that somebody picked stays.
                if (k === 'theme' && prefs.theme === 'vscode' && prefs.accent === DEFAULTS.accent) prefs.accent = 'vscode';
                else if (k === 'theme' && prefs.theme !== 'vscode' && prefs.accent === 'vscode') prefs.accent = DEFAULTS.accent;
                sync();
                apply(prefs); save(prefs);
            });
            field.append(label, select);
            frag.appendChild(field);
        });
        var reset = document.createElement('div');
        reset.className = 'settings-field';
        var btn = document.createElement('button');
        btn.type = 'button'; btn.className = 'settings-btn'; btn.id = 'appearance-reset';
        btn.textContent = 'Reset appearance';
        btn.addEventListener('click', function () {
            prefs = Object.assign({}, DEFAULTS); apply(prefs); save(prefs); sync();
        });
        reset.appendChild(btn);
        frag.appendChild(reset);
        bar.insertBefore(frag, anchor || null);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', build);
    else build();
    window.WingsDeskAppearance = { get: function () { return Object.assign({}, prefs); }, options: OPTIONS };
})();

// Memory: the desktop app's web engine never collected discarded chat DOM on its
// own (measured ~1 MB kept per chat update, 1.1 GB -> 0.2 GB after one collection).
// desktop.py exposes window.gc() to this page only; collect once a minute while idle.
// A full collection blocks the page for 0.1-1 s with a long chat (traced: 984 ms while other
// jobs loaded the machine), so a keystroke or click that lands in it waits. Collect while the
// user is away from the window (hidden, or no input for 30 s), and at the latest every
// 5 minutes as before, so memory stays bounded.
(function () {
    if (typeof window.gc !== 'function') return;
    var idle = window.requestIdleCallback || function (fn) { return setTimeout(fn, 0); };
    var lastInput = 0, lastGc = Date.now();
    ['keydown', 'pointerdown', 'wheel', 'input'].forEach(function (type) {
        window.addEventListener(type, function () { lastInput = Date.now(); }, { capture: true, passive: true });
    });
    setInterval(function () {
        var now = Date.now();
        if (!document.hidden && now - lastInput < 30000 && now - lastGc < 300000) return;
        collect(20);
    }, 60000);
    // Never in the middle of a word: wait for a second and a half without input, for at most 30 s.
    function collect(tries) {
        if (tries && !document.hidden && Date.now() - lastInput < 1500) return void setTimeout(collect, 1500, tries - 1);
        idle(function () { lastGc = Date.now(); window.gc(); }, { timeout: 10000 });
    }
})();
