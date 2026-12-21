"""Local collection search. Adapters emit authorized rows, never raw records to clients."""
import asyncio
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
import hashlib
import heapq
import json
import math
import re
import sqlite3
import threading

from fastapi import Request
from fastapi.responses import JSONResponse

try:
    import re2
except ImportError:
    re2 = None


class Invalid(ValueError):
    pass


@dataclass(frozen=True)
class Collection:
    source: object
    filters: dict
    sorts: tuple
    facets: tuple
    default: str
    candidates: object = None


_sources = {}


def register(name, source, *, filters, sorts, facets=(), default='timestamp', candidates=None):
    if default not in sorts or not set(facets).issubset(filters):
        raise ValueError("Invalid collection fields")
    _sources[name] = Collection(source, filters, tuple(sorts), tuple(facets), default, candidates)


def matcher(query):
    term = query.get('text', '')
    if not isinstance(term, str) or len(term) > 512:
        raise Invalid('Search text must be at most 512 characters.')
    for flag in ('case', 'word', 'regex'):
        if type(query.get(flag, False)) is not bool:
            raise Invalid('Invalid search option.')
    if not term:
        return lambda text: (0, 0)
    if query.get('regex'):
        if re2 is None:
            raise Invalid('Regex unavailable. Install google-re2 or turn off .* to search literally.')
        opts = re2.Options()
        opts.case_sensitive = query.get('case', False)
        opts.log_errors = False
        opts.max_mem = 8 << 20
        pattern = term
        if query.get('word'):
            pattern = r'(?:^|[^\pL\pN_])(' + term + r')(?:$|[^\pL\pN_])'
        try:
            if query.get("word"):
                # Validate first: an unfinished class could consume the closing boundary.
                re2.compile(term, options=opts)
            regex = re2.compile(pattern, options=opts)
        except re2.error as err:
            reason = err.args[0]
            raise Invalid('Invalid regex: ' + (reason.decode(errors='replace') if isinstance(reason, bytes) else str(reason)))
    else:
        pattern = re.escape(term)
        if query.get('word'):
            pattern = r'(?<!\w)(' + pattern + r')(?!\w)'
        regex = re.compile(pattern, 0 if query.get('case') else re.IGNORECASE)
    group = 1 if query.get('word') else 0

    def locate(text):
        found = regex.search(text)
        return found.span(group) if found else None
    return locate


def _number(value):
    return type(value) in (int, float) and abs(value) < 1e100 and math.isfinite(value)


def _filters(schema, filters):
    if not isinstance(filters, dict):
        raise Invalid('Expected filters by field.')
    for field, values in filters.items():
        if field not in schema:
            raise Invalid('Unknown filter.')
        kind = schema[field]
        if isinstance(values, dict) and kind in ('date', 'number'):
            if set(values) - {'from', 'to'} or not all(map(_number, values.values())):
                raise Invalid('Invalid range.')
            start, end = values.get('from', -math.inf), values.get('to', math.inf)
            if start >= end:
                raise Invalid('Check the range.')
            yield field, lambda v, lo=start, hi=end: _number(v) and lo <= v < hi
        elif isinstance(values, list) and len(values) <= 500:
            if not values:
                continue
            if kind == 'keyword':
                if not all(isinstance(v, str) and len(v) <= 1024 for v in values):
                    raise Invalid('Expected text filter values.')
                choices = {v.casefold() for v in values}
                yield field, lambda v, c=choices: isinstance(v, str) and v.casefold() in c
            else:
                if not all(type(v) is bool if kind == 'bool' else _number(v) for v in values):
                    raise Invalid('Invalid filter values.')
                yield field, set(values).__contains__
        else:
            raise Invalid('Invalid filter.')


class _Reverse:
    __slots__ = ('value',)

    def __init__(self, value):
        self.value = value

    def __lt__(self, other):
        return self.value > other.value

    def __eq__(self, other):
        return self.value == other.value


def _hit(row, span):
    start, end = span
    text = row['text']
    left = max(0, start - 70)
    prefix = '…' if left else ''
    excerpt = prefix + text[left:left + 320]
    first = len((prefix + text[left:start]).encode('utf-16-le')) // 2
    last = first + len(text[start:min(end, left + 320)].encode('utf-16-le')) // 2
    if left + 320 < len(text):
        excerpt += '…'
    return dict(row['item'], key=row['key'], excerpt=excerpt, highlights=[[first, last]] if last > first else [])


def execute(name, query, spec=None, cancelled=None, timeline=None):
    spec = spec or _sources[name]
    if not isinstance(query, dict) or set(query) - {'text','case','word','regex','filters','sort','cursor','limit','context'}:
        raise Invalid('Invalid search fields.')
    limit = query.get('limit', 50)
    context = query.get('context', {})
    if type(limit) is not int or not 1 <= limit <= 200 or not isinstance(context, dict):
        raise Invalid('Invalid context or page size (1–200).')
    locate = matcher(query)
    checks = list(_filters(spec.filters, query.get('filters', {})))
    order = query.get('sort') or [{'field': spec.default, 'dir': 'desc'}]
    if not isinstance(order, list) or len(order) > 5:
        raise Invalid('Invalid sort.')
    fields = []
    for clause in order:
        if (not isinstance(clause, dict) or clause.get('field') not in spec.sorts
                or clause.get('dir') not in ('asc', 'desc')):
            raise Invalid('Invalid sort field or direction.')
        fields.append((clause['field'], clause['dir'] == 'desc'))
    fields.append(('key', False))

    def ordered(values):
        return tuple((v is None, _Reverse(v) if desc else v) for (_, desc), v in zip(fields, values))

    signature = hashlib.sha256(json.dumps([name, {k:v for k,v in query.items() if k != 'cursor'}],
                                           sort_keys=True).encode()).hexdigest()[:24]
    after = None
    if query.get('cursor'):
        try:
            token = query['cursor']
            if not isinstance(token, str) or len(token) > 16384:
                raise ValueError
            sig, values = json.loads(token)
            if (sig != signature or not isinstance(values, list) or len(values) != len(fields)
                    or not isinstance(values[-1], str)
                    or any(v is not None and not isinstance(v, str) and not _number(v) for v in values)):
                raise ValueError
            after = ordered(values)
        except (ValueError, TypeError, RecursionError):
            raise Invalid('Search changed. Start from the first page.')
    if timeline and all(field == 'channel' for field, _ in checks) and fields == [('timestamp', True), ('key', False)]:
        page = timeline.page(name, query, spec, cancelled, locate, signature, limit,
                             values if after is not None else None, checks[0][1] if checks else None)
        if page is not None:
            return page
    counts = {f: Counter() for f in spec.facets}
    total = 0

    def candidates():
        nonlocal total
        rows = spec.candidates(context, query) if spec.candidates else spec.source(context)
        for i, row in enumerate(rows):
            if i % 256 == 0 and cancelled and cancelled.is_set():
                raise Invalid('Search cancelled.')
            for field, test in checks:
                v = row.get(field)
                if not (any(map(test, v)) if isinstance(v, (list, tuple, set)) else test(v)):
                    break
            else:
                span = locate(row['text'])
                if span is None:
                    continue
                total += 1
                for f, counter in counts.items():
                    v = row.get(f)
                    if isinstance(v, (list, tuple, set)):
                        counter.update(set(v))
                    elif v is not None and v != '':
                        counter[v] += 1
                values = [row.get(f) for f, _ in fields]
                values = [v.casefold() if isinstance(v, str) and i < len(fields)-1 else v for i,v in enumerate(values)]
                key = ordered(values)
                try:
                    if after is not None and not after < key:
                        continue
                except TypeError:
                    raise Invalid('Invalid search position.')
                yield key, values, row, span

    hits = heapq.nsmallest(limit + 1, candidates(), key=lambda entry: entry[0])
    return dict(items=[_hit(row, span) for _, _, row, span in hits[:limit]],
                next_cursor=json.dumps([signature, hits[limit-1][1]]) if len(hits) > limit else None,
                total=dict(value=total, exact=True),
                facets={f: [dict(value=k, count=n) for k,n in c.most_common(50)] for f,c in counts.items()},
                facet_more={f: len(c) > 50 for f,c in counts.items()})


def _content(m):
    text = m.get('text') or ''
    attachments = m.get('attachments') or ()
    if attachments:
        text += ' · ' + ', '.join(str(a.get('name', '')) for a in attachments if isinstance(a, dict))
    return text


def _messages(row, jobs):
    if not jobs:
        from .store import _HIDDEN_TYPES
        if row.get('type') not in _HIDDEN_TYPES and not row.get('deleted'):
            yield row
        return
    yield dict(id=None, sender=row.get('created_by', ''), timestamp=row['created_at'],
               text=row['title'] + ('\n' + row['body'] if row.get('body') else ''))
    for m in row.get('messages', ()):
        if not m.get('deleted'):
            yield m


def _fold(text):
    # Include Python's extra Unicode IGNORECASE equivalents in the candidate set.
    return text.replace('ı', 'i').replace('İ', 'i').casefold().replace('\0', ' ')


class Index:
    """In-memory candidate index only. The original store always supplies displayed text."""
    def __init__(self, jobs):
        self.jobs = jobs
        self.db = None
        self.store = None
        self.epoch = -1
        self.length = 0
        self.disabled = False

    def close(self):
        if self.db is not None:
            self.db.close()
        self.db = self.store = None
        self.length = 0

    def build(self, store, epoch, rows):
        if self.store is not store or epoch != self.epoch or len(rows) < self.length:
            self.close()
            self.db = sqlite3.connect(':memory:', check_same_thread=False)
            self.db.execute("""CREATE VIRTUAL TABLE entries USING fts5(body, content='',
                               tokenize='trigram case_sensitive 1')""")
            self.store, self.epoch = store, epoch
        if self.length != len(rows):
            with self.db:
                self.db.executemany('INSERT INTO entries(rowid,body) VALUES (?,?)',
                    ((i+1, '\n'.join(_fold(_content(m)) for m in _messages(rows[i], self.jobs)))
                     for i in range(self.length, len(rows))))
            self.length = len(rows)

    def candidates(self, store, query):
        with store._lock:
            epoch = store.search_epoch
            rows = tuple(store._jobs if self.jobs else store._messages)
        term = query.get('text', '')
        if (not self.disabled and not query.get('regex') and len(rows) >= 1000
                and len(term) >= 3 and term.isascii() and '\0' not in term):
            try:
                self.build(store, epoch, rows)
                literal = '"' + _fold(term).replace('"', '""') + '"'
                matches = self.db.execute('SELECT rowid FROM entries WHERE entries MATCH ?', (literal,))
                return (rows[i-1] for i, in matches)
            except sqlite3.OperationalError:
                self.close()
                self.disabled = True
        return iter(rows)


_CODE = re.compile(r'```|~~~|`[^`\n]+`')


def records(rows, jobs, single=None):
    for record in rows:
        channel = record.get('channel', 'general')
        jid = record['id'] if jobs else None
        title = record['title'] if jobs else ''
        for m in ((single,) if single is not None else _messages(record, jobs)):
            text = _content(m)
            sender = m['sender']
            timestamp = m.get('timestamp', 0)
            refs = (m.get('metadata') or {}).get('refs') or ()
            labels = [r['label'] for r in refs if isinstance(r, dict) and isinstance(r.get('label'), str)]
            mid = m['id']
            key = f'job:{jid}:{mid}' if jobs else f'chat:{mid}'
            yield dict(key=key, text=text, sender=sender, name=title or sender, channel=channel,
                       timestamp=timestamp, status=record.get('status') if jobs else None,
                       tag=labels, file=bool(m.get('attachments')), code=bool(_CODE.search(text)),
                       size=len(text.encode()),
                       item=dict(id=mid, job_id=jid, title=title, channel=channel, sender=sender,
                                 timestamp=timestamp))


class Timeline:
    """One local query at a time. Cache order and facets, never duplicate message bodies."""
    MAX_ENTRIES = 600_000  # Larger sets fall back to streaming without truncation.

    def __init__(self, stores, indexes):
        self.stores = stores
        self.indexes = indexes
        self.version = None
        self.entries = []

    def page(self, name, query, spec, cancelled, locate, signature, limit, after, channel_test):
        if after and not _number(after[0]):
            raise Invalid('Invalid search position.')
        sources = []
        for jobs, source in enumerate(self.stores):
            if name == ('chat' if jobs else 'jobs'):
                continue
            store = source()
            with store._lock:
                sources.append((jobs, store, store.search_epoch,
                                len(store._jobs if jobs else store._messages)))
        version = (signature, sources)
        if self.version != version:
            self.version = None
            self.entries = []
            if sum(n for _, _, _, n in sources) > self.MAX_ENTRIES:
                return None
            entries = []
            counts = {f: Counter() for f in spec.facets}
            channels, senders, tags, statuses, files, codes = (
                counts[k] for k in ('channel', 'sender', 'tag', 'status', 'file', 'code'))
            term = query.get('text')
            for jobs, store, _, _ in sources:
                for i, record in enumerate(self.indexes[jobs].candidates(store, query)):
                    if i % 256 == 0 and cancelled and cancelled.is_set():
                        raise Invalid('Search cancelled.')
                    if channel_test and not channel_test(record.get('channel', 'general')):
                        continue
                    for m in _messages(record, jobs):
                        if len(entries) >= self.MAX_ENTRIES:
                            return None
                        text = _content(m)
                        if term and locate(text) is None:
                            continue
                        channel = record.get('channel', 'general')
                        if channel:
                            channels[channel] += 1
                        if m['sender']:
                            senders[m['sender']] += 1
                        if jobs and record.get('status'):
                            statuses[record['status']] += 1
                        refs = (m.get('metadata') or {}).get('refs')
                        if refs:
                            tags.update({r['label'] for r in refs if isinstance(r, dict)
                                         and isinstance(r.get('label'), str)})
                        files[bool(m.get('attachments'))] += 1
                        codes[bool(_CODE.search(text))] += 1
                        key = f"job:{record['id']}:{m['id']}" if jobs else f"chat:{m['id']}"
                        stamp = m.get('timestamp', 0)
                        if not _number(stamp):
                            return None
                        # Synthetic job titles can include long bodies. Recreate only visible ones.
                        entries.append((-stamp, key, record, None if jobs and m['id'] is None else m))
            entries.sort(key=lambda entry: entry[:2])
            self.facets = {f: [dict(value=k, count=n) for k,n in c.most_common(50)]
                           for f,c in counts.items()}
            self.more = {f: len(c) > 50 for f,c in counts.items()}
            self.entries = entries
            self.version = version
        entries = self.entries
        start = bisect_right(entries, (-after[0], after[1]), key=lambda e: e[:2]) if after else 0
        items = []
        for stamp, key, record, m in entries[start:start + limit]:
            row = next(records((record,), key.startswith('job:'), m))
            span = locate(row['text'])
            if span is None:
                return None  # An edit raced this request.
            items.append(_hit(row, span))
        cursor = json.dumps([signature, [-stamp, key]]) if start + limit < len(entries) else None
        return dict(items=items, next_cursor=cursor, total=dict(value=len(entries), exact=True),
                    facets=self.facets, facet_more=self.more)


def install(app, local, store_fn, jobs_fn):
    indexes = (Index(False), Index(True))
    timeline = Timeline((store_fn, jobs_fn), indexes)
    slot = threading.Lock()
    headers = {'Cache-Control': 'no-store'}
    filters = dict(channel='keyword', sender='keyword', tag='keyword', status='keyword',
                   timestamp='date', size='number', file='bool', code='bool')

    def collection(scope):
        def rows(context, query):
            if scope != 'jobs':
                yield from records(indexes[0].candidates(store_fn(), query), False)
            if scope != 'chat':
                yield from records(indexes[1].candidates(jobs_fn(), query), True)
        return Collection(None, filters, ('timestamp', 'name', 'size'),
                          ('sender', 'channel', 'tag', 'status', 'file', 'code'), 'timestamp', rows)

    builtins = {scope: collection(scope) for scope in ('chat', 'jobs', 'all')}

    def error(message, status):
        return JSONResponse({'error': message}, status_code=status, headers=headers)

    def run(name, body, spec, cancelled):
        while not slot.acquire(timeout=.05):
            if cancelled.is_set():
                return error('Search cancelled.', 499)
        try:
            if cancelled.is_set():
                return error('Search cancelled.', 499)
            return JSONResponse(execute(name, body, spec, cancelled, timeline if name in builtins else None), headers=headers)
        except Invalid as exc:
            return error(str(exc), 400)
        finally:
            slot.release()

    @app.post('/api/find/{collection}')
    async def find(collection: str, request: Request):
        if not local(request):
            return error('Local desktop required', 403)
        spec = builtins.get(collection) or _sources.get(collection)
        if not spec:
            return error('Unknown collection.', 404)
        try:
            body = await request.json()
            if len(json.dumps(body, allow_nan=False)) > 65536:
                return error('Search request too large.', 413)
        except (ValueError, RecursionError):
            return error('Invalid search request.', 400)
        if body == {'probe': True}:
            return JSONResponse(dict(available=True, regex=re2 is not None), headers=headers)
        cancelled = threading.Event()
        task = asyncio.create_task(asyncio.to_thread(run, collection, body, spec, cancelled))
        try:
            while not task.done():
                done, _ = await asyncio.wait([task], timeout=.075)
                if not done and await request.is_disconnected():
                    cancelled.set()
                    break
            return await task
        finally:
            cancelled.set()
