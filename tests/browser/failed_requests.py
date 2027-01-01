"""Every request that fails says why, and keeps what the person typed. On every control of every page.

The server is told to fail every change: half of the time with an error and its reason, half of the time as if the
computer were offline. Each control is pressed once with the empty fields beside it filled in. If the page asked the
server for a change, a reason must be seen afterwards, and the words in the fields must still be there.
Run: ../../.tools/desktop-qt/bin/python failed_requests.py [page,page] [--narrow]
"""
import json
import sys
import time

from every_page import Faults, House

NOT_HERE = ("Export history", "Import history", "iframe", "select|", "a||", "textarea|input", "Close", "Back to chat", "Cancel",
            "+ New rule")  # closes an open form; the next press shows it again with its words
WORDS = "Kept 7 words"
QUIET = r"/\/(preview|live|seen|heartbeat|presence|delivered|read|find|workspace-use\/summary)(\/|\?|$)/"  # asked by the page itself, not by the press.
# (workspace-use/summary: who waits in the other channels, asked again by itself, as in core.js ITSELF.
# find: is the search engine there? If not, the page searches by itself. A search that fails: find_bar.py, find_lists.py)
FILL = r"""((key, n) => {  // the empty fields of the part of the page where the control is
  const e = __find(key, n), part = e?.closest('dialog, form, aside, footer, .job-create-form, .workspace-new, [role=dialog]');
  if (!part) return [];
  return [...part.querySelectorAll('input[type=text], input:not([type]), textarea')].filter(f => f.checkVisibility({visibilityProperty: true}) && !f.value && !f.readOnly && !f.disabled).map(f => {
    f.value = %s; f.dispatchEvent(new Event('input', {bubbles: true})); return __key(f); });
})"""
# A reason the person can read: a notice, an alert, or a sentence that appeared after the click.
TOLD = r"""(() => {
  const seen = [...document.querySelectorAll('.toast, [role=alert], [role=status], .error, .work-problem, .sched-pop-error, dialog[open] p, .review-problem')]
    .filter(e => e.checkVisibility({visibilityProperty: true}) && e.textContent.trim()).map(e => e.textContent.trim());
  return seen.concat(__said).join(' | ');
})()"""


GROUPS = [["chat", "jobs", "new job", "job"], ["rules", "new rule", "workspaces", "new workspace", "workspace"], ["files"],
          ["agents", "add agent", "agent tools", "approvals", "settings", "appearance", "settings about"],
          ["pins", "search", "members", "new session", "team chat", "team members", "team invite", "new team channel", "join a team channel"]]


def main():
    names = [a for a in sys.argv[1:] if not a.startswith("--")]
    faults = Faults("failed requests")
    checked = []  # the presses that asked the server for a change
    # Each group starts with everything still there: a press such as Archive or Accept uses up what a later page needs.
    for group in (names[0].split(","),) if names else GROUPS:
        with House(*((390, 800) if "--narrow" in sys.argv else (1280, 900))) as house:
            js = lambda text: house.desk.js(text)
            for page in group:
                start, before = time.time(), faults.tried
                house.go(page)
                for i, c in enumerate(house.controls()):
                    if any(w in c["key"] for w in NOT_HERE) or c["key"].startswith(("textarea", "input|", "label")) and "checkbox" not in c["key"]:
                        continue
                    with faults.case(page):
                        house.go(page)
                        filled = js((FILL % json.dumps(WORDS)) + f"({json.dumps(c['key'])}, {c['n']})")
                        told = js(TOLD)
                        offline = i % 2
                        house.desk.net(f"(method, path) => method !== 'GET' && !{QUIET}.test(path) ? "
                                       + ("'offline'" if offline else "[500, {detail: 'The disk is full.'}]") + " : null")
                        at = house.at(c)
                        if not at:
                            continue
                        house.press(*at)
                        house.release(*at)
                        asked = []
                        for _ in range(12):
                            time.sleep(.1)
                            asked = js(f"__net.calls.filter(c => !c.startsWith('GET') && !{QUIET}.test(c))")
                            if asked and js(TOLD) != told:
                                break
                        if not asked:
                            continue
                        checked.append(f"{page}: {c['key']}")
                        time.sleep(.3)
                        now = js(TOLD)
                        if now == told or not now:
                            faults.add(page, f"{c['key']}: {asked[0][:80]} failed ({'offline' if offline else 'error 500'}) and nothing on the page says so")
                        elif not offline and "disk is full" not in now.lower() and "try again" not in now.lower():
                            print(f"note: {page}: {c['key']}: the reason is not given: {now[:120]}", flush=True)
                        lost = [f for f in filled if not js(f"[...document.querySelectorAll('input, textarea')].some(e => __key(e) === {json.dumps(f)} && e.value === {json.dumps(WORDS)}) || Object.values(localStorage).some(v => v.includes({json.dumps(WORDS)}))")]
                        if lost:
                            faults.add(page, f"{c['key']}: after the failed {asked[0][:60]} the words in {lost[0]} are gone")
                house.desk.net(None)
                for error in house.errors():
                    if "Failed to fetch" not in error and "disk is full" not in error:
                        faults.add(page, "error in the page: " + error)
                print(f"{page}: {faults.tried - before} ({time.time() - start:.0f} s)", flush=True)
    print(f"{len(checked)} presses asked for a change that failed:", "; ".join(checked[:40]))
    assert names or len(checked) >= 25, "too few presses reached the server: the test no longer sees the page"
    faults.finish(0 if names else 400)


if __name__ == "__main__":
    main()
