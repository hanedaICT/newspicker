"""STEP129: read-only retention planner. No filesystem, network or deletion API.
Inputs are a single consistent snapshot. This module cannot apply a plan.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
import re
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from xml.parsers import expat

EP = 'docs/episodes/'
URL = 'https://hanedaict.github.io/newspicker/episodes/'
TRANSCRIPT = '{https://podcastindex.org/namespace/1.0}transcript'
JST = timezone(timedelta(hours=9))
NAME = re.compile(r'(\d{4}-\d{2}-\d{2})_(\d{6})\.(mp3|srt)\Z', re.ASCII)

class UnsafePlan(ValueError):
    pass

def require(condition, reason):
    if not condition:
        raise UnsafePlan(reason)

@dataclass(frozen=True)
class Preview:
    keep_from: date
    delete_files: tuple
    protected: tuple
    unchanged_episode_files: tuple
    rss_before: int
    rss_after: int
    rss_preview: bytes


def raw(value):
    require(isinstance(value, (str, bytes)), 'Expected UTF-8 bytes or text')
    result = value.encode('utf-8') if isinstance(value, str) else value
    try:
        result.decode('utf-8-sig')
    except UnicodeError as exc:
        raise UnsafePlan('Not UTF-8') from exc
    return result


def parse_feed(data):
    # Expat byte offsets let us remove only complete item spans, not reserialize.
    spans, stack = [], []
    start = None
    parser = expat.ParserCreate(namespace_separator=' ')
    def reject(*args):
        raise UnsafePlan('DTD/entity declarations or unsupported encoding')
    def declaration(version, encoding, standalone):
        require(encoding is None or encoding.lower() in ('utf-8', 'utf8'),
                'Unsupported XML encoding')
    def on_start(name, attrs):
        nonlocal start
        stack.append(name)
        if name == 'item':
            require(stack == ['rss', 'channel', 'item'], 'Unexpected item nesting')
            start = parser.CurrentByteIndex
    def on_end(name):
        nonlocal start
        if stack == ['rss', 'channel', 'item']:
            end = parser.CurrentByteIndex
            require(start is not None and data[end:end+2] == b'</', 'Unexpected item closing tag')
            end = data.find(b'>', end)
            require(end >= 0, 'Unclosed item')
            spans.append((start, end+1))
            start = None
        stack.pop()
    parser.StartElementHandler = on_start
    parser.EndElementHandler = on_end
    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    parser.XmlDeclHandler = declaration
    try:
        parser.Parse(data, True)
        root = ET.fromstring(data)
    except (expat.ExpatError, ET.ParseError) as exc:
        raise UnsafePlan('Malformed RSS') from exc
    channels = root.findall('channel')
    require(root.tag == 'rss' and len(channels) == 1, 'Unexpected RSS/channel structure')
    items = channels[0].findall('item')
    require(len(items) == len(spans), 'Item/span mismatch')
    return root, items, spans


def normalized(data):
    text = data.decode('utf-8-sig')
    for _ in range(5):
        next_text = unescape(unquote(text))
        if text == next_text:
            return text.replace('\\/', '/').replace('\\', '/')
        text = next_text
    raise UnsafePlan('Ambiguous encoded reference')


def check_literal_refs(text, paths):
    # Conservative check of literal episode paths, including encoded variants.
    # Runtime-generated references must be reviewed separately before enabling apply.
    for match in re.finditer(r'episodes/', text, re.IGNORECASE):
        tail = text[match.end():]
        token = re.match(r'[^\s<>"\'?#&,;()\[\]{}]+', tail)
        require(token is not None, 'Unknown or dynamic episode reference')
        name = token.group(0)
        require(NAME.fullmatch(name) is not None and EP+name in paths,
                'Unknown/missing episode reference: '+name)


def one_text(item, tag):
    found = item.findall(tag)
    require(len(found) == 1 and len(found[0]) == 0 and bool(found[0].text),
            'Missing or duplicate '+tag)
    return found[0].text.strip()


def filename(value, suffix):
    require(isinstance(value, str) and value.startswith(URL), 'Unknown RSS episode URL')
    name = value[len(URL):]
    require(NAME.fullmatch(name) is not None and name.endswith(suffix), 'Unexpected episode filename')
    return name


def episode_date(name):
    try:
        return datetime.strptime(name[:-4], '%Y-%m-%d_%H%M%S').date()
    except ValueError as exc:
        raise UnsafePlan('Invalid filename date/time') from exc


def plan(feed, html, paths, today, days):
    """Return a preview only; raises UnsafePlan if input is unsafe/unsupported."""
    require(type(today) is date and type(days) is int and days in (7, 14),
            'Expected JST calendar date and retention 7 or 14')
    require(not isinstance(paths, (str, bytes)), 'Expected collection of repository paths')
    paths = tuple(paths)
    require(all(isinstance(p, str) for p in paths), 'Invalid repository path')
    require(len(paths) == len(set(paths)), 'Duplicate repository paths')
    paths = set(paths)
    cutoff = today - timedelta(days=days-1)
    feed, html = raw(feed), raw(html)
    require(bool(html.strip()), 'Empty HTML')
    root, items, spans = parse_feed(feed)
    require(bool(items), 'Empty RSS')
    html_text = normalized(html)
    check_literal_refs(normalized(feed), paths)
    check_literal_refs(html_text, paths)
    used, candidates, protected = set(), [], []
    for i, item in enumerate(items):
        enclosures = item.findall('enclosure')
        require(len(enclosures) == 1, 'Missing or duplicate enclosure')
        mp3 = filename(enclosures[0].get('url'), '.mp3')
        require(filename(one_text(item, 'link'), '.mp3') == mp3 and
                filename(one_text(item, 'guid'), '.mp3') == mp3, 'RSS link/guid mismatch')
        require(mp3 not in used and EP+mp3 in paths, 'Duplicate or missing MP3')
        used.add(mp3)
        day = episode_date(mp3)
        try:
            published = parsedate_to_datetime(one_text(item, 'pubDate'))
            require(published.tzinfo is not None and published.utcoffset() is not None,
                    'pubDate timezone missing')
            require(published.astimezone(JST).date() == day, 'pubDate/filename JST date mismatch')
        except (ValueError, TypeError, OverflowError) as exc:
            raise UnsafePlan('Invalid or inconsistent pubDate') from exc
        require(day <= today, 'Future episode date')
        transcripts = item.findall(TRANSCRIPT)
        require(len(transcripts) <= 1, 'Duplicate transcript')
        srt = mp3[:-4]+'.srt'
        if transcripts:
            require(filename(transcripts[0].get('url'), '.srt') == srt and EP+srt in paths,
                    'Missing/mismatched transcript')
        if day >= cutoff:
            continue
        # All other RSS bytes are checked, including metadata and other items.
        a, b = spans[i]
        other = normalized(feed[:a]+feed[b:]).casefold()
        if (not transcripts or any(n.casefold() in source
                for n in (mp3, srt) for source in (html_text.casefold(), other))):
            protected.append(mp3)
        else:
            candidates.append((i, mp3, srt))
    preview = feed
    delete = []
    for i, mp3, srt in reversed(candidates):
        a,b = spans[i]
        preview = preview[:a]+preview[b:]
        delete.extend((EP+mp3, EP+srt))
    # Retain exact bytes outside removed spans; also check remaining item structure.
    _, remaining, _ = parse_feed(preview)
    removed = {i for i, _, _ in candidates}
    def signature(item):
        item.tail = None  # whitespace outside item is retained byte-for-byte, not part of item
        return ET.tostring(item)
    expected = [signature(item) for i, item in enumerate(items) if i not in removed]
    require([signature(item) for item in remaining] == expected, 'Retained RSS item changed')
    require(bool(remaining), 'Refusing to empty RSS')
    remaining_paths = paths - set(delete)
    check_literal_refs(normalized(preview), remaining_paths)
    check_literal_refs(html_text, remaining_paths)
    return Preview(cutoff, tuple(sorted(delete)), tuple(sorted(protected)),
                   tuple(sorted(p for p in remaining_paths if p.startswith(EP))),
                   len(items), len(remaining), preview)
