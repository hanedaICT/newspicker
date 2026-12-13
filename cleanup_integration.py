"""STEP134-2 trial. Integrate receipt, base->A preservation and isolated staging.
No Git commands, network, API, or publication. Only writes a disposable copy.
The next Git phase must bind base/A snapshots to actual commits, ensure an
exclusive writer, and supply independently reviewed static-file hashes.
A reviewed manifest must NEVER be generated automatically as approval.
"""
from dataclasses import dataclass
from pathlib import Path
from datetime import date
import shutil
from episode_cleanup_preview import (plan, parse_feed, normalized, require,
    NAME, EP, URL, TRANSCRIPT, filename, UnsafePlan)
from episode_cleanup_stage import Eligibility, prepare, digest, plain
from scripts.episode_receipt import verify, EvidenceError
from agents import android

RSS='docs/feed.xml'; HTML='docs/index.html'; SEEN='docs/seen_urls.txt'
DYNAMIC={RSS,HTML,SEEN}

class ProtectedInputs(UnsafePlan):
    """Expected retention hold to preserve the editor inputs."""

@dataclass(frozen=True)
class Outcome:
    status: str
    reason: str = ''
    staged_root: Path | None = None
    preview: object = None
    kind: str = ''


def snapshot(root):
    root=Path(root).absolute()
    for p in (root,*root.parents): plain(p)
    require(root.is_dir(),'Missing snapshot root')
    out={}
    def walk(directory):
        for p in sorted(directory.iterdir()):
            plain(p)
            if directory==root and p.name=='.git': continue
            require(p.name!='.git','Nested Git metadata')
            if p.is_dir(): walk(p)
            else:
                require(p.is_file(),'Not a regular file: '+str(p))
                out[p.relative_to(root).as_posix()]=digest(p)
    walk(root)
    return out


def media_path(p):
    return p.startswith(EP) and NAME.fullmatch(p[len(EP):]) is not None


def reviewed_static(root, snap, review):
    # No automatic approvals. All non-generated files must be reviewed,
    # including code, config, hidden files, workflow and unknown formats.
    require(type(review) is dict and bool(review),'Missing reviewed manifest')
    static={p:h for p,h in snap.items() if p not in DYNAMIC and not media_path(p)}
    require(set(static)==set(review),'Unreviewed or modified static path')
    for path, actual in static.items():
        expected=review[path]
        if type(expected) is str:
            require(actual==expected,'Unreviewed or modified static path: '+path)
        else:
            # Explicit, independently reviewed data-only policy. No blanket config exception.
            from scripts.source_review import verify_policy
            verify_policy(root/path,path,expected)


def signature(element):
    # Preserve text verbatim for leaf nodes; ignore pretty-print whitespace
    # between child elements only (ElementTree rewrites indentation on update).
    children=list(element)
    txt=element.text
    if children and (txt is None or not txt.strip()): txt=None
    def tail(x): return x.tail if x.tail and x.tail.strip() else None
    return (element.tag,tuple(sorted(element.attrib.items())),txt,
            tuple((signature(x),tail(x)) for x in children))


def inspect(root, snap, today, days):
    feed=(root/RSS).read_bytes(); html=(root/HTML).read_bytes()
    preview=plan(feed,html,snap,today,days)
    rss,items,_=parse_feed(feed)
    for item in items:
        enc=item.find('enclosure'); mp3=filename(enc.get('url'),'.mp3')
        size=(root/(EP+mp3)).stat().st_size
        require(size>0 and enc.get('length')==str(size),'RSS MP3 length mismatch: '+mp3)
        tr=item.find(TRANSCRIPT)
        if tr is not None:
            name=filename(tr.get('url'),'.srt')
            require((root/(EP+name)).stat().st_size>0,'Empty SRT: '+name)
    # Exact comparison with the reviewed generator, not a string search for
    # the current audio alone. Any stale, extra or altered HTML blocks cleanup.
    meta=android._load_meta(str(root/'config/podcast_meta.yml'))
    base_url=meta['base_url'].rstrip('/')
    require(base_url+'/episodes/'==URL,'Unexpected base URL')
    expected=android.generate_index_html(android._build_podcast(meta,base_url),
                                        android._extract_episodes(rss.find('channel')))
    require(html==expected.encode('utf-8'),'HTML differs from current RSS rendering')
    return preview,items


def audit_literals(root, snap, candidates):
    # Review of dynamic readers/consumers is external to this function and
    # pinned by the static manifest. Also scan text for concrete old references.
    names=[Path(x).name.casefold() for x in candidates]
    for p in snap:
        if p in (RSS,HTML) or p in candidates: continue
        if media_path(p) and p.endswith('.mp3'): continue
        data=(root/p).read_bytes()
        try: text=normalized(data).casefold()
        except UnicodeError:
            # Opaque static files require explicit independent review via hash.
            # Generated SRT and seen file must be decodable text.
            require(p!=SEEN and not media_path(p),'Unreadable generated text: '+p)
            # Detect ASCII references in binary data as an additional safeguard.
            text=data.decode('latin-1').casefold()
        require(not any(n in text for n in names),'Additional reference: '+p)


def stage_from_receipt(base, source, scratch, identity, receipt, today, days,
                       reviewed_hashes, *, exclusive_writer=False):
    """All failures skip B. A is never changed. Returned stage is caller-owned.
    today is the trusted JST date of this episode (workflow clock in next phase).
    base/source must be separate, stable snapshots of verified base and A.
    """
    stage=None
    try:
        require(exclusive_writer is True,'Exclusive writer not established')
        require(type(today) is date and type(days) is int and days in (7,14),'Invalid retention/date')
        b,a,t=Path(base).absolute(),Path(source).absolute(),Path(scratch).absolute()
        require(b!=a and b not in a.parents and a not in b.parents,'Snapshots overlap')
        require(t!=b and t not in b.parents and b not in t.parents,'Scratch overlaps base')
        bs,asnap=snapshot(b),snapshot(a)
        verify(a,identity,SEEN,receipt)
        stem=receipt['stem']
        require(stem[:10]==today.isoformat(),'Receipt episode date differs from JST run date')
        reviewed_static(b,bs,reviewed_hashes);reviewed_static(a,asnap,reviewed_hashes)
        _,old=inspect(b,bs,today,days)
        preview,new=inspect(a,asnap,today,days)
        require(len(new)==len(old)+1 and new[0].findtext('guid')==URL+stem+'.mp3', 'Unexpected RSS addition')
        require([signature(x) for x in new[1:]]==[signature(x) for x in old], 'Existing RSS item disappeared or changed')
        fresh={EP+stem+'.mp3',EP+stem+'.srt'}
        require(not (fresh & set(bs)), 'Current media not new to base')
        require(set(asnap)-set(bs)==fresh | (DYNAMIC-set(bs)), 'Unexpected new files in A')
        require(all(asnap.get(p)==h for p,h in bs.items() if p not in DYNAMIC),'Existing file missing or changed in A')
        require(not (fresh & set(preview.delete_files)), 'Current media selected for deletion')
        # Reviewed editor._load_recent_srt reads the six newest direct *.srt
        # paths, including orphan subtitles. Do not alter its next-run inputs.
        editor_inputs=sorted((p for p in asnap if p.startswith(EP)
                              and '/' not in p[len(EP):] and p.endswith('.srt')),
                             reverse=True)[:6]
        if set(editor_inputs)&set(preview.delete_files):
            raise ProtectedInputs('Cleanup would change editor latest-six subtitle inputs')
        audit_literals(a,asnap,preview.delete_files)
        require(snapshot(b)==bs and snapshot(a)==asnap,'Snapshot changed during audit')
        # All six status flags verified by receipt; current media and references
        # checked above. Exclusive-writer evidence must come from Git phase.
        status=receipt['status']
        gate=Eligibility(**status,current_media_ok=True,reference_audit_ok=True,
                         exclusive_writer=True)
        result=prepare(a,scratch,today,days,gate,apply=True)
        stage=result.staged_root
        require(result.preview==preview,'Planner/stage disagreement')
        require(snapshot(b)==bs and snapshot(a)==asnap,'Snapshot changed during staging')
        if stage is not None:
            staged=snapshot(stage)
            from hashlib import sha256
            wanted={p:h for p,h in asnap.items() if p.startswith('docs/') and p not in preview.delete_files}
            wanted[RSS]=sha256(preview.rss_preview).hexdigest()
            require(staged==wanted,'Unauthorized stage difference')
        return Outcome(result.status,staged_root=stage,preview=preview)
    except Exception as exc:
        if stage is not None: shutil.rmtree(stage)
        kind = ('PROTECTED' if isinstance(exc, ProtectedInputs) else
                'SAFETY' if isinstance(exc, (UnsafePlan, EvidenceError)) else 'ERROR')
        return Outcome('SKIP_UNSAFE',f'{type(exc).__name__}: {exc}',kind=kind)
