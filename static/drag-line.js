// drag-line.js -- Every dividing line that can be dragged: the left panel, the page beside the chat, the workspace window and its lists.
// Fitting a long chat to a new width takes several frames on a large screen, so doing it for every move made the line trail behind the
// pointer. Here only a copy of the line moves (a transform, which needs no layout). What it divides takes the new size when the pointer
// rests, and when it is let go. Escape brings the old size back.
(function () {
    'use strict';
    const REST = 180;  // ms without a move

    /**
     * begin(event): called when a drag starts; returns null, or
     *   at(event): {size, by}: the size for this place of the pointer, within its limits, and how many pixels the line is then from its start;
     *   across: true for a line that moves up and down;
     *   apply(size): shows this size;  done(): it was let go, remember it;  undo(): shows what was there before.
     */
    function on(grip, begin) {
        let drag = null;
        function show() {
            clearTimeout(drag.timer);
            if (drag.shown === drag.size) return;
            drag.shown = drag.size;
            drag.apply(drag.size);
        }
        function move(e) {
            const { size, by } = drag.at(e);
            if (!Number.isFinite(by)) return;
            drag.line.style.transform = drag.across ? `translateY(${by}px)` : `translateX(${by}px)`;
            if (size === drag.size) return;
            drag.size = size;
            clearTimeout(drag.timer);
            drag.timer = setTimeout(show, REST);
        }
        function end(keep) {
            const was = drag;
            if (!was) return;
            if (keep) show();
            drag = null;  // letting the pointer go below calls this again
            clearTimeout(was.timer);
            was.line.remove();
            grip.classList.remove('dragging');
            was.seen.disconnect();
            removeEventListener('keydown', escape, true);
            document.removeEventListener('lostpointercapture', lost);
            if (grip.hasPointerCapture(was.id)) grip.releasePointerCapture(was.id);
            if (was.shown === undefined) return;  // only a click
            if (keep) was.done?.(); else was.undo();
        }
        /** Heard at the document: that is where it is told when the line itself was taken out of the page meanwhile. */
        function lost(e) { if (drag?.id === e.pointerId) end(grip.isConnected); }
        function escape(e) {
            if (e.key !== 'Escape') return;
            e.preventDefault();
            e.stopImmediatePropagation();
            end(false);
        }
        grip.addEventListener('pointerdown', e => {
            if (e.button !== 0 || !e.isPrimary || drag) return;
            const how = begin(e);
            if (!how) return;
            e.preventDefault();
            const r = grip.getBoundingClientRect(), line = document.createElement('div');
            line.className = 'drag-line';
            Object.assign(line.style, { left: r.left + 'px', top: r.top + 'px', width: r.width + 'px', height: r.height + 'px', cursor: getComputedStyle(grip).cursor });
            (grip.closest('dialog[open]') || document.body).append(line);  // a dialog lies above everything of the page
            grip.setPointerCapture(e.pointerId);
            grip.classList.add('dragging');
            addEventListener('keydown', escape, true);
            document.addEventListener('lostpointercapture', lost);
            // The line can go out of sight during a drag: a narrower window, a panel that closes.
            const seen = new ResizeObserver(() => { if (!grip.getClientRects().length) end(false); });
            seen.observe(grip);
            drag = { ...how, id: e.pointerId, x: e.clientX, y: e.clientY, line, seen, timer: 0, size: undefined, shown: undefined };
        });
        grip.addEventListener('pointermove', e => { if (drag?.id === e.pointerId) move(e); });
        grip.addEventListener('pointerup', e => {
            if (drag?.id !== e.pointerId) return;
            if (drag.size !== undefined || e.clientX !== drag.x || e.clientY !== drag.y) move(e);  // the last way before it was let go; perhaps the only one
            end(true);
        });
        grip.addEventListener('pointercancel', e => { if (drag?.id === e.pointerId) end(false); });
    }
    window.DragLine = { on };
})();
