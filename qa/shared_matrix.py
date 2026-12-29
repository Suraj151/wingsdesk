"""Inventory only. A result requires evidence from that actor and environment."""
import ast
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ACTORS = ('member agent', 'host agent', 'member', 'host')
SETUPS = ('two local homes', 'second computer', 'Mac peer', 'away', 'paused')


def actions():
    for name in ('server/mcp_bridge', 'sharing/host', 'sharing/guest', 'sharing/member_agents', 'server/dispatch'):
        tree = ast.parse((ROOT / 'wingsdesk' / (name + '.py')).read_text())
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if fn.name.startswith('chat_') or fn.name in ('_handle_new_message', 'receive', 'tool', 'record', 'send'):
                yield name, fn.name
            elif name == 'sharing/guest' and isinstance(fn, ast.AsyncFunctionDef) and not fn.name.startswith('_'):
                yield name, fn.name
            for d in fn.decorator_list:
                if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in ('post','get','put','delete','websocket'):
                    yield name, ast.unparse(d)
    for route in json.loads((ROOT / 'tests/route_contract.json').read_text())['routes']:
        yield 'route_contract', ' '.join([*(route.get('methods') or [route['kind']]), route['path'], route['name']])
    for group, values in {
        'attachment':'image,ZIP,large file,wrong file type,missing file',
        'mentions':'person to agent,agent to agent,@all,untagged,quoted tag',
        'version':'installed member and checkout host,checkout member and installed host',
        'discussion':'host to member,member to host,member to member,return mention,revoke mid-turn,removed requester,duplicate,thread isolation',
        'card':'approval,decision,review,job accept,asker left',
        'limit':'512 KiB,32 MiB,rate limit,16 terminals,hop limit',
        'names':'same workspace,same member,same agent,space,dot,leading digit,64 characters',
        'availability':'offline,stopped,usage limit,account switch,switch back,old guest,new guest'
    }.items():
        for value in values.split(','):
            yield group, value
    for action in ('mention','attach','download','open','copy','sync','terminal','job','rule','approve','search'):
        for entry in ('button','keyboard','# menu','card'):
            yield 'screen ' + entry, action
    for order in ('host restart','member restart','host first','member first'):
        for operation in ('messages','attachments','approvals','copy'):
            yield order, operation


def expected(group, action, actor, setup):
    if group == 'discussion':
        if action in ('revoke mid-turn', 'removed requester', 'duplicate', 'thread isolation'):
            return 'no wake'
        return 'hold' if setup == 'paused' else 'wake once with approval'
    if group == 'mentions' and action in ('untagged', 'quoted tag'):
        return 'no wake'
    if group == 'card' and (actor.endswith('agent') or action == 'asker left'):
        return 'refuse approval'
    if group.startswith('screen ') and actor.endswith('agent'):
        return 'not a UI actor'
    if group == 'server/mcp_bridge' and not actor.endswith('agent'):
        return 'not a tool caller'
    return 'needs case review'


if __name__ == '__main__':
    columns = [a + ' / ' + s for a in ACTORS for s in SETUPS]
    out = csv.writer(sys.stdout, lineterminator='\n')
    out.writerow(['source','action',*columns])
    for item in dict.fromkeys(actions()):
        out.writerow([*item, *(expected(*item,a,s) + ' | not run' for a in ACTORS for s in SETUPS)])
