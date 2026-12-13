"""STEP133 candidate: prepare a disposable docs copy; never publish or edit source.
Requires episode_cleanup_preview.py. Caller must ensure source is private and stable.
No network, Git, API calls or CLI apply. Future integration must audit references
and provide an exclusive writer. STEP134 derivative: no quality-warning gate.
"""
from dataclasses import dataclass
from pathlib import Path
import hashlib
import os
import shutil
import tempfile
from episode_cleanup_preview import plan, require, UnsafePlan

RSS = 'docs/feed.xml'
HTML = 'docs/index.html'

@dataclass(frozen=True)
class Eligibility:
    normal: bool = False
    production: bool = False
    current_media_ok: bool = False
    existing_rss_valid: bool = False
    rss_updated: bool = False
    html_updated: bool = False
    seen_saved: bool = False
    reference_audit_ok: bool = False
    exclusive_writer: bool = False

    def allowed(self):
        return all(v is True for v in vars(self).values())

@dataclass(frozen=True)
class Result:
    status: str
    preview: object = None
    staged_root: Path | None = None


def digest(path):
    with path.open('rb') as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024*1024), b''):
            h.update(chunk)
        return h.hexdigest()


def plain(path):
    require(not path.is_symlink() and not getattr(path, 'is_junction', lambda: False)(),
            'Symlink/junction not allowed: '+str(path))


def manifest(root):
    docs = root/'docs'
    plain(docs)
    require(docs.is_dir(), 'Missing docs')
    result = {}
    def walk(directory):
        for p in directory.iterdir():
            plain(p)
            if p.is_dir():
                walk(p)
            else:
                require(p.is_file(), 'Not a regular file: '+str(p))
                result[p.relative_to(root).as_posix()] = digest(p)
    walk(docs)
    return result


def prepare(source, scratch, today, days, eligibility, *, apply=False):
    """Default preview; explicit apply creates isolated copy only. Never edits source.
    Caller owns returned staged_root and must discard it if publishing fails.
    All paths under docs hashed; files outside docs are not copied or modified.
    """
    require(type(eligibility) is Eligibility, 'Invalid eligibility')
    if not eligibility.allowed():
        return Result('SKIP_CONDITIONS')
    src = Path(source).absolute()
    tmp = Path(scratch).absolute()
    for p in (src,tmp):
        for ancestor in (p, *p.parents):
            plain(ancestor)
        require(p.is_dir(), 'Missing source/scratch directory')
    src, tmp = src.resolve(), tmp.resolve()
    require(src != tmp and src not in tmp.parents and tmp not in src.parents,
            'Scratch must be outside source and vice versa')
    before = manifest(src)
    feed = (src/RSS).read_bytes()
    html = (src/HTML).read_bytes()
    require(hashlib.sha256(feed).hexdigest() == before.get(RSS) and
            hashlib.sha256(html).hexdigest() == before.get(HTML), 'Snapshot changed')
    preview = plan(feed, html, before, today, days)
    require(manifest(src) == before, 'Source changed during planning')
    if apply is not True:
        return Result('PREVIEW', preview)
    if not preview.delete_files:
        return Result('NO_CANDIDATES', preview)
    # Audit additional files conservatively for literal references. This is not a
    # substitute for the caller's repository-wide dynamic-reference audit.
    names = [Path(p).name.casefold().encode() for p in preview.delete_files]
    from episode_cleanup_preview import normalized
    for name in before:
        if name in (RSS, HTML) or name in preview.delete_files:
            continue
        p = src/name
        if p.suffix.lower() in ('.html','.htm','.xml','.rss','.json','.js','.css','.txt','.md','.srt','.svg','.mjs','.yaml','.yml'):
            try:
                contents = normalized(p.read_bytes()).casefold().encode()
            except UnicodeError as exc:
                raise UnsafePlan('Undecodable reference source: '+name) from exc
            require(not any(n in contents for n in names), 'Additional reference: '+name)
    stage = Path(tempfile.mkdtemp(prefix='episode-cleanup-', dir=tmp))
    try:
        shutil.copytree(src/'docs', stage/'docs')
        require(manifest(stage) == before and manifest(src) == before, 'Copy/source changed')
        (stage/RSS).write_bytes(preview.rss_preview)
        for name in preview.delete_files:
            (stage/name).unlink()
        expected = {p:h for p,h in before.items() if p not in preview.delete_files}
        expected[RSS] = hashlib.sha256(preview.rss_preview).hexdigest()
        require(manifest(stage) == expected, 'Unexpected staged changes')
        retry = plan((stage/RSS).read_bytes(), (stage/HTML).read_bytes(), expected, today, days)
        require(not retry.delete_files and retry.rss_preview == preview.rss_preview,
                'Staged plan is not stable')
        require(manifest(src) == before, 'Source changed during staging')
        return Result('STAGED', preview, stage)
    except BaseException:
        shutil.rmtree(stage)
        raise
