"""Search collections for the Rules, Sessions and All workspaces lists (POST /api/find/rules|sessions|workspaces).

Each source yields only what the matching list shows this person. /api/find answers the local desktop only, so the
requester is this computer's owner: their private channels are theirs. Channels hosted by someone else are not kept
here and are not searched (their lists keep their own search). `context.channel` narrows a list to one channel.
"""

from wingsdesk.server import find, state

FILTERS = dict(channel='keyword', status='keyword', author='keyword', timestamp='date', updated='date')
ALL = '*'  # the channel value of a rule without a channel list: it holds in all channels


def _channel(context):
    value = context.get('channel')
    return value if isinstance(value, str) and value else None


def _private(channel):
    from wingsdesk.server.store import reserved_channel
    return not reserved_channel(channel) and not (state.sharing and channel in state.sharing.rooms)


def rules(context):
    store = state.rules
    if store is None:
        return
    from wingsdesk.server.rules import applies
    wanted = _channel(context)
    for r in store.list_all():
        if wanted and not applies(r, wanted):
            continue
        channels = [ALL] if r.get('channels') is None else [c for c in r['channels'] if isinstance(c, str)]
        text = str(r.get('text') or '')
        created = r.get('created_at') or 0
        yield dict(key=f"rule:{r['id']}", text=text, name=text, channel=channels, status=r.get('status') or 'draft',
                   author=r.get('author') or '', timestamp=created, updated=r.get('updated_at') or created,
                   item=dict(id=r['id'], title=text[:120], text=text, channels=channels, status=r.get('status'),
                             author=r.get('author') or '', timestamp=created))


def sessions(context):
    """As the Sessions list shows them: those running, and the results not removed. A result is also listed in the
    channel it was started from."""
    store = state.session_store
    if store is None:
        return
    from wingsdesk.server.session_store import RUNNING
    wanted = _channel(context)
    for s in store.list_all():
        channel = s.get('channel') or 'general'
        result = s.get('state') == 'complete' and s.get('output_message_id') is not None and not s.get('removed')
        if not (result or s.get('state') in RUNNING) or not _private(channel):
            continue
        origin = (s.get('setup') or {}).get('origin') if result else None  # a running one is listed in its channel only
        channels = [c for c in dict.fromkeys([None if s.get('channel_deleted') else channel, origin]) if isinstance(c, str) and c]
        if wanted and wanted not in channels:
            continue
        name = str(s.get('template_name') or s.get('template_id') or 'Session')
        goal = str(s.get('goal') or '')
        title = str(s.get('result_name') or goal or name) if result else name
        started = s.get('started_at') or 0
        yield dict(key=f"session:{s['id']}", text='\n'.join(dict.fromkeys(filter(None, [title, name, goal]))), name=title,
                   channel=channels or [channel], status=s.get('state') or '', author=s.get('started_by') or '',
                   timestamp=started, updated=s.get('updated_at') or started,
                   item=dict(id=s['id'], title=title, name=name, goal=goal, channel=channel, status=s.get('state'),
                             result=result, author=s.get('started_by') or '', timestamp=started))


def workspaces(context):
    """Each own workspace once, with every channel it is shared in: deduplicated here, before find cuts pages."""
    from wingsdesk.server import workspaces as spaces
    if state.config is None or state.room_settings is None:
        return
    wanted = _channel(context)
    used = spaces.used(state.config)
    rows, groups = [], {}
    for channel in state.room_settings.get('channels', []):
        if channel not in used or not _private(channel):
            continue
        for w in spaces.local(state.config, channel):  # without those untagged from this channel
            own = w.get('own_id')
            if own in groups:
                groups[own]['channel'].append(channel)
                groups[own]['ids'][channel] = w['id']
                continue
            folder = w.get('folder') or ''  # the folder's name, as the card shows it; the full path stays on this computer
            row = dict(key=f"workspace:own:{own}" if own else f"workspace:{channel}:{w['id']}", text=f"{w['name']}\n{folder}".strip(),
                       name=w['name'], channel=[channel] if own else channel, status='linked' if w.get('linked') else 'not linked', author='',
                       timestamp=0, updated=0,
                       item=dict(id=w['id'], title=w['name'], name=w['name'], channel=channel, folder=folder or None,
                                 linked=bool(w.get('linked'))))
            if own:
                groups[own] = row
                row['ids'] = {channel: w['id']}
                row['item'].update(own_id=own, channels=row['channel'])
            rows.append(row)
    for row in rows:
        ids = row.pop('ids', None)
        if wanted and wanted not in (row['channel'] if ids else [row['channel']]):
            continue
        if ids and wanted:  # looked for in one channel: the result opens that channel's row
            row['item'].update(channel=wanted, id=ids[wanted])
        yield row


def install():
    find.register('rules', rules, filters=FILTERS, sorts=('timestamp', 'updated', 'name'), facets=('channel', 'status', 'author'))
    find.register('sessions', sessions, filters=FILTERS, sorts=('timestamp', 'updated', 'name'), facets=('channel', 'status', 'author'))
    find.register('workspaces', workspaces, filters=FILTERS, sorts=('name', 'timestamp'), facets=('channel', 'status'), default='name')
