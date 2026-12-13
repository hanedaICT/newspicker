"""STEP134 trial: bind normal completion evidence to one workflow attempt.
Read-only. No cleanup, Git operations, API or network. A passing result is only
one input to the existing Eligibility gate, not permission to delete or publish.
"""
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path, PurePosixPath
import re

STATUS = ('normal', 'production', 'existing_rss_valid', 'rss_updated',
          'html_updated', 'seen_saved')
HEX = re.compile(r'[0-9a-f]{40}')
TOKEN = re.compile(r'[0-9a-f]{64}')
STEM = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{6}')

class EvidenceError(ValueError):
    pass

def require(ok, message):
    if not ok:
        raise EvidenceError(message)

@dataclass(frozen=True)
class RunIdentity:
    run_id: str
    attempt: str
    base_sha: str
    nonce: str

    def as_dict(self):
        require(all(type(s) is str and s.isascii() and s.isdecimal() and int(s)>0
                    for s in (self.run_id, self.attempt)), 'Invalid run or attempt')
        require(type(self.base_sha) is str and HEX.fullmatch(self.base_sha), 'Invalid base SHA')
        require(type(self.nonce) is str and TOKEN.fullmatch(self.nonce), 'Invalid nonce')
        return vars(self).copy()

def paths_for(stem, seen_path):
    require(type(stem) is str and STEM.fullmatch(stem), 'Invalid episode stem')
    try:
        datetime.strptime(stem, '%Y-%m-%d_%H%M%S')
    except ValueError as exc:
        raise EvidenceError('Invalid episode datetime') from exc
    require(type(seen_path) is str and '\\' not in seen_path and ':' not in seen_path,
            'Invalid seen path')
    p = PurePosixPath(seen_path)
    require(not p.is_absolute() and p.parts and '..' not in p.parts and
            p.as_posix() == seen_path and '.git' not in p.parts, 'Unsafe seen path')
    output = (f'docs/episodes/{stem}.mp3', f'docs/episodes/{stem}.srt',
              'docs/feed.xml', 'docs/index.html', seen_path)
    require(len(set(output)) == 5, 'Overlapping output paths')
    return output

def fingerprint(root, name):
    path = Path(root).absolute()
    for ancestor in (path, *path.parents):
        require(not ancestor.is_symlink() and not getattr(ancestor, 'is_junction', lambda: False)(),
                'Unsafe root')
    require(path.is_dir(), 'Missing root')
    for part in PurePosixPath(name).parts:
        path = path / part
        require(not path.is_symlink() and not getattr(path, 'is_junction', lambda: False)(),
                'Unsafe output path')
    require(path.is_file(), f'Missing output: {name}')
    h, size = sha256(), 0
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024*1024), b''):
            h.update(chunk)
            size += len(chunk)
    require(size > 0, f'Empty output: {name}')
    return {'size':size,'sha256':h.hexdigest()}

def check_status(status):
    require(type(status) is dict and all(status.get(k) is True for k in STATUS),
            'Normal completion not established')
    return {k: True for k in STATUS}

def capture(root, identity, stem, seen_path, status):
    """Call only after existing normal pipeline has saved its seen data."""
    return {'identity':identity.as_dict(), 'stem':stem, 'status':check_status(status),
            'files':{p:fingerprint(root,p) for p in paths_for(stem,seen_path)}}

def verify(root, expected_identity, seen_path, receipt):
    """Verify against trusted identity from this attempt and stable A snapshot.
    Caller supplies seen_path from actual reviewed production configuration.
    Missing/invalid evidence raises; integration must skip B on failure.
    """
    require(type(receipt) is dict and set(receipt)=={'identity','stem','status','files'},
            'Missing or invalid receipt')
    require(receipt['identity']==expected_identity.as_dict(), 'Stale or mismatched run')
    status=check_status(receipt['status'])
    require(receipt['status']==status, 'Unexpected status fields')
    files={p:fingerprint(root,p) for p in paths_for(receipt['stem'],seen_path)}
    require(receipt['files']==files, 'Output changed or receipt incomplete')
    return True
