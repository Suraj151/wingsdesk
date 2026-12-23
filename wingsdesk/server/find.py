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
import unicodedata
import warnings
from concurrent.futures import ThreadPoolExecutor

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


# VS Code searches with ripgrep, whose regex (Rust) reads \d \s \w \b as Unicode; re2 reads them as ASCII only. The
# classes become their Unicode sets before re2 sees them (as in Rust's regex: \w = letters, marks, digits, connectors).
_UNI = {'d': r'\p{Nd}', 'w': r'\pL\pM\p{Nd}\p{Nl}\p{Pc}\x{200C}\x{200D}',
        's': r'\t\n\v\f\r \x{85}\x{A0}\x{1680}\x{2000}-\x{200A}\x{2028}\x{2029}\x{202F}\x{205F}\x{3000}'}


class _Edges(list):
    repeated = nested = False


def translate(pattern):
    r"""(pattern for re2, word edges, crosses lines) as ripgrep reads the typed pattern:
    - \d \w \s (and \D \W \S outside [...]) become Unicode classes;
    - \b and \B become empty named groups (`_wdb<n>`), whose places the matcher checks with Unicode word letters,
      as re2 has no Unicode \b; the word edges list says (name, True for \B);
    - crosses lines: the pattern has \n, \r or \W, so it is matched against the whole file (VS Code's multiline search)."""
    out, edges, crosses, i, n, depth = [], _Edges(), False, 0, len(pattern), 0
    opened, repeated, counts = [], False, 0
    while i < n:
        c = pattern[i]
        if c == '\\' and i + 1 < n:
            e = pattern[i + 1]
            if e == 'Q':  # literal up to \E
                end = pattern.find('\\E', i + 2)
                end = n if end < 0 else end + 2
                out.append(pattern[i:end])
                crosses |= '\n' in pattern[i:end] or '\r' in pattern[i:end]
                i = end
                continue
            crosses |= e in 'nrW'  # as VS Code's isMultilineRegexSource: \n, \r or \W can take a line break
            if e.lower() in _UNI and (depth == 0 or e.islower()):
                body = _UNI[e.lower()]
                out.append(body if depth else '[' + ('' if e.islower() else '^') + body + ']')
            elif e in 'bB' and depth == 0:
                name = '_wdb%d' % len(edges)
                edges.append((name, e == 'B'))
                out.append('(?P<%s>)' % name)
            else:
                out.append(c + e)
            i += 2
            continue
        crosses |= c in '\n\r'
        if c == '[':
            if depth and pattern.startswith('[:', i):  # [:alpha:] inside a class
                end = pattern.find(':]', i + 2)
                if end >= 0:
                    out.append(pattern[i:end + 2])
                    i = end + 2
                    continue
            if depth == 0:
                depth = 1
                out.append(c)
                i += 1
                if i < n and pattern[i] == '^':
                    out.append('^')
                    i += 1
                if i < n and pattern[i] == ']':  # a ] first is a plain ]
                    out.append(']')
                    i += 1
                continue
        elif c == ']' and depth:
            depth = 0
        elif c == '(' and not depth:
            opened.append((len(edges), counts))
        elif c == ')' and not depth and opened:
            marks, before = opened.pop()
            again = i + 1 < n and pattern[i + 1] in '*+?{'
            # a \b inside a repeated group: re2 tells only where its last round passed it, so every round needs Python
            repeated |= len(edges) > marks and again
            # a repeat inside a repeat can make a backtracking search take for ever: such a pattern never goes to Python
            edges.nested |= again and counts > before
        elif c in '*+?{' and not depth and not (c == '?' and i and pattern[i - 1] == '('):
            counts += 1
        out.append(c)
        i += 1
    edges.repeated = repeated
    return ''.join(out), edges, crosses


def unicode_classes(pattern):
    return translate(pattern)[0]


def _wordy(ch):  # a word letter as in Rust's \w (the _UNI set): letters, marks, digits, letter numbers, connectors, joiners
    cat = unicodedata.category(ch)
    return cat[0] in 'LM' or cat in ('Nd', 'Nl', 'Pc') or ch in '\u200c\u200d'


_ASCII_WORDY = bytes(1 if chr(b).isalnum() or b == 95 else 0 for b in range(128))


def _edge(data, at):
    """Whether UTF-8 byte offset `at` of data is a word edge (letters as in Rust's \\w)."""
    def wordy(i, j):
        b = data[i]
        return _ASCII_WORDY[b] == 1 if b < 0x80 else _wordy(data[i:j].decode(errors='ignore')[:1] or ' ')
    back = at - 1
    while back > 0 and data[back] & 0xC0 == 0x80:
        back -= 1
    before = at > 0 and wordy(back, at)
    after = at < len(data) and wordy(at, at + 4)
    return before != after


def _chars(data, spans):
    """UTF-8 byte spans of data as str offsets, in one pass."""
    out, last, chars = [], 0, 0
    for start, end in spans:
        chars += len(data[last:start].decode('utf-8', 'surrogatepass'))
        width = len(data[start:end].decode('utf-8', 'surrogatepass'))
        out.append((chars, chars + width))
        chars, last = chars + width, end
    return out


# When a match fails its \b check, re2 cannot try the other ways the pattern could match at that place (an alternative
# such as `col(?:o\b|ou)`). From there on the text goes to Python's re, which backtracks like Rust's leftmost-first
# search and checks \b where it stands. The same pattern is written in Python's syntax, with Rust's Unicode classes
# spelled out; a pattern that cannot be written so exactly (a script such as \p{Greek}, a flag in the middle) keeps re2.
_PY_SETS = {}


def _py_set(name):
    """The code points of a Unicode set as a Python class body, built once on first use."""
    if name not in _PY_SETS:
        if name == 'w':
            test = lambda ch: _wordy(ch)
        elif name == 'd':
            test = lambda ch: unicodedata.category(ch) == 'Nd'
        elif name == 's':
            spaces = set('\t\n\v\f\r \x85\xa0\u1680\u2028\u2029\u202f\u205f\u3000') | {chr(c) for c in range(0x2000, 0x200b)}
            test = spaces.__contains__
        elif name == 'edge':  # the letters of the whole-word option: \pL \pN _
            test = lambda ch: ch == '_' or unicodedata.category(ch)[0] in 'LN'
        else:  # a general category: L, Lu, N, ...
            test = lambda ch, n=name: unicodedata.category(ch).startswith(n)
        parts, start = [], None
        for code in range(0x110000 + 1):
            inside = code < 0x110000 and test(chr(code))
            if inside and start is None:
                start = code
            elif not inside and start is not None:
                parts.append('\\U%08x' % start if start == code - 1 else '\\U%08x-\\U%08x' % (start, code - 1))
                start = None
        _PY_SETS[name] = ''.join(parts)
    return _PY_SETS[name]


_CATEGORIES = {'L', 'Lu', 'Ll', 'Lt', 'Lm', 'Lo', 'M', 'Mn', 'Mc', 'Me', 'N', 'Nd', 'Nl', 'No', 'P', 'Pc', 'Pd', 'Ps', 'Pe',
               'Pi', 'Pf', 'Po', 'S', 'Sm', 'Sc', 'Sk', 'So', 'Z', 'Zs', 'Zl', 'Zp', 'C', 'Cc', 'Cf', 'Co', 'Cn'}
_POSIX = {'alnum': '0-9A-Za-z', 'alpha': 'A-Za-z', 'ascii': '\\x00-\\x7f', 'blank': '\\t ', 'cntrl': '\\x00-\\x1f\\x7f',
          'digit': '0-9', 'graph': '!-~', 'lower': 'a-z', 'print': ' -~', 'punct': '!-/:-@\\[-`{-~', 'space': '\\t\\n\\v\\f\\r ',
          'upper': 'A-Z', 'word': '0-9A-Za-z_', 'xdigit': '0-9A-Fa-f'}


def python_pattern(pattern):
    """The re2 pattern in Python's re syntax with the same meaning, or None where that cannot be exact."""
    out, i, n, depth = [], 0, len(pattern), 0
    word = lambda: '[' + _py_set('w') + ']'
    while i < n:
        c = pattern[i]
        if c == '\\' and i + 1 < n:
            e = pattern[i + 1]
            i += 2
            if e == 'Q':
                end = pattern.find('\\E', i)
                end = n if end < 0 else end
                out.append(re.escape(pattern[i:end]))
                i = end + 2
                continue
            if e in 'dwsDWS':
                body = _py_set(e.lower())
                if depth:
                    if e.isupper():
                        return None  # a negated set inside [...] has no exact spelling here
                    out.append(body)
                else:
                    out.append('[' + ('' if e.islower() else '^') + body + ']')
            elif e in 'bB' and not depth:
                w = word()
                out.append('(?:(?<=%s)(?!%s)|(?<!%s)(?=%s))' % (w, w, w, w) if e == 'b' else '(?:(?<=%s)(?=%s)|(?<!%s)(?!%s))' % (w, w, w, w))
            elif e in 'pP':
                if i < n and pattern[i] == '{':
                    end = pattern.find('}', i)
                    name, i = pattern[i + 1:end], end + 1
                else:
                    name, i = pattern[i:i + 1], i + 1
                negate = (e == 'P') != name.startswith('^')
                name = name.lstrip('^')
                if name not in _CATEGORIES or (negate and depth):
                    return None
                body = _py_set(name)
                out.append(body if depth else '[' + ('^' if negate else '') + body + ']')
            elif e == 'x' and i < n and pattern[i] == '{':
                end = pattern.find('}', i)
                out.append('\\U%08x' % int(pattern[i + 1:end], 16))
                i = end + 1
            elif e == 'z':
                out.append('\\Z')
            elif e in 'Aafnrtvx.\\+*?()|[]{}^$#&-~ /':
                out.append('\\' + e)
            else:
                return None  # \C, \pN, back-references and the rest
            continue
        if depth:
            if pattern.startswith('[:', i):
                end = pattern.find(':]', i)
                name = pattern[i + 2:end].lstrip('^')
                if name not in _POSIX or pattern[i + 2] == '^':
                    return None
                out.append(_POSIX[name])
                i = end + 2
                continue
            if c == '[' or pattern.startswith(('&&', '--', '~~'), i):
                return None  # nested classes and set operations
            if c == ']':
                depth = 0
            out.append(c)
            i += 1
            continue
        if c == '[':
            depth = 1
            out.append(c)
            i += 1
            if i < n and pattern[i] == '^':
                out.append('^')
                i += 1
            if i < n and pattern[i] == ']':
                out.append('\\]')
                i += 1
            continue
        if c == '(' and pattern.startswith('(?', i):
            if pattern.startswith('(?P<', i) or pattern.startswith('(?:', i):
                pass
            elif pattern.startswith('(?<', i):
                out.append('(?P<')
                i += 3
                continue
            else:
                flags = re.match(r'\(\?([a-zA-Z-]*)([:)])', pattern[i:])
                if not flags or set(flags.group(1)) - set('ims-') or (flags.group(2) == ')' and out):
                    return None  # U, x, R or a flag that changes the rest of a group: Python reads them otherwise
        if c == '{' and pattern.startswith('{,', i):
            return None  # Python reads {,n} as a count, re2 as letters
        out.append(c)
        i += 1
    return ''.join(out)


def matcher(query):
    """locate(text) -> the first match (start, end), or None; locate.every(text) -> every match, in order, as VS Code
    lists them (empty matches left out); locate.crosses: the regex has \\n, so it goes over a whole file, not a line."""
    term = query.get('text', '')
    if not isinstance(term, str) or len(term) > 512:
        raise Invalid('Search text must be at most 512 characters.')
    for flag in ('case', 'word', 'regex'):
        if type(query.get(flag, False)) is not bool:
            raise Invalid('Invalid search option.')
    if not term:
        none = lambda text: (0, 0)
        none.every, none.crosses = (lambda text: []), False
        return none
    edges, crosses, repeated, nested, names, opts = [], False, False, False, [], None
    if query.get('regex'):
        if re2 is None:
            raise Invalid('Regex unavailable. Install google-re2 or turn off .* to search literally.')
        opts = re2.Options()
        opts.case_sensitive = query.get('case', False)
        opts.log_errors = False
        opts.max_mem = 8 << 20
        pattern, edges, crosses = translate(term)
        if crosses:
            pattern = '(?m)' + pattern  # ^ and $ at every line, as ripgrep's multiline mode
        if query.get('word'):
            pattern = r'(?:^|[^\pL\pN_])(' + pattern + r')(?:$|[^\pL\pN_])'
        try:
            # Validate first: an unfinished class could consume the closing boundary; the error names the typed text.
            re2.compile(term, options=opts)
            regex = re2.compile(pattern, options=opts)
        except re2.error as err:
            reason = err.args[0]
            raise Invalid('Invalid regex: ' + (reason.decode(errors='replace') if isinstance(reason, bytes) else str(reason)))
        repeated, nested = edges.repeated, edges.nested
        names = [name for name, _ in edges]
        edges = [(regex.groupindex[name], inside) for name, inside in edges]
        regex = re2.compile(pattern.encode(), options=opts)  # the same pattern on UTF-8 bytes: a long file is encoded once
    else:
        pattern = re.escape(term)
        if query.get('word'):
            pattern = r'(?<!\w)(' + pattern + r')(?!\w)'
        regex = re.compile(pattern, 0 if query.get('case') else re.IGNORECASE)
    group = 1 if query.get('word') else 0
    utf8 = bool(query.get('regex'))
    data_of = [None]  # the text being searched, as failing() reads it
    exact = []  # the Python form of a pattern with \b or \B, made the first time re2's answer fails its check

    def failing(found):
        """The \\b and \\B this match passed where the text has no word edge (or has one)."""
        return frozenset(name for (g, inside), name in zip(edges, names) if found.start(g) >= 0 and _edge(data_of[0], found.start(g)) == inside)

    def end_ok(found, data):
        for g, inside in edges:
            at = found.start(g)
            if at >= 0 and _edge(data, at) == inside:
                return False
        return True

    variants = {}

    def variant(off):  # the pattern with the ways through these \b closed (an empty class never matches)
        if off not in variants:
            form = pattern
            for name in off:
                form = form.replace('(?P<%s>)' % name, '(?P<%s>[^\\x00-\\x{10FFFF}])' % name)
            variants[off] = re2.compile(form.encode(), options=opts)
        return variants[off]

    def python():
        if not exact:
            form = None if nested else python_pattern(term)
            if form is not None:
                if query.get('word'):
                    edge = _py_set('edge')
                    form = '(?<![%s])(%s)(?![%s])' % (edge, form, edge)
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter('ignore')
                        form = re.compile(form, (0 if query.get('case') else re.IGNORECASE) | (re.MULTILINE if crosses else 0))
                except re.error:
                    form = None
            exact.append(form)
        return exact[0]

    def rest(text, at, first):
        """Every match from str offset `at` on, by Python's re (see python_pattern)."""
        form, spans = python(), []
        while at <= len(text):
            found = form.search(text, at)
            if not found:
                break
            start, end = found.span(group)
            if end > start:
                spans.append((start, end))
                if first:
                    break
                at = end
            else:
                at = found.start(0) + 1
        return spans

    def every(text, first=False):
        data = text.encode('utf-8', 'surrogatepass') if utf8 else text
        data_of[:] = [data]
        found = regex.search(data)  # most lines hold no match: one quick look
        if found is None:
            return []
        if not edges and not (utf8 and query.get('word')):  # nothing to check around a match: one pass
            start, end = found.span(group)
            if first and end > start:
                return _chars(data, [(start, end)]) if utf8 else [(start, end)]
            found_all = []
            for found in regex.finditer(data):
                start, end = found.span(group)
                if end > start and not (utf8 and data[start] & 0xC0 == 0x80):
                    found_all.append((start, end))
                    if first:
                        break
            return _chars(data, found_all) if utf8 else found_all
        found_all, at, touch = [], 0, False
        while at <= len(data):
            if at or found_all:  # the first look was done above
                back = at
                if touch:
                    back = at - 1  # whole word: the letter that ended the last match may stand before the next one
                    while back and data[back] & 0xC0 == 0x80:
                        back -= 1
                touch = False
                found = regex.search(data, back)  # from there on, with what comes before still seen by ^, \b and the word edge
                if found and back < at and found.start(group) < at:  # ^ at the very start: the same match again
                    found = regex.search(data, at)
                if not found:
                    break
            if edges and not repeated and end_ok(found, data):
                start, end = found.span(group)
                if end > start:  # the common case: every \b holds where re2 passed it
                    found_all.append((start, end))
                    if first:
                        break
                    at, touch = end, bool(utf8 and query.get('word'))
                    continue
            if edges and (repeated or failing(found)) and python() is not None:
                # a \b failed (or sits in a repeated group): Python's re tries every other way from here, as ripgrep
                done = _chars(data, found_all)
                return done + rest(text, len(data[:found.start(0)].decode('utf-8', 'surrogatepass')), first and not done)[:1 if first else None]
            off = frozenset()
            while edges and failing(found) and len(off) < len(names):
                # no exact Python form: try the pattern again at the same place without the ways through the failed \b
                off |= failing(found)
                again = variant(off).match(data, found.start(0))
                if again is None:
                    break
                found = again
            start, end = found.span(group)
            if end > start and not failing(found):
                found_all.append((start, end))
                if first:
                    break
                at, touch = end, bool(utf8 and query.get('word'))  # whole word: the letter after a match may start the next
            else:
                at = max(found.start(0) + 1, at)
                while utf8 and at < len(data) and data[at] & 0xC0 == 0x80:
                    at += 1  # the next letter, not the middle of one
        return _chars(data, found_all) if utf8 else found_all

    def locate(text):  # the first match that holds a letter: an empty one (`a*` before `b`) is skipped, as in VS Code
        if not utf8:  # typed words are never empty: the first match is the answer
            found = regex.search(text)
            return found.span(group) if found else None
        found = every(text, True)
        return found[0] if found else None
    locate.every, locate.crosses = every, crosses
    locate.query = dict(text=term, case=query.get('case', False), word=query.get('word', False), regex=query.get('regex', False))
    return locate  # .query: for search_rg, which reads the files of a large folder in a child process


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


def _hit(row, span, every=None):
    """One result: an excerpt around the first match, with every match inside it marked (UTF-16 units, as the page counts)."""
    start, end = span
    text = row['text']
    left = max(0, start - 70)
    prefix = '…' if left else ''
    excerpt = prefix + text[left:left + 320]
    units = lambda part: len(part.encode('utf-16-le')) // 2
    marks = []
    for a, b in (every(text) if every else [span]):
        if b <= left or a >= left + 320:
            continue
        first = units(prefix + text[left:max(a, left)])
        last = first + units(text[max(a, left):min(b, left + 320)])
        if last > first:
            marks.append([first, last])
    if left + 320 < len(text):
        excerpt += '…'
    return dict(row['item'], key=row['key'], excerpt=excerpt, highlights=marks)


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
    return dict(items=[_hit(row, span, locate.every) for _, _, row, span in hits[:limit]],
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
            items.append(_hit(row, span, locate.every))
        cursor = json.dumps([signature, [-stamp, key]]) if start + limit < len(entries) else None
        return dict(items=items, next_cursor=cursor, total=dict(value=len(entries), exact=True),
                    facets=self.facets, facet_more=self.more)


def install(app, local, store_fn, jobs_fn):
    indexes = (Index(False), Index(True))
    timeline = Timeline((store_fn, jobs_fn), indexes)
    slot = threading.Lock()
    # Searches run one at a time (the slot) in a thread of their own: never queued behind the app's other
    # asyncio.to_thread work (Git, disk, databases) in the loop's shared default executor.
    pool = ThreadPoolExecutor(1, thread_name_prefix="find")
    app.router.on_shutdown.append(lambda: pool.shutdown(wait=False, cancel_futures=True))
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
        task = asyncio.get_running_loop().run_in_executor(pool, run, collection, body, spec, cancelled)
        try:
            while not task.done():
                done, _ = await asyncio.wait([task], timeout=.075)
                if not done and await request.is_disconnected():
                    cancelled.set()
                    break
            return await task
        finally:
            cancelled.set()
