"""Check the desktop endpoint from Chrome over a large, disposable room."""
import json
import sys
from live_harness import LiveRoom, ROOT

sys.path.insert(0, str(ROOT))
from wingsdesk import former_name


class SearchRoom(LiveRoom):
    def _start_server(self):
        data = self.tmp / 'data'
        (data/'settings.json').write_text(json.dumps(dict(channels=['general'], history_limit=50)))
        with former_name.chat_file(data).open('x') as out:
            for i in range(300000):
                print(json.dumps(dict(id=i, sender='maya', text=f'Board pin{i:06}', channel='general',
                                      timestamp=1700000000 + i // 50, time='12:00', type='chat')),file=out)
        with (data/'jobs.json').open('x') as out:
            out.write('[')
            for i in range(200000):
                if i:
                    out.write(',')
                json.dump(dict(id=i+1, title=f'Build board {i:06}', channel='general', sort_order=i+1,
                               created_by='ben', created_at=1700000000 + i, status='done', messages=[]),out)
            out.write(']')
        return super()._start_server()


if __name__ == '__main__':
    with SearchRoom() as page:
        page.open_page()
        page.wait("typeof historyLoading !== 'undefined' && !historyLoading", 'desktop ready', 600)
        page.js("toggleJobsPanel()")
        page.wait("document.querySelectorAll('#jobs-list .job-card').length === 100", 'bounded first page')
        for _ in range(4):
            page.js("document.querySelector('.jobs-pages button:last-child').click()")
            assert page.js("document.querySelectorAll('#jobs-list .job-card').length") == 100
        assert page.js("document.querySelector('.jobs-pages span').innerText") == '401–500 of 200000'
        page.js("document.querySelector('.jobs-pages button').click()")
        assert page.js("document.querySelector('.jobs-pages span').innerText") == '301–400 of 200000'
        page.call('HeapProfiler.collectGarbage')
        print('JS heap after paging',page.call('Runtime.getHeapUsage')['usedSize'],flush=True)
        assert not page.js("hasMessage(0)")
        def find(collection, **query):
            response = page.js(f"""(async () => {{
                const start = performance.now();
                const r = await fetch('/api/find/{collection}', {{method:'POST',
                    headers:{{'X-Session-Token':SESSION_TOKEN,'Content-Type':'application/json'}},
                    body:JSON.stringify({json.dumps(query)})}});
                const data = await r.json();
                return {{ok:r.ok,data,ms:Math.round(performance.now()-start)}};
            }})()""")
            assert response['ok'],str(response)[:200]
            print(collection, response['ms'], 'ms', response['data']['total'],flush=True)
            return response['data']
        assert find('chat',text='pin000000',word=True)['items'][0]['id']==0
        assert find('chat',text='pin000000',word=True)['items'][0]['id']==0
        assert not find('chat',text='PIN000000',case=True)['items']
        assert find('jobs',text='199999')['items'][0]['job_id']==200000
        if __import__('importlib.util').util.find_spec('re2'):
            body = dict(text=r'pin2999\d{2}$',regex=True,sort=[dict(field='timestamp',dir='asc')])
            first = find('chat',**body)
            second = find('chat',cursor=first['next_cursor'],**body)
            assert len({x['key'] for x in first['items']+second['items']})==100
            assert second['next_cursor'] is None
