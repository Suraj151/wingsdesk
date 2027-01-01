/* wingsdesk — WebSocket client */

// Session token injected by the server into the HTML page.
// Sent with every API call and WebSocket connection to authenticate.
const SESSION_TOKEN = window.__SESSION_TOKEN__ || "";

let ws = null;
let pendingAttachments = [];
let channelUploads = 0;
let autoScroll = true;
let toEnd = false;  // the chat is on its way to the newest message
let handAt = -Infinity;  // when a person last moved the chat, or asked for another place in it (setupScroll)
let reconnectTimer = null;
let username = 'user';
let workspaceProviders = {};  // Settings only. Never add these to pills or mentions.
let agentConfig = {};  // { name: { color, label } } — registered instances (used for pills)
let baseColors = {};   // { name: { color, label } } — base agent colors (for message coloring)
let todos = {};  // { msg_id: "todo" | "done" }
let rules = [];  // array of rule objects from server
let replyingTo = null;  // { id, sender, text } or null
let unreadCount = 0;    // messages received while scrolled up
let lastMessageDate = null;  // track date for dividers (general channel)
let lastMessageDates = {};  // { channel: dateString } for per-channel dividers
let soundEnabled = false;  // suppress sounds during initial history load
let activeChannel = localStorage.getItem('wingsdesk-channel') || 'general';
let channelList = ['general'];
let channelUnread = {};  // { channelName: count }
let agentHats = {};  // { agent_name: svg_string }
window.customRoles = [];  // saved custom roles from settings
// Roles are off for this release (owner, 2026-12-21): they come back per agent, per channel,
// per member. Matches ROLES_ENABLED in wingsdesk/server/mcp_bridge.py.
const ROLES_ENABLED = false;
let colorOverrides = JSON.parse(localStorage.getItem('wingsdesk-color-overrides') || '{}');
let schedulesList = [];  // array of schedule objects from server

// Expose globals that extracted modules (sessions.js, jobs.js) read via window.*
// Using defineProperty so live values are always returned.
Object.defineProperty(window, 'SESSION_TOKEN', { get() { return SESSION_TOKEN; } });
Object.defineProperty(window, 'activeChannel', { get() { return activeChannel; } });
Object.defineProperty(window, 'channelList', { get() { return channelList; }, set(v) { channelList = v; } });
Object.defineProperty(window, 'channelUnread', { get() { return channelUnread; }, set(v) { channelUnread = v; } });
window._setActiveChannel = function(v) { activeChannel = v; };
window._setPendingChannelSwitch = function(v) { pendingChannelSwitch = v; };
// scrollToBottom is set after function definition (see below)
Object.defineProperty(window, 'username', { get() { return username; } });
Object.defineProperty(window, 'agentConfig', { get() { return agentConfig; } });
Object.defineProperty(window, 'ws', { get() { return ws; } });
Object.defineProperty(window, 'soundEnabled', { get() { return soundEnabled; } });
Object.defineProperty(window, 'rules', { get() { return rules; }, set(v) { rules = v; } });
Object.defineProperty(window, 'autoScroll', { get() { return autoScroll; } });
Object.defineProperty(window, '_lastMentionedAgent', {
    get() { return _lastMentionedAgent; },
    set(v) { _lastMentionedAgent = v; },
});

// --- Drag-scroll for overflow containers ---
function enableDragScroll(el) {
    // The pill containers outlive every rebuild (each reconnect rebuilds the pills): attach once.
    if (el._dragScroll) return;
    el._dragScroll = true;
    let isDown = false, startX, scrollLeft;
    el.addEventListener('mousedown', e => {
        if (e.button !== 0) return;  // left-click only
        isDown = true; startX = e.pageX - el.offsetLeft; scrollLeft = el.scrollLeft;
        el.style.cursor = 'grabbing';
    });
    el.addEventListener('mouseleave', () => { isDown = false; el.style.cursor = ''; });
    el.addEventListener('mouseup', () => { isDown = false; el.style.cursor = ''; });
    el.addEventListener('mousemove', e => {
        if (!isDown) return;
        e.preventDefault();
        el.scrollLeft = scrollLeft - (e.pageX - el.offsetLeft - startX);
    });
}

// --- Notification sounds ---
const SOUND_OPTIONS = [
    { value: 'soft-chime', label: 'Soft Chime' },
    { value: 'bright-ping', label: 'Bright Ping' },
    { value: 'gentle-pop', label: 'Gentle Pop' },
    { value: 'alert-tone', label: 'Alert Tone' },
    { value: 'pluck', label: 'Pluck' },
    { value: 'click', label: 'Click' },
    { value: 'warm-bell', label: 'Warm Bell' },
    { value: 'none', label: 'None' },
];
const DEFAULT_SOUND = 'soft-chime';
const CROSS_CHANNEL_SOUND = 'pluck';
let soundPrefs = JSON.parse(localStorage.getItem('wingsdesk-sounds') || '{}');
const soundCache = {};

function playNotificationSound(sender) {
    const key = sender.toLowerCase();
    const soundName = soundPrefs[key] || soundPrefs['default'] || DEFAULT_SOUND;
    if (soundName === 'none') return;
    if (!soundCache[soundName]) {
        soundCache[soundName] = new Audio(`/static/sounds/${soundName}.mp3`);
    }
    const audio = soundCache[soundName];
    audio.currentTime = 0;
    audio.play().catch(() => {});  // ignore autoplay policy errors
}

function playCrossChannelSound() {
    const soundName = soundPrefs['cross-channel'] || CROSS_CHANNEL_SOUND;
    if (soundName === 'none') return;
    if (!soundCache[soundName]) {
        soundCache[soundName] = new Audio(`/static/sounds/${soundName}.mp3`);
    }
    const audio = soundCache[soundName];
    audio.currentTime = 0;
    audio.play().catch(() => {});
}
window.playCrossChannelSound = playCrossChannelSound;

function buildSoundSettings() {
    const container = document.getElementById('sound-settings');
    if (!container) return;
    container.innerHTML = '';

    // Default sound + cross-channel sound + per-agent rows
    const agents = ['default', 'cross-channel', ...Object.keys({...agentConfig, ...workspaceProviders})];
    for (const name of agents) {
        const row = document.createElement('div');
        row.className = 'sound-row';
        const label = document.createElement('span');
        label.className = 'sound-label';
        label.textContent = name === 'default' ? 'Default sound'
            : name === 'cross-channel' ? 'Background alerts'
            : (agentConfig[name]?.label || workspaceProviders[name]?.label || name);
        if (workspaceProviders[name]?.installed === false)
            label.textContent += ' (not installed)';
        const select = document.createElement('select');
        select.className = 'sound-select';
        select.dataset.agent = name;
        const currentVal = soundPrefs[name]
            || (name === 'default' ? DEFAULT_SOUND : name === 'cross-channel' ? CROSS_CHANNEL_SOUND : '');
        for (const opt of SOUND_OPTIONS) {
            const o = document.createElement('option');
            o.value = opt.value;
            o.textContent = opt.label;
            if (currentVal === opt.value) o.selected = true;
            select.appendChild(o);
        }
        // Add "Use default" option for per-agent rows (not default or cross-channel)
        if (name !== 'default' && name !== 'cross-channel') {
            const o = document.createElement('option');
            o.value = '';
            o.textContent = 'Use default';
            if (!soundPrefs[name]) o.selected = true;
            select.insertBefore(o, select.firstChild);
        }
        // Preview on change
        select.addEventListener('change', () => {
            const val = select.value;
            soundPrefs[name] = val;
            localStorage.setItem('wingsdesk-sounds', JSON.stringify(soundPrefs));
            if (val && val !== 'none') {
                if (!soundCache[val]) soundCache[val] = new Audio(`/static/sounds/${val}.mp3`);
                soundCache[val].currentTime = 0;
                soundCache[val].play().catch(() => {});
            }
        });
        row.appendChild(label);
        row.appendChild(select);
        container.appendChild(row);
    }
}

// Real brand logo SVGs from Bootstrap Icons (MIT licensed)
const BRAND_AVATARS = {
    claude: `<svg viewBox="0 0 16 16" fill="white"><path d="m3.127 10.604 3.135-1.76.053-.153-.053-.085H6.11l-.525-.032-1.791-.048-1.554-.065-1.505-.08-.38-.081L0 7.832l.036-.234.32-.214.455.04 1.009.069 1.513.105 1.097.064 1.626.17h.259l.036-.105-.089-.065-.068-.064-1.566-1.062-1.695-1.121-.887-.646-.48-.327-.243-.306-.104-.67.435-.48.585.04.15.04.593.456 1.267.981 1.654 1.218.242.202.097-.068.012-.049-.109-.181-.9-1.626-.96-1.655-.428-.686-.113-.411a2 2 0 0 1-.068-.484l.496-.674L4.446 0l.662.089.279.242.411.94.666 1.48 1.033 2.014.302.597.162.553.06.17h.105v-.097l.085-1.134.157-1.392.154-1.792.052-.504.25-.605.497-.327.387.186.319.456-.045.294-.19 1.23-.37 1.93-.243 1.29h.142l.161-.16.654-.868 1.097-1.372.484-.545.565-.601.363-.287h.686l.505.751-.226.775-.707.895-.585.759-.839 1.13-.524.904.048.072.125-.012 1.897-.403 1.024-.186 1.223-.21.553.258.06.263-.218.536-1.307.323-1.533.307-2.284.54-.028.02.032.04 1.029.098.44.024h1.077l2.005.15.525.346.315.424-.053.323-.807.411-3.631-.863-.872-.218h-.12v.073l.726.71 1.331 1.202 1.667 1.55.084.383-.214.302-.226-.032-1.464-1.101-.565-.497-1.28-1.077h-.084v.113l.295.432 1.557 2.34.08.718-.112.234-.404.141-.444-.08-.911-1.28-.94-1.44-.759-1.291-.093.053-.448 4.821-.21.246-.484.186-.403-.307-.214-.496.214-.98.258-1.28.21-1.016.19-1.263.112-.42-.008-.028-.092.012-.953 1.307-1.448 1.957-1.146 1.227-.274.109-.477-.247.045-.44.266-.39 1.586-2.018.956-1.25.617-.723-.004-.105h-.036l-4.212 2.736-.75.096-.324-.302.04-.496.154-.162 1.267-.871z"/></svg>`,
    codex: `<svg viewBox="0 0 16 16" fill="white"><path d="M14.949 6.547a3.94 3.94 0 0 0-.348-3.273 4.11 4.11 0 0 0-4.4-1.934A4.1 4.1 0 0 0 8.423.2 4.15 4.15 0 0 0 6.305.086a4.1 4.1 0 0 0-1.891.948 4.04 4.04 0 0 0-1.158 1.753 4.1 4.1 0 0 0-1.563.679A4 4 0 0 0 .554 4.72a3.99 3.99 0 0 0 .502 4.731 3.94 3.94 0 0 0 .346 3.274 4.11 4.11 0 0 0 4.402 1.933c.382.425.852.764 1.377.995.526.231 1.095.35 1.67.346 1.78.002 3.358-1.132 3.901-2.804a4.1 4.1 0 0 0 1.563-.68 4 4 0 0 0 1.14-1.253 3.99 3.99 0 0 0-.506-4.716m-6.097 8.406a3.05 3.05 0 0 1-1.945-.694l.096-.054 3.23-1.838a.53.53 0 0 0 .265-.455v-4.49l1.366.778q.02.011.025.035v3.722c-.003 1.653-1.361 2.992-3.037 2.996m-6.53-2.75a2.95 2.95 0 0 1-.36-2.01l.095.057L5.29 12.09a.53.53 0 0 0 .527 0l3.949-2.246v1.555a.05.05 0 0 1-.022.041L6.473 13.3c-1.454.826-3.311.335-4.15-1.098m-.85-6.94A3.02 3.02 0 0 1 3.07 3.949v3.785a.51.51 0 0 0 .262.451l3.93 2.237-1.366.779a.05.05 0 0 1-.048 0L2.585 9.342a2.98 2.98 0 0 1-1.113-4.094zm11.216 2.571L8.747 5.576l1.362-.776a.05.05 0 0 1 .048 0l3.265 1.86a3 3 0 0 1 1.173 1.207 2.96 2.96 0 0 1-.27 3.2 3.05 3.05 0 0 1-1.36.997V8.279a.52.52 0 0 0-.276-.445m1.36-2.015-.097-.057-3.226-1.855a.53.53 0 0 0-.53 0L6.249 6.153V4.598a.04.04 0 0 1 .019-.04L9.533 2.7a3.07 3.07 0 0 1 3.257.139c.474.325.843.778 1.066 1.303.223.526.289 1.103.191 1.664zM5.503 8.575 4.139 7.8a.05.05 0 0 1-.026-.037V4.049c0-.57.166-1.127.476-1.607s.752-.864 1.275-1.105a3.08 3.08 0 0 1 3.234.41l-.096.054-3.23 1.838a.53.53 0 0 0-.265.455zm.742-1.577 1.758-1 1.762 1v2l-1.755 1-1.762-1z"/></svg>`,
    gemini: `<svg viewBox="0 0 65 65" fill="white"><path d="M32.447 0c.68 0 1.273.465 1.439 1.125a38.904 38.904 0 001.999 5.905c2.152 5 5.105 9.376 8.854 13.125 3.751 3.75 8.126 6.703 13.125 8.855a38.98 38.98 0 005.906 1.999c.66.166 1.124.758 1.124 1.438 0 .68-.464 1.273-1.125 1.439a38.902 38.902 0 00-5.905 1.999c-5 2.152-9.375 5.105-13.125 8.854-3.749 3.751-6.702 8.126-8.854 13.125a38.973 38.973 0 00-2 5.906 1.485 1.485 0 01-1.438 1.124c-.68 0-1.272-.464-1.438-1.125a38.913 38.913 0 00-2-5.905c-2.151-5-5.103-9.375-8.854-13.125-3.75-3.749-8.125-6.702-13.125-8.854a38.973 38.973 0 00-5.905-2A1.485 1.485 0 010 32.448c0-.68.465-1.272 1.125-1.438a38.903 38.903 0 005.905-2c5-2.151 9.376-5.104 13.125-8.854 3.75-3.749 6.703-8.125 8.855-13.125a38.972 38.972 0 001.999-5.905A1.485 1.485 0 0132.447 0z"/></svg>`,
    antigravity: `<svg viewBox="0 0 24 24" fill="white" fill-rule="evenodd"><path d="M21.751 22.607c1.34 1.005 3.35.335 1.508-1.508C17.73 15.74 18.904 1 12.037 1 5.17 1 6.342 15.74.815 21.1c-2.01 2.009.167 2.511 1.507 1.506 5.192-3.517 4.857-9.714 9.715-9.714 4.857 0 4.522 6.197 9.714 9.715z"/></svg>`,
    kimi: `<svg viewBox="0 0 16 16" fill="white"><path d="M6 .278a.77.77 0 0 1 .08.858 7.2 7.2 0 0 0-.878 3.46c0 4.021 3.278 7.277 7.318 7.277q.792-.001 1.533-.16a.79.79 0 0 1 .81.316.73.73 0 0 1-.031.893A8.35 8.35 0 0 1 8.344 16C3.734 16 0 12.286 0 7.71 0 4.266 2.114 1.312 5.124.06A.75.75 0 0 1 6 .278"/></svg>`,
    qwen: `<svg viewBox="0 0 331 328" fill="white"><path d="M120 8l23 39-23 39h180l-23 39H102L77 82l43-74z"/><path d="M30 86h45l88 152-25 43H53l22-39h45L30 86z"/><path d="M143 280l22 39 90-156 22 39h45l-43-74-49 0-87 152z"/></svg>`,
    kilo: `<svg viewBox="48 48 129 132" fill="black"><path d="M66.44 63.01Q64.87 65.23 65.5 68.28A2.33 2.33 0 0 0 67.78 70.13L86.53 70.13A2.43 2.41 67.4 0 1 88.24 70.84L102.02 84.62A3.21 3.21 0 0 1 102.96 86.89L102.96 102.05A.81.81 0 0 1 102.15 102.86L89.67 102.86A.78.77 0 0 1 88.89 102.09L88.89 86.2A2.04 2.04 0 0 0 86.86 84.16Q74.44 84.1 69.34 83.99Q68.24 83.97 67.5 84.16Q65.99 84.54 66.64 85.33L66.35 87.63L65.35 102.17A.65.64 2.3 0 1 64.69 102.77L50.01 102.57L49.99 50.57A.6.59-90 0 1 50.58 49.97L66.18 49.97A.31.31 0 0 1 66.49 50.29L66.44 63.01Z"/><rect x="88.81" y="51" width="14.18" height="16.62" rx="1.08"/><path d="M122.05 63.79L122.05 51.91A1.15 1.14 90 0 1 123.19 50.76L142.37 50.76A4.57 4.56 67.6 0 1 145.61 52.11L153.94 60.44A3.97 3.94 23 0 1 155.1 63.28Q154.92 74.65 155.02 86.25C155.04 88.43 156.32 88.89 158.37 88.92Q166.52 89.04 173.16 88.88A.91.91 0 0 1 174.09 89.79L174.09 102.07A.79.79 0 0 1 173.3 102.86L123.01 102.86A.89.88-90 0 1 122.13 101.97L122.13 89.71A.8.79-89 0 1 122.95 88.91Q130.98 89.21 138 88.78Q140.89 88.61 140.89 85.47Q140.89 75.62 140.52 67.56A2.12 2.11-1.3 0 0 138.4 65.54L123.8 65.54A1.75 1.75 0 0 1 122.05 63.79Z"/><rect x="-6.95" y="-6.95" transform="translate(95.98,129.08) rotate(-0.3)" width="13.9" height="13.9" rx=".88"/><path d="M66.82 158.21Q67.07 158.47 68.12 158.47Q103 158.42 103.5 158.44A.63.62-.5 0 1 104.14 159.06L104.19 174.48A.5.5 0 0 1 103.69 174.98Q94.92 174.96 64.49 175.1C60.2 175.12 58.29 172.24 55.55 169.5C52.81 166.76 49.92 164.85 49.94 160.56Q50.03 130.13 50 121.36A.5.5 0 0 1 50.5 120.86L65.92 120.89A.63.62-89.6 0 1 66.54 121.53Q66.56 122.03 66.56 156.91Q66.56 157.96 66.82 158.21Z"/><path d="M151.27 140.92Q151.82 140.86 151.98 140.39A.33.33 0 0 0 151.67 139.95L139.26 139.95A.32.31 0 0 1 138.94 139.64L138.94 126.18A.55.55 0 0 1 139.5 125.63Q145.94 125.66 153.44 125.56Q156.57 125.51 159.56 124.49L163.35 124.52A1.49 1.48-22.2 0 1 164.36 124.94L173.85 134.44A4.03 4.02-67.7 0 1 175.04 137.3L175.04 161.14A.63.63 0 0 1 174.41 161.77L158.82 161.77A.4.39-90 0 1 158.43 161.37L158.43 141.62A.55.55 0 0 0 157.89 141.07L151.27 140.92Z"/><path d="M136.83 162.31Q137.51 162.99 138.52 163.02Q147.16 163.23 155.66 162.98A1.29 1.29 0 0 1 156.98 164.27L156.98 176.37A.7.69-.4 0 1 156.29 177.06L133.55 177.06A2.39 2.38-21.8 0 1 131.83 176.32Q131.43 175.93 127.32 171.82Q123.2 167.7 122.81 167.3A2.39 2.38-68.1 0 1 122.08 165.58L122.11 142.84A.7.69-89.5 0 1 122.8 142.15L134.9 142.16A1.29 1.29 0 0 1 136.18 143.48Q135.92 151.98 136.13 160.62Q136.15 161.63 136.83 162.31Z"/></svg>`,
    codebuddy: `<svg viewBox="0 0 52 52" fill="white"><path d="M30.5918 3.12856C30.984 2.77679 31.0078 2.7632 31.2955 2.74593C31.7615 2.71193 32.1882 2.93586 32.9147 3.59728C34.6119 5.13959 36.9755 8.30995 38.4449 11.0177L39.0125 12.0691L39.8143 12.4677C40.5885 12.8589 41.8587 13.6611 42.389 14.0913C42.6286 14.2894 42.6626 14.2934 42.912 14.1964C44.0375 13.7583 45.6494 14.3393 47.0714 15.7033C48.3516 16.9303 49.5781 19.0269 50.0478 20.7767C50.1164 21.0582 50.2074 21.6636 50.2405 22.1144C50.3477 23.6973 49.84 24.9617 48.8624 25.5341C48.6628 25.6493 48.6492 25.6807 48.6548 26.1783C48.6998 28.5492 48.0606 30.9165 46.7768 33.2244C45.3276 35.8156 42.7467 38.496 39.2544 41.0214C37.3789 42.3862 32.9421 44.9717 30.9361 45.8792C26.1304 48.0428 22.278 48.8718 18.9316 48.4618C16.9356 48.22 14.6761 47.4417 13.3392 46.5373C12.9873 46.294 12.9318 46.2791 12.6629 46.3561C11.2318 46.7671 9.35752 45.9219 7.76528 44.1544C7.13027 43.448 6.10508 41.7136 5.77273 40.7853C5.00409 38.6128 5.15721 36.6516 6.18105 35.4808C6.44522 35.1797 6.4538 35.1667 6.39603 34.6598C6.30065 33.8298 6.25703 32.6017 6.30061 31.809L6.33535 31.0683L5.22371 29.1019C3.50212 26.0386 2.40857 23.4663 1.98661 21.501C1.76389 20.4233 1.77734 19.9446 2.05091 19.5908C2.21741 19.3773 2.76347 19.1568 3.42155 19.0352C5.07869 18.7442 8.69327 19.0065 12.7142 19.7165L13.1316 19.789L14.0497 18.977C15.5733 17.6274 16.5858 16.8705 18.4518 15.707C20.3967 14.4901 22.5922 13.4895 25.064 12.6968L25.8564 12.4423L26.2926 11.2974C27.8535 7.17701 29.452 4.13917 30.5918 3.12856ZM17.5169 24.2439C15.7528 25.2625 14.8705 25.7716 14.2223 26.3423C11.5975 28.6536 10.6172 32.3151 11.7346 35.6292C12.0106 36.4475 12.5193 37.3301 13.5378 39.0941C14.5563 40.8582 15.0662 41.7401 15.637 42.3882C17.9483 45.0128 21.6091 45.9938 24.923 44.8764C25.7414 44.6004 26.6233 44.0909 28.3875 43.0724L38.5362 37.213C40.3004 36.1945 41.1826 35.6854 41.8308 35.1147C44.4555 32.8034 45.4363 29.1426 44.319 25.8286C44.043 25.0103 43.5343 24.1277 42.5158 22.3637C41.4974 20.5997 40.9873 19.7177 40.4166 19.0696C38.1053 16.4448 34.4441 15.4631 31.1301 16.5806C30.3118 16.8565 29.4297 17.3661 27.6656 18.3846L17.5169 24.2439Z"/></svg>`,
    copilot: `<svg viewBox="0 0 16 16" fill="white"><path d="M8 0c4.42 0 8 3.58 8 8a8.013 8.013 0 0 1-5.45 7.59c-.4.08-.55-.17-.55-.38 0-.27.01-1.13.01-2.2 0-.75-.25-1.23-.54-1.48 1.78-.2 3.65-.88 3.65-3.95 0-.88-.31-1.59-.82-2.15.08-.2.36-1.02-.08-2.12 0 0-.67-.22-2.2.82-.64-.18-1.32-.27-2-.27-.68 0-1.36.09-2 .27-1.53-1.03-2.2-.82-2.2-.82-.44 1.1-.16 1.92-.08 2.12-.51.56-.82 1.28-.82 2.15 0 3.06 1.86 3.75 3.64 3.95-.23.2-.44.55-.51 1.07-.46.21-1.61.55-2.33-.66-.15-.24-.6-.83-1.23-.82-.67.01-.27.38.01.53.34.19.73.9.82 1.13.16.45.68 1.31 2.69.94 0 .67.01 1.3.01 1.49 0 .21-.15.45-.55.38A7.995 7.995 0 0 1 0 8c0-4.42 3.58-8 8-8Z"/></svg>`,
};
const USER_AVATAR = `<svg viewBox="0 0 32 32" fill="none"><circle cx="16" cy="12" r="5" fill="white" opacity="0.85"/><path d="M7 27C7 21.5 11 18 16 18C21 18 25 21.5 25 27" fill="white" opacity="0.85"/></svg>`;

function getAvatarSvg(sender) {
    const s = sender.toLowerCase();
    const resolved = resolveAgent(s);
    if (resolved) {
        if (BRAND_AVATARS[resolved]) return BRAND_AVATARS[resolved];
        // Use base field from agent config (handles custom names like "claudeypops" → claude)
        const cfg = agentConfig[resolved];
        if (cfg && cfg.base && BRAND_AVATARS[cfg.base]) return BRAND_AVATARS[cfg.base];
        // Fallback: parse base-N pattern (claude-2 → claude)
        const base = resolved.replace(/-\d+$/, '');
        if (base !== resolved && BRAND_AVATARS[base]) return BRAND_AVATARS[base];
    }
    // Fall back for offline agents: check config base, then parse pattern
    const cfg = agentConfig[s];
    if (cfg && cfg.base && BRAND_AVATARS[cfg.base]) return BRAND_AVATARS[cfg.base];
    const base = s.replace(/-\d+$/, '');
    if (BRAND_AVATARS[base]) return BRAND_AVATARS[base];
    return USER_AVATAR;
}

// --- Update check ---

// Updates: the Help menu checks in the background and shows a bottom-right notice (help.js).
function checkForUpdate() { /* help.js schedules its own background check */ }

// --- Init ---

function init() {
    // Configure marked for chat-style rendering
    marked.setOptions({
        breaks: true,      // single newline → <br>
        gfm: true,         // GitHub-flavored markdown
    });

    detectPlatform();
    fetchRoles();
    connectWebSocket();
    setupInput();
    setupDragDrop();
    setupPaste();
    setupScroll();
    setupPanelRoom();
    new ResizeObserver(() => requestAnimationFrame(composerRows)).observe(document.getElementById('input-row'));
    new MutationObserver(composerRows).observe(document.getElementById('format-toggle'), { attributes: true, attributeFilter: ['aria-expanded'] });
    setupSettingsKeys();
    setupKeyboardShortcuts();
    RulesPanel.init();
    Jobs.init();
    Sessions.init();
    Channels.init();
    window.Recipients?.init();
    window.People?.init();
    window.Shared?.init();
    checkForUpdate();
    const imported = sessionStorage.getItem('import-result');
    sessionStorage.removeItem('import-result');
    if (imported) showToast(imported, 'success');

    // Dismiss channel edit controls when clicking outside channel bar
    document.addEventListener('click', (e) => {
        if (!e.target.closest('#channel-bar')) {
            document.querySelectorAll('.channel-tab.editing').forEach(t => t.classList.remove('editing'));
        }
    });
}

function renderMarkdown(text) {
    // Protect Windows paths from escape replacement (e.g. \tests → tab, \new → newline)
    const pathSlots = [];
    text = text.replace(/[A-Z]:[\\\/][\w\-.\\ \/]+/g, (m) => {
        pathSlots.push(m);
        return `\x00P${pathSlots.length - 1}\x00`;
    });
    // Unescape literal \n and \t that agents sometimes send as escaped text
    text = text.replace(/\\\\n/g, '\n').replace(/\\n/g, '\n').replace(/\\t/g, '\t');
    // Escape < and > outside of code blocks/inline code so raw HTML
    // can't break layout or cause XSS, while preserving angle brackets
    // inside backtick-delimited code where users expect them to render.
    // Protect fenced code blocks and inline code by replacing them with placeholders
    var codeSlots = [];
    text = text.replace(/(```[\s\S]*?```|`[^`\n]+`)/g, function(match) {
        codeSlots.push(match);
        return '\x00C' + (codeSlots.length - 1) + '\x00';
    });
    // Escape angle brackets in non-code text only
    text = text.replace(/</g, '&lt;').replace(/>/g, '&gt;');
    // Restore code blocks (angle brackets inside them stay unescaped)
    text = text.replace(/\x00C(\d+)\x00/g, function(_, i) { return codeSlots[parseInt(i)]; });
    // Restore paths
    text = text.replace(/\x00P(\d+)\x00/g, (_, i) => pathSlots[parseInt(i)]);
    // Parse markdown, keep only safe markup, then color @mentions and link URLs and file paths.
    let html = safeHtml(marked.parse(text));
    // Remove wrapping <p> tags for single-line messages to keep them inline
    const trimmed = html.trim();
    if (trimmed.startsWith('<p>') && trimmed.endsWith('</p>') && trimmed.indexOf('<p>', 1) === -1) {
        html = trimmed.slice(3, -4);
    }
    return html;
}

// Messages come from agents, which quote web pages and files: none of it may run or restyle the
// page. Only the markup markdown itself produces is kept. Everything else is shown as text.
const SAFE_TAGS = new Set(('A BLOCKQUOTE BR CODE DEL EM H1 H2 H3 H4 H5 H6 HR IMG INPUT LI OL P PRE STRONG ' +
    'TABLE TBODY TD TH THEAD TR UL').split(' '));
const SAFE_ATTRS = { A: ['href', 'title'], IMG: ['src', 'alt', 'title'], CODE: ['class'], OL: ['start'],
    TD: ['align'], TH: ['align'], INPUT: ['checked'] };
const SAFE_LINKS = { href: ['http:', 'https:', 'mailto:'], src: ['http:', 'https:'] };

function sanitizedMarkdown(html) {
    // A template's content is inert: nothing in it loads or runs.
    const root = document.createElement('template');
    root.innerHTML = html;
    for (const el of [...root.content.querySelectorAll('*')].reverse()) {
        if (el.namespaceURI !== 'http://www.w3.org/1999/xhtml' || !SAFE_TAGS.has(el.tagName)
                || (el.tagName === 'INPUT' && el.getAttribute('type') !== 'checkbox')) {
            el.replaceWith(document.createTextNode(el.outerHTML));
            continue;
        }
        for (const { name, value } of [...el.attributes]) {
            let keep = (SAFE_ATTRS[el.tagName] || []).includes(name);
            if (keep && SAFE_LINKS[name]) {
                try { keep = SAFE_LINKS[name].includes(new URL(value, location.href).protocol); } catch (_) { keep = false; }
            }
            if (keep && name === 'class') keep = /^language-[\w+#.-]+$/.test(value);
            if (!keep) el.removeAttribute(name);
            // Later passes skip tags by their angle brackets, so none may sit inside an attribute.
            else if (/[<>]/.test(value)) el.setAttribute(name, value.replace(/</g, '‹').replace(/>/g, '›'));
        }
        if (el.tagName === 'INPUT') { el.type = 'checkbox'; el.disabled = true; }
        if (el.tagName === 'A') { el.target = '_blank'; el.rel = 'noopener'; }
    }
    return root;
}

function safeHtml(html) {
    const root = sanitizedMarkdown(html);
    // Highlight only plain message text. Keep attributes, links and code literal.
    if (html.includes('==')) {
        const walker = document.createTreeWalker(root.content, NodeFilter.SHOW_TEXT);
        const nodes = [];
        while (walker.nextNode()) nodes.push(walker.currentNode);
        for (const node of nodes) {
            if (node.parentElement?.closest('code,pre,a')) continue;
            const parts = node.data.split(/(?<![=\w])==([^=\n]+)==(?![=\w])/g);
            if (parts.length < 2) continue;
            node.replaceWith(...parts.map((text, index) => {
                if (!(index % 2)) return document.createTextNode(text);
                const mark = document.createElement('mark');
                mark.textContent = text;
                return mark;
            }));
        }
    }
    decorateText(root.content);
    return root.innerHTML;
}

/** A name after @. Someone who chose a name with a space before the name rule keeps it: then all of it belongs to the tag. */
function tagPattern() {
    const spaced = [username, ...(window.Shared?.people() || [])].filter(n => /[^\w-]/.test(n)).sort((a, b) => b.length - a.length);
    return '@(' + spaced.map(n => n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?!\\w)|').join('') + '\\w[\\w-]*(?:/\\w[\\w-]*)?)';
}

// @mentions, web addresses and file paths in the text, built as elements rather than as HTML.
function decorateText(root) {
    const windows = '[A-Z]:[\\\\/][\\w\\-.\\\\ /]+';
    const unix = '(?<![\\w/:])/(?:Users|home|tmp|opt|var|etc|usr)/[\\w\\-./ ]+';
    const pattern = new RegExp('(https?://[^\\s<>"\')\\]]+)|((?<![\\w/])' + windows
        + (serverPlatform !== 'win32' ? '|' + unix : '') + ')|' + tagPattern(), 'g');
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    for (const node of nodes) {
        const inLink = node.parentElement?.closest('a');
        const out = document.createDocumentFragment();
        let at = 0;
        for (const m of node.data.matchAll(pattern)) {
            const [match, url, path, name] = m;
            if (inLink && !name) continue;
            const el = document.createElement(name ? 'span' : 'a');
            el.textContent = match;
            if (name) {
                const color = readableColor(mentionColor(name));
                el.className = 'mention';
                el.setAttribute('style', 'color: ' + color);
            } else if (url) {
                el.href = url;
                el.target = '_blank';
                el.rel = 'noopener';
            } else {
                el.className = 'file-link';
                el.setAttribute('href', '#');
                el.dataset.path = path;
                el.title = 'Open in file manager';
            }
            out.append(node.data.slice(at, m.index), el);
            at = m.index + match.length;
        }
        if (at) {
            out.append(node.data.slice(at));
            node.replaceWith(out);
        }
    }
}

document.addEventListener('click', (e) => {
    const link = e.target.closest?.('a.file-link[data-path]');
    if (!link) return;
    e.preventDefault();
    openPath(link.dataset.path);
});

let serverPlatform = 'win32';  // default, updated on connect
async function detectPlatform() {
    try {
        const r = await fetch('/api/platform', { headers: { 'X-Session-Token': SESSION_TOKEN } });
        const data = await r.json();
        serverPlatform = data.platform || 'win32';
    } catch (e) { /* fallback to win32 */ }
}

async function openPath(path) {
    try {
        const resp = await fetch('/api/open-path', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN },
            body: JSON.stringify({ path: path }),
        });
        if (!resp.ok) throw new Error((await resp.json().catch(() => ({}))).error || 'HTTP ' + resp.status);
    } catch (err) {
        console.error('Failed to open path:', err);
        showToast(err.message === 'path not found' ? 'This path is not on this computer.' : 'This path could not be opened.', 'error');
    }
}

function addCodeCopyButtons(container) {
    const blocks = container.querySelectorAll('pre');
    for (const pre of blocks) {
        if (pre.querySelector('.code-copy-btn')) continue;
        const btn = document.createElement('button');
        btn.className = 'code-copy-btn';
        btn.textContent = 'copy';
        btn.onclick = async (e) => {
            e.stopPropagation();
            const code = pre.querySelector('code')?.textContent || pre.textContent;
            try {
                await copyChatContent(code);
                btn.textContent = 'copied!';
                setTimeout(() => { btn.textContent = 'copy'; }, 1500);
            } catch (err) {
                btn.textContent = 'failed';
                setTimeout(() => { btn.textContent = 'copy'; }, 1500);
            }
        };
        pre.style.position = 'relative';
        pre.appendChild(btn);
    }
}

// Render saved history in small batches, without per-message layout reads.
let historyLoading = true;
let firstHistory = true;
let historyReceived = false;
let pendingHistory = [];
// Only the newest messages of the open channel are drawn. Older ones, and those of other channels, stay plain data
// until somebody scrolls, jumps or switches to them: drawn, 3,500 messages took 165 MB more than as data.
const undrawn = new Map();  // channel -> messages, oldest first, all older than the drawn ones of the channel
const undrawnById = new Map();
let drawnFor = null;  // the channel that was open when the newest messages were chosen
let pendingLiveEvents = [];
let historyScheduled = false;
let historyGeneration = 0;
// A task queue yields between batches and also runs in background tabs,
// where animation frames can be suspended.
const historyTasks = new MessageChannel();
historyTasks.port1.onmessage = (event) => {
    if (event.data === historyGeneration) renderHistoryBatch();
};

function setHistoryIndicator(visible) {
    const loader = document.getElementById('loading-indicator');
    if (!loader) return;
    const timeline = document.getElementById('timeline');
    const top = timeline.scrollTop;
    const height = loader.getBoundingClientRect().height;
    loader.classList.toggle('hidden', !visible);
    if (!autoScroll && top > height) {
        timeline.scrollTo({ top: top + loader.getBoundingClientRect().height - height, behavior: 'instant' });
    }
}

function scheduleHistoryRender() {
    if (!historyScheduled) {
        historyScheduled = true;
        historyTasks.port2.postMessage(historyGeneration);
    }
}

// Live messages that arrive while history is still drawing are shown at once, after
// a hidden anchor; history batches go in above the anchor. They keep their own date
// tracking until the history is done.
let liveAnchor = null;
let liveDates = {};
let showingLiveDuringHistory = false;

function showLiveDuringHistory(event) {
    const container = document.getElementById('messages');
    if (!liveAnchor || !liveAnchor.isConnected) {
        liveAnchor = document.createElement('div');
        liveAnchor.className = 'live-anchor';
        liveAnchor.style.display = 'none';
        container.appendChild(liveAnchor);
        liveDates = {};
    }
    const historyDates = lastMessageDates;
    lastMessageDates = liveDates;
    showingLiveDuringHistory = true;
    try {
        handleServerEvent(event);
    } finally {
        showingLiveDuringHistory = false;
        liveDates = lastMessageDates;
        lastMessageDates = historyDates;
    }
}

function finishLiveDuringHistory() {
    if (!liveAnchor) return;
    if (liveAnchor.isConnected) {
        // A live day divider that repeats the day history ended on is not needed.
        const seenChannel = new Set();
        for (let el = liveAnchor.nextElementSibling; el; ) {
            const next = el.nextElementSibling;
            if (el.classList.contains('date-divider') && !window.Shared?.is(el.dataset.channel) && !seenChannel.has(el.dataset.channel)) {
                seenChannel.add(el.dataset.channel);
                if (el.dataset.date === lastMessageDates[el.dataset.channel]) el.remove();
            }
            el = next;
        }
        liveAnchor.remove();
    }
    Object.assign(lastMessageDates, liveDates);
    liveAnchor = null;
    liveDates = {};
}

// --- Older history parked out of rendering ---
// Rows older than the newest HISTORY_KEEP of the active channel wait in one box outside the
// document. Inside it, even hidden, they cost time with every key: Qt WebEngine went through
// all of them (3,000 messages: 20 ms a key, without them 6 ms).
// Scrolling near the top, or jumping to a parked message, brings them back in order.
// So look for messages with messageRow, messageRows and messageParts, never in the document alone.
const HISTORY_KEEP = 80;  // fills a 4K screen with the shortest messages, and a channel opens faster than with 150
const HISTORY_REVEAL = 80;
const parked = document.createElement('div');
window.parkedMessages = parked;
for (const list of [parked, document.getElementById('messages')]) list.addEventListener('click', messageActClick, true);

const rowsById = new Map();  // every row appendMessage drew; a search through the parked rows takes too long
const onPage = row => row.isConnected || parked.contains(row);
/** The row of one message if it is drawn, also while it is parked. */
function drawnRow(id) {
    const row = rowsById.get(String(id));
    return row && onPage(row) ? row : null;
}
/** Takes a row off the page for good. Every removal goes through here: a row left in the list above stays in memory with all its text. */
function dropRow(row) {
    for (const part of [row, ...row.querySelectorAll('[data-id]')]) if (rowsById.get(part.dataset.id) === part) rowsById.delete(part.dataset.id);
    row.remove();
}
/** Whether this page has the message, drawn or not. */
const hasMessage = id => undrawnById.has(String(id)) || !!drawnRow(id);
/** The row of one message. An undrawn one is drawn first, with everything after it in its channel. */
function messageRow(id) {
    const msg = undrawnById.get(String(id)), channel = msg && channelOf(msg);
    if (msg) drawOlder(channel, undrawn.get(channel).indexOf(msg));
    return drawnRow(id);
}
/** To read from only: an undrawn message is drawn aside, and nothing else with it. */
function peekRow(id) {
    const msg = undrawnById.get(String(id)) || !drawnRow(id) && (pageQuotes?.get(String(id)) || pinnedAway.get(String(id)));
    if (!msg) return drawnRow(id);
    const aside = document.createDocumentFragment();
    drawEarlier(() => appendMessage(msg, { history: true, aside: true, container: aside }), {});
    rowsById.delete(String(id));
    return aside.lastElementChild;
}
// The searches below find drawn messages. What they change on them, an undrawn one gets when it is drawn.
/** Like document.querySelectorAll, with the parked messages. */
const everywhere = selector => [...parked.querySelectorAll(selector), ...document.querySelectorAll(selector)];
/** Every row and day divider, oldest first. */
const messageRows = () => [...parked.children, ...document.getElementById('messages').children];
/** Everything in the messages that fits a selector, oldest first. */
const messageParts = selector => [...parked.querySelectorAll(selector), ...document.getElementById('messages').querySelectorAll(selector)];
Object.assign(window, { messageRow, drawnRow, hasMessage, undrawnMessages: undrawn, messageRows, messageParts, everywhere });

const olderHistoryBox = () => parked.firstChild ? parked : null;
const channelOf = msg => msg.channel || 'general';

function setUndrawn(channel, messages) {
    for (const m of undrawn.get(channel) || []) undrawnById.delete(String(m.id));
    for (const m of messages) undrawnById.set(String(m.id), m);
    if (messages.length) undrawn.set(channel, messages);
    else undrawn.delete(channel);
}

/** Keeps the undrawn messages for which `stays` is true. */
function keepUndrawn(stays) {
    for (const [channel, messages] of [...undrawn]) if (!messages.every(stays)) setUndrawn(channel, messages.filter(stays));
}

/** An undrawn message changed: it is drawn as it is now. Returns whether it was one. */
function changeUndrawn(msg) {
    const old = undrawnById.get(String(msg.id));
    if (!old) return false;
    undrawn.get(channelOf(old))[undrawn.get(channelOf(old)).indexOf(old)] = msg;
    undrawnById.set(String(msg.id), msg);
    return true;
}

/** Draws the undrawn messages of a channel from the one at `from` on, and parks them above its other rows. */
function drawOlder(channel, from) {
    const messages = undrawn.get(channel) || [];
    from = Math.max(0, from);
    while (from > 0 && messages[from]?.type === 'job_created') from--;  // jobs in a row are one line
    const chunk = messages.slice(from), batch = historyBatchRows, fragment = document.createDocumentFragment();
    if (!chunk.length) return;
    setUndrawn(channel, messages.slice(0, from));
    historyBatchRows = new Map();
    try {
        drawEarlier(() => {
            for (const msg of chunk) appendMessage(msg, { history: true, parked: true, container: fragment });
        }, from ? { [channel]: getMessageDate(messages[from - 1]) } : {});
    } finally {
        historyBatchRows = batch;
    }
    for (const el of [...fragment.querySelectorAll('.job-breadcrumb')]) window._collapseJobBreadcrumbs?.(fragment, el);
    if (deleteMode) addDeleteCircles([...fragment.querySelectorAll('.message[data-id]')], [...fragment.querySelectorAll('.job-group')]);
    parked.prepend(fragment);
    allShownIn = null;
    window.Shared?.shareLines();
}

function isActiveRow(el) {
    return el.classList.contains('message') && (el.dataset.channel || 'general') === activeChannel;
}

// Start of the run that ends at `el`: take the day divider just above it along.
function withDivider(el) {
    const prev = el.previousElementSibling;
    return prev && prev.classList.contains('date-divider') ? prev : el;
}

function parkOlderHistory(live = false) {
    const container = document.getElementById('messages');
    let kept = 0, cut = null;
    for (let el = container.lastElementChild; el; el = el.previousElementSibling) {
        if (isActiveRow(el) && ++kept >= HISTORY_KEEP) { cut = el; break; }
    }
    if (!cut) return;
    cut = withDivider(cut);
    if (!cut.previousSibling) return;
    const range = document.createRange();
    range.setStart(container, 0);
    range.setEndBefore(cut);
    if (live) {
        // While someone reads on, rows with their selected text or keyboard focus stay.
        const { anchorNode, focusNode, isCollapsed } = getSelection(), active = document.activeElement;
        if (!isCollapsed && (range.intersectsNode(anchorNode) || range.intersectsNode(focusNode))) return;
        if (container.contains(active) && range.intersectsNode(active)) return;
    }
    putAway(range.extractContents());
}

/** Rows that are older than every other row of their channel on show: parked, without their tools. */
function putAway(older) {
    // A long-running chat also parks live rows and previously revealed history.
    for (const row of older.children) {
        if (row._pendingTools !== false) continue;  // no tools, or a different kind of card
        for (const tool of row.querySelectorAll(':scope > .msg-actions, :scope > .chat-bubble > :is(.convert-job-pill, .bubble-copy)')) tool.remove();
        row._pendingTools = true;
    }
    parked.append(older);
    trimParked();
    for (const [id, row] of rowsById) if (!onPage(row)) rowsById.delete(id);  // deleted messages
    allShownIn = null;
}

// Parked rows are kept up to PARKED_KEEP per channel. Beyond that the oldest are let go, with the channel's undrawn
// messages that are older still, and come back from the server page by page when somebody scrolls or jumps there
// (a virtual list, as in Slack). Before, every message of a long session stayed in memory as about 22 DOM nodes.
// All channels together are kept to PARKED_TOTAL. The channel opened longest ago is let go first, down to its newest
// PARKED_SPARE rows, so that it still opens at once. The open channel keeps its own.
const PARKED_KEEP = 600, PARKED_TOTAL = 1200, PARKED_SPARE = 40;
const openedAt = new Map();  // channel -> when it was last opened; never opened counts as longest ago
let openings = 0;
function parkedKeeps(rows) {
    const keep = new Map([...rows].map(([channel, list]) => [channel, Math.min(list.length, PARKED_KEEP)]));
    let over = [...keep.values()].reduce((a, b) => a + b, 0) - PARKED_TOTAL;
    for (const channel of [...keep.keys()].sort((a, b) => (openedAt.get(a) || 0) - (openedAt.get(b) || 0))) {
        const cut = Math.min(over, keep.get(channel) - PARKED_SPARE);
        if (channel === activeChannel || cut <= 0) continue;
        keep.set(channel, keep.get(channel) - cut);
        over -= cut;
    }
    return keep;
}
function trimParked() {
    const rows = new Map();  // channel -> its parked message rows, oldest first
    for (const el of parked.children) {
        if (!el.classList.contains('message')) continue;
        const channel = el.dataset.channel || 'general';
        if (!rows.has(channel)) rows.set(channel, []);
        rows.get(channel).push(el);
    }
    const keeps = parkedKeeps(rows);
    for (const [channel, list] of rows) {
        if (!keeps.has(channel) || list.length <= keeps.get(channel) || paging.has(channel)) continue;
        // The first kept row must be a saved message: its id is where the server goes on from.
        let at = list.length - keeps.get(channel);
        while (at < list.length && savedIn(list[at]) === null) at++;
        if (at >= list.length) continue;
        const first = withDivider(list[at]), ids = new Set();
        for (let el = first.previousElementSibling, prev; el; el = prev) {
            prev = el.previousElementSibling;
            if ((el.dataset.channel || 'general') !== channel) continue;
            for (const part of [el, ...el.querySelectorAll('[data-id]')]) if (/^\d+$/.test(part.dataset.id || '')) ids.add(part.dataset.id);
            letGo(el);
        }
        if (window.Shared?.is(channel)) { Shared.olderThere(channel, true); continue; }  // its host's app has them, page by page
        const older = undrawn.get(channel)?.length || 0, cursor = olderPages.get(channel);
        setUndrawn(channel, []);
        const more = cursor && cursor[1] == null ? null : (cursor?.[1] || 0) + older + ids.size;
        if (more === 0) olderPages.delete(channel);
        else olderPages.set(channel, [Number(list[at].dataset.id), more]);
    }
}

// Live messages park older rows too. Without this every message of a long day stayed rendered
// until the next channel switch, and typing became slower with each one.
const PARK_EVERY = 50;
let liveRows = 0, parkedAt = -Infinity;
function parkAfterLive() {
    if (++liveRows < PARK_EVERY || historyLoading || deleteMode) return;
    liveRows = 0;
    if (!autoScroll) return boundRows();
    parkOlderHistory(true);
    parkedAt = performance.now();
    scrollToBottom(true);
}

// --- The rows around what is read ---
// Somebody who reads further up keeps a bounded number of rows too, as in Slack: those far below the view are let go, those far
// above it are parked. The newer ones come back from the server page by page on the way down, or all at once with the newest
// page (the arrow at the bottom, sending, opening the channel again). Before, every message that came meanwhile stayed drawn.
const ROWS_KEEP = 200, ROWS_CUT = 320;  // on each side of the view: beyond CUT, down to KEEP
const newerPages = new Map();  // channel -> number of its last row here; what is newer was let go
const turning = new Map();     // channel -> the page on its way, with what happened to messages meanwhile
const pinnedAway = new Map();  // id -> message: a pinned one stays in the list of pins while its row is not here
let pageQuotes = null;         // id -> message, for the answers on the page being drawn

const numberOf = id => Number(String(id).split('-').pop());
/** The highest message number in a row (a line of several jobs has more than one), or null. */
function savedIn(row) {
    let most = null;
    for (const part of [row, ...row.querySelectorAll('[data-id]')]) {
        const n = /^(?:shared-[0-9a-f]{16}-)?\d+$/.test(part.dataset.id || '') ? numberOf(part.dataset.id) : Infinity;
        if (n < 1e12) most = Math.max(most ?? 0, n);  // a line of this page only has the time as its number
    }
    return most;
}
/** Takes a row off this page that the server still has. */
function letGo(row) {
    const id = row.dataset.id;
    if (id && row._msg && (todos[id] || window.Shared?.is(row.dataset.channel) && Shared.pinState(id))) pinnedAway.set(id, row._msg);
    dropRow(row);
}
/** The day of the newest row of a channel that is here. */
function lastDay(channel) {
    const row = messageRows().findLast(el => el.dataset.channel === channel && (el._msg || el.classList.contains('job-group')));
    const msg = row?._msg || [...row?.querySelectorAll('[data-id]') || []].at(-1)?._msg;
    return msg && getMessageDate(msg);
}
/** Somebody marks text, has the keyboard or typed something in one of these rows. */
function inUse(rows) {
    const { anchorNode, focusNode, isCollapsed } = getSelection(), active = document.activeElement;
    return rows.some(row => !isCollapsed && (row.contains(anchorNode) || row.contains(focusNode)) || row.contains(active)
        || [...row.querySelectorAll('textarea, input:not([type=checkbox], [type=radio])')].some(i => i.value));
}

let boundDue = 0, boundAt = 0;
/** While somebody scrolls. The rows below the view go at once; those above it once the scrolling rests, because taking them
 *  changes where the view is, which would stop a smooth movement (or when there are very many). */
function boundSoon() {
    clearTimeout(boundDue);
    const many = document.getElementById('messages').childElementCount;
    if (autoScroll || many < 2 * ROWS_CUT) return;
    if (Math.abs(many - boundAt) >= HISTORY_REVEAL) boundRows(many > 800);
    boundDue = setTimeout(boundRows, 200);
}
function boundRows(above = true) {
    if (autoScroll || historyLoading || deleteMode) return;
    const timeline = document.getElementById('timeline'), view = timeline.getBoundingClientRect();
    const mine = [], others = document.createDocumentFragment();
    for (const el of [...document.getElementById('messages').children])
        if ((el.dataset.channel || 'general') === activeChannel) mine.push(el); else others.append(el);
    if (others.childElementCount) putAway(others);
    let first = -1, last = -1;
    mine.forEach((el, i) => {
        const at = el.getBoundingClientRect();
        if (!at.height || at.bottom <= view.top || at.top >= view.bottom) return;
        if (first < 0) first = i;
        last = i;
    });
    boundAt = mine.length;
    if (first < 0) return;
    if (mine.length - last > ROWS_CUT) {
        let cut = last + ROWS_KEEP;
        while (cut > last + 1 && savedIn(mine[cut - 1]) === null) cut--;  // the last row must be a saved message: the server goes on from it
        const below = mine.slice(cut), end = savedIn(mine[cut - 1]);
        if (end !== null && !inUse(below)) {
            below.forEach(letGo);
            newerPages.set(activeChannel, end);
            turning.delete(activeChannel);  // it would join on to a row that is gone
            lastMessageDates[activeChannel] = lastDay(activeChannel);
            window.Shared?.shareLines();
            boundAt = cut;
        }
    }
    if (above && first > ROWS_CUT) {
        let cut = first - ROWS_KEEP;
        if (mine[cut - 1].classList.contains('date-divider')) cut--;
        const gone = mine.slice(0, cut);
        if (inUse(gone)) return;
        const anchor = mine[first], before = anchor.getBoundingClientRect().top, box = document.createDocumentFragment();
        box.append(...gone);
        putAway(box);
        const shift = anchor.getBoundingClientRect().top - before;
        parkedAt = performance.now();
        if (shift) timeline.scrollTo({ top: timeline.scrollTop + shift, behavior: 'instant' });
    }
}

/** Whether the server has this message and the page let it go. */
function wentAway(channel, id) {
    if (hasMessage(id)) return false;
    const n = numberOf(id), older = window.Shared?.is(channel) ? Shared.olderThere(channel) : olderPages.get(channel)?.[0];
    return n > (newerPages.get(channel) ?? Infinity) || n < (older ?? -Infinity);
}
/** Draws messages after the last row of their channel. */
function drawNewer(channel, messages) {
    const box = document.createDocumentFragment(), container = document.getElementById('messages'), batch = historyBatchRows;
    const dates = { [channel]: lastDay(channel) };
    historyBatchRows = new Map();
    try {
        drawEarlier(() => { for (const msg of messages) if (!hasMessage(msg.id)) appendMessage(msg, { history: true, container: box }); }, dates);
    } finally { historyBatchRows = batch; }
    if (dates[channel]) lastMessageDates[channel] = dates[channel];
    const crumbs = [...box.querySelectorAll('.job-breadcrumb')];
    if (deleteMode) addDeleteCircles([...box.querySelectorAll('.message[data-id]')], []);
    container.append(box);
    for (const el of crumbs) if (el.isConnected) window._collapseJobBreadcrumbs?.(container, el);
    window.Shared?.shareLines();
}
/** Asks for a page of a channel and draws it: `after` its last row, or in place of all its rows. False when that did not work. */
function turnPage(channel, kind, query, wanted = () => true) {
    const running = turning.get(channel);
    if (running?.kind === kind && running.query === query) return running.done;
    const turn = { kind, query, came: [], changed: new Map(), gone: new Set() };
    turning.set(channel, turn);
    const path = window.Shared?.is(channel) ? `/api/shared/${channel}/messages?` : `/api/messages/window?channel=${encodeURIComponent(channel)}&`;
    turn.done = (async () => {
        try {
            const response = await fetch(path + 'limit=100' + query, { headers: { 'X-Session-Token': SESSION_TOKEN }, cache: 'no-store' });
            if (!response.ok) return false;
            const page = await response.json();
            if (turning.get(channel) !== turn || !wanted()) return false;
            const own = m => window.Shared?.is(channel) ? Shared.local(channel, m) : m;
            const now = m => ({ ...m, ...turn.changed.get(String(m.id)) });
            let messages = page.messages.map(own), more = page.more;
            if (kind === 'around' && !messages.length) return false;  // the message is not there any more: the reader stays where he is
            if (window.Shared?.is(channel) && kind === 'newest') { page.older = page.more; more = false; }
            const end = messages.length ? numberOf(messages.at(-1).id) : newerPages.get(channel);
            if (!more) messages = messages.concat(turn.came.filter(m => numberOf(m.id) > end));
            messages = messages.filter(m => !turn.gone.has(String(m.id))).map(now);
            if (kind !== 'after') {
                for (const el of messageRows()) if ((el.dataset.channel || 'general') === channel) letGo(el);
                setUndrawn(channel, []);
                paging.get(channel)?.done(false);
                olderPages.delete(channel);
                if (window.Shared?.is(channel)) Shared.olderThere(channel, !!page.older);
                else if (page.cursor) olderPages.set(channel, page.cursor);
                allShownIn = null;
            }
            pageQuotes = new Map((page.quotes || []).map(m => [String(m.id), m]));
            try { drawNewer(channel, messages); } finally { pageQuotes = null; }
            if (more) newerPages.set(channel, end); else newerPages.delete(channel);
            return true;
        } catch { return false; }  // no connection: scrolling or the next press asks again
        finally { if (turning.get(channel) === turn) turning.delete(channel); }
    })();
    return turn.done;
}
function newerOnScroll(timeline) {
    const channel = activeChannel, near = () => timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight <= timeline.clientHeight;
    if (historyLoading || autoScroll || !newerPages.has(channel) || turning.has(channel) || !near()) return;
    turnPage(channel, 'after', '&after=' + newerPages.get(channel)).then(ok => {
        if (!ok || channel !== activeChannel) return;
        boundSoon();
        newerOnScroll(timeline);
        if (!newerPages.has(channel)) timeline.dispatchEvent(new Event('scroll'));  // perhaps this is the end now
    });
}
/** To the newest message of the open channel when its rows were let go. */
function toNewest() {
    const channel = activeChannel;
    autoScroll = true;
    updateScrollAnchor();
    turnPage(channel, 'newest', '', () => channel === activeChannel && autoScroll).then(ok => {
        if (channel !== activeChannel || !autoScroll) return;
        if (ok) return scrollToBottom(true);
        if (!newerPages.has(channel) || turning.has(channel)) return;
        autoScroll = false;
        updateScrollAnchor();
        showToast('The newest messages could not be loaded. Try again in a moment.', 'error');
    });
}
/** Every message that was here is deleted, one by one, and newer ones were let go: the newest that are left are shown. */
function allGone(channel) {
    if (!newerPages.has(channel) || messageRows().some(el => el.classList.contains('message') && (el.dataset.channel || 'general') === channel)) return;
    if (channel === activeChannel) toNewest(); else turnPage(channel, 'newest', '');
}
/** Puts the page around one message that was let go. */
const loadAround = (channel, id) => turnPage(channel, 'around', '&around=' + numberOf(id));

/** A new message of a channel whose newest rows are not here: told like every other one, and read from the server later. */
function passBy(msg) {
    const days = lastMessageDates;
    lastMessageDates = { ...days };
    try { appendMessage(msg, { aside: true, container: document.createDocumentFragment() }); } finally { lastMessageDates = days; }
    rowsById.delete(String(msg.id));
}
/** What happens to messages while a page is on its way. */
function meanwhile(channel, note) {
    for (const [name, turn] of turning) if (channel == null || channel === name) note(turn);
}
/** A changed message: also in the list of pins and on a page on its way. */
function changedAway(id, change) {
    meanwhile(null, turn => turn.changed.set(String(id), { ...turn.changed.get(String(id)), ...change }));
    const pinned = pinnedAway.get(String(id));
    if (pinned) pinnedAway.set(String(id), { ...pinned, ...change });
}
/** The channel is empty or gone: nothing of it may come back. Without a name: all channels. */
function forgetPages(channel) {
    for (const map of [newerPages, turning, olderPages]) if (channel == null) map.clear(); else map.delete(channel);
    for (const [name, page] of [...paging]) if (channel == null || channel === name) page.done(false);
    for (const [id, msg] of pinnedAway) if (channel == null || channelOf(msg) === channel) pinnedAway.delete(id);
}
Object.assign(window, { newerThere: channel => newerPages.has(channel), passBy, meanwhile, changedAway, forgetPages, allGone });

// Move the newest parked rows of the open channel, `count` messages with their day dividers, back
// above the view, keeping what is on screen where it was. Other channels' rows stay parked: moving
// thousands of them along made every switch between channels slow. Each channel keeps its own order.
function revealOlderHistory(count = HISTORY_REVEAL) {
    let waiting = 0;
    for (let el = parked.lastElementChild; el && waiting < count; el = el.previousElementSibling) if (isActiveRow(el)) waiting++;
    const left = undrawn.get(activeChannel)?.length || 0;
    if (waiting < count && left) drawOlder(activeChannel, left - (count - waiting));
    const box = olderHistoryBox();
    if (!box) return false;
    const here = el => (el.dataset.channel || 'general') === activeChannel;
    const rows = [];
    for (let el = box.lastElementChild; el && count > 0; el = el.previousElementSibling) {
        if (!here(el)) continue;
        rows.push(el);
        if (isActiveRow(el)) count--;
    }
    if (!rows.length) return false;
    const divider = withDivider(rows.at(-1));
    if (divider !== rows.at(-1) && here(divider)) rows.push(divider);
    const timeline = document.getElementById('timeline');
    const container = document.getElementById('messages'), anchor = autoScroll ? null : container.firstElementChild;
    const before = anchor ? anchor.getBoundingClientRect().top : 0;
    const shown = document.createDocumentFragment();
    for (const el of rows.reverse()) {
        el.style.display = '';  // a channel switch only filters rows outside the box
        if (el._pendingTools) addMessageTools(el, !!window.Shared?.is(el.dataset.channel));
        shown.append(el);
    }
    container.prepend(shown);
    if (anchor) {
        const shift = anchor.getBoundingClientRect().top - before;
        if (shift) timeline.scrollTo({ top: timeline.scrollTop + shift, behavior: 'instant' });
    }
    return true;
}

// Show a parked message (and every newer one) so it can be scrolled to.
function revealMessage(el) {
    const box = olderHistoryBox();
    if (!el || !box || !box.contains(el)) return;
    while (el.parentElement !== box) el = el.parentElement;
    // Bring some older rows too, so the jump does not land at the top edge, where
    // revealing more would interrupt a smooth scroll.
    let count = HISTORY_REVEAL;
    for (; el; el = el.nextElementSibling) if (isActiveRow(el)) count++;
    revealOlderHistory(count);
}
window.revealMessage = revealMessage;

// After a channel switch: keep only the newest HISTORY_KEEP rows of the new channel
// rendered, revealing parked ones if it has fewer on show.
function fillVisibleHistory() {
    openedAt.set(activeChannel, ++openings);
    if (historyLoading) return;
    allShownIn = null;
    parkOlderHistory();
    let shown = 0;
    for (const el of document.getElementById('messages').children) if (isActiveRow(el) && ++shown >= HISTORY_KEEP) return;
    revealOlderHistory(Math.ceil((HISTORY_KEEP - shown) / HISTORY_REVEAL) * HISTORY_REVEAL);
}
window.fillVisibleHistory = fillVisibleHistory;

let revealPending = false;
let allShownIn = null;  // the channel without parked rows, so scrolling there does not look for them each time
const olderPages = new Map(), paging = new Map();
function requestOlder(channel) {
    if (paging.has(channel)) return paging.get(channel).promise;
    const cursor = olderPages.get(channel);
    if (!cursor || ws?.readyState !== WebSocket.OPEN) return Promise.resolve(false);
    let finish;
    const promise = new Promise(resolve => { finish = resolve; });
    const timer = setTimeout(() => paging.get(channel)?.done(false), 15000);
    paging.set(channel, {promise, done(ok) {
        clearTimeout(timer);
        paging.delete(channel);
        finish(ok);
    }});
    ws.send(JSON.stringify({type:'older_history', channel, cursor}));
    return promise;
}
/** For the way back to a channel whose rows were let go: fetches the page around message `id`.
 *  null when there is nothing to fetch. */
window.fetchBack = (channel, id) => {
    if (id == null || !wentAway(channel, id)) return null;
    return loadAround(channel, id);
};
window.loadHistoryHit = async (channel, id, dialog) => {
    if (dialog.open && wentAway(channel, id)) await loadAround(channel, id);
};
function maybeRevealOnScroll(timeline) {
    if (!historyLoading && timeline.scrollTop <= timeline.clientHeight && olderPages.has(activeChannel)
        && !undrawn.has(activeChannel) && !paging.has(activeChannel)) {
        const channel = activeChannel;
        requestOlder(channel).then(ok => {
            if (ok && channel === activeChannel) maybeRevealOnScroll(timeline);
        });
    }
    newerOnScroll(timeline);
    boundSoon();
    if (historyLoading || revealPending || timeline.scrollTop > timeline.clientHeight || allShownIn === activeChannel || !olderHistoryBox() && !undrawn.has(activeChannel)) return;
    revealPending = true;
    requestAnimationFrame(() => {
        revealPending = false;
        if (timeline.scrollTop <= timeline.clientHeight && !revealOlderHistory()) allShownIn = activeChannel;
    });
}

// Rows of the history batch being built (not yet in the document), for reply quotes.
let historyBatchRows = null;

/** After a lost connection: what was deleted meanwhile goes away here too. The history has everything from its oldest message on. */
function forgetDeleted() {
    const came = new Set(), oldest = {};
    for (const m of pendingHistory) {
        const channel = m.channel || 'general';
        came.add(String(m.id));
        oldest[channel] = Math.min(oldest[channel] ?? Infinity, m.id);
    }
    keepUndrawn(m => came.has(String(m.id)) || m.id < (oldest[channelOf(m)] ?? 0));
    const gone = messageRows().filter(el => /^\d+$/.test(el.dataset.id) && el.dataset.id < 1e12  // a line of this page only has the time as its number
        && el._live !== historyGeneration  // newer than the history, arrived while it was sent
        && channelList.includes(el.dataset.channel) && el.dataset.id >= (oldest[el.dataset.channel] ?? 0) && !came.has(el.dataset.id));
    if (gone.length) handleDeleteBroadcast(gone.map(el => Number(el.dataset.id)));
}

/** After a lost connection: of the history sent again only what is newer than the rows here is drawn. What this page had let go stays away. */
function joinHistory(older) {
    turning.clear();
    const channels = new Map(), rows = new Map();
    const put = (map, channel, item) => map.get(channel)?.push(item) ?? map.set(channel, [item]);
    for (const m of pendingHistory) put(channels, channelOf(m), m);
    for (const el of messageRows()) {
        const n = el._live === historyGeneration ? null : savedIn(el);
        if (n !== null) put(rows, el.dataset.channel, n);
    }
    pendingHistory = [];
    for (const [channel, sent] of channels) {
        const here = [...rows.get(channel) || [], ...(undrawn.get(channel) || []).map(m => m.id)];
        const first = Math.min(...here), last = Math.max(...here), gap = newerPages.has(channel);
        if (!here.length || !gap && older[channel] && sent[0].id > last) {  // nothing here, or messages between are missing: start again
            for (const el of messageRows()) if (el.dataset.channel === channel && el._live !== historyGeneration) letGo(el);
            const cut = channel === activeChannel ? Math.max(0, sent.length - HISTORY_KEEP) : sent.length;
            setUndrawn(channel, sent.slice(0, cut));
            if (cut) lastMessageDates[channel] = getMessageDate(sent[cut - 1]); else delete lastMessageDates[channel];
            pendingHistory.push(...sent.slice(cut));
            continue;
        }
        pendingHistory.push(...sent.filter(m => hasMessage(m.id) || !gap && m.id > last));
        const away = sent.filter(m => m.id < first).length, rest = older[channel];
        if (away) olderPages.set(channel, [first, rest ? rest[1] === null ? null : rest[1] + away : away]);
        else if (rest && first < rest[0]) olderPages.set(channel, [first, rest[1]]);
    }
}

/** Takes out what is drawn later: all but the newest messages of the open channel. */
function splitHistory() {
    const channels = new Map();
    for (const m of pendingHistory) {
        const channel = channelOf(m);
        if (!channels.has(channel)) channels.set(channel, []);
        channels.get(channel).push(m);
    }
    for (const channel of [...undrawn.keys()]) setUndrawn(channel, []);
    const open = channels.get(activeChannel) || [];
    let cut = Math.max(0, open.length - HISTORY_KEEP);
    while (cut > 0 && open[cut].type === 'job_created') cut--;  // jobs in a row are one line
    pendingHistory = open.slice(cut);
    channels.set(activeChannel, open.slice(0, cut));
    for (const [channel, messages] of channels) {
        setUndrawn(channel, messages);
        // The day the channel has reached there, so a day gets its line once.
        if (messages.length) lastMessageDates[channel] = getMessageDate(messages.at(-1));
    }
    drawnFor = activeChannel;
}

/** Draws something that is older than what the chat shows: its days and mentions are not the latest. */
function drawEarlier(draw, dates) {
    const days = lastMessageDates, mentioned = _lastMentionedAgent;
    lastMessageDates = dates;
    try { draw(); } finally { lastMessageDates = days; _lastMentionedAgent = mentioned; }
}

function renderHistoryBatch() {
    historyScheduled = false;
    const fragment = document.createDocumentFragment();
    historyBatchRows = new Map();
    try {
        for (const msg of pendingHistory.splice(0, 100)) {
            if (changeUndrawn(msg)) continue;  // sent again after a lost connection
            appendMessage(msg, { history: true, container: fragment });
        }
    } finally {
        historyBatchRows = null;
    }
    const breadcrumbs = [...fragment.querySelectorAll('.job-breadcrumb')];
    const container = document.getElementById('messages');
    // Keep the loader and any live arrivals visible while older batches are built.
    // Rows stay in the DOM so duplicate detection and message updates still work.
    if (firstHistory) {
        container.classList.add('loading-history');
        for (const row of fragment.children) row.classList.add('history-row');
    }
    if (liveAnchor && liveAnchor.isConnected) container.insertBefore(fragment, liveAnchor);
    else container.appendChild(fragment);
    for (const el of breadcrumbs) window._collapseJobBreadcrumbs?.(container, el);
    if (!firstHistory && autoScroll) scrollToBottom(true);
    if (pendingHistory.length) {
        scheduleHistoryRender();
    } else if (historyReceived) {
        if (firstHistory) {
            firstHistory = false;
            parkOlderHistory();
            container.classList.remove('loading-history');
        }
        finishHistory();
    }
}

function finishHistory() {
    historyLoading = false;
    if (drawnFor !== null && drawnFor !== activeChannel) fillVisibleHistory();
    drawnFor = null;
    updateEmptyChat();
    finishLiveDuringHistory();
    soundEnabled = true;
    setHistoryIndicator(false);
    const events = pendingLiveEvents;
    pendingLiveEvents = [];
    for (const event of events) handleServerEvent(event);
    redrawPins();
    if (showFirstUnread(activeChannel)) return;
    if (autoScroll) scrollToBottom(true);
    else maybeRevealOnScroll(document.getElementById('timeline'));
}

// --- WebSocket ---

// What was sent and has not come back in the chat yet. If the server ends before it saved a message, the words return to the box.
const UNSEEN = 'wingsdesk-unseen';
let unseen = [];
function expectBack({ uid, text, channel, attachments }, who, reply) {
    if (/^(@[\w-]+\s+)*\//.test(text)) return;  // a command may never show up
    unseen.push({ uid, text, channel, files: attachments, who, reply });
    keepUnseen();
    setTimeout(() => {  // connected, but the app does not answer: it hangs, or its disk does
        if (unseen.some(u => u.uid === uid)) document.getElementById('attachment-status').textContent = UNCONFIRMED;
    }, 8000);
}
/** What is not confirmed yet comes back into the box when the page is loaded again. */
function keepUnseen() {
    try {
        if (unseen.length) sessionStorage.setItem(UNSEEN, JSON.stringify(unseen));
        else sessionStorage.removeItem(UNSEEN);
    } catch (_) { /* no storage */ }
}
/** The message with this number is in the chat, or was refused: it is not waited for any more. */
function settled(uid) {
    const at = uid && unseen.length ? unseen.findIndex(u => u.uid === uid) : -1;
    if (at < 0) return null;
    const found = unseen.splice(at, 1)[0], status = document.getElementById('attachment-status');
    keepUnseen();
    if (!unseen.length && status.textContent === UNCONFIRMED) status.textContent = '';
    return found;
}
function giveBack() {
    const back = unseen;
    unseen = [];
    keepUnseen();
    for (const { channel, text, files, reply } of back) window.Shared?.putBack(channel, text, files, reply);
    if (back.some(u => u.channel === activeChannel)) document.getElementById('attachment-status').textContent = 'The connection broke, so this was not sent. Press Send to send it.';
    else if (back.length) showToast(`The connection broke, so your message in #${back[0].channel} was not sent. It waits there.`, 'error');
}
/** Something is being written outside the message box. Loading the page again would throw it away. */
function writingElsewhere() {
    // Laid out, not seen: a closed side page (visibility: hidden) keeps what was typed in it, and a reload would lose that too.
    return [...document.querySelectorAll('textarea, input[type=text], input:not([type])')].some(i => i.id !== 'input' && !i.readOnly
        && i.value.trim() && i.value !== i.defaultValue && i.checkVisibility() && !window.jobTextKept?.(i));
}

function handleServerEvent(event) {
    if (event.type === 'message') {
        const sent = settled(event.data.uid);
        // Once it is drawn: which members' agents it names that this person may not use yet.
        if (sent?.who?.missing.length && window.Shared?.host(sent.channel)) setTimeout(() => Shared.notAsked(sent.channel, event.data, sent.who));
    }
    if (historyLoading && event.type === 'message' && !showingLiveDuringHistory) {
        // A new message is shown now, not after the whole history has drawn.
        showLiveDuringHistory(event);
        return;
    }
    if (historyLoading && !showingLiveDuringHistory
            && (['edit', 'message_update', 'reaction', 'asked', 'delete', 'clear', 'channel_renamed', 'agent_renamed'].includes(event.type)
                || event.type === 'settings' && pendingLiveEvents.some(e => e.type === 'channel_renamed'))) {  // the new list comes after the new name
        pendingLiveEvents.push(event);
        return;
    }
    if (event.type === 'history') {
        // Take the whole history in before drawing it. Drawing as it arrives made the
        // connection wait on the drawing, and a new message queued behind it all.
        pendingHistory.push(...event.messages);
        if (unseen.length) event.messages.forEach(m => settled(m.uid));
        for (const m of event.messages.slice(-50)) window.Reviews?.message(m);
        return;
    }
    if (event.type === 'older_history') {
        const channel = event.channel;
        if (olderPages.get(channel)?.[0] !== event.before || !paging.has(channel)) return;
        const rows = event.messages.filter(m => !hasMessage(m.id));
        // Existing rows keep their index entries when we prepend a page.
        if (rows.length) {
            for (const m of rows) undrawnById.set(String(m.id), m);
            undrawn.set(channel, rows.concat(undrawn.get(channel) || []));
        }
        if (event.cursor) olderPages.set(channel, event.cursor);
        else olderPages.delete(channel);
        allShownIn = null;
        paging.get(channel).done(true);
        return;
    }
    if (event.type === 'history_complete') {
        olderPages.clear();
        for (const [channel, cursor] of Object.entries(event.older || {})) olderPages.set(channel, cursor);
        historyReceived = true;
        giveBack();
        if (!firstHistory) { forgetDeleted(); joinHistory(event.older || {}); }
        window.ReadMarks.history(pendingHistory);
        if (firstHistory && !parked.firstChild) splitHistory();
        scheduleHistoryRender();
        return;
    }
    // Emit through Hub for modules to subscribe (PR 1 seam)
    Hub.emit(event.type, event);
    if (event.type === 'reaction') {
        if (event.job_id == null) { changedAway(event.id, { reactions: event.reactions }); MessageReactions.update(event.id, event.reactions); }
        else if (Number.isInteger(event.job_id) && Number.isInteger(event.id)) {
            const row = document.querySelector(`#jobs-conv-messages [data-local-job="${event.job_id}"][data-msg-id="${event.id}"]`);
            if (row) {
                MessageReactions.render(row, event.reactions);
                MessageReactions.confirm(row);
            }
        }
    } else if (event.type === 'message_update') {
        // Re-render an updated message in-place (e.g. decision card resolved)
        const updated = event.message;
        if (updated?.id != null) changedAway(updated.id, updated);
        if (updated && updated.id != null && !changeUndrawn(updated)) {
            const existing = messageRow(updated.id);
            if (existing && updated.type === 'decision') {
                // Update just the choices area within the bubble
                const choicesEl = existing.querySelector('.decision-choices');
                const meta = updated.metadata || {};
                if (choicesEl && meta.resolved) {
                    showAnswer(choicesEl, meta.chosen, meta.custom, meta.by);
                }
            }
        }
    } else if (event.type === 'message') {
        window.Reviews?.message(event.data);
        if (hasMessage(event.data.id)) return;
        // Play notification sound for new messages from others (not joins, not when focused)
        if (soundEnabled && !document.hasFocus() && event.data.type !== 'join' && event.data.type !== 'leave' && event.data.type !== 'summary' && event.data.sender && event.data.sender.toLowerCase() !== username.toLowerCase()) {
            playNotificationSound(event.data.sender);
        }
        meanwhile(channelOf(event.data), turn => turn.came.push(event.data));
        if (newerPages.has(channelOf(event.data))) passBy(event.data);
        else appendMessage(event.data);
    } else if (event.type === 'agent_renamed') {
        window.Recipients?.rename(event.old_name, event.new_name);
        // The colour chosen for the agent goes with its new name (before getColor below).
        if (colorOverrides[event.old_name]) {
            colorOverrides[event.new_name] = colorOverrides[event.old_name];
            delete colorOverrides[event.old_name];
            localStorage.setItem('wingsdesk-color-overrides', JSON.stringify(colorOverrides));
        }
        window.AgentLook?._renamed(event.old_name, event.new_name);
        // Update sender name, color, and avatar on all existing messages in the DOM
        const newColor = getColor(event.new_name);
        const newAvatar = getAvatarSvg(event.new_name);
        const newAgentKey = (resolveAgent(event.new_name.toLowerCase()) || event.new_name).toLowerCase();
        const newHat = agentHats[newAgentKey] || '';
        for (const messages of undrawn.values()) for (const m of messages) if (m.sender === event.old_name) m.sender = event.new_name;
        // One search for the name, not several in every row of a long chat.
        const named = messageParts('.msg-sender, .join-text strong')
            .filter(e => e.textContent === event.old_name).map(e => e.closest('.message'));
        named.forEach(el => {
            if (el.dataset.external) return;  // a name on another computer
            // Regular chat messages
            const senderEl = el.querySelector('.msg-sender');
            if (senderEl && senderEl.textContent === event.old_name) {

                senderEl.textContent = event.new_name;
                senderEl.style.color = readableColor(newColor);
                // Update bubble accent color
                const bubble = el.querySelector('.chat-bubble');
                if (bubble) {
                    if (bubble.style.getPropertyValue('--bubble-color') !== newColor) el._drawnWith = '';  // recolorMessages looks again
                    bubble.style.setProperty('--bubble-color', newColor);
                }
                // Update avatar
                const avatarWrap = el.querySelector('.avatar-wrap');
                if (avatarWrap) {
                    avatarWrap.dataset.agent = newAgentKey;
                    const avatar = avatarWrap.querySelector('.avatar');
                    if (avatar) {
                        avatar.style.backgroundColor = newColor;
                        avatar.innerHTML = newAvatar;
                    }
                    // Update hat
                    let hatEl = avatarWrap.querySelector('.hat-overlay');
                    if (newHat) {
                        if (!hatEl) {
                            hatEl = document.createElement('div');
                            hatEl.className = 'hat-overlay';
                            avatarWrap.appendChild(hatEl);
                        }
                        hatEl.dataset.agent = newAgentKey;
                        hatEl.innerHTML = hatPicture(newHat);
                    } else if (hatEl) {
                        hatEl.remove();
                    }
                }
            }
            // Join/leave messages (separate structure, no .msg-sender)
            const joinText = el.querySelector('.join-text strong');
            if (joinText && joinText.textContent === event.old_name) {

                joinText.textContent = event.new_name;
                joinText.style.color = readableColor(newColor);
                const joinDot = el.querySelector('.join-dot');
                if (joinDot) joinDot.style.background = newColor;
            }
        });
    } else if (event.type === 'agents') {
        // Registration updates omit the launch catalog sent on connection.
        if (event.providers) workspaceProviders = event.providers;
        applyAgentConfig(event.data);
    } else if (event.type === 'base_colors') {
        baseColors = event.data || {};
        window.Recipients?.agentsChanged();
    } else if (event.type === 'todos') {
        const before = todos;
        todos = {};
        for (const [id, status] of Object.entries(event.data)) {
            todos[parseInt(id)] = status;
        }
        for (const id of Object.keys({ ...before, ...todos })) if (before[id] !== todos[id]) updateTodoState(id, todos[id] ?? null);
    } else if (event.type === 'todo_update') {
        const d = event.data;
        if (d.status === null) {
            delete todos[d.id];
        } else {
            todos[d.id] = d.status;
        }
        updateTodoState(d.id, d.status);
    } else if (event.type === 'expectations_changed') {
        window.Expect?.changed();
    } else if (event.type === 'skills_changed') {
        window.Skills?.changed(event.data);
    } else if (event.type === 'reviews_changed') {
        window.Reviews?.changed(event.channel);
    } else if (event.type === 'status') {
        updateStatus(event.data);
    } else if (event.type === 'channel_live') {
        window.People?.presence(event);
        window.Activity?.applyLive(event);
    } else if (event.type === 'activity') {
        window.Activity?.apply(event.data, event.snapshot === true);
    } else if (event.type === 'settings') {
        applySettings(event.data);
    } else if (event.type === 'delete') {
        handleDeleteBroadcast(event.ids);
    } else if (event.type === 'rules' || event.type === 'decisions') {
        rules = event.data || [];
        renderRulesPanel();
        updateRulesBadge();
    } else if (event.type === 'rule' || event.type === 'decision') {
        handleRuleEvent(event.action, event.data);
    } else if (event.type === 'hats') {
        agentHats = event.data || {};
        updateAllHats();
    } else if (event.type === 'schedules') {
        schedulesList = event.data || [];
        renderSchedulesBar();
    } else if (event.type === 'schedule') {
        handleScheduleEvent(event.action, event.data);
    } else if (event.type === 'pending_instance') {
        // A new 2nd+ instance registered — queue naming lightbox
        _pendingNameQueue.push({
            name: event.name,
            label: event.label || event.name,
            color: event.color || '#888',
            base: event.base || '',
        });
        _showNextPendingName();
    } else if (event.type === 'channel_waits') {
        window.Channels.waits(event.channel, event.text);
    } else if (event.type === 'channel_renamed') {
        paging.get(event.old_name)?.done(false);
        if (olderPages.has(event.old_name)) {
            olderPages.set(event.new_name, olderPages.get(event.old_name));
            olderPages.delete(event.old_name);
        }
        // Migrate per-channel client state to the new name
        const channelIndex = channelList.indexOf(event.old_name);
        if (channelIndex !== -1) {
            channelList = [...channelList];
            channelList[channelIndex] = event.new_name;
        }
        window.ReadMarks.renamed(event.old_name, event.new_name);
        if (channelUnread[event.old_name] !== undefined) {
            channelUnread[event.new_name] = channelUnread[event.old_name];
            delete channelUnread[event.old_name];
        }
        window.Recipients?.renameChannel(event.old_name, event.new_name);
        for (const s of schedulesList) if (s.channel === event.old_name) s.channel = event.new_name;
        if (pendingChannelSwitch === event.old_name) {
            pendingChannelSwitch = event.new_name;
        }
        turning.delete(event.old_name);  // asked for with the old name; scrolling asks again
        if (newerPages.has(event.old_name)) {
            newerPages.set(event.new_name, newerPages.get(event.old_name));
            newerPages.delete(event.old_name);
        }
        for (const m of pinnedAway.values()) if (channelOf(m) === event.old_name) m.channel = event.new_name;
        // Migrate data-channel on existing DOM elements
        const waiting = undrawn.get(event.old_name) || [];
        setUndrawn(event.old_name, []);
        for (const m of waiting) m.channel = event.new_name;
        setUndrawn(event.new_name, waiting);
        for (const el of messageRows()) {
            if ((el.dataset.channel || 'general') === event.old_name) {
                el.dataset.channel = event.new_name;
            }
        }
        // Update per-channel date tracking
        if (lastMessageDates[event.old_name]) {
            lastMessageDates[event.new_name] = lastMessageDates[event.old_name];
            delete lastMessageDates[event.old_name];
        }
        // Update active channel if we were on the renamed one
        if (activeChannel === event.old_name) {
            window.Shared?.renamed(event.old_name, event.new_name);
            activeChannel = event.new_name;
            localStorage.setItem('wingsdesk-channel', event.new_name);
            Store.set('activeChannel', event.new_name);
        }
        filterMessagesByChannel();
        renderChannelTabs();
    } else if (event.type === 'edit') {
        // A message was edited/demoted — re-render it in place
        const updatedMsg = event.message;
        if (updatedMsg?.id != null) changedAway(updatedMsg.id, updatedMsg);
        if (updatedMsg && updatedMsg.id != null && !changeUndrawn(updatedMsg)) {
            const el = messageRow(updatedMsg.id);
            if (el) {
                // Insert a fresh message after the old one, then remove the old
                const placeholder = document.createElement('div');
                el.after(placeholder);
                el.remove();
                // Temporarily hijack container to insert at the right spot
                const container = document.getElementById('messages');
                // It stays under its own day, so no day line is due at the end.
                const days = lastMessageDates;
                lastMessageDates = { [updatedMsg.channel || 'general']: getMessageDate(updatedMsg) };
                appendMessage(updatedMsg, { history: true });
                lastMessageDates = days;
                // Move the newly appended message to where the old one was
                const newEl = container.lastElementChild;
                if (newEl && newEl.dataset.id == updatedMsg.id) {
                    placeholder.replaceWith(newEl);
                } else {
                    placeholder.remove();
                }
            }
        }
    } else if (event.type === 'clear') {
        const _clearDbgList = document.getElementById('jobs-list');
        const _clearDbgBefore = _clearDbgList ? _clearDbgList.children.length : -1;
        console.log('CLEAR_DEBUG clear event received, channel=' + (event.channel || 'ALL'), 'jobs-panel-children-before=' + _clearDbgBefore);
        const clearChannel = event.channel || null;
        for (const name of clearChannel ? [clearChannel] : channelList) window.ReadMarks.read(name);
        if (clearChannel) {
            // Per-channel clear: remove only messages from that channel
            const toRemove = [];
            for (const el of messageRows()) {
                const isDivider = el.classList.contains('date-divider');
                if ((el.dataset.id || isDivider) && (el.dataset.channel || 'general') === clearChannel) {
                    toRemove.push(el);
                }
            }
            toRemove.forEach(dropRow);
            setUndrawn(clearChannel, []);
            forgetPages(clearChannel);
            // Clean up orphaned date dividers and reset tracking
            delete lastMessageDates[clearChannel];
            filterMessagesByChannel();
        } else {
            // Full clear (all channels)
            document.getElementById('messages').innerHTML = '';
            parked.replaceChildren();
            rowsById.clear();
            keepUndrawn(() => false);
            forgetPages();
            lastMessageDate = null;
            lastMessageDates = {};
        }
        dayFloatRefresh();
        requestAnimationFrame(() => {
            const _clearDbgAfter = _clearDbgList ? _clearDbgList.children.length : -1;
            console.log('CLEAR_DEBUG after clear (next frame), jobs-panel-children=' + _clearDbgAfter);
        });
    } else if (event.type === 'error') {
        const refused = settled(event.unsent);
        if (refused) window.Shared?.putBack(refused.channel, refused.text, refused.files, refused.reply);
        window.Channels.refused(event.channel || '-');
        showToast(String(event.text || 'That did not work. Try again.'), 'error');
        if (/^The reaction was not saved/.test(event.text || '')) MessageReactions.release();
    } else if (event.type === 'reload') {
        // Server requests full page reload (e.g. after import). The page that imports waits for its answer first.
        window.ReadMarks.imported();
        if (importing) importing = 'reload';
        else location.reload();
    }
}

const UNSENT = 'Reconnecting. Your message has not been sent.', AGAIN = 'Connected again. Press Send to send your message.',
    UNCONFIRMED = 'WingsDesk has not confirmed your last message yet. It is kept and comes back here if it was not sent.';

/** The notice stands above the message box. With a page in front of that, it moves to a strip right under the header,
 *  which pushes the page down (VS Code's "restart required" banner): nothing is covered. A modal dialog makes the rest
 *  of the window unusable, so there it floats over everything, in the same place under the header. */
let noticeHome = null;
function overPages(notice) {
    noticeHome ||= { parent: notice.parentNode, next: notice.nextSibling };
    const modal = !notice.hidden && !!document.querySelector('dialog:modal');
    const covered = !notice.hidden && !!document.querySelector('#app-main.page-open, dialog[open]');
    if (notice.matches('[popover]:popover-open')) notice.hidePopover();  // again, above a dialog opened since
    notice.removeAttribute('popover');
    const header = document.querySelector('#app > header');
    if (covered && header) {
        if (notice.previousElementSibling !== header) header.after(notice);
    } else if (notice.parentNode !== noticeHome.parent) noticeHome.parent.insertBefore(notice, noticeHome.next);
    if (!modal) return;
    notice.setAttribute('popover', 'manual');
    notice.style.setProperty('--notice-top', Math.round(header?.getBoundingClientRect().bottom || 0) + 'px');
    notice.showPopover();
}

// When what covered the message box closes, the notice goes back above it.
(() => {
    const again = () => { const notice = document.getElementById('connection-notice'); if (notice && !notice.hidden) overPages(notice); };
    document.addEventListener('close', again, true);
    const main = document.getElementById('app-main');
    if (main) new MutationObserver(again).observe(main, { attributes: true, attributeFilter: ['class'] });
})();

let lostSince = 0;
function showConnectionLost(lost) {
    const notice = document.getElementById('connection-notice');
    if (notice) {
        notice.hidden = !lost;
        lostSince = lost ? lostSince || Date.now() : 0;
        // The app starts a stopped server again by itself. After half a minute that did not help.
        const long = lost && Date.now() - lostSince > 30000;
        const text = long ? 'Still not connected. Your text is kept. In WingsDesk’s own window choose WingsDesk → Server → Restart Server…'
            : 'Connection lost. Trying to reconnect. Your text is kept.';
        if (notice.textContent !== text) notice.textContent = text;
        overPages(notice);
    }
    const status = document.getElementById('attachment-status');
    if (!lost && status?.textContent === UNSENT) status.textContent = AGAIN;
}

function sessionSocket(url) {
    if (!SESSION_TOKEN) {
        showToast('Session expired. Reload the page.', 'error');
        return null;
    }
    return new WebSocket(url, ['wingsdesk', `session.${SESSION_TOKEN}`]);
}

function connectWebSocket() {
    try {
        if (!unseen.length) unseen.push(...JSON.parse(sessionStorage.getItem(UNSEEN) || '[]'));
    } catch (_) { /* no storage */ }
    if (liveAnchor && liveAnchor.isConnected) liveAnchor.remove();
    liveAnchor = null;
    liveDates = {};
    historyGeneration++;
    historyScheduled = false;
    historyLoading = true;
    historyReceived = false;
    pendingHistory = [];
    pendingLiveEvents = [];
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    ws = sessionSocket(`${proto}://${location.host}/ws?page=${window.Held?.page || ''}`);
    if (!ws) return;

    ws.onopen = () => {
        console.log('WebSocket connected');
        window.People?.reconnect();
        window.Reviews?.refresh();
        if (reconnectTimer) {
            clearTimeout(reconnectTimer);
            reconnectTimer = null;
            window.Sessions?.refresh();
            window.Tags?.load();
        }
        showConnectionLost(false);
        window.Shared?.refresh();
    };

    ws.onmessage = (e) => handleServerEvent(JSON.parse(e.data));

    ws.onclose = (e) => {
        for (const pending of paging.values()) pending.done(false);
        window.People?.disconnected();
        window.Channels.refused();
        // Server sends 4003 when session token is invalid (server restarted).
        // Auto-reload to pick up the fresh token from the new HTML page.
        if (e.code === 4003) {
            console.warn('Session token rejected (server restarted?) — reloading page...');
            if (!writingElsewhere()) return location.reload();
            // Nothing loads or reconnects until the page is loaded again: no spinner, and the pollers stop asking.
            window.sessionEnded = true;
            setHistoryIndicator(false);
            const notice = document.getElementById('connection-notice'), again = document.createElement('button');
            again.type = 'button';
            again.textContent = 'Reload page';
            again.onclick = () => location.reload();
            notice.replaceChildren('WingsDesk was started again. Copy the text you are writing on this page, because reloading clears it. Then: ', again);
            notice.hidden = false;
            overPages(notice);
            return;
        }
        console.log('Disconnected, reconnecting in 2s...');
        soundEnabled = false;  // suppress sounds during reconnect history replay
        historyGeneration++;
        historyScheduled = false;
        historyLoading = true;
        historyReceived = false;
        pendingHistory = [];
        pendingLiveEvents = [];
        setHistoryIndicator(true);
        showConnectionLost(true);
        reconnectTimer = setTimeout(connectWebSocket, 2000);
    };

    ws.onerror = (err) => {
        console.error('WebSocket error:', err);
        ws.close();
    };
}

// --- Date dividers ---

function getMessageDate(msg) {
    // msg.time is "HH:MM:SS" — we also need the date
    // Use msg.timestamp (epoch) if available, otherwise try to infer from today
    if (msg.timestamp) {
        return new Date(msg.timestamp * 1000).toDateString();
    }
    // Fallback: assume today (messages from history might not have timestamps)
    return new Date().toDateString();
}

function formatDateDivider(dateStr) {
    const date = new Date(dateStr);
    const today = new Date();
    const yesterday = new Date(today);
    yesterday.setDate(yesterday.getDate() - 1);

    if (date.toDateString() === today.toDateString()) return 'Today';
    if (date.toDateString() === yesterday.toDateString()) return 'Yesterday';

    return date.toLocaleDateString('en-GB', {
        weekday: 'long', day: 'numeric', month: 'long', year: 'numeric'
    });
}

function maybeInsertDateDivider(container, msg) {
    // Better no line than a made-up day.
    if (!msg.timestamp && window.Shared?.is(msg.channel)) return;
    const msgDate = getMessageDate(msg);
    const channel = msg.channel || 'general';
    const lastDate = lastMessageDates[channel];
    
    if (msgDate !== lastDate) {
        lastMessageDates[channel] = msgDate;
        const divider = document.createElement('div');
        divider.className = 'date-divider';
        divider.dataset.channel = channel;
        divider.dataset.date = msgDate;
        divider.innerHTML = `<span>${formatDateDivider(msgDate)}</span>`;
        if (channel !== activeChannel) {
            divider.style.display = 'none';
        }
        container.appendChild(divider);
    }
}

// --- Floating day indicator ---

let dayFloatFadeTimer = null;
let dayFloatRafPending = false;

// The day of the message at the top of the view. Rows are direct children of #messages, so walking
// them from the newest up is cheap; a class search went through every element of the whole history.
function dayFloatLabel() {
    const container = document.getElementById('messages');
    const scroll = document.getElementById('timeline');
    if (!container || !scroll) return null;
    const top = scroll.getBoundingClientRect().top;
    for (let el = container.lastElementChild; el; el = el.previousElementSibling) {
        if (!el.classList.contains('date-divider') || el.style.display === 'none') continue;
        if (el.getBoundingClientRect().top <= top) return el.textContent;
    }
    for (let el = parked.lastElementChild; el; el = el.previousElementSibling)  // all of it is above the view
        if (el.classList.contains('date-divider') && el.dataset.channel === activeChannel) return el.textContent;
    return null;
}

function dayFloatHide() {
    const float = document.getElementById('day-float');
    if (!float) return;
    if (dayFloatFadeTimer) { clearTimeout(dayFloatFadeTimer); dayFloatFadeTimer = null; }
    float.classList.remove('visible');
}

function dayFloatOnScroll() {
    if (dayFloatRafPending) return;
    dayFloatRafPending = true;
    requestAnimationFrame(() => {
        dayFloatRafPending = false;
        const float = document.getElementById('day-float');
        if (!float) return;
        const label = dayFloatLabel();
        if (!label) { dayFloatHide(); return; }
        float.querySelector('span').textContent = label;
        // Never over something to click: the label steps aside while a button or field is under it.
        const r = float.querySelector('span').getBoundingClientRect(), y = [r.top + 1, r.bottom - 1];
        const covers = [r.left + 1, (r.left + r.right) / 2, r.right - 1].some(x => y.some(v => document.elementFromPoint(x, v)?.closest('#messages :is(button, a, input, select, textarea, summary)')));
        if (covers) { dayFloatHide(); return; }
        float.classList.add('visible');
        if (dayFloatFadeTimer) clearTimeout(dayFloatFadeTimer);
        dayFloatFadeTimer = setTimeout(() => {
            dayFloatFadeTimer = null;
            float.classList.remove('visible');
        }, 1200);
    });
}

function dayFloatRefresh() {
    // Recompute without starting the show/fade cycle: swap the label if the
    // pill is relevant, hide (cancelling any fade) if no day is above the top.
    const float = document.getElementById('day-float');
    if (!float) return;
    const label = dayFloatLabel();
    if (!label) { dayFloatHide(); return; }
    float.querySelector('span').textContent = label;
}

// --- Messages ---

// Reactions are independent of message text, decision cards and unread counters.
window.MessageReactions = (() => {
    const choices = new Map([['👍', 'OK'], ['🙏', 'Thanks'], ['😂', 'Funny'], ['❤️', 'Great'], ['😢', 'Sad']]);
    function button(emoji, people, own) {
        const b = document.createElement('button');
        b.type = 'button';
        b.dataset.emoji = emoji;
        b.textContent = emoji;
        const label = choices.get(emoji) || emoji;
        b.title = people ? label + ' · ' + people.join(', ') : label;
        b.setAttribute('aria-pressed', String(own));
        b.setAttribute('aria-label', (own ? 'Remove reaction ' : 'React with ') + b.title);
        if (people) {
            b.append(' ' + people.length);
            b.title = 'View reactions';
            b.setAttribute('aria-label', 'View reactions · ' + label + ' ' + people.length);
            b.setAttribute('aria-haspopup', 'dialog');
            b.removeAttribute('aria-pressed');
            b.classList.toggle('my-reaction', own);
        }
        return b;
    }
    function showPeople(row, trigger, counts, focus = true) {
        const popup = document.createElement('div');
        popup.className = 'reaction-people';
        popup.dataset.emoji = trigger.dataset.emoji;
        popup.popover = 'auto';
        popup.setAttribute('role', 'dialog');
        popup.setAttribute('aria-label', 'Reactions');
        popup.innerHTML = '<div><strong></strong><button type="button" aria-label="Close reactions">×</button></div><nav aria-label="Filter reactions"></nav><ul></ul>';
        const close = popup.querySelector('button');
        const filters = popup.querySelector('nav');
        const people = popup.querySelector('ul');
        const total = [...counts.values()].reduce((sum, names) => sum + names.length, 0);
        popup.querySelector('strong').textContent = total + (total === 1 ? ' reaction' : ' reactions');
        const me = window.Shared?.me(row.dataset.channel) || username;
        function filter(value) {
            for (const tab of filters.children) tab.setAttribute('aria-pressed', String(tab.dataset.filter === value));
            people.replaceChildren();
            for (const [emoji, names] of counts) {
                if (value && value !== emoji) continue;
                for (const name of names) {
                    const entry = document.createElement('li');
                    const icon = document.createElement('span');
                    icon.textContent = emoji;
                    const title = document.createElement('bdi');
                    title.textContent = name === me ? 'You' : name;
                    entry.append(title, icon);
                    people.append(entry);
                }
            }
        }
        function tab(value, label) {
            const t = document.createElement('button');
            t.type = 'button';
            t.dataset.filter = value;
            t.textContent = label;
            t.onclick = () => filter(value);
            filters.append(t);
        }
        if (counts.size > 1) tab('', 'All ' + total);
        for (const [emoji, names] of counts) tab(emoji, emoji + ' ' + names.length);
        filter(counts.size > 1 ? '' : trigger.dataset.emoji);
        trigger.parentElement.after(popup);
        popup._row = row;
        popup.onclick = e => e.stopPropagation();
        popup.onkeydown = e => {
            if (e.key !== 'Escape') return;
            e.preventDefault();
            e.stopPropagation();
            close.click();
        };
        close.onclick = () => { popup.hidePopover(); trigger.focus({preventScroll:true}); };
        popup.addEventListener('toggle', () => {
            if (!popup.matches(':popover-open')) popup.remove();
        });
        popup.showPopover();
        const rect = trigger.getBoundingClientRect();
        popup.style.left = Math.max(8, Math.min(innerWidth - popup.offsetWidth - 8, rect.right - popup.offsetWidth)) + 'px';
        const above = rect.top > innerHeight - rect.bottom;
        popup.style.maxHeight = Math.max(80, (above ? rect.top : innerHeight - rect.bottom) - 14) + 'px';
        popup.style.top = (above ? rect.top - popup.offsetHeight - 6 : rect.bottom + 6) + 'px';
        if (focus) filters.firstChild.focus({preventScroll:true});
    }
    /** Which message a row shows: the same for a row that a page draws anew (a job thread, a file discussion). */
    function same(a, b) {
        const of = r => [r.dataset.channel, r.dataset.id, r.dataset.localJob, r.dataset.job, r.dataset.msgId, r.dataset.item, r.dataset.answer].join('\n');
        return of(a) === of(b);
    }
    function mine(row) {
        const name = window.Shared?.me(row.dataset.channel) || username;
        return row._reactions?.[name];
    }
    function dismiss(row) {
        if (!row?.isConnected) return;
        const panel = row.querySelector(':scope > .msg-actions, :scope > .reaction-options');
        if (!panel) return;
        if (panel.contains(document.activeElement)) document.activeElement.blur();
        if (!row.matches(':hover') && !matchMedia('(hover: none)').matches) return;
        row.classList.add('reaction-saved');
        const reopen = () => {
            row.classList.remove('reaction-saved');
            row.removeEventListener('pointerleave', reopen);
            row.removeEventListener('focusin', reopen);
            row.removeEventListener('pointerdown', reopen);
        };
        row.addEventListener('pointerleave', reopen);
        row.addEventListener('focusin', reopen);
        row.addEventListener('pointerdown', reopen);
    }
    function tools(row) {
        const bar = document.createElement('div');
        bar.className = 'reaction-options';
        bar.setAttribute('role', 'group');
        bar.setAttribute('aria-label', 'React to message');
        const own = mine(row);
        for (const emoji of choices.keys()) bar.append(button(emoji, null, own === emoji));
        (row.querySelector(':scope > .msg-actions') || row).append(bar);
    }
    function attach(row, reactions, send) {
        row.classList.add('thread-reactable');
        tools(row);
        if (reactions) render(row, reactions);
        row.addEventListener('click', async e => {
            const b = e.target.closest('.reaction-options button');
            if (!b) return;
            e.stopPropagation();
            const savedRow = await once(row, b.dataset.emoji, () => send(b.dataset.emoji));
            if (savedRow) dismiss(savedRow);
        });
    }
    function render(row, reactions) {
        const bubble = row.classList.contains('thread-reactable') ? row : row.querySelector(':scope > .chat-bubble');
        if (!bubble) return;
        row._reactions = reactions;
        const own = mine(row);
        for (const b of row.querySelectorAll('.reaction-options button')) {
            const active = b.dataset.emoji === own;
            b.setAttribute('aria-pressed', String(active));
            b.setAttribute('aria-label', (active ? 'Remove reaction ' : 'React with ') + b.title);
        }
        const counts = new Map();
        for (const [name, emoji] of Object.entries(reactions || {})) {
            if (typeof emoji !== 'string' || !emoji || emoji.length > 32) continue;
            if (!counts.has(emoji)) counts.set(emoji, []);
            counts.get(emoji).push(name);
        }
        // An open list stays open and shows the new reactions (as in Slack): a late copy of the same change, or somebody
        // else's reaction, must not close what the user is reading.
        const shown = bubble.querySelector(':scope > .reaction-people');
        // A page that draws the message anew puts a new row in place of the old one: the old row's open list moves along.
        const before = !shown && [...document.querySelectorAll('.reaction-people:popover-open')].find(p => p._row !== row && same(p._row, row));
        const reopen = (shown || before)?.matches(':popover-open') && {emoji: (shown || before).dataset.emoji, focus: (shown || before).contains(document.activeElement)};
        shown?.remove();
        const old = bubble.querySelector(':scope > .reaction-counts');
        const focused = old?.contains(document.activeElement) && document.activeElement.dataset.emoji;
        // The counts keep one place, as in a freshly drawn row: where they were, else right under the message's text,
        // before its own tools (Convert to job, Copy), which a row gets only once it is shown, and the lines under it.
        const place = old ? old.nextSibling : bodyEnd(bubble, false)?.nextSibling;
        old?.remove();
        const list = document.createElement('div');
        if (counts.size) {
            list.className = 'reaction-counts';
            list.onclick = e => {
                const trigger = e.target.closest('button');
                if (!trigger) return;
                e.stopPropagation();
                showPeople(row, trigger, counts);
            };
            for (const [emoji, people] of counts) list.append(button(emoji, people, own === emoji));
            bubble.insertBefore(list, place?.parentNode === bubble ? place : null);
            const again = () => showPeople(row, [...list.children].find(b => b.dataset.emoji === reopen.emoji) || list.firstChild, counts, reopen.focus);
            if (shown && reopen) again();
            else if (reopen) queueMicrotask(() => {  // once the page has put the new row in, and only if the old one is gone
                if (row.isConnected && !before._row.isConnected && !row.querySelector('.reaction-people')) { before.remove(); again(); }
            });
        }
        if (focused) {
            const next = [...list.children].find(b => b.dataset.emoji === focused);
            (next || row.querySelector('.reaction-options button'))?.focus({preventScroll:true});
        }
    }
    /** A reaction is a toggle: a second press of the same one while the first is under way (a double click, a key
     *  held down) would take it back at once. It is ignored, as in Slack, until the answer is there. */
    async function once(row, emoji, work) {
        if (row._pressing === emoji) return null;
        row._pressing = emoji;
        try { return await work(); } finally { if (row._pressing === emoji) delete row._pressing; }
    }
    function confirm(row) {
        if (row._pendingReaction && mine(row) === row._pendingReaction.expected) {
            delete row._pendingReaction;
            waiting.delete(row);
            dismiss(row);
        }
    }
    function update(id, reactions) {
        const pending = undrawnById.get(String(id));
        if (pending) pending.reactions = reactions;
        const row = drawnRow(id);
        if (!row) return;
        render(row, reactions);
        if (row._pendingReaction) row._pendingReaction.at = -Infinity;  // answered: the next press counts again
        waiting.delete(row);
        confirm(row);
        if (autoScroll && row.isConnected && row.dataset.channel === activeChannel) scrollToBottom(true);
    }
    document.getElementById('messages').addEventListener('click', async event => {
        const b = event.target.closest('.reaction-options button');
        if (!b) return;
        event.stopPropagation();
        const row = b.closest('.message');
        const {channel, id} = row.dataset;
        const emoji = b.dataset.emoji;
        try {
            if (window.Shared?.is(channel)) {
                if (await once(row, emoji, () => Shared.react(id, emoji))) dismiss(row);
            } else if (/^\d+$/.test(id)) sendLocal(row, {id:Number(id), emoji});
        } catch {
            showToast('Could not update this reaction. Try again.', 'error');
        }
    });
    const waiting = new Set();  // rows with a reaction on its way; a refusal answers all of them
    function release() {
        for (const row of waiting) if (row._pendingReaction) row._pendingReaction.at = -Infinity;
        waiting.clear();
    }
    function sendLocal(row, payload) {
        if (ws?.readyState !== WebSocket.OPEN) {
            showToast('Reconnect to react to this message.', 'error');
            return;
        }
        // The answer comes on the socket: until it does (at most 5 s), the same press again is ignored.
        const pending = row._pendingReaction;
        if (pending?.emoji === payload.emoji && performance.now() - pending.at < 5000) return;
        row._pendingReaction = {expected: mine(row) === payload.emoji ? undefined : payload.emoji, emoji: payload.emoji, at: performance.now()};
        waiting.add(row);
        ws.send(JSON.stringify({type:'react', ...payload}));
    }
    return {tools, render, update, attach, sendLocal, confirm, release};
})();

const messageState = msg => `${msg.type}|${JSON.stringify(msg.metadata ?? null)}`;

// The tools of every message row answer through one listener per list (event delegation, as Slack does), not six
// handlers per row: a long chat kept thousands of them. Capture on the list runs where each button's own handler ran,
// before the row and the list hear the click, so stopping the click still stops it there. Parked rows have their own.
const COPY_ICON = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';
const MESSAGE_ACTS = {
    job: (id, event) => { window.startJobFromMessage(id); event.stopPropagation(); },
    copy: (id, event) => window.copyMessage(id, event),
    reply: (id, event) => window.startReply(id, event),
    decision: (id, event, button) => { window.saveDecision(button); event.stopPropagation(); },
    todo: (id, event) => { window.todoCycle(Number(id)); event.stopPropagation(); },
    delete: (id, event) => window.deleteClick(Number(id), event),
    pin: (id, event) => { event.stopPropagation(); window.personalPin(id, 'cycle'); },  // shared channels
    remove: (id, event, button) => { event.stopPropagation(); window.Shared.removeOwn(button.closest('.message'), button); },
};
function messageActClick(event) {
    const button = event.target.closest?.('button[data-msg-act]');
    const act = button && MESSAGE_ACTS[button.dataset.msgAct], row = button?.closest('.message');
    if (act && row && this.contains(row)) act(row.dataset.id, event, button);
}

// History keeps searchable text and reply targets. Build its controls only when the row is shown.
// The end of a bubble's own body: its text, choices, files and, with counts, its reactions. The message's tools come
// right after it and the lines added under a message later (no agent was asked, expectations, not asked) after those,
// so a row that gets its tools only when it is shown again looks the same as a freshly drawn one.
function bodyEnd(bubble, counts = true) {
    return [...bubble.querySelectorAll(`:scope > :is(.msg-text, .decision-choices, .msg-attachments${counts ? ', .reaction-counts' : ''})`)].pop();
}
function addMessageTools(el, inJoined) {
    const id = el.dataset.id, statusLabel = todoStatusLabel(inJoined ? Shared.pinState(id) : todos[id]);
    const bubble = el.querySelector('.chat-bubble'), end = bodyEnd(bubble);
    (end || bubble).insertAdjacentHTML(end ? 'afterend' : 'beforeend', `${`<button class="convert-job-pill" data-msg-act="job" title="Convert to job">Convert to job</button>`}<button class="bubble-copy" data-msg-act="copy" title="Copy message">${COPY_ICON}</button>`);
    el.insertAdjacentHTML('beforeend', `<div class="msg-actions"><button class="reply-btn" title="Reply" data-msg-act="reply">reply</button><button class="save-decision" title="Save decision" aria-label="Save decision" aria-haspopup="dialog" data-msg-act="decision"></button>${inJoined ? '' : `<button class="todo-hint" title="${statusLabel}" data-msg-act="todo">${statusLabel}</button><button class="delete-btn" data-msg-act="delete" title="Delete" aria-label="Delete">del</button>`}</div>`);
    if (inJoined) {
        const actions = el.querySelector('.msg-actions');
        const pin = document.createElement('button');
        pin.className = 'todo-hint';
        pin.title = pin.textContent = statusLabel;
        pin.dataset.msgAct = 'pin';
        actions.append(pin);
        {
            const remove = document.createElement('button');
            remove.className = el.classList.contains('self') ? 'delete-btn' : 'delete-btn co-owner-only';  // shared.css shows it to a co-owner
            remove.title = 'Delete';
            remove.setAttribute('aria-label', 'Delete');
            remove.textContent = 'del';
            remove.dataset.msgAct = 'remove';
            actions.append(remove);
        }
    }
    if (el._canReact) MessageReactions.tools(el);
    el._pendingTools = false;
}

function appendMessage(msg, options = {}) {
    // History replay and a live delivery can contain the same saved message.
    const prior = drawnRow(msg.id);
    if (prior) {
        if (options.history && prior._canReact && (msg.reactions || prior._reactions))
            MessageReactions.render(prior, msg.reactions);
        const card = prior.querySelector('.decision-choices');
        if (card && msg.type === 'decision' && msg.metadata?.resolved)
            showAnswer(card, msg.metadata.chosen, msg.metadata.custom, msg.metadata.by);
        else if (options.history && prior._state !== messageState(msg)) pendingLiveEvents.push({ type: 'edit', message: msg });  // changed while the connection was lost
        return;
    }
    const container = options.container || document.getElementById('messages');

    // Insert date divider if needed
    maybeInsertDateDivider(container, msg);

    const el = document.createElement('div');
    el.className = 'message';
    el.id = `message-${msg.id}`;
    rowsById.set(String(msg.id), el);
    el.dataset.id = msg.id;
    el._state = messageState(msg);
    el._msg = msg;
    if (showingLiveDuringHistory) el._live = historyGeneration;
    const msgChannel = msg.channel || 'general';
    el.dataset.channel = msgChannel;

    if (msg.type === 'join' || msg.type === 'leave') {
        el.classList.add('join-msg');
        const color = getColor(msg.sender);
        el.innerHTML = `<span class="join-dot" style="background: ${color}"></span><span class="join-text"><strong style="color: ${readableColor(color)}">${escapeHtml(msg.sender)}</strong> ${msg.type === 'join' ? 'joined' : 'left'}</span>`;
    } else if (msg.type === 'summary') {
        el.classList.add('summary-msg');
        const color = getColor(msg.sender);
        el.innerHTML = `<div class="summary-card"><span class="summary-pill">Summary</span><span class="summary-author" style="color: ${readableColor(color)}">${escapeHtml(msg.sender)}</span><div class="summary-text">${escapeHtml(msg.text)}</div></div>`;
    } else if (msg.type === 'job_proposal') {
        el.classList.add('proposal-msg');
        const meta = msg.metadata || {};
        const title = escapeHtml(meta.title || '');
        const body = meta.body ? renderMarkdown(meta.body) : '';
        const color = getColor(msg.sender);
        const status = meta.status || 'pending';
        const isPending = status === 'pending';
        el.dataset.proposalTitle = meta.title || '';
        el.dataset.proposalBody = meta.body || '';
        el.dataset.proposalSender = msg.sender || '';
        el.innerHTML = `
            <div class="proposal-card ${isPending ? '' : 'proposal-resolved'}">
                <div class="proposal-header">
                    <span class="proposal-pill">Job Proposal</span>
                    <span class="proposal-author" style="color: ${readableColor(color)}">${escapeHtml(msg.sender)}</span>
                </div>
                <div class="proposal-title">${title}</div>
                ${body ? `<div class="proposal-body">${body}</div>` : ''}
                ${isPending ? `
                    <div class="proposal-actions">
                        <button class="proposal-accept" data-card-action="acceptProposal" data-card-id="${Number(msg.id)}">Accept</button>
                        <button class="proposal-request-changes" data-card-action="requestChangesProposal" data-card-id="${Number(msg.id)}">Request Changes</button>
                        <button class="proposal-request-changes" data-card-action="job" data-card-id="${Number(msg.id)}">Send to…</button>
                        <button class="proposal-dismiss" data-card-action="dismissProposal" data-card-id="${Number(msg.id)}">Dismiss</button>
                    </div>
                ` : `
                    <div class="proposal-status-resolved">${status === 'accepted' ? 'Accepted' : 'Dismissed'}</div>
                `}
            </div>
            ${!isPending ? `<div class="msg-actions"><button class="reply-btn" title="Reply" data-msg-act="reply">reply</button><button class="delete-btn" data-msg-act="delete" title="Delete" aria-label="Delete">del</button></div>` : ''}`;
    } else if (msg.type === 'rule_proposal') {
        el.classList.add('proposal-msg');
        const meta = msg.metadata || {};
        const ruleText = escapeHtml(meta.text || msg.text || '');
        el.dataset.rule = meta.rule_id ?? '';
        const color = getColor(msg.sender);
        const status = meta.status || 'pending';
        const isPending = status === 'pending';
        el.innerHTML = `
            <div class="proposal-card rule-proposal-card ${isPending ? '' : 'proposal-resolved'}">
                <div class="proposal-header">
                    <span class="proposal-pill rule-proposal-pill">Rule Proposal</span>
                    <span class="proposal-author" style="color: ${readableColor(color)}">${escapeHtml(msg.sender)}</span>
                </div>
                <div class="rule-proposal-text">${ruleText}</div>
                ${isPending ? `
                    <div class="proposal-actions">
                        <button class="proposal-accept" data-card-action="resolveRuleProposalActivate" data-card-id="${Number(msg.id)}">Activate</button>
                        <button class="proposal-request-changes" data-card-action="resolveRuleProposalDraft" data-card-id="${Number(msg.id)}">Add to drafts</button>
                        <button class="proposal-dismiss" data-card-action="dismissRuleProposal" data-card-id="${Number(msg.id)}">Dismiss</button>
                    </div>
                ` : `
                    <div class="proposal-status-resolved">${status === 'activated' ? 'Activated' : status === 'drafted' ? 'Added to drafts' : 'Dismissed'}</div>
                `}
            </div>
            ${!isPending ? `<div class="msg-actions"><button class="reply-btn" title="Reply" data-msg-act="reply">reply</button><button class="delete-btn" data-msg-act="delete" title="Delete" aria-label="Delete">del</button></div>` : ''}`;
    } else if (window._messageRenderers && window._messageRenderers[msg.type]) {
        window._messageRenderers[msg.type](el, msg);
    } else if (msg.type === 'system' || msg.sender === 'system') {
        el.classList.add('system-msg');
        el.innerHTML = `<span class="msg-text">${escapeHtml(msg.text)}</span>`;
        window.TeamWork?.line(el, msg);
        window.WorkspaceLines?.line(el, msg);
    } else {
        const isError = msg.text.startsWith('[') && msg.text.includes('error');
        if (isError) el.classList.add('error-msg');

        // Update last mentioned agent if message is from user (Ben)
        if (msg.sender.toLowerCase() === username.toLowerCase() && !window.Shared?.who(msg)) {
            const mentions = msg.text.match(/@(\w[\w-]*(?:\/\w[\w-]*)?)/g);
            if (mentions) {
                const lastMention = mentions[mentions.length - 1].slice(1).toLowerCase().split('/').pop();
                // Check against registered agents (agentConfig keys are name labels)
                if (agentConfig[lastMention]) {
                    _lastMentionedAgent = lastMention;
                }
            }
        }

        let textHtml = styleHashtags(renderMarkdown(msg.text));

        // Set for a message from another computer: its author is shown as such, never as a local agent.
        const who = window.Shared?.who(msg);
        const inJoined = !!window.Shared?.is(msgChannel);
        if (who) {
            el.dataset.external = '1';
            textHtml = Shared.safeText(textHtml);
        }
        const senderColor = who ? who.color : getColor(msg.sender);
        const isSelf = who ? who.self : msg.sender.toLowerCase() === username.toLowerCase();
        el.classList.add(isSelf ? 'self' : 'other');

        let attachmentsHtml = '';
        if (msg.attachments && msg.attachments.length > 0) {
            attachmentsHtml = '<div class="msg-attachments">';
            for (const att of msg.attachments) {
                attachmentsHtml += attachmentWithCopy(att);
            }
            attachmentsHtml += '</div>';
        }

        const todoStatus = inJoined ? Shared.pinState(msg.id) : todos[msg.id] || null;

        // Reply quote (if this message is a reply)
        let replyHtml = '';
        if (msg.reply_to !== undefined && msg.reply_to !== null) {
            // By id: a hashed lookup. A `[data-id]` selector scanned the whole document for each
            // reply (O(n^2) over history) and missed parents still in the unattached batch.
            const parentEl = historyBatchRows?.get(String(msg.reply_to))
                || (options.aside ? null : peekRow(msg.reply_to));
            if (parentEl) {
                const parentSender = (parentEl.querySelector('.msg-owner')?.textContent || '') + (parentEl.querySelector('.msg-sender')?.textContent || '?');
                const parentText = parentEl.dataset.rawText || parentEl.querySelector('.msg-text')?.textContent || '';
                const truncated = parentText.length > 80 ? parentText.slice(0, 80) + '...' : parentText;
                const parentColor = parentEl.querySelector('.msg-sender')?.style.color || 'var(--text-dim)';
                replyHtml = `<div class="reply-quote" data-card-action="scrollToMessage" data-card-id="${Number(msg.reply_to)}"><span class="reply-sender" style="color: ${parentColor}">${escapeHtml(parentSender)}</span> ${escapeHtml(truncated)}</div>`;
            }
        }

        const agentKey = (resolveAgent(msg.sender.toLowerCase()) || msg.sender).toLowerCase();
        const hatSvg = agentHats[agentKey] || '';
        const hatHtml = hatSvg ? `<div class="hat-overlay" data-agent="${escapeHtml(agentKey)}">${hatPicture(hatSvg)}</div>` : '';
        const avatarHtml = who ? who.avatar : `<div class="avatar-wrap" data-agent="${escapeHtml(agentKey)}"><div class="avatar" style="background-color: ${senderColor}">${getAvatarSvg(msg.sender)}</div>${hatHtml}</div>`;

        el.dataset.rawText = msg.text;
        el._drawnWith = drawnWith(msg.sender, msg.text);
        const senderRole = _agentRoles[msg.sender] || '';
        const roleClass = senderRole ? 'bubble-role has-role' : 'bubble-role';
        const rolePillHtml = who || !ROLES_ENABLED ? '' : !isSelf ? `<button class="${roleClass}" data-role-picker title="${senderRole ? escapeHtml(senderRole) : 'Set role'}">${senderRole ? escapeHtml(senderRole) : 'Choose a role'}</button>` : '';
        // In a shared channel an agent is owner/agent. The slot is there for its own agents too: the channel may be shared later.
        const owner = window.Shared?.ownerOf(msg) || '';
        const ownerHtml = isSelf || (who && !owner) ? '' : `<span class="msg-owner"${who ? ' data-agent="1"' : ''}>${owner ? escapeHtml(owner) + '/' : ''}</span>`;
        const choicesHtml = msg.type === 'decision' && Array.isArray(msg.metadata?.choices)
            ? '<div class="decision-choices"></div>' : '';
        el.innerHTML = `<div class="todo-strip"></div>${isSelf ? '' : avatarHtml}<div class="chat-bubble" style="--bubble-color: ${senderColor}">${replyHtml}<div class="bubble-header">${ownerHtml}<span class="msg-sender" style="color: ${readableColor(senderColor)}">${escapeHtml(msg.sender)}</span>${rolePillHtml}<span class="msg-time">${window.escapeHtml(msg.time || '')}</span><span class="msg-num">#${escapeHtml(String(msg.id).split('-').pop())}</span></div><div class="msg-text">${textHtml}</div>${choicesHtml}${attachmentsHtml}</div>`;
        const picker = el.querySelector('[data-role-picker]');
        if (picker) picker.onclick = () => showBubbleRolePicker(picker, msg.sender);
        el._canReact = !msg.type || msg.type === 'chat' || msg.type === 'decision';
        if (el._canReact && msg.reactions) MessageReactions.render(el, msg.reactions);
        if (options.parked) el._pendingTools = true;
        else addMessageTools(el, inJoined);
        if (!who) window.linkEditorRefs?.(el.querySelector('.msg-text'), msg.sender);
        if (msg.metadata?.refs) { el.tagRefs = msg.metadata.refs; window.Tags?.decorate(el.querySelector('.msg-text'), el.tagRefs); }
        loadPictures(el);
        if (choicesHtml) renderQuestion(el.querySelector('.decision-choices'), msg);
        if (inJoined) Shared.question(el, msg.channel, msg.id);
        window.Recipients?.addLine(el, msg, !options.history);
        if (!who && !options.aside) window.Expect?.row(el, msg, isSelf);
        if (!options.history && !isSelf && (msg.channel || 'general') === activeChannel) window.pageNews?.();
        if (todoStatus) el.classList.add('msg-todo', `msg-todo-${todoStatus}`);
        if (msg.metadata?.session_output) el.classList.add('session-output');

        // Add copy buttons to code blocks
        addCodeCopyButtons(el);
    }

    // Hide messages from other channels
    // What is unread: not joins and leaves, and what the history brings is counted as a whole.
    if (!options.history && msg.id != null && msg.type !== 'join' && msg.type !== 'leave') window.ReadMarks.came(msgChannel, [msg.id]);
    if (msgChannel !== activeChannel) {
        el.style.display = 'none';
        if (!options.history && soundEnabled && msg.type !== 'join' && msg.type !== 'leave') {
            // Play soft pluck for cross-channel chat messages from others (only when focused)
            if (document.hasFocus() && msg.type === 'chat' && msg.sender && msg.sender.toLowerCase() !== username.toLowerCase()) {
                playCrossChannelSound();
            }
        }
    }

    if (!options.history && msgChannel === activeChannel) {
        el.classList.add('arrived');
        setTimeout(() => el.classList.remove('arrived'), 300);  // also when it was hidden meanwhile, else it played again
    }
    container.appendChild(el);
    historyBatchRows?.set(el.dataset.id, el);

    // Collapse consecutive job_created messages into a group
    if (!options.history && msg.type === 'job_created' && window._collapseJobBreadcrumbs) {
        window._collapseJobBreadcrumbs(container, el);
    }

    if (options.history) return;
    parkAfterLive();
    if (msgChannel !== activeChannel) return;

    if (autoScroll) {
        scrollToBottom();
    } else {
        unreadCount++;
        updateScrollAnchor();
    }
}

function getSenderClass(sender) {
    const s = sender.toLowerCase();
    if (s === 'system') return 'system';
    if (resolveAgent(s)) return 'agent';
    // Check base colors for offline agents
    const base = s.replace(/-\d+$/, '');
    if (base in baseColors) return 'agent';
    return 'user';
}

function resolveAgent(name) {
    const s = name.toLowerCase();
    if (s in agentConfig) return s;
    // Try prefix match: "gemini-cli" → "gemini"
    for (const key of Object.keys(agentConfig)) {
        if (s.startsWith(key)) return key;
    }
    return null;
}

function getColor(sender) {
    const s = sender.toLowerCase();
    if (s === 'system') return 'var(--system-color)';
    const resolved = resolveAgent(s);
    if (resolved) {
        if (colorOverrides[resolved]) return colorOverrides[resolved];
        return agentConfig[resolved].color;
    }
    // Check overrides for unresolved names too
    if (colorOverrides[s]) return colorOverrides[s];
    // Fall back to base agent colors (for historical messages from offline agents)
    const base = s.replace(/-\d+$/, '');
    if (colorOverrides[base]) return colorOverrides[base];
    if (base in baseColors) return baseColors[base].color;
    return 'var(--user-color)';
}

// Agent and accent colours are picked for fills. As text they are mixed towards the theme's
// strongest text colour, so a name stays readable on every theme (see --ink-mix in desktop.css).
function readableColor(color) {
    return `color-mix(in srgb, ${color || 'var(--text-dim)'} var(--ink-mix, 50%), var(--text-strong))`;
}
window.readableColor = readableColor;

function mentionColor(name) {
    const lower = name.toLowerCase();
    if (lower === 'both' || lower === 'all') return 'var(--accent)';
    const resolved = resolveAgent(lower) || (lower.includes('/') && resolveAgent(lower.split('/').pop()));
    // Non-agent mention (e.g. @ben, @user): use user color
    return resolved ? getColor(resolved) : 'var(--user-color)';
}

function scrollToBottom(instant = false) {
    if (newerPages.has(activeChannel)) return toNewest();
    const timeline = document.getElementById('timeline');
    // Long jumps go straight to the bottom; smooth-scrolling thousands of pixels is slow.
    const far = timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight > 3 * timeline.clientHeight;
    const behavior = instant || historyLoading || far ? 'instant' : 'auto';
    toEnd = true;
    handAt = -Infinity;  // what a person did before this no longer counts
    if (timeline.scrollHeight <= timeline.clientHeight) autoScroll = true;  // all of it is shown: no movement will tell that this is the end
    timeline.scrollTo({ top: timeline.scrollHeight, behavior });
    if (behavior === 'instant') {
        // Off-screen messages use an estimated height (content-visibility in desktop.css) until
        // they are first shown, so the bottom can move as they render. Settle within a few frames.
        let frames = 0;
        const settle = () => {
            if (!autoScroll) return;
            const gap = timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight;
            if (gap > 2 && frames++ < 20) {
                timeline.scrollTo({ top: timeline.scrollHeight, behavior: 'instant' });
                requestAnimationFrame(settle);
            }
        };
        requestAnimationFrame(settle);
    }
    unreadCount = 0;
    updateScrollAnchor();
}
window.scrollToBottom = scrollToBottom;
window.autoScrollNow = () => autoScroll;
window.appendMessage = appendMessage;

function updateScrollAnchor() {
    const anchor = document.getElementById('scroll-anchor');
    if (autoScroll) {
        anchor.classList.add('hidden');
    } else {
        anchor.classList.remove('hidden');
        const badge = anchor.querySelector('.unread-badge');
        if (badge) {
            badge.textContent = unreadCount;
            badge.style.display = unreadCount > 0 ? 'flex' : 'none';
        }
    }
    repositionScrollAnchor();
}

// document.querySelector('footer') walks every chat row before reaching the footer;
// this runs on each scroll event, so keep the element.
let _footerEl = null;
function footerEl() {
    if (!_footerEl || !_footerEl.isConnected) _footerEl = document.querySelector('footer');
    return _footerEl;
}

/** Once per frame: measuring lays the page out, and one switch of the channel asks for it several times. */
let anchorDue = false;
function repositionScrollAnchor() {
    if (anchorDue) return;
    anchorDue = true;
    requestAnimationFrame(() => { anchorDue = false; placeScrollAnchor(); });
}
function placeScrollAnchor() {
    const anchor = document.getElementById('scroll-anchor');
    if (!anchor) return;
    const timeline = document.getElementById('timeline');
    if (timeline) {
        const rect = timeline.getBoundingClientRect();
        // From the chat's own edge: the agent list under the composer counts too.
        anchor.style.bottom = (window.innerHeight - rect.bottom + 12) + 'px';
        anchor.style.left = (rect.left + rect.width / 2) + 'px';
    }
}

// --- Agents ---

function applyAgentConfig(data) {
    agentConfig = {};
    for (const [name, cfg] of Object.entries(data)) {
        agentConfig[name.toLowerCase()] = cfg;
    }
    buildStatusPills();
    window.Recipients?.agentsChanged();
    buildSoundSettings();
    // Re-color any messages already rendered (e.g. from a reconnect)
    recolorMessages();
    updateJobReplyTargetUI();
}

/** Everything outside the message itself that its look depends on. */
function drawnWith(sender, text) {
    const names = (text || '').includes('@') && text.match(new RegExp(tagPattern(), 'g')) || [];
    return [serverPlatform, getColor(sender), ...names.map(n => mentionColor(n.slice(1)))].join();
}

function recolorMessages() {
    const msgs = messageParts('.message[data-id]');
    for (const el of msgs) {
        if (el.dataset.external) continue;
        const sender = el.querySelector('.msg-sender');
        if (!sender) continue;
        const name = sender.textContent.trim();
        // An agent joining or leaving rarely changes any colour: only rows that would look
        // different are drawn again. Redrawing all of a long chat froze the page.
        const drawn = drawnWith(name, el.dataset.rawText);
        if (el._drawnWith === drawn) continue;
        el._drawnWith = drawn;
        const color = getColor(name);
        sender.style.color = readableColor(color);
        // Update bubble color
        const bubble = el.querySelector('.chat-bubble');
        if (bubble) bubble.style.setProperty('--bubble-color', color);
        // Update avatar color
        const avatar = el.querySelector('.avatar');
        if (avatar) avatar.style.backgroundColor = color;
        // Re-render markdown with updated mention colors and hashtags
        const textEl = el.querySelector('.msg-text');
        if (textEl && el.dataset.rawText) {
            textEl.innerHTML = styleHashtags(renderMarkdown(el.dataset.rawText));
            window.linkEditorRefs?.(textEl, el.querySelector('.msg-sender')?.textContent);
            if (el.tagRefs) window.Tags?.decorate(textEl, el.tagRefs);
            addCodeCopyButtons(el);
        }
    }
}

// --- Hats ---

/** An agent drew this: as a picture it can run nothing, load nothing and style nothing of the page. */
function hatPicture(svg) {
    const t = document.createElement('template');
    t.innerHTML = svg;
    const drawing = t.content.querySelector('svg');
    return drawing ? `<img alt="" src="data:image/svg+xml,${encodeURIComponent(new XMLSerializer().serializeToString(drawing))}">` : '';
}

function updateAllHats() {
    // Update hat overlays on all message avatars
    everywhere('.avatar-wrap[data-agent]').forEach(wrap => {
        const agent = wrap.dataset.agent;
        const svg = agentHats[agent] || '';
        let overlay = wrap.querySelector('.hat-overlay');

        if (svg) {
            if (!overlay) {
                overlay = document.createElement('div');
                overlay.className = 'hat-overlay';
                overlay.dataset.agent = agent;
                wrap.appendChild(overlay);
            }
            overlay.innerHTML = hatPicture(svg);
        } else {
            if (overlay) overlay.remove();
        }
    });
}

// --- Hat drag-to-trash ---

const TRASH_SVG = `<svg viewBox="0 0 20 20" fill="none" width="20" height="20"><rect x="4" y="6" width="12" height="12" rx="1.5" stroke="currentColor" stroke-width="1.3"/><path d="M3 6h14" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/><path d="M8 3h4v3H8z" stroke="currentColor" stroke-width="1.2"/><rect class="trash-lid" x="3" y="4.5" width="14" height="2" rx="0.5" fill="currentColor" style="transform-origin: 10px 5.5px"/></svg>`;

let hatDragState = null;  // { agent, ghostEl, originRect, trashEl, wrapEl }

document.addEventListener('mousedown', (e) => {
    const overlay = e.target.closest('.hat-overlay');
    if (!overlay || hatDragState) return;
    e.preventDefault();

    const agent = overlay.dataset.agent;
    const wrap = overlay.closest('.avatar-wrap');
    if (!wrap) return;

    const rect = overlay.getBoundingClientRect();

    // Create drag ghost (fixed position, follows cursor)
    const ghost = document.createElement('div');
    ghost.className = 'hat-drag-ghost';
    ghost.innerHTML = overlay.innerHTML;
    ghost.style.width = rect.width + 'px';
    ghost.style.height = rect.height + 'px';
    ghost.style.left = rect.left + 'px';
    ghost.style.top = rect.top + 'px';
    document.body.appendChild(ghost);

    // Hide original overlay
    overlay.style.visibility = 'hidden';

    // Create trash can to the left of the avatar-wrap
    const trash = document.createElement('div');
    trash.className = 'hat-trash';
    trash.innerHTML = TRASH_SVG;
    wrap.appendChild(trash);
    // Force reflow then show
    trash.offsetHeight;
    trash.classList.add('visible');

    hatDragState = { agent, ghostEl: ghost, originRect: rect, trashEl: trash, wrapEl: wrap, overlayEl: overlay };
});

document.addEventListener('mousemove', (e) => {
    if (!hatDragState) return;
    const { ghostEl, trashEl } = hatDragState;

    // Move ghost to follow cursor (centered on cursor)
    ghostEl.style.left = (e.clientX - ghostEl.offsetWidth / 2) + 'px';
    ghostEl.style.top = (e.clientY - ghostEl.offsetHeight / 2) + 'px';

    // Check proximity to trash for highlight
    const trashRect = trashEl.getBoundingClientRect();
    const ghostCX = e.clientX;
    const ghostCY = e.clientY;
    const overTrash = ghostCX >= trashRect.left - 12 && ghostCX <= trashRect.right + 12 &&
                      ghostCY >= trashRect.top - 12 && ghostCY <= trashRect.bottom + 12;
    trashEl.classList.toggle('hover', overTrash);
});

document.addEventListener('mouseup', (e) => {
    if (!hatDragState) return;
    const { agent, ghostEl, originRect, trashEl, wrapEl, overlayEl } = hatDragState;

    // Check if dropped on trash
    const trashRect = trashEl.getBoundingClientRect();
    const overTrash = e.clientX >= trashRect.left - 12 && e.clientX <= trashRect.right + 12 &&
                      e.clientY >= trashRect.top - 12 && e.clientY <= trashRect.bottom + 12;

    if (overTrash) {
        // Snap ghost to trash center, shrink, fade out
        ghostEl.style.transition = 'all 0.25s ease-in';
        ghostEl.style.left = (trashRect.left + trashRect.width / 2 - ghostEl.offsetWidth / 2) + 'px';
        ghostEl.style.top = (trashRect.top + trashRect.height / 2 - ghostEl.offsetHeight / 2) + 'px';
        ghostEl.style.transform = 'scale(0.2)';
        ghostEl.style.opacity = '0';

        // Chomp animation on trash
        trashEl.classList.remove('hover');
        trashEl.classList.add('chomping');

        // Send DELETE to server
        fetch(`/api/hat/${agent}`, {
            method: 'DELETE',
            headers: { 'X-Session-Token': SESSION_TOKEN },
        }).catch(err => console.error('Hat delete failed:', err));

        // Cleanup after animation
        setTimeout(() => {
            ghostEl.remove();
            trashEl.remove();
            if (overlayEl) overlayEl.remove();
        }, 600);
    } else {
        // Return ghost to original position
        ghostEl.style.transition = 'all 0.3s ease';
        ghostEl.style.left = originRect.left + 'px';
        ghostEl.style.top = originRect.top + 'px';

        // Fade out trash
        trashEl.classList.remove('hover', 'visible');

        setTimeout(() => {
            ghostEl.remove();
            trashEl.remove();
            overlayEl.style.visibility = '';
        }, 300);
    }

    hatDragState = null;
});

// Cancel hat drag on Escape
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && hatDragState) {
        const { ghostEl, originRect, trashEl, overlayEl } = hatDragState;
        ghostEl.style.transition = 'all 0.3s ease';
        ghostEl.style.left = originRect.left + 'px';
        ghostEl.style.top = originRect.top + 'px';
        trashEl.classList.remove('hover', 'visible');
        setTimeout(() => {
            ghostEl.remove();
            trashEl.remove();
            overlayEl.style.visibility = '';
        }, 300);
        hatDragState = null;
    }
});

function buildStatusPills() {
    const container = document.getElementById('agent-status');
    container.innerHTML = '';
    for (const [name, cfg] of Object.entries(agentConfig)) {
        const pill = document.createElement('div');
        pill.className = 'status-pill';
        if (cfg.state === 'pending') pill.classList.add('pending');
        pill.id = `status-${name}`;
        pill.title = `@${name}`;  // Tooltip: canonical name for manual @-typing
        pill.tabIndex = 0;
        pill.setAttribute('role', 'button');
        pill.setAttribute('aria-haspopup', 'dialog');
        pill.addEventListener('keydown', (e) => {
            if (e.key !== 'Enter' && e.key !== ' ') return;
            e.preventDefault();
            pill.click();
        });
        pill.style.setProperty('--agent-color', colorOverrides[name] || cfg.color || '#4ade80');
        pill.innerHTML = `<span class="status-dot"></span><span class="status-label">${escapeHtml(cfg.label || name)}</span>`;
        // Left-click to toggle pill popover (rename + role + color)
        pill.addEventListener('click', (e) => {
            e.stopPropagation();
            // Toggle: close if this pill's popover is already open
            const existing = document.querySelector(`.pill-popover[data-agent="${name}"]`);
            if (existing) { existing.remove(); return; }
            const mode = cfg.state === 'pending' ? 'pending' : 'rename';
            showPillPopover(pill, {
                name, label: cfg.label || name, color: cfg.color || '#888',
                base: cfg.base || '', mode,
            });
        });
        container.appendChild(pill);
    }
    showStatusPills();
    enableDragScroll(container);
}
/** Only the agents of the open channel. One that still needs its name stays in sight everywhere. */
function showStatusPills() {
    for (const pill of document.querySelectorAll('#agent-status .status-pill')) {
        const here = window.Shared?.isIn(pill.id.slice('status-'.length)) ?? true;
        pill.hidden = !here && !pill.classList.contains('pending');
    }
}

// --- Agent name and colour (used by the agent's own window in Agents) ---
const AGENT_SWATCHES = ['#ef4444','#da7756','#f97316','#f59e0b','#84cc16','#10a37f','#14b8a6','#06b6d4','#1783ff','#4285f4','#6366f1','#8b5cf6','#ec4899','#ff6b35'];
window.AgentLook = {
    swatches: AGENT_SWATCHES,
    defaultColor: name => agentConfig[name]?.color || '#888888',
    colorOf: name => colorOverrides[name] || agentConfig[name]?.color || '#888888',
    custom: name => !!colorOverrides[name],
    /** Same as the old pill menu: a colour kept in this browser; null resets to the default. */
    setColor(name, color) {
        if (color) colorOverrides[name] = color;
        else delete colorOverrides[name];
        localStorage.setItem('wingsdesk-color-overrides', JSON.stringify(colorOverrides));
        document.getElementById(`status-${name}`)?.style.setProperty('--agent-color', this.colorOf(name));
        recolorMessages();
    },
    _waits: [],
    _renamed(oldName, newName) {
        for (const w of this._waits.splice(0)) if (w.name === oldName) w.done({ ok: true, name: newName }); else this._waits.push(w);
    },
    /** Same message the old pill menu sent. Resolves only on the server's answer:
     *  {ok, name} on a new name, {ok, name, kept} when only the shown name changed, {ok: false} otherwise. */
    rename(name, label) {
        label = String(label || '').trim();
        if (!label || !ws || ws.readyState !== WebSocket.OPEN) return Promise.resolve({ ok: false, why: 'offline' });
        const wanted = label.toLowerCase().replace(/ /g, '-').replace(/[^a-z0-9-]/g, '').replace(/^-+|-+$/g, '') || name;
        return new Promise(resolve => {
            const started = Date.now();
            const w = { name, done: r => { clearInterval(timer); resolve(r); } };
            const timer = setInterval(() => {
                if (!this._waits.includes(w)) return clearInterval(timer);
                // Same id, or the server kept the id because the name is taken: only the label changes.
                if (agentConfig[name]?.label === label && Date.now() - started > (wanted === name ? 0 : 1500)) {
                    this._waits.splice(this._waits.indexOf(w), 1);
                    w.done({ ok: true, name, kept: wanted !== name });
                } else if (Date.now() - started > 6000) {
                    this._waits.splice(this._waits.indexOf(w), 1);
                    w.done({ ok: false, why: 'unconfirmed' });
                }
            }, 150);
            this._waits.push(w);
            ws.send(JSON.stringify({ type: 'rename_agent', name, label }));
        });
    },
};

// --- Role presets (shared by pill popover + bubble picker) ---

const ROLE_PRESETS = [
    { label: 'Planner', emoji: '📋' },
    { label: 'Designer', emoji: '✨' },
    { label: 'Architect', emoji: '🏛️' },
    { label: 'Builder', emoji: '🔨' },
    { label: 'Reviewer', emoji: '🔍' },
    { label: 'Researcher', emoji: '🔬' },
    { label: 'Red Team', emoji: '🛡️' },
    { label: 'Wry', emoji: '🍸' },
    { label: 'Unhinged', emoji: '🤪' },
    { label: 'Hype', emoji: '🎉' },
];

// --- Agent naming lightbox ---

const _pendingNameQueue = [];
let _nameModalActive = false;

function _showNextPendingName() {
    if (_nameModalActive || _pendingNameQueue.length === 0) return;
    const next = _pendingNameQueue.shift();
    // Only show if still pending in agentConfig
    const cfg = agentConfig[next.name];
    if (cfg && cfg.state === 'pending') {
        // The top-bar pills are gone: the naming window opens in the middle.
        showPillPopover(null, { ...next, mode: 'pending' });
    } else {
        _showNextPendingName(); // skip stale entries
    }
}

// --- Pill popover (rename + role) ---

function showPillPopover(pillEl, opts) {
    if (opts.mode === 'pending') _nameModalActive = true;

    document.querySelectorAll('.pill-popover').forEach(p => p.remove());

    const popover = document.createElement('div');
    popover.className = 'pill-popover';
    popover.dataset.agent = opts.name;
    popover.style.setProperty('--agent-color', colorOverrides[opts.name] || opts.color);

    const currentRole = (_agentRoles[opts.name] || '').toLowerCase();
    const roleChipsHtml = ROLE_PRESETS.map(p =>
        `<button class="role-preset-chip pill-role-chip ${currentRole === p.label.toLowerCase() ? 'active' : ''}" data-role="${escapeHtml(p.label)}">${p.emoji} ${escapeHtml(p.label)}</button>`
    ).join('');
    const customChipsHtml = (window.customRoles || [])
        .filter(r => r && !ROLE_PRESETS.some(p => p.label.toLowerCase() === r.toLowerCase()))
        .map(r =>
            `<button class="role-preset-chip pill-role-chip pill-custom-chip ${currentRole === r.toLowerCase() ? 'active' : ''}" data-role="${escapeHtml(r)}"><span class="pill-custom-label">${escapeHtml(r)}</span><span class="pill-custom-trash"><svg width="10" height="10" viewBox="0 0 16 16" fill="none"><path d="M3 4h10M6 4V3h4v1M5 4v8.5h6V4" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg></span><span class="pill-custom-confirm"><span class="pill-confirm-yes">&#10003;</span><span class="pill-confirm-no">&#10005;</span></span></button>`
        ).join('');

    popover.innerHTML = `
        <div class="pill-popover-section">
            <label class="pill-popover-label">${opts.mode === 'pending' ? 'Name this agent' : 'Rename'}</label>
            <div class="pill-popover-rename-row">
                <input type="text" class="pill-popover-input" value="${escapeHtml(opts.label)}" maxlength="24" spellcheck="false" />
                <button class="pill-popover-confirm">${opts.mode === 'pending' ? 'Confirm' : 'Rename'}</button>
            </div>
        </div>
        ${ROLES_ENABLED ? `<div class="pill-popover-section">
            <label class="pill-popover-label">Role</label>
            <div class="pill-popover-roles">
                <button class="role-preset-chip pill-role-chip ${!currentRole ? 'active' : ''}" data-role="">None</button>
                ${roleChipsHtml}
                ${customChipsHtml}
            </div>
            <div class="pill-popover-custom-row">
                <input type="text" class="pill-popover-custom-input" placeholder="Custom role..." maxlength="20" />
            </div>
        </div>` : ''}
        ${(() => {
            // Resolve the actual current color: override → pill CSS var → config → fallback
            let current = colorOverrides[opts.name] || '';
            if (!current && pillEl) {
                const computed = getComputedStyle(pillEl).getPropertyValue('--agent-color').trim();
                if (computed && !computed.startsWith('var(')) current = computed;
            }
            if (!current) current = opts.color || '';
            current = current.toLowerCase();
            const swatches = AGENT_SWATCHES;
            const matchesSwatch = swatches.some(c => current === c.toLowerCase());
            const colorInputVal = (current && !current.startsWith('var(')) ? current : (opts.color || '#888888');
            return `<div class="pill-popover-section">
                <label class="pill-popover-label">Colour</label>
                <div class="pill-popover-colors">
                    ${swatches.map(c =>
                        `<button class="color-swatch ${current === c.toLowerCase() ? 'active' : ''}" data-color="${c}" style="background:${c}" title="${c}"></button>`
                    ).join('')}
                </div>
                <div class="pill-popover-color-custom">
                    <input type="color" class="pill-popover-color-input ${!matchesSwatch ? 'active' : ''}" value="${colorInputVal}" title="Pick custom color" />
                    <button class="pill-popover-color-reset" title="Reset to default">Reset</button>
                </div>
            </div>`;
        })()}
    `;

    const inputEl = popover.querySelector('.pill-popover-input');
    const confirmBtn = popover.querySelector('.pill-popover-confirm');
    const customInput = popover.querySelector('.pill-popover-custom-input');

    const closePopover = () => {
        const back = popover.contains(document.activeElement) && pillEl?.isConnected;
        popover.remove();
        if (back) pillEl.focus({ preventScroll: true });
        document.removeEventListener('click', outsideClickHandler, true);
        if (opts.mode === 'pending') {
            _nameModalActive = false;
            setTimeout(_showNextPendingName, 200);
        }
    };

    const outsideClickHandler = (e) => {
        if (!popover.contains(e.target) && !(pillEl && pillEl.contains(e.target))) {
            closePopover();
        }
    };

    if (pillEl && opts.mode !== 'pending' && window.AgentsPanel && !window.AgentsPanel.terminalRoute(opts.name)) {
        const open = document.createElement('button');
        open.className = 'pill-popover-confirm pill-open-terminal';
        open.textContent = 'Open terminal';
        open.style.cssText = 'width:100%;margin-top:10px';
        open.addEventListener('click', () => { closePopover(); window.AgentsPanel.answer(opts.name); });
        popover.appendChild(open);
    }
    if (pillEl && opts.mode !== 'pending' && window.pywebview?.api?.request_stop) {
        const stop = document.createElement('button');
        stop.className = 'pill-popover-confirm pill-stop-agent';
        stop.textContent = 'Stop agent…';
        stop.style.cssText = 'width:100%;margin-top:10px;background:var(--bg-secondary);color:var(--danger,#ef6464);border:1px solid currentColor';
        stop.addEventListener('click', async () => {
            closePopover();
            try {
                if (await window.pywebview.api.request_stop(opts.name)) return;
            } catch (_) {}
            showToast('Session unavailable. Check WingsDesk → Stop agent.', 'error');
        });
        popover.appendChild(stop);
    }

    popover.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && !e.defaultPrevented) { e.preventDefault(); closePopover(); }
    });
    confirmBtn.addEventListener('click', () => {
        const label = inputEl.value.trim();
        if (!label) return;
        if (_askServer({ type: opts.mode === 'pending' ? 'name_pending' : 'rename_agent', name: opts.name, label })) closePopover();
    });

    inputEl.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { confirmBtn.click(); e.preventDefault(); }
        if (e.key === 'Escape') { closePopover(); e.preventDefault(); }
    });

    popover.querySelectorAll('.pill-role-chip').forEach(chip => {
        chip.addEventListener('click', () => {
            const role = chip.dataset.role || '';
            _setRole(opts.name, role);
            closePopover();
        });
    });

    // Custom chip: trash icon → confirm mode (red chip with tick/cross)
    popover.querySelectorAll('.pill-custom-chip').forEach(chip => {
        const trash = chip.querySelector('.pill-custom-trash');
        const yesBtn = chip.querySelector('.pill-confirm-yes');
        const noBtn = chip.querySelector('.pill-confirm-no');

        if (trash) trash.addEventListener('click', (e) => {
            e.stopPropagation();
            chip.classList.add('confirm-delete');
        });
        if (yesBtn) yesBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            _deleteCustomRole(chip.dataset.role);
            chip.remove();
        });
        if (noBtn) noBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            chip.classList.remove('confirm-delete');
        });
    });

    customInput?.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            const val = customInput.value.trim();
            if (val) { _setRole(opts.name, val); closePopover(); }
            e.preventDefault();
        }
        if (e.key === 'Escape') { closePopover(); e.preventDefault(); }
    });

    // --- Color picker handlers ---
    const applyColorOverride = (color) => {
        colorOverrides[opts.name] = color;
        localStorage.setItem('wingsdesk-color-overrides', JSON.stringify(colorOverrides));
        // Update pill color
        const pillToUpdate = document.getElementById(`status-${opts.name}`);
        if (pillToUpdate) pillToUpdate.style.setProperty('--agent-color', color);
        popover.style.setProperty('--agent-color', color);
        // Recolor all messages
        recolorMessages();
        // Update active swatch + color input highlight
        const swatchColors = [];
        popover.querySelectorAll('.color-swatch').forEach(s => {
            const match = s.dataset.color.toLowerCase() === color.toLowerCase();
            s.classList.toggle('active', match);
            swatchColors.push(s.dataset.color.toLowerCase());
        });
        const colorInput = popover.querySelector('.pill-popover-color-input');
        if (colorInput) {
            colorInput.value = color;
            // Highlight color input if color doesn't match any swatch
            colorInput.classList.toggle('active', !swatchColors.includes(color.toLowerCase()));
        }
    };

    popover.querySelectorAll('.color-swatch').forEach(swatch => {
        swatch.addEventListener('click', (e) => {
            e.stopPropagation();
            applyColorOverride(swatch.dataset.color);
        });
    });

    const colorInput = popover.querySelector('.pill-popover-color-input');
    if (colorInput) {
        colorInput.addEventListener('input', (e) => {
            applyColorOverride(e.target.value);
        });
    }

    const resetBtn = popover.querySelector('.pill-popover-color-reset');
    if (resetBtn) {
        resetBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            delete colorOverrides[opts.name];
            localStorage.setItem('wingsdesk-color-overrides', JSON.stringify(colorOverrides));
            const defaultColor = opts.color || '#888';
            const pillToUpdate = document.getElementById(`status-${opts.name}`);
            if (pillToUpdate) pillToUpdate.style.setProperty('--agent-color', defaultColor);
            popover.style.setProperty('--agent-color', defaultColor);
            recolorMessages();
            popover.querySelectorAll('.color-swatch').forEach(s => s.classList.remove('active'));
            if (colorInput) colorInput.value = defaultColor;
        });
    }

    document.body.appendChild(popover);

    if (pillEl) {
        const rect = pillEl.getBoundingClientRect();
        const popoverWidth = popover.offsetWidth;
        let left;
        // If pill is in the right half of the screen, align popover's right edge to pill's right edge
        if (rect.right + popoverWidth - rect.width > window.innerWidth - 12) {
            left = rect.right - popoverWidth;
        } else {
            left = rect.left;
        }
        // Final clamp to keep on screen
        left = Math.max(12, Math.min(left, window.innerWidth - popoverWidth - 12));
        popover.style.top = `${Math.max(12, Math.min(rect.bottom + 8, window.innerHeight - popover.offsetHeight - 12))}px`;
        popover.style.left = `${left}px`;
    } else {
        popover.style.top = '50%';
        popover.style.left = '50%';
        popover.style.transform = 'translate(-50%, -50%)';
    }

    setTimeout(() => document.addEventListener('click', outsideClickHandler, true), 0);
    inputEl.focus();
}

// --- Bubble role picker ---

function showBubbleRolePicker(btn, agentName) {
    // Close any existing picker and reset z-index on its parent message
    document.querySelectorAll('.bubble-role-picker').forEach(p => {
        const msg = p.closest('.message');
        if (msg) msg.style.zIndex = msg.style.contentVisibility = '';
        p.remove();
    });

    const currentRole = (_agentRoles[agentName] || '').toLowerCase();
    const picker = document.createElement('div');
    picker.className = 'bubble-role-picker';
    const closePicker = () => { if (msgEl) msgEl.style.zIndex = msgEl.style.contentVisibility = ''; picker.remove(); };

    // None chip
    const noneChip = document.createElement('button');
    noneChip.className = 'role-preset-chip' + (!currentRole ? ' active' : '');
    noneChip.textContent = 'None';
    noneChip.addEventListener('click', () => { _setRole(agentName, ''); closePicker(); });
    picker.appendChild(noneChip);

    for (const preset of ROLE_PRESETS) {
        const chip = document.createElement('button');
        chip.className = 'role-preset-chip' + (currentRole === preset.label.toLowerCase() ? ' active' : '');
        chip.textContent = `${preset.emoji} ${preset.label}`;
        chip.addEventListener('click', () => { _setRole(agentName, preset.label); closePicker(); });
        picker.appendChild(chip);
    }

    // Saved custom roles
    for (const r of (window.customRoles || [])) {
        if (!r || ROLE_PRESETS.some(p => p.label.toLowerCase() === r.toLowerCase())) continue;
        const chip = document.createElement('button');
        chip.className = 'role-preset-chip' + (currentRole === r.toLowerCase() ? ' active' : '');
        chip.textContent = r;
        chip.addEventListener('click', () => { _setRole(agentName, r); closePicker(); });
        picker.appendChild(chip);
    }

    // Custom text input
    const customRow = document.createElement('div');
    customRow.className = 'bubble-role-custom';
    const customInput = document.createElement('input');
    customInput.type = 'text';
    customInput.className = 'bubble-role-input';
    customInput.placeholder = 'Custom...';
    customInput.maxLength = 20;
    customInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            const val = customInput.value.trim();
            if (val) { _setRole(agentName, val); closePicker(); }
            e.preventDefault();
        }
        if (e.key === 'Escape') { closePicker(); }
    });
    customRow.appendChild(customInput);
    picker.appendChild(customRow);

    // Place inside the chat-bubble, positioned below the clicked button
    const bubble = btn.closest('.chat-bubble');
    const msgEl = btn.closest('.message');
    if (msgEl) {
        msgEl.style.zIndex = '50';
        msgEl.style.contentVisibility = 'visible';  // a row that may skip drawing (desktop.css) cuts off all that hangs out of it
    }
    bubble.appendChild(picker);

    // Position picker below the button that was clicked
    requestAnimationFrame(() => {
        const btnRect = btn.getBoundingClientRect();
        const bubbleRect = bubble.getBoundingClientRect();
        picker.style.top = (btnRect.bottom - bubbleRect.top + 4) + 'px';
        picker.style.left = (btnRect.left - bubbleRect.left) + 'px';
        picker.style.right = 'auto';

        // Flip upward if picker would overflow below the footer/viewport
        const pickerRect = picker.getBoundingClientRect();
        const footer = footerEl();
        const maxBottom = footer ? footer.getBoundingClientRect().top : window.innerHeight - 20;
        if (pickerRect.bottom > maxBottom) {
            picker.style.top = 'auto';
            picker.style.bottom = (bubbleRect.bottom - btnRect.top + 4) + 'px';
        }
        // Nudge left if overflowing right edge
        if (pickerRect.right > window.innerWidth - 10) {
            picker.style.left = 'auto';
            picker.style.right = '0';
        }
        // A short window has no room above or below: slide it back inside the chat.
        const top = document.getElementById('timeline').getBoundingClientRect().top;
        const placed = picker.getBoundingClientRect();
        if (placed.top < top) picker.style.marginTop = picker.style.top === 'auto' ? '' : (top - placed.top) + 'px';
        if (placed.top < top && picker.style.top === 'auto') picker.style.marginBottom = (placed.top - top) + 'px';
    });

    // Close on outside click (next tick to avoid catching the current click)
    setTimeout(() => {
        const closeHandler = (e) => {
            if (!picker.contains(e.target)) {
                closePicker();
                document.removeEventListener('click', closeHandler, true);
            }
        };
        document.addEventListener('click', closeHandler, true);
    }, 0);
}

function _syncBubbleRolePills(agentName) {
    const role = String(_agentRoles[agentName] || '').trim();
    const pillText = role || 'Choose a role';
    messageParts('.message').forEach(msg => {
        const senderEl = msg.querySelector('.msg-sender');
        const btn = msg.querySelector('.bubble-role');
        if (!btn || !senderEl || senderEl.textContent !== agentName) return;
        if (btn.textContent !== pillText) btn.textContent = pillText;
        if (btn.title !== (role || 'Set role')) btn.title = role || 'Set role';
        btn.classList.toggle('has-role', !!role);
    });
}

function _setRole(agentName, role) {
    const before = _agentRoles[agentName];
    fetch(`/api/roles/${agentName}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN },
        body: JSON.stringify({ role }),
    }).then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); }).catch(() => {
        if (_agentRoles[agentName] === role) _agentRoles[agentName] = before;
        _syncBubbleRolePills(agentName);
        showToast('The role was not saved. Try again.', 'error');
    });
    // Optimistic update
    _agentRoles[agentName] = role;
    _syncBubbleRolePills(agentName);
    // If custom role (not in presets), auto-save it
    if (role && !ROLE_PRESETS.some(p => p.label.toLowerCase() === role.toLowerCase())) {
        _addCustomRole(role);
    }
}

function _addCustomRole(role) {
    const list = window.customRoles || [];
    const lower = role.trim().toLowerCase();
    if (list.some(r => r.toLowerCase() === lower)) return;
    const updated = [...list, role.trim()].slice(-20);
    if (_askServer({ type: 'update_settings', data: { custom_roles: updated } })) window.customRoles = updated;
}

function _deleteCustomRole(role) {
    const lower = role.trim().toLowerCase();
    const updated = (window.customRoles || []).filter(r => r.toLowerCase() !== lower);
    if (!_askServer({ type: 'update_settings', data: { custom_roles: updated } })) return;
    window.customRoles = updated;
    // Unassign from any agents currently using this role
    for (const [agentName, agentRole] of Object.entries(_agentRoles)) {
        if (agentRole && agentRole.toLowerCase() === lower) {
            _setRole(agentName, '');
        }
    }
}

// --- Status ---

const _agentRoles = {};  // name → role string

function fetchRoles() {
    fetch('/api/roles').then(r => r.json()).then(roles => {
        for (const [name, role] of Object.entries(roles || {})) {
            if (_agentRoles[name] === role) continue;
            _agentRoles[name] = role;
            _syncBubbleRolePills(name);
        }
    }).catch(() => {});
}

/** What the colour of the agent's tag says: working, waiting (for the owner), problem or idle. */
function agentStateOf(name) {
    if (name.includes('/')) return window.Activity?.memberDot(name) || 'idle';
    const tag = document.getElementById(`status-${name}`)?.classList;
    return tag?.contains('ov-problem') ? 'problem' : tag?.contains('ov-terminal') ? 'waiting' : tag?.contains('working') ? 'working' : 'idle';
}
/** What the mouse reads over its picture: the title of its tag, or what another person's computer says about it. */
function agentTitleOf(name) {
    return name.includes('/') ? name + ' · ' + window.Activity?.memberText(name) : document.getElementById('status-' + name)?.title || '';
}
/** The agent's picture among the members has the same dot. Called after every change of a tag. */
function syncAgentDots() {
    for (const dot of document.querySelectorAll('.agent-dot')) {
        const state = agentStateOf(dot.dataset.agent);
        if (dot.dataset.state !== state) dot.dataset.state = state;
        const title = agentTitleOf(dot.dataset.agent);
        if (dot.parentElement.title !== title) dot.parentElement.title = title;
    }
    for (const line of document.querySelectorAll('.member-state')) {
        const text = window.Activity?.memberText(line.dataset.memberAgent) || '';
        if (line.textContent !== text) line.textContent = text;
    }
}

function renderStatusPill(pill) {
    if (pill.classList.contains('pending')) return;
    const mode = pill.dataset.activity || pill.dataset.presence || 'offline';
    for (const cls of ['working', 'available', 'offline']) {
        if (pill.classList.contains(cls) !== (mode === cls)) pill.classList.toggle(cls, mode === cls);
    }
    const label = pill.dataset.activityLabel ||
        ({ working: 'Working', available: 'Ready', offline: 'Offline' })[mode];
    syncAgentDots();
    const title = '@' + pill.id.slice(7) + ' · ' + (label === 'Ready' ? 'Ready to chat' : label);
    if (pill.title !== title) pill.title = title;
}

function updateStatus(data) {
    updateUnreadNotice(data);
    for (const [name, info] of Object.entries(data)) {
        if (name === 'paused') continue;
        const pill = document.getElementById(`status-${name}`);
        if (!pill) continue;

        // Presence is the fallback for rooms without local activity reports.
        pill.dataset.presence = !info.available ? 'offline' : info.busy ? 'working' : 'available';
        renderStatusPill(pill);

        // Keep agent color in sync
        if (info.color && pill.style.getPropertyValue('--agent-color') !== info.color) {
            pill.style.setProperty('--agent-color', info.color);
        }

        // Track role (displayed on bubbles, not on pill)
        if (info.role !== undefined && _agentRoles[name] !== info.role) {
            _agentRoles[name] = info.role;
            _syncBubbleRolePills(name);
        }
    }
}

// Keep a terminal question visible even before a mention becomes overdue.
let lastUnreadStatus = {};
let terminalQuestions = new Map();
// Notices in the chat the owner closed: agent name -> the sentence that was closed. Kept over a reload.
const CLOSED_NOTICES_KEY = 'wingsdesk-closed-notices';
let closedNotices = {};
try { closedNotices = JSON.parse(localStorage.getItem(CLOSED_NOTICES_KEY) || '{}') || {}; } catch (_) { closedNotices = {}; }
function saveClosedNotices() {
    try { localStorage.setItem(CLOSED_NOTICES_KEY, JSON.stringify(closedNotices)); } catch (_) { /* private mode: until reload */ }
}
function forgetClosedNotice(name) { delete closedNotices[name]; saveClosedNotices(); }
/** The × of a notice above the text field. */
function noticeClose(label, onClose) {
    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'notice-close';
    close.textContent = '×';
    close.title = 'Close';
    close.setAttribute('aria-label', label);
    close.onclick = onClose;
    return close;
}
document.addEventListener('agents-overview', event => {
    const box = document.getElementById('terminal-questions');
    if (!box) return;
    const panel = window.AgentsPanel;
    // A closed notice stays closed until the agent needs something else (Slack's dismissible banner); the activity
    // note and the status line at the bottom keep showing it.
    for (const name of Object.keys(closedNotices)) {
        const agent = event.detail.find(a => a.name === name);
        // An agent that is missing or offline says nothing new: its closed notice is forgotten only once it is back with other needs.
        if (agent && agent.state !== 'offline' && panel && panel.needs(agent) !== closedNotices[name]) forgetClosedNotice(name);
    }
    const waiting = event.detail.filter(a => a.state !== 'offline' && panel?.needs(a) && closedNotices[a.name] !== panel.needs(a));
    const next = new Map(waiting.map(a => [a.name, JSON.stringify([a.label, panel.needs(a), a.lines, panel.terminalRoute(a)])]));
    if (next.size === terminalQuestions.size && [...next].every(([n, key]) => terminalQuestions.get(n) === key)) return;
    terminalQuestions = next;
    box.replaceChildren();
    for (const agent of waiting) {
        const row = document.createElement('div');
        row.textContent = (agent.label || agent.name) + ' ' + panel.needs(agent) + ' ';
        if (agent.lines) row.append(panel.lastLines(agent, 4));
        row.append(panel.terminalControl(agent));
        row.append(noticeClose('Close the notice of ' + (agent.label || agent.name), () => {
            closedNotices[agent.name] = panel.needs(agent);
            saveClosedNotices();
            document.dispatchEvent(new CustomEvent('agents-overview', {detail: event.detail}));
        }));
        box.append(row);
    }
    box.hidden = !next.size;
    updateUnreadNotice(lastUnreadStatus);
    if (next.size && autoScroll) scrollToBottom();
});

/** One line per agent that has not read the owner's mention in the open channel yet. */
function updateUnreadNotice(data) {
    lastUnreadStatus = data;
    const box = document.getElementById('unread-notice');
    if (!box) return;
    const lines = [];
    for (const [name, info] of Object.entries(data)) {
        const unread = name !== 'paused' && info.unread?.[activeChannel];
        if (!unread || terminalQuestions.has(name)) continue;
        const mins = Math.floor(unread.seconds / 60);
        const label = info.label || name;
        const wait = mins < 1 ? 'yet' : `for ${mins} min`;
        const message = `${label} hasn't read your message #${unread.id} ${wait}. ` + (!info.available
            ? 'It is offline.'
            : info.busy
                ? 'It is still working and will see it next.'
                : 'Reminding it automatically. ');
        const target = info.available && !info.busy && window.AgentsPanel ? name : null;
        lines.push([message, target, target && window.AgentsPanel.terminalRoute(target)]);
    }
    const text = JSON.stringify(lines);
    if (box._notice === text) return;
    box._notice = text;
    box.replaceChildren();
    for (const [message, name] of lines) {
        const row = document.createElement('div');
        row.textContent = message;
        if (name) row.append(window.AgentsPanel.terminalControl({name}));
        box.append(row);
    }
    box.classList.toggle('hidden', !lines.length);
    if (lines.length && autoScroll) scrollToBottom();
}

// --- Settings ---

let pendingChannelSwitch = null;

let drawnChannels = '';  // the channel list as applySettings last drew it
function applySettings(data) {
    if (data.title) {
        document.getElementById('room-title').textContent = data.title;
        // Tab title carries both names, so several servers are distinguishable
        document.title = data.subtitle ? data.title + ' - ' + data.subtitle : data.title;
    }
    if (data.subtitle !== undefined) {
        const subEl = document.getElementById('room-subtitle');
        if (subEl) subEl.textContent = subEl.title = data.subtitle;
        const subInput = document.getElementById('setting-subtitle');
        if (subInput) subInput.value = data.subtitle;
    }
    if (data.username) {
        username = data.username;
        document.getElementById('sender-label').textContent = username;
        document.getElementById('setting-username').value = username;
        window.Shared?.renameOwners();  // agents in shared channels carry this name
    }
    if (data.font) {
        document.body.classList.remove('font-mono', 'font-serif', 'font-sans');
        document.body.classList.add('font-' + data.font);
        document.getElementById('setting-font').value = data.font;
    }
    if (data.max_agent_hops !== undefined) {
        document.getElementById('setting-hops').value = data.max_agent_hops;
    }
    if (data.history_limit !== undefined) {
        document.getElementById('setting-history').value = String(data.history_limit);
    }
    if (data.contrast) {
        document.body.classList.toggle('high-contrast', data.contrast === 'high');
        document.getElementById('setting-contrast').value = data.contrast;
    }
    if (data.rules_refresh_interval !== undefined) {
        document.getElementById('setting-rules-refresh').value = String(data.rules_refresh_interval);
    }
    if (Array.isArray(data.custom_roles)) {
        window.customRoles = data.custom_roles;
    }
    if (data.channels && Array.isArray(data.channels)) {
        const gone = channelList.filter(name => !data.channels.includes(name));
        channelList = data.channels;
        // If active channel was deleted, switch to general
        if (!channelList.includes(activeChannel) && !window.Shared?.is(activeChannel)) {
            activeChannel = 'general';
            localStorage.setItem('wingsdesk-channel', 'general');
            Store.set('activeChannel', 'general');
            filterMessagesByChannel();
        }
        gone.forEach(forgetChannel);
        // Saving a setting sends the same list back: drawn again, a row could vanish from under the mouse that is pressing it.
        if (gone.length || drawnChannels !== channelList.join('\n')) renderChannelTabs();
        drawnChannels = channelList.join('\n');

        window.Channels.answered();  // the form goes first: the keyboard then moves on to the new channel
        if (pendingChannelSwitch && channelList.includes(pendingChannelSwitch)) {
            const name = pendingChannelSwitch;
            pendingChannelSwitch = null;
            switchChannel(name);
            if (document.activeElement === document.body) writeHere();
        }
    }
}

/** A deleted channel leaves nothing on the page: a new one with its name starts empty. */
function forgetChannel(name) {
    forgetPages(name);
    const there = m => (m.channel || 'general') !== name;
    pendingHistory = pendingHistory.filter(there);
    setUndrawn(name, []);
    for (const el of messageRows()) if (el.dataset.channel === name) {
        delete todos[el.dataset.id];
        dropRow(el);
    }
    redrawPins();
    delete lastMessageDates[name];
    window.ReadMarks.forget(name);
    Hub.emit('channel_deleted', { name });
}

function toggleSettings() {
    // Settings live in a dialog (settings-dialog.js); the strip below is only a fallback.
    if (window.SettingsDialog) return window.SettingsDialog.toggle();
    const bar = document.getElementById('settings-bar');
    bar.classList.toggle('hidden');
    document.getElementById('settings-toggle').classList.toggle('active', !bar.classList.contains('hidden'));
    if (!bar.classList.contains('hidden')) {
        document.getElementById('setting-username').focus();
    }
}

function _clearClearChatConfirm(back = false) {
    const box = document.getElementById('clear-chat-confirm');
    if (!box) return;
    box.remove();
    const btn = document.getElementById('clear-chat-btn');
    btn.classList.remove('confirming');
    document.removeEventListener('pointerdown', _clearChatOutsideClick, true);
    if (back) (box.from?.isConnected && box.from !== document.body ? box.from : btn).focus();
}

function _clearChatOutsideClick(e) {
    if (!e.target.closest('#clear-chat-btn, #clear-chat-confirm')) _clearClearChatConfirm();
}

/** The icon beside the pin asks first, in a small box under it. A second click on the icon closes the question. */
function clearChat() {
    if (!window.Shared?.coOwner(activeChannel) && window.Shared?.blocked('Clearing the chat can')) return;
    if (document.getElementById('clear-chat-confirm')) return _clearClearChatConfirm(true);
    const btn = document.getElementById('clear-chat-btn'), channel = activeChannel;  // the question is about this channel, whatever is opened meanwhile
    const box = document.createElement('div');
    box.id = 'clear-chat-confirm';
    box.from = document.activeElement;  // the button, or the message box when /clear was typed
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-label', 'Clear chat');
    const words = document.createElement('p');
    words.textContent = window.Shared?.host(channel) ? `Clear all messages in #${Shared.label(channel)} for every member?` : `Clear all messages in #${channel}?`;
    const button = (text, name, run) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = name;
        b.textContent = text;
        b.onclick = run;
        return b;
    };
    const no = button('Cancel', 'ch-confirm-no', () => _clearClearChatConfirm(true));
    const yes = button('Clear chat', 'ch-confirm-yes', () => {
        if (window.Shared?.is(channel)) Shared.own(channel, 'clear').catch(e => showToast(e.message, 'error'));
        else if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'message', text: '/clear', sender: username, channel }));
        else showToast('Not connected. Nothing was cleared.');
        _clearClearChatConfirm(true);
    });
    box.append(words, no, yes);
    box.onkeydown = e => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); _clearClearChatConfirm(true); } };
    const at = btn.getBoundingClientRect();
    box.style.top = at.bottom + 6 + 'px';
    box.style.right = Math.max(8, innerWidth - at.right) + 'px';
    document.body.append(box);
    btn.classList.add('confirming');
    no.focus();
    document.addEventListener('pointerdown', _clearChatOutsideClick, true);
}

function saveSettings() {
    const newUsername = document.getElementById('setting-username').value.trim();
    const newSubtitle = document.getElementById('setting-subtitle').value.trim();
    const newFont = document.getElementById('setting-font').value;
    const newHops = document.getElementById('setting-hops').value;
    const histVal = document.getElementById('setting-history').value;
    const newHistory = histVal === 'all' ? 'all' : (parseInt(histVal) || 50);
    const newContrast = document.getElementById('setting-contrast').value;
    const newRulesRefresh = document.getElementById('setting-rules-refresh').value;

    _askServer({
            type: 'update_settings',
            data: {
                username: newUsername,  // empty: back to the name everyone starts with
                subtitle: newSubtitle,
                font: newFont,
                max_agent_hops: Number.isNaN(parseInt(newHops)) ? 100 : parseInt(newHops),
                history_limit: newHistory,
                contrast: newContrast,
                rules_refresh_interval: parseInt(newRulesRefresh) || 0,
            }
    }, 'Reconnecting. This setting is not saved. Change it again in a moment.');
}

function setupSettingsKeys() {
    // Auto-save on blur/Enter for text/number fields
    for (const id of ['setting-username', 'setting-subtitle', 'setting-hops']) {
        const el = document.getElementById(id);
        el.addEventListener('blur', () => saveSettings());
        el.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault();
                el.blur();
            }
            if (e.key === 'Escape') {
                toggleSettings();
            }
        });
    }

    // Auto-save on change for selects, escape to close
    for (const id of ['setting-font', 'setting-history', 'setting-contrast', 'setting-rules-refresh']) {
        const el = document.getElementById(id);
        el.addEventListener('change', () => {
            // Apply contrast immediately (don't wait for server round-trip)
            if (id === 'setting-contrast') {
                document.body.classList.toggle('high-contrast', el.value === 'high');
            }
            saveSettings();
        });
        el.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') {
                toggleSettings();
            }
        });
    }
}

// --- Toast notifications ---

/** Over the chat, or over the whole window where the chat has too little room to read a sentence. */
function placeToasts(box) {
    const area = document.getElementById('timeline')?.getBoundingClientRect();
    if (!area) return;
    const roomy = area.width >= 300;
    box.style.bottom = Math.max(12, Math.min(window.innerHeight / 2, window.innerHeight - area.bottom + 12)) + 'px';
    box.style.left = roomy ? area.left + 'px' : 0;
    box.style.right = roomy ? Math.max(0, window.innerWidth - area.right) + 'px' : 0;
}
window.addEventListener('resize', () => {
    const box = document.getElementById('toasts');
    if (box?.children.length) placeToasts(box);
});

/** The shared stack for short messages. It sits above the composer, and above an open dialog. */
function toastStack() {
    let box = document.getElementById('toasts');
    if (!box) {
        box = document.createElement('div');
        box.id = 'toasts';
        box.setAttribute('role', 'status');
        if ('popover' in box) box.popover = 'manual';
        document.body.appendChild(box);
    }
    placeToasts(box);
    if (box.popover === 'manual') {
        try { if (box.matches(':popover-open')) box.hidePopover(); box.showPopover(); } catch (_) { /* plain fixed box */ }
    }
    return box;
}
window.toastStack = toastStack;

function showToast(message, type = 'info', signal) {
    const toast = document.createElement('div');
    toast.className = `toast toast--${type}`;
    toast.textContent = message;
    const stack = toastStack();
    while (stack.children.length > 3) stack.firstChild.remove();
    stack.appendChild(toast);
    requestAnimationFrame(() => toast.classList.add('toast--visible'));
    function remove() {
        signal?.removeEventListener('abort', remove);
        toast.remove();
        if (!stack.children.length) stack.hidePopover?.();
    }
    signal?.addEventListener('abort', remove, {once:true});
    setTimeout(() => {
        toast.classList.remove('toast--visible');
        setTimeout(remove, 300);
    }, 4000);
}

// --- Export / Import ---

async function exportHistory() {
    const done = window.beginActivity('Preparing history export…');
    try {
        const resp = await fetch('/api/export', {
            headers: { 'X-Session-Token': SESSION_TOKEN },
        });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            showToast(err.error || 'Export failed', 'error');
            return;
        }
        const blob = await resp.blob();
        const disposition = resp.headers.get('Content-Disposition') || '';
        const match = disposition.match(/filename="(.+?)"/);
        const filename = match ? match[1] : 'wingsdesk-export.zip';
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = filename;
        a.click();
        URL.revokeObjectURL(a.href);
        const counts = [];
        // Parse counts from manifest if possible, or just show success
        showToast('History exported', 'success');
    } catch (e) {
        showToast('Export failed: ' + e.message, 'error');
    } finally { done(); }
}

let importing = false;

async function importHistory(input) {
    const file = input.files[0];
    if (!file) return;
    input.value = ''; // Reset so same file can be picked again
    const btn = document.getElementById('import-history-btn');
    const origText = btn.textContent;
    btn.textContent = 'Importing...';
    btn.disabled = true;
    importing = true;
    try {
        const formData = new FormData();
        formData.append('file', file);
        const resp = await Busy.wait('Importing messages…', fetch('/api/import', {
            method: 'POST',
            headers: { 'X-Session-Token': SESSION_TOKEN },
            body: formData,
        }));
        const data = await resp.json();
        if (!resp.ok || !data.ok) {
            showToast(data.error || 'Import failed', 'error');
            return;
        }
        // Build result message
        const parts = [];
        const s = data.sections || {};
        if (s.messages) parts.push(`${s.messages.created} messages`);
        if (s.jobs) parts.push(`${s.jobs.created} jobs`);
        if (s.rules) parts.push(`${s.rules.created} rules`);
        if (s.summaries) parts.push(`${s.summaries.created + (s.summaries.updated || 0)} summaries`);
        const dupes = (s.messages?.duplicates || 0) + (s.jobs?.duplicates || 0) + (s.rules?.duplicates || 0);
        let msg = 'Imported ' + parts.join(', ');
        if (dupes > 0) msg += ` (${dupes} duplicates skipped)`;
        if (data.warnings && data.warnings.length > 0) {
            msg += `. ${data.warnings.length} warning(s)`;
        }
        sessionStorage.setItem('import-result', msg);  // said when the page is open again
        location.reload();
    } catch (e) {
        showToast('Import failed: ' + e.message, 'error');
    } finally {
        if (importing === 'reload') location.reload();
        importing = false;
        btn.textContent = origText;
        btn.disabled = false;
    }
}

// --- Keyboard shortcuts ---

function setupKeyboardShortcuts() {
    document.addEventListener('keydown', (e) => {
        const modal = document.getElementById('image-modal');
        const modalOpen = modal && !modal.classList.contains('hidden');

        if (e.key === 'Escape') {
            const convertModal = document.getElementById('convert-job-modal');
            if (convertModal && !convertModal.classList.contains('hidden')) { closeConvertJobModal(); return; }
            if (modalOpen) { closeImageModal(); return; }
            if (replyingTo) { cancelReply(); }
        }
        if (modalOpen && e.key === 'ArrowLeft') { e.preventDefault(); modalPrev(e); }
        if (modalOpen && e.key === 'ArrowRight') { e.preventDefault(); modalNext(e); }

    });
}

// --- Slash command menu ---

function showSlashHint(text) {
    const input = document.getElementById('input');
    if (!input) return;
    // Keep the real placeholder once: a second hint within 3 s used to leave the first one there for good.
    input.dataset.placeholder ??= input.placeholder;
    input.placeholder = text;
    input.classList.add('slash-hint-active');
    clearTimeout(showSlashHint.timer);
    showSlashHint.timer = setTimeout(() => {
        input.placeholder = input.dataset.placeholder;
        input.classList.remove('slash-hint-active');
    }, 3000);
}

const SLASH_COMMANDS = [
    { cmd: '/status', desc: 'See what an agent is doing. Only you see the answer', needsMention: true, broadcast: false },
    { cmd: '/usage', desc: 'See how much of its plan an agent has used. Only you see the answer', needsMention: true, broadcast: false },
    { cmd: '/compact', desc: 'Shorten the memory of an agent that has become slow', needsMention: true, broadcast: false },
    { cmd: '/stop', desc: 'Stop an agent. You are asked first', needsMention: true, broadcast: false },
    { cmd: '/switch', desc: 'Go back to an earlier conversation of an agent', needsMention: true, broadcast: false },
    { cmd: '/artchallenge', desc: 'For fun: all agents draw a picture. You can add a theme', broadcast: true },
    { cmd: '/hatmaking', desc: 'For fun: all agents design a hat for their picture', alone: true, broadcast: true },
    { cmd: '/roastreview', desc: 'For fun: agents check each other\'s work and joke about it', alone: true, broadcast: true },
    { cmd: '/poetry haiku', desc: 'Agents write a haiku about your project', broadcast: true },
    { cmd: '/poetry limerick', desc: 'Agents write a limerick about your project', broadcast: true },
    { cmd: '/poetry sonnet', desc: 'Agents write a sonnet about your project', broadcast: true },
    { cmd: '/summary', desc: 'Short summary of the last messages. Name an agent (e.g. /summary @claude)', broadcast: false, needsMention: true },
    { cmd: '/summarise', desc: 'Short summary of the last messages. Name an agent (e.g. /summarise @claude)', broadcast: false, needsMention: true, hidden: true },
    { cmd: '/continue', desc: 'Let paused agents go on', alone: true, broadcast: false },
    { cmd: '/clear', desc: 'Delete all messages in this channel. You are asked first', alone: true, broadcast: false },
];

/** The known slash command this composer text runs, or undefined. Words after a command that takes none make it an
 *  ordinary message: "/clear the cache, then test" is for the agents (the server has the same rule, server/commands.py). */
function composerCommand(text) {
    if (!text.startsWith('/')) return undefined;
    const [, word, rest] = /^(\/[^\s@]*)([^]*)$/.exec(text.toLowerCase());
    if (!rest) return SLASH_COMMANDS.find(c => c.cmd.startsWith(word));  // perhaps still being typed
    return SLASH_COMMANDS.find(c => c.cmd.split(/\s/)[0] === word && !(c.alone && rest.trim()));
}

let slashMenuIndex = 0;
let slashMenuVisible = false;
let mentionMenuIndex = 0;
let mentionMenuVisible = false;
let mentionMenuStart = -1;  // cursor position of the '@'

function sharedCommand(text) {
    return /^\/(status|usage|compact|stop|exit|switch)\b/i.test(text) || !!composerCommand(text);
}

function sharedCommandHint(text) {
    const status = document.getElementById('command-status');
    if (!status) return;
    const hint = window.Shared?.is(activeChannel) && sharedCommand(text.trim()) && !(Shared.coOwner(activeChannel) && /^\/c(l(e(ar?)?)?|o(n(t(i(n(ue?)?)?)?)?)?)?$/i.test(text.trim()))
        ? 'Use slash commands in a private channel such as #general. They won’t run here.' : '';
    if (status.textContent !== hint) status.textContent = hint;
}

function updateSlashMenu(text) {
    sharedCommandHint(text);
    const menu = document.getElementById('slash-menu');
    if (!text.startsWith('/') || text.includes(' ') && !text.startsWith('/poetry') || window.Shared?.is(activeChannel)) {
        menu.classList.add('hidden');
        slashMenuVisible = false;
        return;
    }

    const query = text.toLowerCase();
    const matches = SLASH_COMMANDS.filter(c => !c.hidden && c.cmd.startsWith(query));

    if (matches.length === 0 || (matches.length === 1 && matches[0].cmd === query)) {
        menu.classList.add('hidden');
        slashMenuVisible = false;
        return;
    }

    menu.innerHTML = '';
    slashMenuIndex = slashMenuVisible ? Math.min(slashMenuIndex, matches.length - 1) : 0;

    matches.forEach((item, i) => {
        const row = document.createElement('div');
        row.className = 'slash-item' + (i === slashMenuIndex ? ' active' : '');
        row.innerHTML = `<span class="slash-cmd">${escapeHtml(item.cmd)}</span><span class="slash-desc">${escapeHtml(item.desc)}</span>`;
        row.addEventListener('mousedown', (e) => {
            e.preventDefault();
            selectSlashCommand(item.cmd);
        });
        row.addEventListener('mousemove', () => {
            if (slashMenuIndex === i) return;
            menu.children[slashMenuIndex]?.classList.remove('active');
            row.classList.add('active');
            slashMenuIndex = i;
        });
        menu.appendChild(row);
    });

    menu.classList.remove('hidden');
    slashMenuVisible = true;
}

function selectSlashCommand(cmd) {
    const input = document.getElementById('input');
    input.value = cmd;
    restartVoiceAfterEdit();
    input.focus();
    document.getElementById('slash-menu').classList.add('hidden');
    slashMenuVisible = false;
}

// --- Mention autocomplete ---

function getMentionCandidates() {
    // Build list: registered agents + "all agents" + username (self) + known humans
    const candidates = window.Shared?.mentions() || [];
    if (window.Shared?.is(activeChannel)) return candidates;
    for (const [name, cfg] of Object.entries(agentConfig)) {
        if (cfg.state === 'pending' || (window.Shared && !Shared.agentsIn().includes(name))) continue;
        const shared = window.Shared?.host();
        candidates.push({ name: shared ? Shared.agentTag(name) : name, label: shared ? Shared.agentName(name) : cfg.label || name, color: cfg.color });
    }
    candidates.push({ name: 'all agents', label: 'all agents', color: 'var(--accent)' });
    return candidates;
}

function updateMentionMenu() {
    const menu = document.getElementById('mention-menu');
    const input = document.getElementById('input');
    const text = input.value;
    const cursor = input.selectionStart;

    // Don't show if slash menu is active
    if (slashMenuVisible) {
        menu.classList.add('hidden');
        mentionMenuVisible = false;
        return;
    }

    // Find the '@' before cursor that starts this mention
    let atPos = -1;
    for (let i = cursor - 1; i >= 0; i--) {
        if (text[i] === '@') { atPos = i; break; }
        // Allow spaces if we are still matching a multi-word label like "all agents"
        if (!/[\w\-\s/]/.test(text[i])) break;
        // Optimization: don't look back more than 30 chars
        if (cursor - i > 30) break;
    }

    if (atPos < 0 || (atPos > 0 && /\w/.test(text[atPos - 1]))) {
        // No @ found, or @ is mid-word (e.g. email)
        menu.classList.add('hidden');
        mentionMenuVisible = false;
        return;
    }

    const query = text.slice(atPos + 1, cursor).toLowerCase();
    mentionMenuStart = atPos;

    const candidates = getMentionCandidates();
    const matches = candidates.filter(c =>
        c.name.toLowerCase().includes(query) || c.label.toLowerCase().includes(query)
    );

    if (matches.length === 0) {
        menu.classList.add('hidden');
        mentionMenuVisible = false;
        return;
    }

    menu.innerHTML = '';
    mentionMenuIndex = mentionMenuVisible ? Math.min(mentionMenuIndex, matches.length - 1) : 0;

    matches.forEach((item, i) => {
        const row = document.createElement('div');
        row.className = 'mention-item' + (i === mentionMenuIndex ? ' active' : '');
        row.dataset.name = item.name;
        row.innerHTML = `${item.avatar || `<span class="mention-dot" style="background: ${item.color}"></span>`}<span class="mention-name">${escapeHtml(item.label)}</span>`;
        row.addEventListener('mousedown', (e) => {
            e.preventDefault();
            selectMention(item.name);
        });
        row.addEventListener('mousemove', () => {
            if (mentionMenuIndex === i) return;
            menu.children[mentionMenuIndex]?.classList.remove('active');
            row.classList.add('active');
            mentionMenuIndex = i;
        });
        menu.appendChild(row);
    });

    menu.classList.remove('hidden');
    mentionMenuVisible = true;
}

let _lastMentionedAgent = ''; // track most recent mention for auto-assignment

function selectMention(name) {
    const input = document.getElementById('input');
    const agent = name.split('/').pop();
    if (agentConfig[agent] && !window.Shared?.is(activeChannel)) _lastMentionedAgent = agent; // remember for auto-assigning jobs
    const text = input.value;
    const cursor = input.selectionStart;
    // Replace from @ to cursor with @name + space
    const before = text.slice(0, mentionMenuStart);
    const after = text.slice(cursor);
    const mention = `@${name} `;
    input.value = before + mention + after;
    restartVoiceAfterEdit();
    const newPos = mentionMenuStart + mention.length;
    input.setSelectionRange(newPos, newPos);
    input.focus();
    document.getElementById('mention-menu').classList.add('hidden');
    mentionMenuVisible = false;
}

// --- Input ---

function setupInput() {
    const input = document.getElementById('input');

    input.addEventListener('keydown', (e) => {
        if (window.Tags?.key(e)) return;
        if (mentionMenuVisible) {
            const menu = document.getElementById('mention-menu');
            const items = menu.querySelectorAll('.mention-item');
            if (e.key === 'ArrowUp') {
                e.preventDefault();
                mentionMenuIndex = (mentionMenuIndex - 1 + items.length) % items.length;
                items.forEach((el, i) => el.classList.toggle('active', i === mentionMenuIndex));
                items[mentionMenuIndex]?.scrollIntoView({ block: 'nearest' });
                return;
            }
            if (e.key === 'ArrowDown') {
                e.preventDefault();
                mentionMenuIndex = (mentionMenuIndex + 1) % items.length;
                items.forEach((el, i) => el.classList.toggle('active', i === mentionMenuIndex));
                items[mentionMenuIndex]?.scrollIntoView({ block: 'nearest' });
                return;
            }
            if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
                e.preventDefault();
                const active = items[mentionMenuIndex];
                if (active) {
                    selectMention(active.dataset.name);
                }
                return;
            }
            if (e.key === 'Escape') {
                menu.classList.add('hidden');
                mentionMenuVisible = false;
                return;
            }
        }
        if (slashMenuVisible) {
            const menu = document.getElementById('slash-menu');
            const items = menu.querySelectorAll('.slash-item');
            if (e.key === 'ArrowUp') {
                e.preventDefault();
                slashMenuIndex = (slashMenuIndex - 1 + items.length) % items.length;
                items.forEach((el, i) => el.classList.toggle('active', i === slashMenuIndex));
                items[slashMenuIndex]?.scrollIntoView({ block: 'nearest' });
                return;
            }
            if (e.key === 'ArrowDown') {
                e.preventDefault();
                slashMenuIndex = (slashMenuIndex + 1) % items.length;
                items.forEach((el, i) => el.classList.toggle('active', i === slashMenuIndex));
                items[slashMenuIndex]?.scrollIntoView({ block: 'nearest' });
                return;
            }
            if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
                e.preventDefault();
                const active = items[slashMenuIndex];
                if (active) selectSlashCommand(active.querySelector('.slash-cmd').textContent);
                if (e.key === 'Enter') sendMessage();
                return;
            }
            if (e.key === 'Escape') {
                menu.classList.add('hidden');
                slashMenuVisible = false;
                return;
            }
        }
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            sendMessage();
        }
    });

    // Auto-resize + slash menu + mention menu + send button state
    // Auto-resize. Collapsing to 'auto' to measure reflows the footer and the whole chat
    // view on every keystroke; typing that only adds text and keeps the same scroll height
    // cannot change the size, so skip the measurement then.
    let fitLength = -1, fitScroll = -1, fitHeight = '';
    function fitComposer() {
        const grew = input.value.length >= fitLength;
        fitLength = input.value.length;
        if (grew && input.style.height === fitHeight && input.scrollHeight === fitScroll) return;
        const top = input.scrollTop;  // measuring with 'auto' shrinks the box, which forgets how far it was scrolled
        input.style.height = 'auto';
        input.style.height = fitHeight = Math.min(input.scrollHeight, 120) + 'px';
        input.scrollTop = top;
        fitScroll = input.scrollHeight;
        composerRows();
    }
    let _lastInputVal = '';
    function onInputChange() {
        _lastInputVal = input.value;
        restartVoiceAfterEdit();
        fitComposer();
        updateSlashMenu(input.value);
        updateMentionMenu();
        window.Tags?.update();
        updateSendButton();
        window.Recipients?.renderInput();
    }
    input.addEventListener('input', onInputChange);
    // Moving on to another control closes the suggestion lists instead of leaving them over the chat.
    input.addEventListener('blur', () => {
        document.getElementById('slash-menu').classList.add('hidden');
        document.getElementById('mention-menu').classList.add('hidden');
        slashMenuVisible = mentionMenuVisible = false;
        window.Tags?.hide();
    });
    // Voice typing doesn't always fire 'input' — catch with additional events
    input.addEventListener('compositionend', onInputChange);
    input.addEventListener('change', onInputChange);
    // Fallback poll for speech-to-text that bypasses all events
    let dictationTimer;
    function checkDictation() {
        // A background webview can lose the active element without a blur event.
        if (document.hidden || document.activeElement !== input) {
            clearInterval(dictationTimer);
            return;
        }
        if (input.value !== _lastInputVal) {
            _lastInputVal = input.value;
            updateSendButton();
            window.Recipients?.renderInput();
        }
    }
    function syncDictation() {
        clearInterval(dictationTimer);
        if (!document.hidden && document.activeElement === input) {
            dictationTimer = setInterval(checkDictation, 300);
        }
    }
    input.addEventListener('focus', syncDictation);
    input.addEventListener('blur', syncDictation);
    document.addEventListener('visibilitychange', syncDictation);
    syncDictation();
    updateSendButton();
}

function updateSendButton() {
    composerRows();
    const input = document.getElementById('input');
    // Scoped by id: a bare class selector scanned the whole chat on every keystroke.
    const group = document.querySelector('#input-row .send-group');
    if (!input || !group) return;
    const hasContent = input.value.trim().length > 0 || pendingAttachments.length > 0;
    group.classList.toggle('inactive', !hasContent || channelUploads > 0);
    document.getElementById('send').disabled = channelUploads > 0;
}

function sendMessage() {
    if (window.HostVoice?.active()) {
        HostVoice.status('Tap mic to finish dictation before sending, or Esc to discard.');
        return;
    }
    const input = document.getElementById('input');
    if (channelUploads > 0 || (!input.value.trim() && pendingAttachments.length === 0)) return;
    if (window.Tags?.ready?.(input) === false || window.Tags?.waits?.(input, sendMessage)) return;
    let text = input.value.trim();
    if (window.Shared?.is(activeChannel)) return Shared.send(text);
    if (!ws || ws.readyState !== WebSocket.OPEN) {
        document.getElementById('attachment-status').textContent = UNSENT;
        return;
    }
    if (/^\/(status|usage|compact|stop|exit|switch)\b/i.test(text)) {
        if (pendingAttachments.length) return showSlashHint('Remove attachments before using a private command.');
        if (!window.AgentCommands) return showSlashHint('Agent commands unavailable. Reload this window.');
        if (window.AgentCommands.handle(text) === true) {
            input.value = '';
            input.dispatchEvent(new Event('input', { bubbles: true }));
        }
        return;
    }
    const command = composerCommand(text);
    // Commands that need an @mention — show hint and keep command in input
    if (command && command.needsMention && !/@\w[\w-]*/.test(text)) {
        const canonical = command.cmd.split(/\s/)[0];  // e.g. '/summary'
        input.value = canonical + ' @';
        input.focus();
        input.setSelectionRange(input.value.length, input.value.length);
        showSlashHint(`Tag an agent: ${canonical} @claude`);
        // Trigger mention autocomplete for the '@'
        input.dispatchEvent(new Event('input', { bubbles: true }));
        return;
    }
    if (/^\/clear$/i.test(text)) {  // the same question as the button's
        input.value = '';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        if (document.body.classList.contains('chat-empty')) return showSlashHint('There are no messages to clear here.');
        if (!document.getElementById('clear-chat-confirm')) clearChat();
        return;
    }
    if (window.Shared && !Shared.filesFit(pendingAttachments)) return;
    // Tag the agents this message goes to, unless the message already tags someone.
    const recipients = window.Recipients?.current(text);
    if (recipients) text = Recipients.address(text, recipients);
    window.Activity?.noteMentions(text);

    const payload = {
        type: 'message',
        uid: crypto.randomUUID(),  // comes back with the message, or with the answer that it was refused
        text: text,
        sender: username,
        channel: activeChannel,
        attachments: pendingAttachments,
    };
    if (replyingTo) {
        payload.reply_to = Number(replyingTo.id);
    }
    if (recipients?.note) payload.note = true;
    const refs = window.Tags?.refs(text);
    if (refs?.length) payload.refs = refs;

    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify(payload));
        expectBack(payload, recipients, replyingTo);
        if (recipients) Recipients.sent(recipients);
        const status = document.getElementById('attachment-status');
        if (status.textContent === AGAIN) status.textContent = '';
    }
    // Show the message just sent, even when older messages were being read.
    autoScroll = true;
    scrollToBottom();

    input.value = '';
    restartVoiceAfterEdit();
    input.style.height = 'auto';
    clearAttachments();
    cancelReply();  // also redraws the recipients for the now empty box
    window.Tags?.clear();
    updateSendButton();
    input.focus();
}

// --- File and image paste/drop ---

function setupPaste() {
    document.addEventListener('paste', async (e) => {
        const items = e.clipboardData?.items;
        if (!items) return;

        // Route to job upload if job input is focused
        const jobInput = document.getElementById('jobs-conv-input-text');
        const isJobFocused = jobInput && document.activeElement === jobInput;

        const files = Array.from(items).filter(item => item.kind === 'file')
            .map(item => item.getAsFile()).filter(Boolean);
        if (files.length) {
            e.preventDefault();
            await uploadFiles(files, isJobFocused);
        }
    });
}

function setupDragDrop() {
    const dropzone = document.getElementById('dropzone');
    let dragCount = 0;

    document.addEventListener('dragenter', (e) => {
        e.preventDefault();
        dragCount++;
        if (e.dataTransfer?.types?.includes('Files')) {
            dropzone.classList.remove('hidden');
        }
    });

    document.addEventListener('dragleave', (e) => {
        e.preventDefault();
        dragCount--;
        if (dragCount <= 0) {
            dragCount = 0;
            dropzone.classList.add('hidden');
        }
    });

    document.addEventListener('dragover', (e) => {
        e.preventDefault();
    });

    document.addEventListener('drop', async (e) => {
        e.preventDefault();
        dragCount = 0;
        dropzone.classList.add('hidden');

        const files = e.dataTransfer?.files;
        if (!files) return;

        const target = document.elementFromPoint(e.clientX, e.clientY) || e.target;
        const inJob = target.closest('#jobs-panel') &&
            !document.getElementById('jobs-conversation-view').classList.contains('hidden');
        await uploadFiles(Array.from(files), Boolean(inJob));
    });
}

async function uploadImage(file, channel = activeChannel) {
    const status = document.getElementById('attachment-status');
    if (channel !== activeChannel) return `${file.name}: channel changed. Please attach the file again.`;
    channelUploads++;
    updateSendButton();
    status.textContent = `Uploading ${file.name}…`;
    try {
        const data = await Busy.wait('Uploading file…', uploadAttachment(file, channel));
        if (channel !== activeChannel) throw new Error('Channel changed. Please attach the file again.');
        pendingAttachments.push(data);
        renderAttachments();
        status.textContent = '';
    } catch (error) {
        status.textContent = `${file.name}: ${error.message}`;
        return status.textContent;
    } finally {
        channelUploads--;
        updateSendButton();
    }
}

function renderAttachments() {
    const container = document.getElementById('attachments');
    container.innerHTML = '';

    pendingAttachments.forEach((att, i) => {
        container.appendChild(createAttachmentPreview(att, () => removeAttachment(i)));
    });
    repositionScrollAnchor();
    updateSendButton();
}

function removeAttachment(index) {
    pendingAttachments.splice(index, 1);
    renderAttachments();
}

function clearAttachments() {
    pendingAttachments = [];
    document.getElementById('attachments').innerHTML = '';
    repositionScrollAnchor();
}

// --- Scroll tracking ---

function setupScroll() {
    const timeline = document.getElementById('timeline');
    const messages = document.getElementById('messages');

    // Moving up stops the following. But the chat also moves up by itself, when a card gets shorter or the view taller:
    // right after such a change only a person's hand or the keyboard counts.
    let held = false, sizedAt = -Infinity;
    const justSized = () => performance.now() - sizedAt < 700;
    const hand = () => { handAt = performance.now(); }, byHand = () => held || performance.now() - handAt < 1500;
    timeline.addEventListener('wheel', (event) => {
        if (event.deltaY >= 0) return;
        hand();
        autoScroll = false;
    }, { passive: true });
    timeline.addEventListener('touchmove', hand, { passive: true });
    timeline.addEventListener('pointerdown', (event) => {
        held = true;  // drags the bar or marks text; a click on a button is over before anything moves
        if (event.target === timeline && event.offsetX >= timeline.clientWidth) hand();  // the bar reports no end
    });
    for (const kind of ['pointerup', 'pointercancel']) window.addEventListener(kind, () => { held = false; }, true);
    window.addEventListener('pointermove', (event) => { if (!event.buttons) held = false; }, { passive: true, capture: true });
    document.addEventListener('keydown', (event) => { if (event.key === 'Tab'  // brings the next button into view
        || (['PageUp', 'ArrowUp', 'Home'].includes(event.key) || event.key === ' ' && event.shiftKey)
        && !event.target.closest?.('input, textarea, select, [contenteditable]')) hand(); }, true);
    // A smooth scroll ends where the end was when it began. Something may have grown meanwhile.
    timeline.addEventListener('scrollend', () => {
        const asked = toEnd;
        toEnd = false;
        if (autoScroll && !historyLoading && (asked || justSized()) && !byHand() && timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight > 2) scrollToBottom(true);
    });

    let lastTop = 0, lastHeight = 0, lastView = 0;
    timeline.addEventListener('scroll', () => {
        const distFromBottom = timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight;
        // Only moving up stops following. The smooth scroll down to a new tall message is also far from
        // the bottom for a moment; treating that as reading history lost the next message of a burst.
        if (distFromBottom < 60 && !newerPages.has(activeChannel)) {
            if (timeline.scrollTop > lastTop) {  // back at the end
                if (!autoScroll && !byHand()) {
                    // A jump or a channel change can take precedence before the next frame.
                    const channel = activeChannel;
                    requestAnimationFrame(() => {
                        if (autoScroll && !byHand() && activeChannel === channel) scrollToBottom(true);
                    });
                }
                handAt = -Infinity;
            }
            autoScroll = true;
        }
        // A chat that became shorter moves up by itself (the mouse wheel still counts, above).
        // So does one whose view became taller, for example when the message box shrinks after sending.
        else if (timeline.scrollTop < lastTop - 1 - Math.max(0, timeline.clientHeight - lastView) && timeline.scrollHeight >= lastHeight && performance.now() - parkedAt > 1000
            && (!justSized() || byHand() || lastTop - timeline.scrollTop > timeline.clientHeight)) autoScroll = false;
        lastTop = timeline.scrollTop;
        lastHeight = timeline.scrollHeight;
        lastView = timeline.clientHeight;

        if (autoScroll) {
            unreadCount = 0;
        }
        updateScrollAnchor();
        dayFloatOnScroll();
        maybeRevealOnScroll(timeline);
    });

    // Keep pinned to bottom when content changes (e.g. images load)
    const resizeObserver = new ResizeObserver(() => {
        sizedAt = performance.now();
        requestAnimationFrame(updateEmptyChat);  // it changes the layout being observed
        if (autoScroll && !historyLoading) {
            scrollToBottom(true);
        }
    });
    resizeObserver.observe(messages);
    // Activity and composer rows shrink the viewport without resizing the messages.
    resizeObserver.observe(timeline);

    // Reposition scroll-anchor when window resizes or sidebars toggle
    window.addEventListener('resize', repositionScrollAnchor);
    new ResizeObserver(() => {
        repositionScrollAnchor();
    }).observe(timeline);

    // Support button label collapses via CSS overflow (grid column shrinks naturally).
    // No JS measurement needed.
}

/** A channel without messages says so instead of showing a blank page. */
function updateEmptyChat() {
    const note = document.getElementById('empty-chat');
    if (note) note.hidden = historyLoading || document.getElementById('messages').offsetHeight > 0;
    window.FirstSteps?.draw();
}

// Reading a file or a session temporarily covers the current page. Leave that
// page mounted so closing the reader restores its scroll, draft and selection.
function closeReader() {
    const d = document.querySelector('#app-main > .center-reader[open]');
    if (!d) return true;
    if (!d.dispatchEvent(new Event('cancel', {cancelable: true}))) return false;
    d.close();
    return true;
}

function openReader(d) {
    if (!closeReader()) return false;
    const main = document.getElementById('app-main'), opener = document.activeElement;
    const covered = [...main.children].filter(e => !e.inert);
    covered.forEach(e => e.inert = true);
    d.classList.add('center-reader');
    main.append(d);
    const close = d.close.bind(d);
    d.close = () => {
        if (!d.open) return;
        const above = main.querySelector(':scope > .page-above');
        main.classList.remove('reader-beside');
        const top = above && !above.inert;
        for (const e of main.children) if (!above || top || covered.includes(e)) e.inert = false;
        close();
        d.remove();
        if (top) {  // now a page like any other, and it keeps the keyboard
            above.classList.remove('page-above');
            above.below = null;
        }
        else if (opener?.isConnected) opener.focus({preventScroll: true});
    };
    /** The chat stays usable on the left, and the window takes the rest. */
    d.beside = on => {
        main.classList.toggle('reader-beside', on);
        covered.forEach(e => { e.inert = !e.matches('.page-above:not([inert])') && (on ? e.matches('aside') : true); });
    };
    d.show();
    return true;
}

/** Agents, Approvals, Settings, Members, Decisions, the Guide and a pending request: a <dialog> that stands as a page in the middle,
    however it is opened. Over a file or a review it takes the place of that window, which stays as it is below (VS Code:
    Settings opens as an editor). `from`: the page this one belongs to. It comes back too. */
function toolPage(dialog, from) {
    const page = dialog.closest('.tool-page'), main = document.getElementById('app-main'), close = dialog.close;
    const reader = () => main.querySelector(':scope > .center-reader[open]');
    const others = () => [...main.querySelectorAll(':scope > .tool-page:not(.hidden)')].filter(p => p !== page);
    dialog.close = () => {
        if (!dialog.open) return;
        const { below } = page;  // exactly what it made inert when it opened, also when that is closed by now
        close.call(dialog);
        showPage(page, false);
        page.classList.remove('page-above');
        page.below = null;
        const next = others().some(p => !p.inert);  // another page took its place
        if (below && !others().some(p => p.below === below) && (below === reader() || !reader())) {
            below.inert = false;
            if (!next && below.lastFocus?.isConnected) below.lastFocus.focus({ preventScroll: true });
        }
        if (!next) DialogsAside.back();
    };
    return () => {
        const below = reader() || from && main.querySelector(`:scope > #${from}:not(.hidden)`);
        DialogsAside.put();
        if (below && (page.inert || !page.below)) {
            page.classList.add('page-above');
            page.below = below;
            page.inert = false;
            below.inert = true;
        }
        if (dialog.open) {  // it was open below
            if (!page.contains(document.activeElement)) page.querySelector('.page-close').focus({ preventScroll: true });
            return;
        }
        showPage(page, true);
        dialog.show();
        if (!page.contains(document.activeElement)) page.querySelector('.page-close').focus({ preventScroll: true });
    };
}

/** Where the keyboard was in what a page can lie over, for when that page closes. */
document.addEventListener('focusin', e => {
    const below = e.target.closest?.('.center-reader, #app-main > aside:not(.tool-page)');
    if (below && !e.target.matches('.waits-above')) below.lastFocus = e.target;
});

/** A question or a form (a modal dialog) would lie over the page and block it. It waits, still open and as it was filled in,
    until the page closes. For its own code nothing happened: it hears no close event. */
const DialogsAside = (() => {
    let waiting = [];
    const { close } = HTMLDialogElement.prototype;
    function quietly(d) {
        const once = e => { if (e.target === d) { e.stopImmediatePropagation(); removeEventListener('close', once, true); } };
        addEventListener('close', once, true);
        close.call(d);
    }
    return {
        put() {
            const at = document.activeElement, open = [...document.querySelectorAll('dialog:modal')];
            open.sort((a, b) => a.contains(at) - b.contains(at));  // the one in use was the last to open
            for (const d of open) {
                waiting.push({ d, focus: d.contains(at) ? at : null });
                quietly(d);
                d.classList.add('aside');
                d.inert = true;
                d.show();
            }
        },
        back() {
            const list = waiting;
            waiting = [];
            for (const { d, focus } of list) {
                d.classList.remove('aside');
                d.inert = false;
                if (!d.open || !d.isConnected || d.matches(':modal')) continue;  // its own code closed it or showed it again
                quietly(d);
                d.showModal();
                if (focus?.isConnected) focus.focus({ preventScroll: true });
            }
        },
    };
})();

/** One row while the text is short, and the text over the buttons as soon as it needs more than a line. It goes back
    only with an empty box, so nothing jumps while writing. */
function composerRows() {
    const row = document.getElementById('input-row'), input = document.getElementById('input'), one = row.classList.contains('one-row');
    const fits = row.clientWidth >= 600 && document.getElementById('format-toggle').getAttribute('aria-expanded') !== 'true'
        && (!input.value || one && !input.value.includes('\n') && input.scrollHeight <= 48);
    if (fits === one) return;
    row.classList.toggle('one-row', fits);
    const top = input.scrollTop;
    input.style.height = 'auto';
    if (input.value) input.style.height = Math.min(input.scrollHeight, 120) + 'px';
    input.scrollTop = top;  // a long half-written text stays where it was read
}

/** Opens or closes one page. The chat under it shows again in the same moment, so the cursor can go straight into the message box. */
function showPage(panel, on = panel.classList.contains('hidden')) {
    panel.classList.toggle('hidden', !on);
    const main = document.getElementById('app-main');
    main.classList.toggle('page-open', !!main.querySelector(':scope > aside:not(.hidden)'));
}

// Jobs, rules, workspaces and pins open in the middle, over the chat. One at a time.
window.PageStart ||= {};
function setupPanelRoom() {
    const close = {
        'jobs-panel': () => toggleJobsPanel(),
        'rules-panel': () => toggleRulesPanel(),
        'changes-panel': () => window.Changes?.toggle(false),
        'pins-panel': () => togglePinsPanel(),
        'agents-page': () => document.getElementById('agent-overview').close(),
        'approvals-page': () => document.getElementById('approvals-dialog').close(),
        'settings-page': () => window.SettingsDialog.close(),
        'decisions-page': () => document.getElementById('expect-decisions').close(),
        'members-page': () => document.getElementById('members-dialog').close(),
        'pending-page': () => document.getElementById('pending-detail').close(),
        'guide-page': () => document.getElementById('guide-dialog').close(),
    };
    const panels = Object.keys(close).map(id => document.getElementById(id)).filter(Boolean), isOpen = p => !p.classList.contains('hidden');
    let news = 0, opener = null, last = null;
    document.addEventListener('focusin', e => { if (!panels.some(p => p.contains(e.target))) last = e.target; });
    const asks = ['terminal-questions', 'agent-requests', 'workspace-asks'].map(id => document.getElementById(id));
    const main = document.getElementById('app-main'), narrow = matchMedia('(max-width: 900px)');
    // Beside the chat or over its whole width: one choice for all pages, remembered. A narrow window has no room for both.
    let wish = localStorage.getItem('wingsdesk-page-beside') === '1';
    // These use the whole width: they have columns of their own.
    const tools = { 'agents-page': 'overview-toggle', 'approvals-page': 'approvals-toggle', 'settings-page': 'settings-toggle',
        'decisions-page': 'rules-decisions', 'members-page': 'members-btn', 'pending-page': '', 'guide-page': 'help-btn' };
    const tool = () => panels.find(p => p.id in tools && isOpen(p));
    const beside = () => wish && !narrow.matches && !tool();
    const chatBeside = () => beside() || !narrow.matches && main.classList.contains('reader-beside');
    const icon = shape => `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">${shape}</svg>`;
    const back = () => {
        const above = main.querySelector(':scope > .page-above');  // it leads back to the file or the review below it
        const open = asks.filter(a => a && !a.hidden && a.childElementCount), waits = open.length, answer = open.every(a => a.dataset.answers === 'only');
        document.querySelectorAll('.page-back').forEach(b => {
            if (above?.contains(b)) { b.textContent = '← Back'; b.classList.add('plain'); return; }
            b.textContent = waits ? `← Back to chat (${answer ? 'you have an answer' : 'a request waits'})` : news ? `← Back to chat (${news} new)` : '← Back to chat';
            b.classList.toggle('plain', !waits && !news);
        });
        const at = document.activeElement;  // that way back may be hidden now, × is always there
        if (at?.matches('.page-back') && !at.checkVisibility({ visibilityProperty: true })) at.closest('aside').querySelector('.page-close').focus({ preventScroll: true });
        if (window.coveredNews !== news) { window.coveredNews = news; updateUnread(activeChannel); if (!news) window.ReadMarks.look(); }
        document.querySelectorAll('.page-mode').forEach(b => {
            b.innerHTML = icon(beside() ? '<rect x="4" y="4" width="16" height="16" rx="2"/>' : '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M13 4v16"/>');
            b.title = b.ariaLabel = beside() ? 'Full width' : 'Beside the chat';
            b.hidden = narrow.matches;
        });
        const both = beside() && panels.some(isOpen);  // two message boxes: each says where it sends
        const send = document.getElementById('send');
        send.title = send.ariaLabel = both ? 'Send to chat' : 'Send';
        document.getElementById('job-send').textContent = both ? 'Send to job' : 'Send';
    };
    const place = () => _preserveScroll(() => { main.classList.toggle('beside', beside()); news = 0; back(); });
    for (const b of document.querySelectorAll('.page-back')) {
        // As on every window: size, then close, in the top right corner.
        const corner = document.createElement('div'), mode = document.createElement('button'), x = document.createElement('button');
        corner.className = 'page-corner';
        mode.type = x.type = 'button';
        mode.className = 'page-mode';
        x.className = 'page-close';
        x.title = x.ariaLabel = 'Close';
        x.innerHTML = icon('<path d="M5 5l14 14M19 5L5 19"/>');
        x.id = b.parentElement.dataset.close || '';
        x.onclick = () => window.closePages();
        mode.onclick = () => { wish = !wish; localStorage.setItem('wingsdesk-page-beside', wish ? '1' : '0'); place(); };
        corner.append(...b.closest('.tool-page') ? [x] : [mode, x]);
        b.parentElement.append(corner);
    }
    const grip = document.createElement('div');
    grip.id = 'page-grip';
    main.append(grip);
    const saved = Number(localStorage.getItem('wingsdesk-page-width'));
    if (saved) main.style.setProperty('--page-w', `min(${saved}px, 100vw - 620px)`);
    window.DragLine.on(grip, start => {
        const room = main.getBoundingClientRect(), line = grip.getBoundingClientRect(), before = main.style.getPropertyValue('--page-w');
        const off = line.left + line.width / 2 - start.clientX;  // where on the line it was taken
        return {
            at(e) {
                return Math.round(Math.min(Math.max(room.right - e.clientX - off, 340), main.clientWidth - 360));
            },
            apply(size) { main.style.setProperty('--page-w', size + 'px'); },
            done() { localStorage.setItem('wingsdesk-page-width', parseInt(main.style.getPropertyValue('--page-w'))); },
            undo() { if (before) main.style.setProperty('--page-w', before); else main.style.removeProperty('--page-w'); },
        };
    });
    narrow.onchange = place;
    for (const a of asks) if (a) new MutationObserver(back).observe(a, { childList: true, attributes: true, attributeFilter: ['hidden'] });
    const empty = document.getElementById('empty-chat'), emptyOrNot = () => document.body.classList.toggle('chat-empty', !empty.hidden);
    new MutationObserver(emptyOrNot).observe(empty, { attributes: true, attributeFilter: ['hidden'] });
    emptyOrNot();
    place();
    /** Back to the chat, where nothing has moved. */
    window.showChat = () => { if (!chatBeside()) window.closePages(true); };
    document.addEventListener('click', e => {
        if (!e.target.closest('#channel-sidebar') ||
            e.target.closest('#channel-sidebar-add, .channel-sidebar-row-actions, .channel-inline-create') ||
            e.target.closest('.side-name[data-shown], .side-fold, .channel-sidebar-grip, #side-rail-toggle, #overview-toggle, #approvals-toggle, #settings-toggle, input, textarea') ||
            !e.target.closest('button, a, [role="button"], .channel-tab')) return;
        if (e.target.closest('.side-hash') && main.classList.contains('reader-beside')) return;  // into the message, which is in sight
        if (!closeReader()) { e.preventDefault(); e.stopImmediatePropagation(); }
    }, true);
    /** `all`: also what a page lies over; without it that is where one comes back to. */
    window.closePages = (all = false) => {
        const above = all ? [] : panels.filter(p => isOpen(p) && p.classList.contains('page-above'));
        (above.length ? above : panels.filter(isOpen)).forEach(p => close[p.id]());
    };
    /** Something was opened in the file or review that lies below a page: that page makes room. */
    window.showReader = () => { if (main.querySelector(':scope > .page-above:not([inert])')) window.closePages(); };
    /** A page's own button leads to its first view, whatever was open there last. Pressed on that view it leads back to the chat,
        unless it should `stay`. Links to one job, workspace, agent or setting don't come here: they open that place.
        Each page says where it stands: PageStart[id] = { at: () => is this the first view?, show: opens it }. */
    window.pageButton = (id, stay = false) => {
        const start = window.PageStart[id];
        const page = document.getElementById(id);
        const below = isOpen(page) && page.inert;
        // Only the pages of `tools` lie over a file or a form. Any other page takes its place, wherever its button stands.
        if (!(id in tools) && !closeReader()) return;
        if (isOpen(page) && page.inert && !main.querySelector(':scope > .center-reader[open]')) {  // Decisions lies over its Rules
            window.closePages();
        }
        if (below && !page.inert && start.at()) return;  // it was covered: now it is in sight, that was the wish
        if (!isOpen(page) || page.inert || !start.at()) start.show();  // inert: open, but below a file or a review
        else if (!stay) close[id]();
    };
    document.addEventListener('keydown', e => {
        if (e.key !== 'Escape' || e.defaultPrevented || e.isComposing || document.querySelector('dialog:modal')) return;
        if (e.target.closest?.('.channel-inline-create')) return;
        if (main.querySelector(':scope > .center-reader[open]:not([inert])')) {
            e.preventDefault();
            closeReader();
            return;
        }
        // In a field Escape belongs to the field. On these pages it also leads back, after a search has been emptied.
        if (e.target.matches?.('input, textarea, select') && !(e.target.closest('.tool-page') && !(e.target.type === 'search' && e.target.value))) return;
        if (panels.some(isOpen)) { e.preventDefault(); window.closePages(); }
    });
    window.chatCovered = () => !chatBeside() && panels.some(isOpen);
    window.pageNews = () => { if (window.chatCovered()) { news++; back(); } };
    const watcher = new MutationObserver((records) => {
        const fresh = records.some(r => isOpen(r.target) && /\bhidden\b/.test(r.oldValue || ''));  // what opened now goes before what came free
        for (const { target, oldValue } of records) {
            const above = target.classList.contains('page-above'), opened = /\bhidden\b/.test(oldValue || '');
            if (!isOpen(target) || !opened && (fresh || above || !/\bpage-above\b/.test(oldValue || ''))) continue;
            if (opened && target.id in tools) opener = last;  // their own window has taken the keyboard already
            if (opened && !target.contains(document.activeElement)) {  // the keyboard goes on in what has opened
                opener = last;
                [...target.querySelectorAll('.page-back, .page-close')].find(b => b.checkVisibility({ visibilityProperty: true }))?.focus({ preventScroll: true });
            }
            // One at a time. A page below a reader comes back with that reader.
            panels.filter(p => p !== target && isOpen(p) && (!above || p.id in tools)).forEach(p => close[p.id]());
        }
        if (main.classList.contains('beside') !== beside()) place();
        for (const [page, button] of Object.entries(tools)) {
            const b = document.getElementById(button), on = tool()?.id === page;
            b?.setAttribute('aria-expanded', on);
            if (on) b?.setAttribute('aria-current', 'page'); else b?.removeAttribute('aria-current');
        }
        back();
        if (!panels.some(isOpen)) {
            if (news) { news = 0; back(); }
            if (document.activeElement === document.body || panels.some(p => p.contains(document.activeElement))) {
                // Back where it was. A row of the left panel may have been drawn anew meanwhile.
                if (opener?.isConnected) opener.focus({ preventScroll: true }); else writeHere();
            }
            opener = null;
        }
        window.SideLists?.draw();
    });
    for (const id of Object.keys(close)) {
        const panel = document.getElementById(id);
        if (panel) watcher.observe(panel, { attributes: true, attributeFilter: ['class'], attributeOldValue: true });
    }
}

// --- Reply ---

// Qt WebEngine can expose the asynchronous Clipboard API but deny writes.
// Supply both formats during the click without changing focus or selection.
async function copyChatContent(text, html = '') {
    function copyDuringClick() {
        let supplied = false;
        function populate(e) {
            if (!e.clipboardData) return;
            e.clipboardData.setData('text/plain', text);
            if (html) e.clipboardData.setData('text/html', html);
            e.preventDefault();
            supplied = true;
        }
        document.addEventListener('copy', populate, true);
        try {
            return document.execCommand('copy') && supplied;
        } catch {
            return false;
        } finally {
            document.removeEventListener('copy', populate, true);
        }
    }
    const desktop = document.documentElement.classList.contains('desktop');
    if (desktop && copyDuringClick()) return;
    try {
        if (html && navigator.clipboard?.write && window.ClipboardItem) {
            await clipboardAnswer(navigator.clipboard.write([new ClipboardItem({
                'text/html': new Blob([html], {type: 'text/html'}),
                'text/plain': new Blob([text], {type: 'text/plain'}),
            })]));
            return;
        }
    } catch { /* Some browsers allow only plain text. */ }
    try {
        await clipboardAnswer(navigator.clipboard.writeText(text));
    } catch (error) {
        if (desktop || !copyDuringClick()) throw error;
    }
}

// A blocked request can stay unanswered, so do not wait for it forever.
function clipboardAnswer(request, longest = 1500) {
    return Promise.race([request,
        new Promise((_, reject) => setTimeout(reject, longest, Error('Clipboard did not answer')))]);
}

async function copyMessage(msgId, event) {
    if (event) event.stopPropagation();
    const el = messageRow(msgId);
    if (!el) return;
    const msgText = el.querySelector('.msg-text');
    const html = msgText?.innerHTML || '';
    const markdown = el.dataset.rawText || msgText?.innerText || '';
    try {
        await copyChatContent(markdown, html);
        showToast('Message copied');
        const btn = el.querySelector('.bubble-copy');
        if (btn) {
            btn.classList.add('copied');
            setTimeout(() => btn.classList.remove('copied'), 1500);
        }
    } catch {
        showToast('Copy failed. Select the message text and use the Copy shortcut.', 'error');
    }
}

function startReply(msgId, event) {
    if (event) event.stopPropagation();
    const el = messageRow(msgId);
    if (!el) return;
    const sender = el.querySelector('.msg-sender')?.textContent?.trim() || '?';
    const text = el.dataset.rawText || el.querySelector('.msg-text')?.textContent || '';
    const shown = (el.querySelector('.msg-owner')?.textContent || '') + sender;
    replyingTo = { id: msgId, sender, shown, text, color: el.querySelector('.msg-sender')?.style.color };
    renderReplyPreview();

    // The reply goes to its author; the channel's own choice stays as it is.
    const other = window.Shared?.offers().find(a => a.tag.toLowerCase() === shown.toLowerCase());
    if (other) window.Recipients?.replyTo(other.tag);  // another person's agent
    else if (window.Shared?.is(activeChannel) && Shared.agentsIn().some(n => Shared.agentName(n) === shown)) window.Recipients?.replyTo(sender);
    else if (el.dataset.external) window.Recipients?.replyTo(null, sender);  // a person on another computer
    else window.Recipients?.replyTo(resolveAgent(sender.toLowerCase()));

    document.getElementById('input').focus();
}

function renderReplyPreview() {
    let container = document.getElementById('reply-preview');
    if (!replyingTo) {
        if (container) container.remove();
        return;
    }
    if (!container) {
        container = document.createElement('div');
        container.id = 'reply-preview';
        const inputRow = document.getElementById('input-row');
        inputRow.parentNode.insertBefore(container, inputRow);
    }
    const truncated = replyingTo.text.length > 100 ? replyingTo.text.slice(0, 100) + '...' : replyingTo.text;
    const color = replyingTo.color || readableColor(getColor(replyingTo.sender));
    container.innerHTML = `<span class="reply-preview-label">replying to</span> <span class="reply-preview-text"><span style="color: ${color}; font-weight: 600">${escapeHtml(replyingTo.shown || replyingTo.sender)}</span>: ${escapeHtml(truncated)}</span> <button class="dismiss-btn reply-cancel" onclick="cancelReply()" title="Cancel reply" aria-label="Cancel reply">&times;</button>`;
}

function cancelReply() {
    replyingTo = null;
    window.Recipients?.replyTo(null);
    const el = document.getElementById('reply-preview');
    if (el) el.remove();
}

function scrollToMessage(msgId, instant = false) {
    unreadTarget = null;  // an explicit search or pin jump wins over an unfinished channel switch
    const el = messageRow(msgId);
    if (!el) {
        const channel = activeChannel;  // let go meanwhile: it comes back first
        if (wentAway(channel, msgId)) loadAround(channel, msgId).then(ok => { if (ok && channel === activeChannel && hasMessage(msgId)) scrollToMessage(msgId, true); });
        return;
    }
    window.showChat?.();
    cancelScrollRestore?.();
    autoScroll = false;
    handAt = performance.now();
    revealMessage(el);
    const group = el.closest('.job-group:not(.expanded)');  // folded into "2 jobs were added": open it, or nothing is seen
    if (group) group.querySelector('.job-group-summary').click();
    // Long jumps go straight there (as scrollToBottom does): a smooth scroll over rows
    // with estimated heights (content-visibility) can stop short of the target.
    const timeline = document.getElementById('timeline');
    const far = Math.abs(el.getBoundingClientRect().top - timeline.getBoundingClientRect().top) > 3 * timeline.clientHeight;
    el.scrollIntoView({ behavior: instant || far ? 'instant' : 'smooth', block: 'center' });
    if (far) requestAnimationFrame(() => el.scrollIntoView({ behavior: 'instant', block: 'center' }));
    el.classList.add('highlight');
    setTimeout(() => el.classList.remove('highlight'), 1500);
}

// --- Todos ---

function todoStatusLabel(status) {
    if (!status) return 'Pin';
    if (status === 'todo') return 'Mark done';
    return 'Unpin';
}

// A pin change goes out once: until the answer for that message has come (or a few seconds have passed),
// a second click or a held key on its Pin, tick or Unpin button is ignored, and the change sent is the one the button showed.
const todoSending = new Map();
function todoSend(msgId, type) {
    if (todoSending.has(String(msgId)) || !_askServer({ type, id: msgId })) return;
    todoSending.set(String(msgId), setTimeout(() => todoSending.delete(String(msgId)), 4000));
}
function todoSent(msgId) {
    clearTimeout(todoSending.get(String(msgId)));
    todoSending.delete(String(msgId));
}

// A personal pin in a team channel is kept on this device and changes at once, so there is no answer to wait for:
// a second click (or a held key) on the same pin within half a second is taken as part of the same click and ignored.
const personalPinAt = new Map();
function personalPin(id, action) {
    const now = performance.now(), last = personalPinAt.get(id);
    if (last !== undefined && now - last < 500) return;
    personalPinAt.set(id, now);
    setTimeout(() => { if (personalPinAt.get(id) === now) personalPinAt.delete(id); }, 600);
    Shared.pin(id, action);
}

function todoCycle(msgId) {
    const status = todos[msgId] || null;
    todoSend(msgId, !status ? 'todo_add' : status === 'todo' ? 'todo_toggle' : 'todo_remove');  // done → remove
}

function todoToggle(msgId) {
    todoSend(msgId, 'todo_toggle');
}

function todoRemove(msgId) {
    todoSend(msgId, 'todo_remove');
}

function updateTodoState(msgId, status) {
    todoSent(msgId);
    if (!status) pinnedAway.delete(String(msgId));
    const el = messageRow(msgId);
    if (!el) return redrawPins();

    el.classList.remove('msg-todo', 'msg-todo-todo', 'msg-todo-done');

    if (status === 'todo') {
        el.classList.add('msg-todo', 'msg-todo-todo');
    } else if (status === 'done') {
        el.classList.add('msg-todo', 'msg-todo-done');
    }

    const hint = el.querySelector('.todo-hint');
    if (hint) hint.title = hint.textContent = todoStatusLabel(status);

    redrawPins();
}

/** The list of pinned messages, while it is open. */
function redrawPins() {
    if (!document.getElementById('pins-panel').classList.contains('hidden')) renderTodosPanel();
}

// --- Delete mode ---

let deleteMode = false;
let deleteSelected = new Set();
let deleteDragging = false;

function deleteClick(msgId, event) {
    event.stopPropagation();
    enterDeleteMode(msgId);
}

function enterDeleteMode(initialId) {
    if (deleteMode) return;
    deleteMode = true;
    deleteSelected.clear();
    if (initialId != null) deleteSelected.add(initialId);

    // Add delete-mode class — children transform right (no layout reflow)
    document.getElementById('messages').classList.add('delete-mode');

    addDeleteCircles(messageParts('.message[data-id]'), everywhere('.job-group'));

    // Show floating delete bar
    showDeleteBar();
    updateDeleteBar();
    repositionScrollAnchor();
}

function addDeleteCircles(rows, groups) {
    // Add radio circles to all messages (not joins)
    rows.forEach(el => {
        if (el.classList.contains('join-msg') || el.classList.contains('summary-msg')) return;
        // system-msg is excluded UNLESS it's a deletable subtype (banners, breadcrumbs, drafts)
        if (el.classList.contains('system-msg')
            && !el.classList.contains('session-banner')
            && !el.classList.contains('session-draft-card')
            && !el.classList.contains('job-breadcrumb')) return;
        const id = parseInt(el.dataset.id);
        const circle = document.createElement('div');
        circle.className = 'delete-radio' + (deleteSelected.has(id) ? ' selected' : '');
        circle.addEventListener('mousedown', (e) => {
            e.preventDefault();
            toggleDeleteSelect(id);
            deleteDragging = true;
        });
        circle.addEventListener('mouseenter', () => {
            if (deleteDragging) toggleDeleteSelect(id, true);
        });
        el.prepend(circle);
    });

    // Add radio circles to collapsed job-groups (selects all children)
    groups.forEach(group => {
        const ids = [...group.querySelectorAll('.job-breadcrumb[data-id]')].map(el => parseInt(el.dataset.id));
        if (ids.length === 0) return;
        const circle = document.createElement('div');
        circle.className = 'delete-radio';
        circle.addEventListener('mousedown', (e) => {
            e.preventDefault();
            const allSelected = ids.every(id => deleteSelected.has(id));
            ids.forEach(id => {
                if (allSelected) deleteSelected.delete(id); else deleteSelected.add(id);
                const child = group.querySelector(`.job-breadcrumb[data-id="${id}"] .delete-radio`);
                if (child) child.classList.toggle('selected', !allSelected);
            });
            circle.classList.toggle('selected', !allSelected);
            updateDeleteBar();
            deleteDragging = true;
        });
        circle.addEventListener('mouseenter', () => {
            if (deleteDragging) {
                ids.forEach(id => deleteSelected.add(id));
                circle.classList.add('selected');
                updateDeleteBar();
            }
        });
        group.prepend(circle);
    });
}

function toggleDeleteSelect(id, dragForceSelect) {
    const el = messageRow(id);
    if (!el) return;
    const circle = el.querySelector('.delete-radio');

    if (dragForceSelect) {
        deleteSelected.add(id);
        if (circle) circle.classList.add('selected');
    } else {
        if (deleteSelected.has(id)) {
            deleteSelected.delete(id);
            if (circle) circle.classList.remove('selected');
        } else {
            deleteSelected.add(id);
            if (circle) circle.classList.add('selected');
        }
    }
    updateDeleteBar();
}

function showDeleteBar() {
    let bar = document.getElementById('delete-bar');
    if (!bar) {
        bar = document.createElement('div');
        bar.id = 'delete-bar';
        bar.innerHTML = `<button class="delete-bar-cancel" onclick="exitDeleteMode()">Cancel</button><span class="delete-bar-count"></span><button class="delete-bar-confirm" onclick="confirmDelete()">Delete</button>`;
        const footer = document.querySelector('footer');
        footer.parentNode.insertBefore(bar, footer);
    }
    bar.classList.remove('hidden');
}

function updateDeleteBar() {
    const count = deleteSelected.size;
    const span = document.querySelector('#delete-bar .delete-bar-count');
    if (span) span.textContent = count > 0 ? `${count} selected` : 'Select messages';
    const btn = document.querySelector('#delete-bar .delete-bar-confirm');
    if (btn) {
        btn.textContent = count > 0 ? `Delete (${count})` : 'Delete';
        btn.disabled = count === 0;
    }
}

function confirmDelete() {
    if (deleteSelected.size === 0) return;
    if (_askServer({ type: 'delete', ids: [...deleteSelected] }, 'Reconnecting. Nothing was deleted. Try again in a moment.')) exitDeleteMode();
}

function exitDeleteMode() {
    deleteMode = false;
    deleteSelected.clear();
    stopDeleteDrag();

    // Remove delete-mode — children transform back (no layout reflow)
    document.getElementById('messages').classList.remove('delete-mode');

    // Collapse bar
    const bar = document.getElementById('delete-bar');
    if (bar) {
        bar.classList.add('hidden');
    }

    // Fade out radios then remove
    everywhere('.delete-radio').forEach(el => {
        el.style.opacity = '0';
        el.style.transition = 'opacity 0.2s';
        setTimeout(() => el.remove(), 200);
    });

    repositionScrollAnchor();
}

// Auto-scroll while dragging near edges
let deleteScrollInterval = null;
let deleteScrollStep = 0;
function stopDeleteDrag() {
    deleteDragging = false;
    clearInterval(deleteScrollInterval);
    deleteScrollInterval = null;
}
document.addEventListener('mousemove', (e) => {
    if (!deleteDragging) return;
    const timeline = document.getElementById('timeline');
    const rect = timeline.getBoundingClientRect();
    // Browsers can coalesce moves directly from one edge to the other.
    deleteScrollStep = e.clientY < rect.top + 60 ? -8 : e.clientY > rect.bottom - 60 ? 8 : 0;
    if (!deleteScrollStep) {
        clearInterval(deleteScrollInterval);
        deleteScrollInterval = null;
    } else if (!deleteScrollInterval) {
        deleteScrollInterval = setInterval(() => timeline.scrollTop += deleteScrollStep, 16);
    }
});
document.addEventListener('mouseup', stopDeleteDrag);
window.addEventListener('blur', stopDeleteDrag);
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && deleteMode) exitDeleteMode();
});

function handleDeleteBroadcast(ids) {
    const lost = new Set(ids.map(String));
    keepUndrawn(m => !lost.has(String(m.id)));
    meanwhile(null, turn => { for (const id of lost) turn.gone.add(id); });
    for (const id of lost) pinnedAway.delete(id);
    window.ReadMarks.gone(ids);
    for (const id of ids) {
        const el = drawnRow(id);
        if (el) dropRow(el);
        // Clean from todos
        delete todos[id];
        deleteSelected.delete(id);
    }
    for (const channel of [...newerPages.keys()]) allGone(channel);
    window._joinJobLines?.(document.getElementById('messages'));
    if (deleteMode) updateDeleteBar();
    redrawPins();
}

function togglePinsPanel() {
    _preserveScroll(() => {
        const panel = document.getElementById('pins-panel');
        showPage(panel);
        document.getElementById('pins-toggle').classList.toggle('active', !panel.classList.contains('hidden'));
        if (!panel.classList.contains('hidden')) {
            renderTodosPanel();
        }
    });
}

/** Pinned messages whose rows were let go before they were pinned, in another window for example: read from the server. */
let pinsAsked = '';
async function fetchPinned() {
    const missing = Object.keys(todos).filter(id => !hasMessage(id) && !pinnedAway.has(id)).join();
    if (!missing || missing === pinsAsked) return;
    pinsAsked = missing;  // one that can't be shown is not asked for again and again
    try {
        const response = await fetch('/api/messages/pinned', { headers: { 'X-Session-Token': SESSION_TOKEN }, cache: 'no-store' });
        if (!response.ok) { pinsAsked = ''; return; }
        let some = false;
        for (const m of (await response.json()).messages) if (todos[m.id] && wentAway(channelOf(m), m.id)) { pinnedAway.set(String(m.id), m); some = true; }
        if (some) redrawPins();
    } catch { pinsAsked = ''; }  // no connection: asked again when the list is drawn
}

function renderTodosPanel() {
    fetchPinned();
    const list = document.getElementById('pins-list');
    list.innerHTML = '';

    const personal = window.Shared?.pinned() || {};
    const todoIds = [...Object.keys(todos).map(Number).filter(id => hasMessage(id) || pinnedAway.has(String(id))), ...Object.keys(personal)];
    if (todoIds.length === 0) {
        list.innerHTML = '<div class="pins-empty"><strong>No pinned messages</strong><span>Pin a message to find it again quickly: point at the message and click <b>pin</b>. Here you can open it, tick it as done or unpin it.</span></div>';
        return;
    }

    // Chronological order (by message ID)
    const sorted = todoIds.sort((a, b) => Number(String(a).split('-').pop()) - Number(String(b).split('-').pop()));

    for (const id of sorted) {
        const el = peekRow(id);
        if (!el && personal[id]) {
            const key = id.slice(0, id.lastIndexOf('-'));
            const item = document.createElement('div');
            item.className = 'todo-item';
            const open = document.createElement('button'), remove = document.createElement('button');
            open.className = 'shared-link';
            open.textContent = 'Open #' + Shared.label(key) + ' · message ' + id.slice(key.length + 1);
            open.onclick = () => Shared.openPin(key, id, open);
            remove.className = 'dismiss-btn danger';
            remove.textContent = '×';
            remove.setAttribute('aria-label', 'Unpin');
            remove.onclick = () => personalPin(id, 'remove');
            item.append(open, remove);
            list.append(item);
            continue;
        }
        if (!el) continue;

        const status = personal[id] || todos[id];
        const item = document.createElement('div');
        item.className = `todo-item ${status === 'done' ? 'todo-done' : ''}`;

        const time = el.querySelector('.msg-time')?.textContent || '';
        const sender = (el.querySelector('.msg-sender')?.textContent || '').trim();
        const text = el.querySelector('.msg-text')?.textContent || '';
        const senderColor = el.querySelector('.msg-sender')?.style.color || 'var(--text)';

        const check = status === 'done' ? '&#10003;' : '&#9675;';
        const checkClass = status === 'done' ? 'todo-check done' : 'todo-check';
        const msgChannel = el.dataset.channel || 'general';

        item.innerHTML = `<button class="${checkClass}" aria-label="${status === 'done' ? 'Mark as not done' : 'Mark as done'}" title="${status === 'done' ? 'Mark as not done' : 'Mark as done'}">${check}</button><span class="msg-time" style="color:var(--accent-text);font-weight:600;margin-right:4px">#${escapeHtml(personal[id] ? Shared.label(msgChannel) : msgChannel)}</span> <span class="msg-time">${escapeHtml(time)}</span> <span class="msg-sender" style="color: ${senderColor}">${escapeHtml(sender)}</span> <span class="msg-text">${escapeHtml(text)}</span><button class="dismiss-btn danger" title="Unpin" aria-label="Unpin">&times;</button>`;
        item.querySelector('.todo-check').onclick = () => personal[id] ? personalPin(id, 'toggle') : todoToggle(id);
        item.querySelector('.dismiss-btn').onclick = () => personal[id] ? personalPin(id, 'remove') : todoRemove(id);
        item.querySelector('.msg-text').title = text.slice(0, 600);  // the row shows three lines
        item.addEventListener('click', (e) => {
            if (e.target.closest('button')) return;
            // Cross-channel pin: switch channel if needed
            const msgChannel = el.dataset.channel || 'general';
            if (msgChannel !== activeChannel) {
                switchChannel(msgChannel);
            }
            scrollToMessage(id, true);
        });
        list.appendChild(item);
    }
}

// --- Voice typing ---

let recognition = null;
let isListening = false;
let voiceText = '';
let voiceRestartPending = false;
let voiceRestartTimer = null;

function focusComposerInput() {
    const input = document.getElementById('input');
    if (!input) return null;
    try {
        input.focus({ preventScroll: true });
    } catch (_) {
        input.focus();
    }
    return input;
}

function toggleVoice(host = false) {
    if (window.HostVoice?.active()) return HostVoice.finish();
    window.HostVoice?.status('');
    if (isListening) {
        stopVoice();
        return;
    }
    if (host || window.pywebview || !(window.SpeechRecognition || window.webkitSpeechRecognition)) {
        return window.HostVoice?.start();
    }
    if (!focusComposerInput()) return;

    // Reserve the recording immediately, including while start/permission is pending.
    isListening = true;
    const micButton = document.getElementById('mic');
    micButton.classList.add('recording');
    micButton.setAttribute('aria-pressed', 'true');
    startVoiceRecognition();
}

function scheduleVoiceRestart() {
    clearTimeout(voiceRestartTimer);
    // Avoid restarting the microphone for every keystroke while the user edits.
    voiceRestartTimer = setTimeout(startVoiceRecognition, 250);
}

function restartVoiceAfterEdit() {
    const input = document.getElementById('input');
    if (!isListening || !input || input.value === voiceText) return;
    voiceText = input.value;
    if (!recognition) {
        scheduleVoiceRestart();
    } else if (!voiceRestartPending) {
        voiceRestartPending = true;
        try { recognition.abort(); } catch (_) { stopVoice(); }
    }
}

function startVoiceRecognition() {
    clearTimeout(voiceRestartTimer);
    voiceRestartTimer = null;
    if (!isListening || recognition) return;
    const input = document.getElementById('input');
    const baseText = input.value;
    voiceText = baseText;
    voiceRestartPending = false;

    try {
        const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
        const current = new SpeechRecognition();
        recognition = current;
        current.lang = /^en-/i.test(navigator.language) ? navigator.language : 'en-GB';
        current.continuous = true;
        current.interimResults = true;

        current.onresult = (e) => {
            if (!isListening || recognition !== current || voiceRestartPending) return;
            // Also protect programmatic edits that did not dispatch an input event.
            if (input.value !== voiceText) {
                restartVoiceAfterEdit();
                return;
            }
            const transcript = Array.from(e.results, result => result[0].transcript).join('');
            const separator = baseText && transcript && !/\s$/.test(baseText) && !/^\s/.test(transcript) ? ' ' : '';
            voiceText = baseText + separator + transcript;
            input.value = voiceText;
            input.dispatchEvent(new Event('input', { bubbles: true }));
        };

        current.onerror = (e) => {
            if (!isListening || recognition !== current) return;
            if (e.error === 'no-speech' || e.error === 'aborted') return;
            stopVoice();
            if (e.error === 'not-allowed' || e.error === 'service-not-allowed') {
                alert('Microphone access was blocked. Allow microphone access in Chrome and try again.');
            } else {
                window.HostVoice?.status('Voice typing did not work. Right-click the microphone to use the one of the computer that runs WingsDesk.');
            }
        };

        current.onend = () => {
            if (!isListening || recognition !== current) return;
            recognition = null;
            if (voiceRestartPending) scheduleVoiceRestart();
            else startVoiceRecognition();
        };

        current.start();
    } catch (e) {
        window.HostVoice?.status('Voice typing could not start. Check that the microphone is allowed, or right-click it to use the one of the computer that runs WingsDesk.');
        stopVoice();
    }
}

function stopVoice() {
    isListening = false;
    clearTimeout(voiceRestartTimer);
    voiceRestartTimer = null;
    voiceRestartPending = false;
    const current = recognition;
    recognition = null;
    const micButton = document.getElementById('mic');
    if (micButton) {
        micButton.classList.remove('recording');
        micButton.setAttribute('aria-pressed', 'false');
    }
    // Invalidate this run before abort: its late events must not touch a new run.
    if (current) {
        try { current.abort(); } catch (_) {}
    }
    focusComposerInput();
}

// --- Copy image (Slack: a button on the picture, one in the viewer, and the right-click menu) ---

/** The picture as PNG, the only picture format every browser takes on the clipboard. Of a moving picture, its first frame. */
async function pictureAsPng(img) {
    if (!img.src && img.dataset.file) await showSharedPicture(img);  // of a shared channel, not fetched yet
    if (!img.src) throw Error('No picture');
    const response = await fetch(img.src, { signal: AbortSignal.timeout(15000) });
    const data = response.ok && await response.blob();
    if (!data) throw Error('No picture');
    const url = URL.createObjectURL(data);
    try {
        const picture = new Image();
        picture.src = url;
        await picture.decode();
        if (data.type === 'image/png') return data;
        const canvas = document.createElement('canvas');
        canvas.width = picture.naturalWidth || img.width;  // a drawing (SVG) may have no size of its own
        canvas.height = picture.naturalHeight || img.height;
        canvas.getContext('2d').drawImage(picture, 0, 0, canvas.width, canvas.height);
        return await new Promise((resolve, reject) => canvas.toBlob(png => png ? resolve(png) : reject(Error('No picture')), 'image/png'));
    } finally {
        URL.revokeObjectURL(url);
    }
}

/** An attachment of a message in the chat or in a job. A picture gets its button. */
function attachmentWithCopy(att) {
    const markup = attachmentMarkup(att);
    // The empty data-name keeps this title out of the file names that the search in shared.js reads.
    return markup.startsWith('<img') ? `<span class="msg-picture">${markup}<button type="button" class="picture-copy" data-card-action="copyPicture" data-card-id="0" data-name="" title="Copy image" aria-label="Copy image">${COPY_ICON}</button></span>` : markup;
}

/** Every "Copy image" comes here. The clipboard is asked during the click and gets the picture when it is ready. */
async function copyPicture(img, button) {
    let png, request;
    try {
        png = pictureAsPng(img);
        request = navigator.clipboard.write([new ClipboardItem({ 'image/png': png })]);
    } catch (error) {  // no such clipboard here: an old browser, or a page without https
        request = Promise.reject(error);
    }
    request.catch(() => {});  // it may be refused while the picture is still being loaded
    try {
        await png;
    } catch {
        return showToast('Copy failed. The picture could not be loaded.', 'error');
    }
    try {
        await clipboardAnswer(request, 5000);
    } catch {
        return showToast('Copy failed. This window is not allowed to copy pictures.', 'error');
    }
    showToast('Image copied');
    if (button) {
        button.classList.add('copied');
        setTimeout(() => button.classList.remove('copied'), 1500);
    }
}

document.addEventListener('contextmenu', event => {
    const img = event.target.closest?.('.msg-attachments img, .job-msg-attachments img, #image-modal img');
    if (!img || event.shiftKey) return;  // with Shift the browser's own menu opens
    event.preventDefault();
    const before = document.activeElement, menu = document.createElement('div'), item = document.createElement('button');
    menu.className = 'channel-ctx-menu picture-menu';
    menu.setAttribute('role', 'menu');
    item.type = 'button';
    item.setAttribute('role', 'menuitem');
    item.textContent = 'Copy image';
    menu.append(item);
    document.body.append(menu);
    menu.style.left = Math.max(0, Math.min(event.clientX, innerWidth - menu.offsetWidth)) + 'px';
    menu.style.top = Math.max(0, Math.min(event.clientY, innerHeight - menu.offsetHeight)) + 'px';
    const gone = () => menu.remove();
    const close = () => { menu.removeEventListener('focusout', gone); gone(); before?.focus({ preventScroll: true }); };
    item.onclick = () => { close(); copyPicture(img); };
    menu.addEventListener('focusout', gone);  // a click or Tab elsewhere
    menu.onkeydown = e => {
        e.stopPropagation();  // Escape closes the menu, not the viewer under it
        if (e.key === 'Escape') close();
    };
    item.focus();
});

// --- Image modal ---

let modalImages = [];  // all image URLs in chat
let modalIndex = 0;    // current image index

function getAllChatImages() {
    const imgs = everywhere('.msg-attachments img, .job-msg-attachments img');
    // Pictures of messages that are not drawn, by the same rule as drawn ones.
    const older = [...undrawn.values()].flat().flatMap(m => m.attachments || [])
        .filter(a => attachmentIsOwn(a) && attachmentIsImage(a)).map(a => new URL(a.url, location.href).href);
    return [...older, ...imgs.map(img => img.src)].filter(Boolean);  // a shared picture that was not fetched has none
}

function openImageModal(url) {
    modalImages = getAllChatImages();
    // Match by endsWith since onclick passes relative URL but img.src is absolute
    modalIndex = modalImages.findIndex(src => src.endsWith(url) || src === url);
    if (modalIndex === -1) {
        // Image not in chat gallery (e.g. composer preview) — show it standalone
        modalImages = [url];
        modalIndex = 0;
    }

    let modal = document.getElementById('image-modal');
    if (!modal) {
        modal = document.createElement('div');
        modal.id = 'image-modal';
        modal.className = 'hidden';
        modal.innerHTML = `<button class="modal-nav modal-prev" aria-label="Previous picture" onclick="modalPrev(event)">&lsaquo;</button><img onclick="event.stopPropagation()"><button class="modal-nav modal-next" aria-label="Next picture" onclick="modalNext(event)">&rsaquo;</button><span class="modal-counter"></span><button type="button" class="modal-copy" title="Copy image" aria-label="Copy image">${COPY_ICON}</button><button type="button" class="modal-x" aria-label="Close">×</button>`;
        modal.tabIndex = -1;
        modal.querySelector('.modal-copy').onclick = e => { e.stopPropagation(); copyPicture(modal.querySelector('img'), e.currentTarget); };
        modal.querySelector('.modal-x').onclick = e => { e.stopPropagation(); closeImageModal(); };
        window.closeOnClickBeside(modal, closeImageModal);
        document.body.appendChild(modal);
    }
    updateModalImage(modal);
    modal.classList.remove('hidden');
    modal.focus({ preventScroll: true });  // so Tab goes to the viewer's buttons
}

function updateModalImage(modal) {
    if (!modal) modal = document.getElementById('image-modal');
    if (!modal || modalImages.length === 0) return;
    modal.querySelector('img').src = modalImages[modalIndex];
    const counter = modal.querySelector('.modal-counter');
    if (counter) {
        counter.textContent = modalImages.length > 1 ? `${modalIndex + 1} / ${modalImages.length}` : '';
    }
    // Hide arrows at beginning/end, or if only one image
    const prev = modal.querySelector('.modal-prev');
    const next = modal.querySelector('.modal-next');
    if (prev) prev.style.display = modalIndex > 0 ? 'flex' : 'none';
    if (next) next.style.display = modalIndex < modalImages.length - 1 ? 'flex' : 'none';
}

function modalPrev(event) {
    event.stopPropagation();
    if (modalIndex <= 0) return;
    modalIndex--;
    updateModalImage();
}

function modalNext(event) {
    event.stopPropagation();
    if (modalIndex >= modalImages.length - 1) return;
    modalIndex++;
    updateModalImage();
}

function closeImageModal() {
    const modal = document.getElementById('image-modal');
    if (modal) modal.classList.add('hidden');
}

let cancelScrollRestore = null;
async function _preserveScroll(fn) {
    cancelScrollRestore?.();
    const timeline = document.getElementById('timeline');
    if (!timeline) { await fn(); return; }

    // Check if we are at the bottom (with a small buffer)
    const wasAtBottom = autoScroll || (timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight < 60);
    const topId = _getTopVisibleMsgId();

    // Save the exact pixel offset of the top visible message
    let savedOffset = 0;
    if (topId) {
        const el = messageRow(topId);
        if (el) {
            savedOffset = el.getBoundingClientRect().top - timeline.getBoundingClientRect().top;
        }
    }

    // Disable smooth scrolling for instant correction
    const oldSmooth = timeline.style.scrollBehavior;
    timeline.style.scrollBehavior = 'auto';
    const cancel = cancelScrollRestore = () => {
        timeline.style.scrollBehavior = oldSmooth;
        cancelScrollRestore = null;
    };
    try { await fn(); }
    catch (error) {
        if (cancelScrollRestore === cancel) cancel();
        throw error;
    }
    if (cancelScrollRestore !== cancel) return;

    // Continuously correct scroll during sidebar CSS transition
    function correctScroll() {
        if (wasAtBottom) {
            timeline.scrollTop = timeline.scrollHeight;
        } else if (topId) {
            const el = messageRow(topId);
            if (el) {
                const newRect = el.getBoundingClientRect();
                const timelineRect = timeline.getBoundingClientRect();
                timeline.scrollTop += (newRect.top - timelineRect.top) - savedOffset;
            }
        }
    }

    // Correct immediately
    void timeline.scrollHeight;
    correctScroll();

    // Keep correcting each frame during the transition (~300ms)
    let frames = 0;
    function tick() {
        if (cancelScrollRestore !== cancel) return;
        correctScroll();
        if (++frames < 20) requestAnimationFrame(tick); // ~333ms at 60fps
        else cancel();
    }
    requestAnimationFrame(tick);
}
window._preserveScroll = _preserveScroll;

// Style #hashtags in rendered message text
function styleHashtags(html) {
    // "Match and skip" pattern: consume HTML tags first (to skip hex colors in
    // style attributes like color: #da7756), then match real hashtags in text.
    return html.replace(/<[^>]*>|((?:^|\s))(#([a-zA-Z][a-zA-Z0-9_-]{0,39}))(?![a-zA-Z0-9_/-])\b/g,
        (match, prefix, fullHash, tag) => {
            if (tag === undefined) return match; // HTML tag — skip
            const lower = tag.toLowerCase();
            if (['clear', 'off', 'none', 'end'].includes(lower)) {
                return `${prefix}<span class="msg-hashtag" style="opacity:0.5">#${tag}</span>`;
            }
            return `${prefix}<span class="msg-hashtag">#${tag}</span>`;
        });
}

// --- Helpers ---


function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML.replace(/"/g, '&quot;');  // it goes into attributes too
}
window.escapeHtml = escapeHtml;

// --- Schedules strip ---

/** Those of the open channel. A message that was sent counts as unread in its channel, like any other. */
const schedulesHere = () => window.Shared?.is(activeChannel) ? (window.CoOwner?.now()?.schedules || []).map(s => ({ ...s, channel: activeChannel }))
    : schedulesList.filter(s => (s.channel || 'general') === activeChannel);
Hub.on('co_owner', ({ channel }) => { if (channel === activeChannel) renderSchedulesBar(); });
Store.watch('activeChannel', () => { renderSchedulesBar(); updateUnreadNotice(lastUnreadStatus); });

function handleScheduleEvent(action, schedule) {
    if (action === 'create') {
        schedulesList = schedulesList.filter(s => s.id !== schedule.id);
        schedulesList.push(schedule);
    } else if (action === 'update') {
        schedulesList = schedulesList.map(s => s.id === schedule.id ? schedule : s);
    } else if (action === 'delete') {
        schedulesList = schedulesList.filter(s => s.id !== schedule.id);
    }
    renderSchedulesBar();
}

function renderSchedulesBar() {
    const bar = document.getElementById('schedules-bar');
    if (!bar) return;

    const schedules = schedulesHere(), active = schedules.filter(s => s.active !== false);
    if (schedules.length === 0) {
        bar.classList.add('hidden');
        bar.classList.remove('expanded');
        document.getElementById('schedules-list')?.classList.add('hidden');
        repositionScrollAnchor();
        return;
    }

    bar.classList.remove('hidden');

    // Summary line -- Slack-style: describe the next firing
    const countEl = document.getElementById('schedules-count');
    const nextEl = document.getElementById('schedules-next');

    const summaryDiv = bar.querySelector('.schedules-bar-summary');

    if (schedules.length === 1) {
        const s = schedules[0];
        const isPaused = s.active === false;
        const targetStr = (s.targets || []).map(t => '@' + t).join(', ');
        countEl.textContent = `${targetStr} "${s.prompt}"` + (isPaused ? ' (paused)' : '');
        const nextStr = (!isPaused && s.next_run) ? formatScheduleTime(s.next_run) : '';
        nextEl.textContent = nextStr
            ? formatScheduleInterval(s) + ' -- next in ' + nextStr
            : formatScheduleInterval(s);
    } else if (active.length > 0) {
        const paused = schedules.length - active.length;
        const parts = [`${active.length} active`];
        if (paused > 0) parts.push(`${paused} paused`);
        countEl.textContent = parts.join(', ');
        const futureRuns = active.filter(s => s.next_run && s.next_run * 1000 > Date.now()).map(s => s.next_run);
        const nextTimeStr = futureRuns.length > 0 ? formatScheduleTime(Math.min(...futureRuns)) : '';
        nextEl.textContent = nextTimeStr ? 'next in ' + nextTimeStr : '';
    } else {
        const paused = schedules.length;
        countEl.textContent = `${paused} paused schedule${paused !== 1 ? 's' : ''}`;
        nextEl.textContent = '';
    }

    // The countdown above changes every few seconds. The buttons are drawn again only when the schedules changed:
    // drawn anew, the button under the mouse or the keyboard would be gone.
    const drawn = JSON.stringify(schedules);
    if (bar.dataset.drawn === drawn) return;
    bar.dataset.drawn = drawn;
    // Clean up inline controls from previous render
    summaryDiv.querySelector('.schedule-toggle-inline')?.remove();
    summaryDiv.querySelector('.schedule-delete-inline')?.remove();
    summaryDiv.querySelector('.schedule-edit-inline')?.remove();

    // Inline pause + trash when only 1 schedule; hide "See all" link
    const seeAllLink = summaryDiv.querySelector('.schedules-see-all');
    if (schedules.length === 1) {
        const s = schedules[0];
        const isPaused = s.active === false;

        const pauseBtn = document.createElement('button');
        pauseBtn.className = 'schedule-toggle-inline' + (isPaused ? ' paused' : '');
        pauseBtn.innerHTML = isPaused
            ? '<svg width="13" height="13" viewBox="0 0 16 16" fill="none"><path d="M5 3l8 5-8 5V3z" fill="currentColor"/></svg>'
            : '<svg width="13" height="13" viewBox="0 0 16 16" fill="none"><rect x="4" y="3" width="3" height="10" rx="0.5" fill="currentColor"/><rect x="9" y="3" width="3" height="10" rx="0.5" fill="currentColor"/></svg>';
        pauseBtn.title = isPaused ? 'Resume' : 'Pause';
        pauseBtn.onclick = () => toggleSchedule(s, pauseBtn);

        const trashBtn = document.createElement('button');
        trashBtn.className = 'schedule-delete-inline';
        trashBtn.innerHTML = '<svg width="13" height="13" viewBox="0 0 16 16" fill="none"><path d="M3 4h10M5.5 4V3a1 1 0 011-1h3a1 1 0 011 1v1M6 7v5M10 7v5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/><path d="M4 4l.5 9a1 1 0 001 1h5a1 1 0 001-1L12 4" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg>';
        trashBtn.title = 'Delete';
        trashBtn.onclick = () => ScheduleEdit.remove(s);

        const editBtn = document.createElement('button');
        editBtn.className = 'schedule-edit-inline';
        editBtn.innerHTML = ScheduleEdit.PEN;
        editBtn.title = 'Edit';
        editBtn.onclick = () => ScheduleEdit.open(s);

        summaryDiv.append(editBtn, pauseBtn, trashBtn);
        if (seeAllLink) seeAllLink.style.display = 'none';
        // Collapse expanded list — summary has everything
        bar.classList.remove('expanded');
        document.getElementById('schedules-list')?.classList.add('hidden');
        if (seeAllLink) seeAllLink.textContent = 'See all';
    } else {
        if (seeAllLink) seeAllLink.style.display = '';
    }

    // Adjust scroll-anchor so it sits above the footer
    repositionScrollAnchor();

    // Expanded list
    const list = document.getElementById('schedules-list');
    list.innerHTML = '';
    for (const s of schedules) {
        const row = document.createElement('div');
        row.className = 'schedule-row' + (s.active === false ? ' paused' : '');

        const targets = document.createElement('span');
        targets.className = 'schedule-targets';
        targets.textContent = (s.targets || []).map(t => '@' + t).join(' ');

        const prompt = document.createElement('span');
        prompt.className = 'schedule-prompt';
        prompt.textContent = s.prompt || '';
        prompt.title = s.prompt || '';

        const interval = document.createElement('span');
        interval.className = 'schedule-interval';
        interval.textContent = formatScheduleInterval(s);

        const toggleBtn = document.createElement('button');
        toggleBtn.className = 'schedule-toggle';
        toggleBtn.textContent = s.active === false ? '▶' : '⏸';
        toggleBtn.title = s.active === false ? 'Resume' : 'Pause';
        toggleBtn.onclick = () => toggleSchedule(s, toggleBtn);

        const deleteBtn = document.createElement('button');
        deleteBtn.className = 'schedule-delete';
        deleteBtn.innerHTML = '<svg width="13" height="13" viewBox="0 0 16 16" fill="none"><path d="M3 4h10M5.5 4V3a1 1 0 011-1h3a1 1 0 011 1v1M6 7v5M10 7v5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/><path d="M4 4l.5 9a1 1 0 001 1h5a1 1 0 001-1L12 4" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg>';
        deleteBtn.title = 'Delete';
        deleteBtn.onclick = () => ScheduleEdit.remove(s);

        const editBtn = document.createElement('button');
        editBtn.className = 'schedule-edit';
        editBtn.innerHTML = ScheduleEdit.PEN;
        editBtn.title = 'Edit';
        editBtn.onclick = () => ScheduleEdit.open(s);

        row.append(targets, prompt, interval, editBtn, toggleBtn, deleteBtn);
        list.appendChild(row);
    }
}

function formatScheduleTime(ts) {
    const d = new Date(ts * 1000);
    const now = new Date();
    const diffMs = d - now;
    if (diffMs < 0) return '';
    if (diffMs < 60000) return '<1m';
    const mins = Math.ceil(diffMs / 60000);  // whole minutes first, or 59 and a half of them read as 60m
    if (mins < 60) return mins + 'm';
    if (diffMs < 86400000) {
        const h = Math.floor(mins / 60);
        const m = mins % 60;
        return m > 0 ? `${h}h ${m}m` : `${h}h`;
    }
    return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

function formatOneShotWhen(ts) {
    if (!ts) return 'once';
    const d = new Date(ts * 1000);
    const time = d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
    const today = new Date();
    const tomorrow = new Date(today);
    tomorrow.setDate(tomorrow.getDate() + 1);
    if (d.toDateString() === today.toDateString()) return 'once at ' + time;
    if (d.toDateString() === tomorrow.toDateString()) return 'once tomorrow at ' + time;
    const day = d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
    return 'once on ' + day + ' at ' + time;
}

function formatScheduleInterval(s) {
    // A one-shot has no recurrence; its next_run is the whole story.
    if (s.one_shot) return formatOneShotWhen(s.next_run);
    if (s.daily_at) return 'daily at ' + s.daily_at;
    const sec = s.interval_seconds || 0;
    // The largest unit that says it exactly: 90 minutes are not 2h.
    if (sec % 3600) return 'every ' + Math.round(sec / 60) + 'm';
    if (sec % 86400) return 'every ' + sec / 3600 + 'h';
    return 'every ' + sec / 86400 + 'd';
}

function toggleSchedulesExpand() {
    const bar = document.getElementById('schedules-bar');
    const list = document.getElementById('schedules-list');
    if (!bar || !list) return;
    const expanded = bar.classList.toggle('expanded');
    list.classList.toggle('hidden', !expanded);
    const link = bar.querySelector('.schedules-see-all');
    if (link) link.textContent = expanded ? 'Hide' : 'See all';
}

/** Pause or Resume, once: while the answer is awaited the button is busy, and after it the button stays used until the
    list is drawn again with the new state, so a double click does not pause and resume again. */
async function toggleSchedule(s, button) {
    if (button?.dataset.sent) return;
    try {
        await Busy.run(button, 'Updating schedule…', async () => {
            if (window.Shared?.is(s.channel)) {
                await CoOwner.run(s.channel, 'schedule-toggle', { id: s.id });
                if (button) button.dataset.sent = '1';
                return;
            }
            const resp = await fetch(`/api/schedules/${s.id}/toggle`, {
                method: 'PATCH',
                headers: { 'X-Session-Token': SESSION_TOKEN },
            });
            if (!resp.ok) throw new Error('HTTP ' + resp.status);
            if (button) button.dataset.sent = '1';
        });
    } catch (e) {
        console.error('Failed to toggle schedule:', e);
        showToast('The schedule was not changed. Try again.', 'error');
    }
}

function showScheduleConfirmation() {
    const bar = document.getElementById('schedules-bar');
    if (!bar) return;
    bar.classList.remove('hidden');
    // Flash the bar green for 2s then transition back
    bar.classList.add('sched-flash');
    setTimeout(() => bar.classList.remove('sched-flash'), 2000);
}

// --- Schedule popover ---

function toggleSchedulePopover(e) {
    if (e) e.stopPropagation();
    const pop = document.getElementById('schedule-popover');
    if (!pop || !window.CoOwner?.now() && window.Shared?.blocked('Scheduled messages')) return;
    const opening = pop.classList.contains('hidden');
    pop.classList.toggle('hidden');
    if (opening) {
        populateScheduleDropdowns();
        // Always reopen on the absolute path. Leaving "in a while" checked
        // from a previous send would carry its past-time guard off with it.
        const rel = document.getElementById('sched-relative');
        if (rel && rel.checked) {
            rel.checked = false;
            toggleRelativeFields();
        }
        updateSchedulePopoverState();
        keepAboveInside(pop);
    }
}

/** A popover that opens upwards ends inside the window: it gets the room above what it hangs on, and scrolls in it. */
function keepAboveInside(pop) {
    if (!pop.offsetParent) return;
    pop.style.maxHeight = Math.max(120, pop.offsetParent.getBoundingClientRect().top - 16) + 'px';
}
new ResizeObserver(() => keepAboveInside(document.getElementById('schedule-popover'))).observe(document.querySelector('footer'), { box: 'border-box' });
window.addEventListener('resize', () => keepAboveInside(document.getElementById('schedule-popover')));

function closeSchedulePopover() {
    const pop = document.getElementById('schedule-popover');
    if (pop) pop.classList.add('hidden');
}

function stepNumInput(id, delta) {
    const el = document.getElementById(id);
    if (!el) return;
    // Number.isFinite, not `||`: a legitimate min/value of 0 is falsy.
    const min = Number.isFinite(parseInt(el.min)) ? parseInt(el.min) : 1;
    const max = Number.isFinite(parseInt(el.max)) ? parseInt(el.max) : 99;
    const current = Number.isFinite(parseInt(el.value)) ? parseInt(el.value) : min;
    const val = Math.max(min, Math.min(max, current + delta));
    el.value = val;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
}

function stepSchedNum(delta) {
    stepNumInput('sched-interval-val', delta);
}

let _scheduleSubmitInFlight = false;

function isSchedulePopoverRecurring() {
    return !!document.getElementById('sched-recurring')?.checked;
}

function isSchedulePopoverRelative() {
    return !!document.getElementById('sched-relative')?.checked;
}

function readClampedNum(id) {
    // There is no <form> here, so browsers do not enforce min/max on typed
    // input. Clamp on read, or "999" in the hours box means a 999h delay.
    const el = document.getElementById(id);
    if (!el) return 0;
    const min = Number.isFinite(parseInt(el.min)) ? parseInt(el.min) : 0;
    const max = Number.isFinite(parseInt(el.max)) ? parseInt(el.max) : 99;
    const val = Number.isFinite(parseInt(el.value)) ? parseInt(el.value) : min;
    const clamped = Math.max(min, Math.min(max, val));
    // Write back, or the box keeps showing "999" while 72 is what gets sent.
    if (String(clamped) !== el.value) el.value = String(clamped);
    return clamped;
}

function getScheduleRelativeSeconds() {
    return readClampedNum('sched-rel-h') * 3600 + readClampedNum('sched-rel-m') * 60;
}

function toggleRecurringFields() {
    const checked = isSchedulePopoverRecurring();
    // Recurring and "in a while" are mutually exclusive ways to say when.
    if (checked) {
        const rel = document.getElementById('sched-relative');
        if (rel) rel.checked = false;
    }
    const fields = document.getElementById('sched-recurring-fields');
    if (fields) fields.classList.toggle('hidden', !checked);
    document.getElementById('sched-relative-fields')?.classList.add('hidden');
    updateScheduleWhenRows();
}

function toggleRelativeFields() {
    const checked = isSchedulePopoverRelative();
    if (checked) {
        const rec = document.getElementById('sched-recurring');
        if (rec) rec.checked = false;
    }
    const fields = document.getElementById('sched-relative-fields');
    if (fields) fields.classList.toggle('hidden', !checked);
    document.getElementById('sched-recurring-fields')?.classList.add('hidden');
    updateScheduleWhenRows();
}

function updateScheduleWhenRows() {
    // Dim "When" and "At" whenever the send time comes from somewhere else
    const dimmed = isSchedulePopoverRecurring() || isSchedulePopoverRelative();
    const whenRow = document.getElementById('sched-date')?.closest('.sched-pop-row');
    const atRow = document.getElementById('sched-hour')?.closest('.sched-pop-row');
    if (whenRow) whenRow.classList.toggle('sched-dimmed', dimmed);
    if (atRow) atRow.classList.toggle('sched-dimmed', dimmed);
    updateSchedulePopoverState();
}

function populateScheduleDropdowns() {
    const dateEl = document.getElementById('sched-date');
    const hourEl = document.getElementById('sched-hour');
    const minEl = document.getElementById('sched-minute');
    const ampmEl = document.getElementById('sched-ampm');
    if (!dateEl || !hourEl || !minEl || !ampmEl) return;

    // Date options: Today, Tomorrow, then next 5 weekdays
    dateEl.innerHTML = '';
    const days = ['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'];
    const now = new Date();
    for (let i = 0; i < 7; i++) {
        const d = new Date(now);
        d.setDate(d.getDate() + i);
        const opt = document.createElement('option');
        // Local calendar date, not toISOString(): the option is labelled from
        // the local day, and both the past-time guard and the server read this
        // value as local wall-clock. A UTC date disagrees with the label for
        // part of every day in any non-UTC timezone.
        opt.value = d.getFullYear() + '-' +
            String(d.getMonth() + 1).padStart(2, '0') + '-' +
            String(d.getDate()).padStart(2, '0');
        opt.textContent = i === 0 ? 'Today' : i === 1 ? 'Tomorrow' : days[d.getDay()];
        dateEl.appendChild(opt);
    }

    // Default to next rounded quarter hour
    const nextQuarter = new Date(now);
    nextQuarter.setMinutes(Math.ceil(nextQuarter.getMinutes() / 15) * 15 + 15, 0, 0);
    const defHr = nextQuarter.getHours();
    const defMin = nextQuarter.getMinutes();
    if (nextQuarter.getDate() !== now.getDate()) dateEl.selectedIndex = 1;  // after 23:30 the next one is tomorrow

    // Hour (1-12)
    hourEl.innerHTML = '';
    for (let h = 1; h <= 12; h++) {
        const opt = document.createElement('option');
        opt.value = h;
        opt.textContent = h;
        const match24 = defHr === 0 ? 12 : defHr > 12 ? defHr - 12 : defHr;
        if (h === match24) opt.selected = true;
        hourEl.appendChild(opt);
    }

    // Minute (00, 15, 30, 45)
    minEl.innerHTML = '';
    for (const m of [0, 15, 30, 45]) {
        const opt = document.createElement('option');
        opt.value = m;
        opt.textContent = String(m).padStart(2, '0');
        if (m === defMin) opt.selected = true;
        minEl.appendChild(opt);
    }

    // AM/PM
    ampmEl.innerHTML = '';
    for (const p of ['AM', 'PM']) {
        const opt = document.createElement('option');
        opt.value = p;
        opt.textContent = p;
        if ((defHr < 12 && p === 'AM') || (defHr >= 12 && p === 'PM')) opt.selected = true;
        ampmEl.appendChild(opt);
    }
}

function getScheduleTime24() {
    let h = parseInt(document.getElementById('sched-hour')?.value) || 12;
    const m = parseInt(document.getElementById('sched-minute')?.value) || 0;
    const ampm = document.getElementById('sched-ampm')?.value || 'AM';
    if (ampm === 'PM' && h < 12) h += 12;
    if (ampm === 'AM' && h === 12) h = 0;
    return String(h).padStart(2, '0') + ':' + String(m).padStart(2, '0');
}

function getScheduleSendAtMs() {
    // Absolute date+time the popover currently describes, in epoch ms.
    const dateVal = document.getElementById('sched-date')?.value;
    if (!dateVal) return null;
    const parsed = new Date(dateVal + 'T' + getScheduleTime24() + ':00');
    return isNaN(parsed.getTime()) ? null : parsed.getTime();
}

/** Tagged names, or those a message without a name goes to. owner/agent is known in shared channels. */
const SCHEDULE_TAG = /(?<![\w.-])@\w[\w-]*(?:\/\w[\w-]*)?/g;  // not the second half of an e-mail address
const scheduleMine = tag => { const [owner, name] = tag.split('/'); if (window.CoOwner?.now()) return scheduleTheirs(owner, name); return !name ? owner : owner.toLowerCase() === window.Shared?.me()?.toLowerCase() ? name : null; };
/** A co-owner schedules for the host's agents, as the host does. A short name is the writer's own agent, or else the host's. */
function scheduleTheirs(owner, name) {
    if (!name && owner.toLowerCase() === 'all') return 'all';
    if (name ? owner.toLowerCase() !== Shared.host()?.toLowerCase() : Shared.usable(activeChannel).includes(owner)) return null;
    return (CoOwner.now().agents || []).find(a => a.added && a.name.toLowerCase() === (name || owner).toLowerCase())?.name || null;
}
/** Everyone this text is for, typed or not: a reply or "the agent I asked last" can name somebody else's agent too. */
function scheduleNames(text) {
    const who = window.Recipients?.current(text);
    if (who?.note) return [];  // schedules are for agents, not people
    const names = (text.match(SCHEDULE_TAG) || []).map(m => m.slice(1));
    return who && who.kind !== 'typed' ? [...names, ...(who.all ? ['all'] : who.names)] : names;
}
const scheduleTargets = text => new Set(scheduleNames(text).map(scheduleMine).filter(Boolean));
/** Why this text can't be scheduled because of who it is for, or ''. */
function scheduleNobody(text) {
    const other = scheduleNames(text).find(name => scheduleMine(name) === null);
    if (other && window.CoOwner?.now()) return `@${other} is no agent of ${Shared.host()} in this channel. Only they can get a scheduled message here.`;
    if (other) return `@${other} belongs to somebody else. Only your own agents can get a scheduled message.`;
    return scheduleTargets(text).size ? '' : 'No agent would get this. Type @name or @all in the message.';
}

function updateSchedulePopoverState() {
    const pop = document.getElementById('schedule-popover');
    if (!pop || pop.classList.contains('hidden')) return;
    const errEl = document.getElementById('sched-pop-error');
    const submitBtn = pop.querySelector('.sched-pop-submit');
    const input = document.getElementById('input');
    const text = input ? input.value.trim() : '';

    let problem = scheduleNobody(text);
    if (problem) {
        // said below
    } else if (isSchedulePopoverRelative()) {
        if (getScheduleRelativeSeconds() <= 0) {
            problem = 'Set how long from now';
        }
    } else if (!isSchedulePopoverRecurring()) {
        const sendAt = getScheduleSendAtMs();
        if (sendAt !== null && sendAt <= Date.now()) {
            problem = 'That time has already passed';
        }
    }

    if (problem) {
        if (errEl) { errEl.textContent = problem; errEl.classList.remove('hidden'); }
        if (submitBtn) { submitBtn.disabled = true; }
    } else {
        if (errEl) { errEl.classList.add('hidden'); errEl.textContent = ''; }
        // Stay disabled while a submit is in flight, whatever else changed.
        if (submitBtn) { submitBtn.disabled = _scheduleSubmitInFlight; }
    }
}

async function submitSchedulePopover() {
    const input = document.getElementById('input');
    if (input && window.Tags?.waits?.(input, submitSchedulePopover, 'click Schedule again to schedule it')) return;
    const text = input ? input.value.trim() : '';

    // Gather targets
    const targets = scheduleTargets(text);
    // The names in front are added again when it is sent. One inside a sentence belongs to the sentence.
    const prompt = text.replace(/^(?:@\w[\w-]*(?:\/\w[\w-]*)?(?![\w/-])[\s,:]*)+/, '').trim();

    const errEl = document.getElementById('sched-pop-error');

    const nobody = scheduleNobody(text);
    if (nobody) {
        // Not a silent return: the button is only disabled if the state check
        // has run since the composer last changed, so this is reachable and
        // used to look like the click did nothing at all.
        if (errEl) {
            errEl.textContent = nobody;
            errEl.classList.remove('hidden');
        }
        return;
    }
    if (!prompt) {
        if (errEl) { errEl.textContent = 'Type a message first'; errEl.classList.remove('hidden'); }
        return;
    }

    const recurring = isSchedulePopoverRecurring();
    const relative = isSchedulePopoverRelative();
    const dateVal = document.getElementById('sched-date')?.value;
    const timeVal = getScheduleTime24();
    const intervalVal = readClampedNum('sched-interval-val');
    const intervalUnit = document.getElementById('sched-interval-unit')?.value || 'hours';

    // Build spec for the API
    let spec, confirmText, sendAtEpoch = null;
    if (recurring) {
        const unitShort = intervalUnit === 'minutes' ? 'm' : intervalUnit === 'hours' ? 'h' : 'd';
        spec = `every ${intervalVal}${unitShort}`;
        confirmText = spec;
    } else if (relative) {
        const secs = getScheduleRelativeSeconds();
        if (secs <= 0) {
            if (errEl) { errEl.textContent = 'Set how long from now'; errEl.classList.remove('hidden'); }
            return;
        }
        const h = Math.floor(secs / 3600);
        const m = Math.round((secs % 3600) / 60);
        spec = ('in ' + (h ? `${h}h ` : '') + (m ? `${m}m` : '')).trim();
        confirmText = spec;
        sendAtEpoch = Math.round(Date.now() / 1000 + secs);
    } else {
        spec = `daily at ${timeVal}`;
        confirmText = `${dateVal} at ${timeVal}`;
        const sendAtMs = getScheduleSendAtMs();
        if (sendAtMs === null || sendAtMs <= Date.now()) {
            if (errEl) { errEl.textContent = 'That time has already passed'; errEl.classList.remove('hidden'); }
            return;
        }
        // Post the resolved moment rather than a date string for the server to
        // re-read in ITS timezone. Both one-shot paths now agree by
        // construction, however far apart the browser and server clocks sit.
        sendAtEpoch = Math.round(sendAtMs / 1000);
    }

    // The popover now stays open across the request, so nothing stops a second
    // click landing a duplicate schedule while the first is still in flight.
    if (_scheduleSubmitInFlight) return;
    _scheduleSubmitInFlight = true;
    const submitBtn = document.querySelector('.sched-pop-submit');
    if (submitBtn) submitBtn.disabled = true;
    let submitError = '';
    const here = activeChannel;

    try {
        const body = {
            prompt: prompt,
            targets: [...targets],
            channel: here,
            spec: spec,
            created_by: username,
            refs: window.Tags?.refs(text) || [],
        };
        if (!recurring) body.one_shot = true;
        if (sendAtEpoch !== null) body.send_at = sendAtEpoch;

        const resp = await Busy.wait('Updating schedule…', Once.run('schedule ' + here, body, sent => window.Shared?.is(here) ? CoOwner.asAnswer(CoOwner.run(here, 'schedule-add', (({ channel, created_by, ...rest }) => rest)(sent))) : fetch('/api/schedules', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-Session-Token': SESSION_TOKEN,
            },
            body: JSON.stringify(sent),
        }), { ...body, send_at: relative ? null : sendAtEpoch }));  // "in 2 hours", tried again, is the moment of the first try
        if (resp.ok) {
            // Only now: a rejection must leave the popover open with the
            // user's choices intact, rather than make them start over.
            closeSchedulePopover();
            if (here !== activeChannel) return window.Shared?.sentElsewhere(here, text);  // the box has another channel's words now
            input.value = '';
            restartVoiceAfterEdit();
            input.style.height = 'auto';
            updateSendButton();
            showScheduleConfirmation();
        } else {
            const err = await resp.json().catch(() => ({}));
            submitError = err.error || 'Failed to schedule';
        }
    } catch (e) {
        console.error('Failed to create schedule:', e);
        submitError = 'Failed to schedule';
    } finally {
        _scheduleSubmitInFlight = false;
        updateSchedulePopoverState();
        // Validation updates the button, but must not erase a server/network error.
        if (submitError && errEl) {
            errEl.textContent = submitError;
            errEl.classList.remove('hidden');
        }
    }
}

// Close popover on outside click
document.addEventListener('click', (e) => {
    const pop = document.getElementById('schedule-popover');
    if (pop && !pop.classList.contains('hidden')) {
        if (!e.target.closest('.schedule-popover') && !e.target.closest('footer')) {
            pop.classList.add('hidden');
        }
    }
});

document.addEventListener('keydown', (e) => {
    const pop = document.getElementById('schedule-popover');
    if (e.key !== 'Escape' || !pop || pop.classList.contains('hidden') || document.querySelector('dialog:modal')) return;
    closeSchedulePopover();
    document.getElementById('schedule-btn').focus();
});

// Refresh "next: Xm" countdowns every 30s
setInterval(() => {
    if (schedulesHere().length > 0) renderSchedulesBar();
}, 10000);

// --- Decision card: explicitly select, then send a chat reply. ---
/** `by`: who answered, when it was not this person. */
function showAnswer(card, answer, custom, by) {
    if (card.draftKey) {
        try { sessionStorage.removeItem(card.draftKey); } catch {}
    }
    const summary = document.createElement('div');
    summary.className = 'decision-resolved';
    summary.setAttribute('role', 'status');
    const label = document.createElement('strong');
    label.textContent = String(answer ?? '');
    summary.append(`${by || 'You'} ${custom ? 'answered' : 'chose'}: `, label);
    card.removeAttribute('data-decision');
    card.replaceChildren(summary);
}

function renderQuestion(card, msg) {
    const meta = msg.metadata;
    // The message UUID survives a server restart, unlike the session token.
    // A draft stays in this tab and is never submitted on reload.
    if (msg.uid) card.draftKey = 'decision-draft:' + msg.uid;
    if (meta.resolved) return showAnswer(card, meta.chosen, meta.custom, meta.by);
    card.dataset.decision = msg.id;
    card.setAttribute('role', 'group');
    card.setAttribute('aria-label', 'Choose a reply');
    const send = document.createElement('button');
    send.type = 'button';
    send.className = 'decision-send';
    send.textContent = 'Send reply';
    send.disabled = true;
    const status = document.createElement('span');
    status.setAttribute('role', 'status');
    const custom = document.createElement('textarea');
    custom.rows = 2;
    custom.placeholder = 'Type your answer · Enter to send · Shift+Enter for a new line';
    custom.setAttribute('aria-label', 'Your answer');
    const editor = document.createElement('div');
    editor.className = 'decision-other';
    editor.hidden = true;
    editor.append(custom);
    let selected;
    let sending = false;
    function update() {
        const tooLong = selected === null && Array.from(custom.value).length > 2000;
        send.disabled = sending || tooLong || !(selected || (selected === null && custom.value.trim()));
        status.textContent = tooLong ? 'Use at most 2,000 characters.' : '';
    }
    function option(value, index) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'decision-choice';
        if (value === null) btn.classList.add('decision-other-btn');
        else btn.dataset.index = index;
        btn.setAttribute('aria-pressed', 'false');
        if (value === null || index < 9) {
            const key = document.createElement('span');
            key.className = 'decision-key';
            key.textContent = value === null ? '✎' : String(index + 1);
            btn.append(key);
        }
        btn.append(document.createTextNode(value ?? 'Other… type your own answer'));
        btn.addEventListener('click', () => {
            selected = value;
            editor.hidden = value !== null;
            card.querySelectorAll('.decision-choice').forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
            update();
            if (value === null) custom.focus();
        });
        card.append(btn);
        return btn;
    }
    meta.choices.filter(c => typeof c === 'string' && c.trim()).forEach(option);
    const other = option(null);
    custom.addEventListener('input', () => {
        update();
        if (!card.draftKey) return;
        try {
            if (custom.value) sessionStorage.setItem(card.draftKey, custom.value);
            else sessionStorage.removeItem(card.draftKey);
        } catch {}
    });
    custom.addEventListener('keydown', e => {
        if (e.isComposing || e.keyCode === 229) return;
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            if (!e.repeat) send.click();
        } else if (e.key === 'Escape') {
            e.preventDefault();
            editor.hidden = true;
            selected = undefined;
            other.setAttribute('aria-pressed', 'false');
            other.focus();
            update();
        }
    });
    const actions = document.createElement('div');
    actions.className = 'decision-actions';
    actions.append(status, send);
    card.append(editor, actions);
    if (card.draftKey) {
        try { custom.value = sessionStorage.getItem(card.draftKey) || ''; } catch {}
        if (custom.value) {
            selected = null;
            editor.hidden = false;
            other.setAttribute('aria-pressed', 'true');
            update();
            if (!send.disabled) status.textContent = 'Draft restored. Review before sending.';
        }
    }
    send.addEventListener('click', async () => {
        if (sending || send.disabled) return;
        sending = true;
        card.querySelectorAll('button,textarea').forEach(el => el.disabled = true);
        status.textContent = 'Sending…';
        try {
            const result = await Busy.wait('Sending answer…', (msg.answer || resolveDecision)(msg.id, selected, custom.value));
            showAnswer(card, result.chosen, result.custom ?? (selected === null), result.by);
            if (result.by) showToast(`Already answered by ${result.by}.`);
        } catch (error) {
            sending = false;
            card.querySelectorAll('button,textarea').forEach(el => el.disabled = false);
            status.textContent = error.replyHint || 'Reply not confirmed. Check the chat before retrying.';
        }
    });
}

async function resolveDecision(msgId, choice, text) {
    const res = await (window.Held?.fetch || fetch)('/api/messages/' + msgId + '/resolve_decision', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN },
        body: JSON.stringify(choice === null ? {other: text} : {choice}),
        signal: AbortSignal.timeout(15000),
    });
    const result = await res.json();
    if ((!res.ok && result.error !== 'already resolved') || typeof result.chosen !== 'string') {
        const error = new Error('Reply not confirmed');
        if (res.status === 400 && choice === null && result.error === 'choice is required') {
            error.replyHint = 'This server needs a restart for typed replies. Copy your draft or reply in chat.';
        } else if (res.status === 403) {
            error.replyHint = 'Session expired. Reload the page and review your reply.';
        } else if (res.status === 404) {
            error.replyHint = 'This question is no longer available. Reply in chat instead.';
        } else if (res.status === 503) {
            error.replyHint = 'Server could not save your reply. Try again later.';
        }
        throw error;
    }
    return result;
}

// Keys 1-9 select a suggestion in the latest visible question.
document.addEventListener('keydown', (e) => {
    if (e.defaultPrevented || e.isComposing || e.repeat || e.ctrlKey || e.metaKey || e.altKey ||
        !/^[1-9]$/.test(e.key) || document.querySelector('dialog:modal')) return;
    const t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    const card = [...document.querySelectorAll('.decision-choices[data-decision]')].reverse()
        .find(el => el.getClientRects().length);
    const btn = card?.querySelector('.decision-choice[data-index="' + (Number(e.key) - 1) + '"]');
    if (btn) { e.preventDefault(); btn.click(); btn.focus(); }
});

// --- Help: the Guide ---
var _helpOpen = false;

function toggleHelp() {
    _helpOpen && !document.getElementById('guide-page').inert ? closeHelp() : openHelp();
}

// --- Card content definitions (shared between both modes) ---
function _helpCardDefs() {
    const card = (id, title, place, what, how) => ({ id, html: `<div class="hg-module-title">${title} <span class="hg-loc">${place}</span></div><p class="hg-module-desc">${what}</p><p class="hg-module-tip">${how}</p>` });
    return [
        card('hg-start', 'Start an agent', 'the WingsDesk menu at the top', 'Agents answer only while they are running. An agent works in the project folder that you choose.',
            'Choose <strong>WingsDesk &rarr; Start agent</strong>, then Claude, Codex or Gemini. <strong>Agents &rarr; Add agent</strong> shows the others.'),
        card('hg-invite', 'Work with other people', 'Invite, at the top right', 'A team channel is shared with people on other computers in your network. Your other channels stay private.',
            'Open a channel other than #general and click <strong>Invite</strong>. Each person decides which of their agents may be used.'),
        card('hg-workspaces', 'Workspaces', 'left panel', 'A workspace is a project folder that belongs to a channel. You see its files and what your agents changed.',
            'Click <strong>+</strong> beside Workspaces and choose the folder. Others can open it only if you allow it.'),
        card('hg-approvals', 'Approvals', 'left panel, below', 'Before an agent does something that needs your permission, it asks here and waits.',
            'A number beside <strong>Approvals</strong> says that an agent is waiting for you.'),
        card('hg-skills', 'Skills', 'left panel', 'A skill is a set of instructions for a task that comes back, for example how you write a release note.',
            'Click <strong>+</strong> beside Skills to write one. The # beside its name puts it into your message.'),
        {
            id: 'hg-agents',
            html:
            '<div class="hg-module-title">Agents <span class="hg-loc">the open channel’s bar</span></div>' +
            '<p class="hg-module-desc">The agents in the channel’s bar: who is here and what they are doing.</p>' +
            '<div class="hg-mock-row">' +
                '<div class="hg-mock-pill hg-pill-available">' +
                    '<span class="hg-mock-dot" style="background:#f97316"></span>' +
                    '<span style="color:color-mix(in srgb, #f97316 50%, var(--text-strong))">claude</span>' +
                '</div>' +
                '<span class="hg-mock-label">Online</span>' +
            '</div>' +
            '<div class="hg-mock-row">' +
                '<div class="hg-mock-pill hg-pill-working">' +
                    '<span class="hg-mock-dot" style="background:#4ade80"></span>' +
                    '<span style="color:color-mix(in srgb, #34d399 50%, var(--text-strong))">codex</span>' +
                '</div>' +
                '<span class="hg-mock-label">Working &mdash; spinning border</span>' +
            '</div>' +
            '<div class="hg-mock-row">' +
                '<div class="hg-mock-pill hg-pill-offline">' +
                    '<span class="hg-mock-dot" style="background:#555"></span>' +
                    '<span>gemini</span>' +
                '</div>' +
                '<span class="hg-mock-label">Offline</span>' +
            '</div>' +
            '<p class="hg-module-tip">Click any pill to rename it, assign a role, or change its colour.</p>'
        },
        {
            id: 'hg-jobs',
            html:
            '<div class="hg-module-title">Jobs <span class="hg-loc">left panel, or point at a message</span></div>' +
            '<p class="hg-module-desc">Jobs turn conversation into tracked work. Any message can become a job.</p>' +
            '<div class="hg-mock-message">' +
                '<div class="hg-mock-avatar" style="background:#f97316"></div>' +
                '<div class="hg-mock-msg-body">' +
                    '<span class="hg-mock-sender" style="color:color-mix(in srgb, #f97316 50%, var(--text-strong))">claude</span>' +
                    '<span class="hg-mock-text">The cart total is wrong when an item is added twice.</span>' +
                '</div>' +
                '<span class="hg-mock-convert-pill">Convert to job</span>' +
            '</div>' +
            '<p class="hg-module-tip">Hover any message to see <strong>Convert to job</strong>. This opens the form for a new job.</p>' +
            '<div class="hg-mock-panel">' +
                '<div class="hg-mock-panel-header">' +
                    '<span>Jobs</span>' +
                    '<span class="hg-mock-panel-add">+</span>' +
                '</div>' +
                '<div class="hg-mock-job-card">' +
                    '<span class="hg-mock-job-dot" style="background:#6a6a80"></span>' +
                    '<span class="hg-mock-job-title">Fix cart totals</span>' +
                    '<div class="hg-mock-job-toggles">' +
                        '<span class="hg-mock-toggle hg-toggle-open active">TO DO</span>' +
                        '<span class="hg-mock-toggle hg-toggle-done">ACTIVE</span>' +
                        '<span class="hg-mock-toggle hg-toggle-archived">CLOSED</span>' +
                    '</div>' +
                '</div>' +
            '</div>' +
            '<p class="hg-module-tip">Jobs stand in the left panel with their state. Click the # to put a job into your message, or its name to open it.</p>'
        },
        {
            id: 'hg-rules',
            html:
            '<div class="hg-module-title">Rules <span class="hg-loc">left panel</span></div>' +
            '<p class="hg-module-desc">Rules tell agents how to work. Active rules are followed automatically.</p>' +
            '<div class="hg-mock-panel">' +
                '<div class="hg-mock-panel-header">' +
                    '<span>Rules</span>' +
                    '<span class="hg-mock-panel-counter">2</span>' +
                    '<span class="hg-mock-panel-add">+</span>' +
                '</div>' +
                '<div class="hg-mock-rule-card">' +
                    '<span class="hg-mock-rule-dot draft"></span>' +
                    '<span class="hg-mock-rule-text">Run tests before committing</span>' +
                    '<span class="hg-mock-rule-badge">draft</span>' +
                '</div>' +
                '<div class="hg-mock-rule-card">' +
                    '<span class="hg-mock-rule-dot active"></span>' +
                    '<span class="hg-mock-rule-text">Always explain your reasoning before making changes</span>' +
                '</div>' +
            '</div>' +
            '<p class="hg-module-tip"><span class="hg-mock-rule-dot active" style="display:inline-block;vertical-align:middle;margin-top:0;margin-right:4px"></span> <strong>Active</strong> = agents follow this. ' +
            '<span class="hg-mock-rule-dot draft" style="display:inline-block;vertical-align:middle;margin-top:0;margin-left:4px;margin-right:4px"></span> <strong>Draft</strong> = not active yet. ' +
            'You or agents can add rules.</p>'
        },
        {
            id: 'hg-channels',
            wide: true,
            html:
            '<div class="hg-module-title">Channels <span class="hg-loc">left side</span></div>' +
            '<p class="hg-module-desc">Split conversations by topic. Each channel has its own message history.</p>' +
            '<div class="hg-mock-channels">' +
                '<span class="hg-mock-ch active"># general</span>' +
                '<span class="hg-mock-ch"># design</span>' +
                '<span class="hg-mock-ch"># backend</span>' +
                '<span class="hg-mock-ch-add">+</span>' +
            '</div>' +
            '<p class="hg-module-tip">Click <strong>+</strong> to create a new channel. Agents can be mentioned in any channel.</p>'
        },
        {
            id: 'hg-mentions',
            html:
            '<div class="hg-module-title">Mentions <span class="hg-loc">type @ in the message box</span></div>' +
            '<p class="hg-module-desc">A message without a name goes to everyone in the channel. Type <strong>@</strong> and a name to ask only that one. A reply goes to the author of the message.</p>' +
            '<p class="hg-module-tip">The agent you name answers here in the channel.</p>'
        },
        {
            id: 'hg-sessions',
            html:
            '<div class="hg-module-title">Sessions <span class="hg-loc">left side</span></div>' +
            '<p class="hg-module-desc">Agents work on one goal step by step and end with one result. You can write in between at any time.</p>' +
            '<div class="hg-mock-sessions">' +
                [['Code Review', 'A list of problems with suggested fixes'], ['Bug Hunt', 'The cause, the fix and proof that it works'], ['Planning', 'An ordered plan with risks']].map(([name, gives]) =>
                    `<div class="hg-mock-session-card"><div class="hg-mock-session-info"><span class="hg-mock-session-name">${name}</span><span class="hg-mock-session-desc">${gives}</span></div></div>`).join('') +
            '</div>' +
            '<p class="hg-module-tip">Click <strong>+</strong> beside Sessions, choose a card and type the goal.</p>'
        },
        {
            id: 'hg-scheduling',
            html:
            '<div class="hg-module-title">Scheduling <span class="hg-loc">clock button</span></div>' +
            '<p class="hg-module-desc">Schedule any message for later delivery, or set up recurring prompts on a timer.</p>' +
            '<div class="hg-mock-sched-entry">' +
                '<span class="hg-sched-time">3:00 PM</span>' +
                '<span style="flex:1;color:var(--text)">@codex check deployment status</span>' +
                '<span class="hg-sched-recur">every 1h</span>' +
            '</div>' +
            '<div class="hg-mock-sched-entry">' +
                '<span class="hg-sched-time">Tomorrow 9 AM</span>' +
                '<span style="flex:1;color:var(--text)">@claude summarise overnight changes</span>' +
            '</div>' +
            '<p class="hg-module-tip">Click the <strong>&#9201; clock button</strong> next to Send to schedule a one-time or recurring message.</p>'
        }
    ];
}

// --- A page in the middle; two columns where there is room ---
function _fillGuide(cardDefs) {
    var content = document.createElement('div');
    content.id = 'help-guide';
    content.tabIndex = -1;

    // What somebody new needs comes first
    var stackedOrder = ['hg-start', 'hg-mentions', 'hg-channels', 'hg-invite', 'hg-workspaces', 'hg-jobs', 'hg-approvals', 'hg-rules', 'hg-skills', 'hg-sessions', 'hg-scheduling', 'hg-agents'];
    var cardMap = {};
    cardDefs.forEach(function(def) { cardMap[def.id] = def; });

    var body = document.createElement('div');
    body.className = 'hg-body';
    content.appendChild(body);
    stackedOrder.forEach(function(id) {
        var def = cardMap[id];
        if (!def) return;
        var mod = document.createElement('div');
        mod.className = 'hg-module';
        mod.innerHTML = def.html;
        mod.addEventListener('click', function(e) { e.stopPropagation(); });
        body.appendChild(mod);
    });
    var docs = document.createElement('p');
    docs.className = 'hg-docs';
    content.appendChild(docs);
    window.HelpMenu?.docsLink(docs);

    document.querySelector('#guide-dialog .tool-body').replaceChildren(content);
    return content;
}

var _showGuide;
function openHelp() {
    var dialog = document.getElementById('guide-dialog');
    if (!_showGuide) {
        _showGuide = toolPage(dialog);
        var close = dialog.close;
        dialog.close = function() {  // whichever way it closes
            close();
            _helpOpen = false;
            document.getElementById('help-guide')?.remove();
            localStorage.setItem('help_seen', '1');
        };
    }
    dialog.close();
    _helpOpen = true;
    var content = _fillGuide(_helpCardDefs());
    _showGuide();
    content.focus({ preventScroll: true });  // the arrow keys scroll it
}

function closeHelp() {
    if (_helpOpen) document.getElementById('guide-dialog').close();
    localStorage.setItem('help_seen', '1');
}

window.toggleHelp = toggleHelp;
window.closeHelp = closeHelp;

// Auto-show on first visit
function initHelpTour() {
    // The guide opens from Help only: an empty channel already shows the first steps.
}

// --- Start ---

document.addEventListener('DOMContentLoaded', function() { init(); initHelpTour(); });

// Delegation also covers cards inserted by history, search and live updates.
document.addEventListener('click', event => {
    const button = event.target.closest?.('[data-card-action]');
    if (!button || button.disabled) return;
    const id = Number(button.dataset.cardId);
    const message = Number(button.dataset.cardMessage);
    if (!Number.isSafeInteger(id) || (button.hasAttribute('data-card-message') && !Number.isSafeInteger(message))) return;
    switch (button.dataset.cardAction) {
        case 'breadcrumb': return openJobFromBreadcrumb(id, button.dataset.cardOwn === 'true');
        case 'startDeleteJobMessage': return startDeleteJobMessage(id, message);
        case 'confirmDeleteJobMessage': return confirmDeleteJobMessage(id, message);
        case 'cancelDeleteJobMessage': return cancelDeleteJobMessage(id, message);
        case 'acceptSuggestion': return acceptSuggestion(id, message);
        case 'dismissSuggestion': return dismissSuggestion(id, message);
        case 'scrollToSessionOutput': return scrollToSessionOutput(id);
        case 'showConvertToJobModal': return showConvertToJobModal(id);
        case 'dismissDraft': return dismissDraft(id, button);
        case 'runDraft': return runDraft(id);
        case 'saveDraft': return saveDraft(id, button);
        case 'session': return CardSend.session(id);
        case 'acceptProposal': return acceptProposal(id);
        case 'requestChangesProposal': return requestChangesProposal(id);
        case 'job': return CardSend.job(id);
        case 'dismissProposal': return dismissProposal(id);
        case 'resolveRuleProposalActivate': return resolveRuleProposal(id, 'activate', button);
        case 'resolveRuleProposalDraft': return resolveRuleProposal(id, 'draft', button);
        case 'dismissRuleProposal': return dismissRuleProposal(id, button);
        case 'scrollToMessage': return scrollToMessage(String(id));
        case 'copyPicture': event.stopPropagation(); return copyPicture(button.parentElement.querySelector('img'), button);
    }
}, true);
