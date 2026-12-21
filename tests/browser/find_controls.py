"""Exercise the integrated search bar against a large disposable room."""
import json
from find_live import SearchRoom

with SearchRoom() as p:
    p.call('Page.addScriptToEvaluateOnNewDocument', source="localStorage.setItem('help_seen','1')")
    p.open_page()
    p.wait("typeof historyLoading !== 'undefined' && !historyLoading","ready",600)
    p.js('toggleJobsPanel()')
    p.wait("!!document.querySelector('.jobs-pages button:last-child')","jobs")
    p.js("document.querySelector('.jobs-pages button:last-child').click()")
    p.js("toggleJobsPanel(); document.querySelector('#local-search-toggle').click()")
    p.wait("!!document.querySelector('.fb-text')","bar")
    def type_query(text):
        p.js(f"""(()=>{{const i=document.querySelector('.fb-text'); i.value={json.dumps(text)};
            i.dispatchEvent(new Event('input',{{bubbles:true}}))}})()""")
    type_query("pin299999")
    p.wait("document.querySelector('.fb-row')?.innerText.includes('299999')","typed while first request active",400)
    p.js("document.querySelector('.fb-case').click();document.querySelector('.fb-word').click();document.querySelector('.fb-regex').click()")
    type_query('pin2999[0-9]{2}')
    p.wait("document.querySelector('.fb-count')?.innerText.includes('100')","regex matches",400)
    type_query('[')
    p.wait("!!document.querySelector('.fb-problem:not([hidden])')","bad regex",400)
    type_query('pin299998')
    p.wait("document.querySelector('.fb-row')?.innerText.includes('299998')","corrected regex",400)
    print('large browser controls passed')
