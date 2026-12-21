"""A delayed response must not discard work started after the request."""
from live_harness import LiveRoom
from panel_tools import Desk

with LiveRoom() as room:
    Desk(room).open()
    result = room.js("""(async () => {
        const result = {};
        let finish;
        const delay = () => new Promise(resolve => finish = resolve);
        localRules.rules = [{id:1, status:'active', text:'First'}];
        ruleRows = [{...localRules.rules[0], all:true, channels:[], teams:[]}];
        drawRuleRows();
        editRule(1);
        localRules.request = delay;
        saveRuleEdit(1);
        cancelRuleEdit(1);
        editRule(1);
        document.querySelector('.rule-edit-field').value = 'Later';
        finish(new Response('{}'));
        await new Promise(resolve => setTimeout(resolve, 50));
        result.rule = document.querySelector('.rule-edit-field')?.value === 'Later';
        board.openId = 1;
        board.request = delay;
        document.getElementById('jobs-conv-input-text').value = 'Sending';
        const sending = sendJobMessage();
        jobPendingAttachments.push({name:'later.txt',file_id:'later'});
        finish({ok:true});
        await sending;
        result.attachment = jobPendingAttachments.length === 1;
        board.openId = null;
        const old = board;
        old.jobs = [{id:1,status:'archived',title:'First'}];
        const deleting = deleteArchiveIds([1], document.createElement('div'));
        showBoard('other', true);
        board.jobs = [{id:1,status:'open',title:'Other'}];
        finish({ok:true});
        await deleting;
        result.archive = board.jobs.length === 1 && old.jobs.length === 0;
        sessionTemplates = [{id:'one', name:'One', roles:[], is_custom:true}, {id:'two', name:'Two', roles:[]}];
        showSessionLauncher();
        const original = window.fetch;
        window.fetch = (url,opts) => opts?.method === 'DELETE' ? delay() : Promise.resolve(new Response(JSON.stringify(sessionTemplates.slice(1))));
        document.querySelector('[data-id="one"].session-tmpl-card').click();
        const remove = document.querySelector('.session-delete');
        remove.click();
        const deletingTemplate = remove.onclick();
        document.querySelector('[data-id="two"].session-tmpl-card').click();
        document.querySelector('#session-goal-input').value = 'Later';
        finish(new Response('{}'));
        await deletingTemplate;
        window.fetch = original;
        result.cast = document.querySelector('dialog[open] #session-goal-input')?.value === 'Later'
            && document.querySelector('dialog[open] #session-title').textContent.includes('Two');
        return result;
    })()""")
    print(result)
    assert all(result.values()), result
