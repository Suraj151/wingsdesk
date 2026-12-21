// drag-line.js -- Every dividing line that can be dragged: the left panel, the page beside the chat, the workspace window and its lists.
// What it divides takes the new size with every frame, so the line and the columns move together under the pointer. Several moves in
// one frame are shown once. Escape brings the old size back.
(function () {
    'use strict';

    /**
     * begin(event): called when a drag starts; returns null, or
     *   at(event): the size for this place of the pointer, within its limits; NaN: no change;
     *   apply(size): shows this size;  done(): it was let go, remember it;  undo(): shows what was there before.
     */
    function on(grip, begin) {
        let drag = null;
        function show() {
            cancelAnimationFrame(drag.frame);
            drag.frame = 0;
            if (drag.shown === drag.size) return;
            drag.shown = drag.size;
            drag.apply(drag.size);
        }
        function move(e) {
            const size = drag.at(e);
            if (size === drag.size || Number.isNaN(size)) return;
            drag.size = size;
            drag.frame ||= requestAnimationFrame(show);
        }
        function end(keep) {
            const was = drag;
            if (!was) return;
            if (keep) show();
            drag = null;  // letting the pointer go below calls this again
            cancelAnimationFrame(was.frame);
            document.documentElement.classList.remove('line-dragged');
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
            document.documentElement.classList.add('line-dragged');
            grip.setPointerCapture(e.pointerId);
            grip.classList.add('dragging');
            addEventListener('keydown', escape, true);
            document.addEventListener('lostpointercapture', lost);
            // The line can go out of sight during a drag: a narrower window, a panel that closes.
            const seen = new ResizeObserver(() => { if (!grip.getClientRects().length) end(false); });
            seen.observe(grip);
            drag = { ...how, id: e.pointerId, x: e.clientX, y: e.clientY, seen, frame: 0, size: undefined, shown: undefined };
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
