"""STEP134-3 candidate. Only use in an isolated CI checkout, never a user's repo.
No API calls. Git push is real when invoked; tests use temporary local bare repos.
The workflow serializes known writers; an external writer is not locked.
"""
from pathlib import Path
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass
from contextlib import contextmanager
import json, os, re, subprocess, sys, tempfile, shutil

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.episode_receipt import RunIdentity
RSS="docs/feed.xml"
EP="docs/episodes/"
NAME=re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{6}\.(mp3|srt)\Z")

MASTER='refs/heads/master'
JST=timezone(timedelta(hours=9))
class PublishError(RuntimeError): pass
class SafetyStop(PublishError): pass

def safety(ok,msg):
    if not ok: raise SafetyStop(msg)

def require(ok,msg):
    if not ok: raise PublishError(msg)

def git(root,*args,check=True):
    p=subprocess.run(['git','-C',str(root),*args],capture_output=True,check=False)
    if check and p.returncode: raise PublishError(f'git {args[0]} failed ({p.returncode}): '+p.stderr.decode(errors='replace').strip())
    return p

def out(root,*args): return git(root,*args).stdout.decode('utf-8').strip()
def head(root): return out(root,'rev-parse','HEAD')
def remote_head(root):
    lines=out(root,'ls-remote','--exit-code','origin',MASTER).splitlines()
    require(len(lines)==1,'Expected one remote master')
    sha,ref=lines[0].split('\t');require(ref==MASTER and re.fullmatch('[a-f0-9]{40}',sha),'Invalid remote master')
    return sha

def diagnostic(p):
    return p.startswith(EP) and any(p.lower().endswith(s) for s in ('.wav','.pcm','.tts.txt','.tts_prompt.txt'))

def staged(root):
    return [p.decode('utf-8') for p in git(root,'diff','--cached','--name-only','-z','--no-renames').stdout.split(b'\0') if p]

def commit_a(root,base):
    require(head(root)==base,'Checkout base changed before A')
    require(not staged(root),'Unexpected pre-staged changes')
    git(root,'add','--','docs/')
    for p in staged(root):
        if diagnostic(p):git(root,'reset','--',p)
    require(all(p.startswith('docs/') and not diagnostic(p) for p in staged(root)),'Unexpected A paths')
    if not staged(root):return base
    git(root,'commit','-m',f'chore: add episode {datetime.now(timezone.utc):%Y-%m-%d} [skip ci]')
    a=head(root);require(out(root,'rev-parse',a+'^')==base,'Unexpected A parent')
    require(out(root,'rev-list','--parents','-n','1',a)==a+' '+base,'Unexpected A ancestry')
    actual=changes(root,base,a)
    require(all(p.startswith('docs/') and not diagnostic(p) for _,p in actual),'Unexpected committed A paths')
    return a

def changes(root,a,b):
    tokens=git(root,'diff','--name-status','--no-renames','-z',a,b).stdout.split(b'\0')[:-1]
    require(len(tokens)%2==0,'Unexpected diff format')
    return {(tokens[i].decode('ascii'),tokens[i+1].decode('utf-8')) for i in range(0,len(tokens),2)}

@contextmanager
def worktree(root,path,sha):
    git(root,'worktree','add','--detach',str(path),sha)
    try:
        require(head(path)==sha and not out(path,'status','--porcelain','--untracked-files=all'),'Worktree not clean')
        yield path
    finally:
        git(root,'worktree','remove','--force',str(path))

@dataclass(frozen=True)
class Outcome:
    a: str
    target: str
    cleanup: str
    reason: str
    publication: str
    kind: str = ''


def tree_bytes(root,sha,docs_only=False):
    args=['ls-tree','-r','-l','-z',sha]
    if docs_only: args+=['--','docs/']
    total=0
    for row in git(root,*args).stdout.split(b'\0'):
        if not row: continue
        meta,_=row.split(b'\t',1)
        mode,kind,obj,size=meta.split()
        require(kind==b'blob' and mode in (b'100644',b'100755'), 'Unsupported tree entry for staging')
        total+=int(size)
    return total

def staging_space(root,base,a,temp):
    # Two worktrees plus the isolated docs copy; reserve extra filesystem/Git space.
    estimate=tree_bytes(root,base)+tree_bytes(root,a)+tree_bytes(root,a,True)
    reserve=max(128*1024**2,estimate//4)
    free=min(shutil.disk_usage(root).free,shutil.disk_usage(temp).free)
    safety(free>=estimate+reserve,'Insufficient free space for cleanup staging')
    return estimate, reserve

def make_b(root,base,a,temp,identity,receipt,today,days,review,exclusive):
    staging_space(root,base,a,temp)
    from cleanup_integration import stage_from_receipt
    # Committed snapshots, not the dirty generation checkout with diagnostic files.
    with tempfile.TemporaryDirectory(prefix='news-publication-',dir=temp) as td:
        t=Path(td); scratch=t/'scratch';scratch.mkdir()
        with worktree(root,t/'base',base) as b, worktree(root,t/'a',a) as aw:
            r=stage_from_receipt(b,aw,scratch,identity,receipt,today,days,review,exclusive_writer=exclusive)
            if r.status!='STAGED':return a,r.status,r.reason,r.kind
            require(r.staged_root is not None and r.preview is not None,'Missing isolated stage')
            deleted=set(r.preview.delete_files)
            require(bool(deleted) and all(p.startswith(EP) and NAME.fullmatch(p[len(EP):]) for p in deleted),'Unsafe B paths')
            # Apply only on the disposable A worktree, never the main checkout.
            (aw/RSS).write_bytes((r.staged_root/RSS).read_bytes())
            for p in sorted(deleted):(aw/p).unlink()
            git(aw,'add','--',RSS,*sorted(deleted))
            require(set(staged(aw))=={RSS}|deleted,'Unexpected staged B paths')
            git(aw,'commit','-m','chore: expire old episodes [skip ci]')
            target=head(aw)
            require(out(aw,'rev-list','--parents','-n','1',target)==target+' '+a,'Unexpected B parent')
            require(changes(aw,a,target)=={('M',RSS)}|{('D',p) for p in deleted},'Unexpected committed B changes')
            require(git(aw,'show',target+':'+RSS).stdout==r.preview.rss_preview,'Committed RSS differs from validated bytes')
            require(out(aw,'ls-tree',a,'--',RSS).split()[0]==out(aw,'ls-tree',target,'--',RSS).split()[0],'RSS mode changed')
            require(not out(aw,'status','--porcelain','--untracked-files=all'),'Unexpected B worktree residue')
            return target,'STAGED','',''


def publish(root,base,temp,identity,receipt,today,days,review,*,exclusive=False,clock=None):
    root=Path(root).resolve(strict=True);temp=Path(temp).resolve(strict=True)
    require(root!=temp and root not in temp.parents and temp not in root.parents,'Unsafe scratch location')
    require(re.fullmatch('[a-f0-9]{40}',base) is not None,'Invalid base')
    a=commit_a(root,base);target=a;status='SKIP_NO_CHANGES';reason='';kind=''
    if a==base:return Outcome(a,a,status,reason,'NO_CHANGES')
    if receipt is None:status='SKIP_NO_RECEIPT'
    else:
        try:
            safety(identity.base_sha==base,'Identity base mismatch')
            safety(exclusive is True,'Exclusive writer not established')
            safety(type(review) is dict and bool(review),'Missing reviewed manifest')
            safety(type(days) is int and days in (7,14),'Invalid retention')
            if clock is not None:safety(clock()==today,'JST date crossed before staging')
            target,status,reason,kind=make_b(root,base,a,temp,identity,receipt,today,days,review,exclusive)
            if target!=a and clock is not None and clock()!=today:target,status,reason,kind=a,'SKIP_UNSAFE','JST date crossed during staging','SAFETY'
        except Exception as exc:
            target,status,reason,kind=a,'SKIP_UNSAFE',f'{type(exc).__name__}: {exc}',('SAFETY' if isinstance(exc,SafetyStop) else 'ERROR')
    print(f'[cleanup] {status} {reason}',flush=True)
    # A and optional B are already committed; no rebase and no force push.
    require(remote_head(root)==base,'Remote master changed; publication withheld')
    if target!=a and clock is not None and clock()!=today:
        target,status,reason,kind=a,'SKIP_UNSAFE','JST date crossed before push','SAFETY'
        print(f'[cleanup] {status} {reason}',flush=True)
    # Explicit SHA refspec works even when B is detached and its worktree removed.
    try:
        git(root,'push','origin',target+':'+MASTER)
    except Exception as exc:
        # Never retry automatically. A failed response may mean server accepted.
        try: observed=remote_head(root)
        except Exception as lookup:raise PublishError(f'Push result unknown; remote lookup failed: {lookup}') from exc
        if observed==target:return Outcome(a,target,status,reason,'CONFIRMED_AFTER_PUSH_ERROR',kind)
        raise PublishError(f'Push failed or uncertain; observed master {observed}; target {target}; no retry') from exc
    observed=remote_head(root)
    require(observed==target,'Push returned success but remote differs; no retry')
    return Outcome(a,target,status,reason,'CONFIRMED',kind)


def notify_cleanup(result, base, run_id):
    """Best-effort warning only after A is confirmed on remote master.
    No raw reason, URL secret or unverified delivery claim in the message.
    No additional push, retry or change to the publication outcome.
    """
    if (result.publication not in ('CONFIRMED','CONFIRMED_AFTER_PUSH_ERROR')
            or result.a==base or result.target!=result.a
            or result.cleanup!='SKIP_UNSAFE' or result.kind not in ('SAFETY','ERROR')):
        return
    try:
        from scripts.discord_notify import send_discord_message
        label = '安全条件不成立のため見送り' if result.kind=='SAFETY' else '処理エラーのため中止'
        message = ('【AIニュース自動整理警告】\n'
                   'Gitへの配信データ反映（A）：確認済み\n'
                   f'自動整理：{label}（B未公開）\n'
                   'ニュース内容・Pages公開：この通知では未確認\n'
                   '詳細はActionsログを確認してください。\n'
                   f'https://github.com/hanedaICT/newspicker/actions/runs/{run_id}')
        if send_discord_message(message) is not True:
            print('[cleanup notification] Discord notification failed',flush=True)
        else:
            print('[cleanup notification] Discord notification sent',flush=True)
    except Exception as exc:
        print('[cleanup notification] Discord notification failed:',type(exc).__name__,flush=True)


def jst_day():return datetime.now(JST).date()

def main():
    e=os.environ; root=Path.cwd();temp=Path(e['RUNNER_TEMP'])
    require(e.get('GITHUB_ACTIONS')=='true' and e.get('GITHUB_REF')==MASTER and e.get('GITHUB_REPOSITORY','').lower()=='hanedaict/newspicker','Not production master workflow')
    base=e['NEWS_CLEANUP_BASE_SHA'];identity=RunIdentity(e['GITHUB_RUN_ID'],e['GITHUB_RUN_ATTEMPT'],base,e['NEWS_CLEANUP_NONCE'])
    identity.as_dict();receipt=None;review={};days=0
    # Invalid configuration only blocks B. The workflow supplies trusted identity
    # from checkout, and the reviewed manifest is an independent repository variable.
    try:
        p=temp/('news-cleanup-'+identity.nonce+'.json')
        if p.is_file() and not p.is_symlink():receipt=json.loads(p.read_text(encoding='utf-8'))
    except (OSError,ValueError,TypeError) as exc:print('[cleanup] Invalid completion evidence:',type(exc).__name__)
    try:review=json.loads(e.get('NEWS_CLEANUP_REVIEW_JSON') or '{}')
    except (ValueError,TypeError) as exc:print('[cleanup] Invalid review manifest:',type(exc).__name__)
    try:days=int(e.get('NEWS_RETENTION_DAYS') or '14')
    except (ValueError,TypeError) as exc:print('[cleanup] Invalid retention setting:',type(exc).__name__)
    from datetime import date
    try: today=date.fromisoformat(e['NEWS_CLEANUP_DAY'])
    except (KeyError,ValueError): today=None
    # Workflow scope is a conditional serialization guarantee for known writers,
    # not a proof of absence of external pushes. Full static review still required.
    exclusive=e.get('NEWS_CLEANUP_SERIALIZED')=='1'
    git(root,'config','user.name','github-actions[bot]');git(root,'config','user.email','github-actions[bot]@users.noreply.github.com')
    result=publish(root,base,temp,identity,receipt,today,days,review,exclusive=exclusive,clock=jst_day)
    print('[publish]',result,flush=True)
    notify_cleanup(result,base,identity.run_id)

if __name__=='__main__':main()
