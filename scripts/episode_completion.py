"""STEP134 trial: normal-completion evidence only. No deletion, push or API.
The workflow must supply a fresh nonce and verified checkout SHA; not yet wired.
"""
from pathlib import Path
from html.parser import HTMLParser
from xml.etree import ElementTree as ET
import json, os
from scripts.episode_receipt import RunIdentity, capture, require

SEEN='docs/seen_urls.txt'
BASE='https://hanedaict.github.io/newspicker/episodes/'
TRANSCRIPT='{https://podcastindex.org/namespace/1.0}transcript'

class AudioSources(HTMLParser):
    def __init__(self):
        super().__init__();self.urls=[]
    def handle_starttag(self,tag,attrs):
        if tag=='audio':self.urls.append(dict(attrs).get('src'))

def emit_completion(result):
    e=os.environ
    require(e.get('GITHUB_ACTIONS')=='true' and e.get('GITHUB_REF')=='refs/heads/master'
            and e.get('GITHUB_REPOSITORY','').lower()=='hanedaict/newspicker'
            and not e.get('TEST_OUTPUT_PATH'), 'Not a production run')
    identity=RunIdentity(e['GITHUB_RUN_ID'],e['GITHUB_RUN_ATTEMPT'],e['NEWS_CLEANUP_BASE_SHA'],e['NEWS_CLEANUP_NONCE'])
    identity.as_dict()
    root=Path.cwd()
    require(result.get('fresh_media') is True and result['duration']>0, 'Media not freshly generated')
    receipt=capture(root,identity,result['stem'],SEEN,result['status'])
    stem=result['stem'];mp3=BASE+stem+'.mp3';srt=BASE+stem+'.srt'
    feed=ET.parse(root/'docs/feed.xml').getroot()
    require(feed.tag=='rss' and len(feed.findall('channel'))==1,'Invalid RSS structure')
    items=feed.findall('channel/item')
    matches=[i for i in items if any(x.get('url')==mp3 for x in i.findall('enclosure'))]
    require(len(matches)==1,'Current item not unique')
    item=matches[0];enc=item.findall('enclosure');tr=item.findall(TRANSCRIPT)
    require(len(enc)==1 and enc[0].get('url')==mp3 and enc[0].get('length')==str(receipt['files'][f'docs/episodes/{stem}.mp3']['size']) and len(tr)==1 and tr[0].get('url')==srt and item.findtext('guid')==mp3 and item.findtext('link')==mp3,'Current RSS references mismatch')
    parser=AudioSources();parser.feed((root/'docs/index.html').read_text(encoding='utf-8'));parser.close()
    require(parser.urls.count(mp3)==1,'Current HTML audio reference missing or duplicate')
    seen={line.split('\t',1)[1] for line in (root/SEEN).read_text(encoding='utf-8').splitlines() if '\t' in line}
    require(bool(result['urls']) and all(u and u in seen for u in result['urls']),'Current seen URLs missing')
    temp=Path(e['RUNNER_TEMP']).resolve(strict=True)
    require(temp.is_dir() and temp!=root and root not in temp.parents, 'Unsafe evidence directory')
    path=temp/('news-cleanup-'+identity.nonce+'.json')
    # Exclusive creation; a partial write never qualifies. Never overwrite another run.
    created=False
    try:
        with path.open('x',encoding='utf-8') as f:
            created=True
            json.dump(receipt,f,ensure_ascii=False,sort_keys=True)
            f.flush();os.fsync(f.fileno())
    except BaseException:
        if created:path.unlink(missing_ok=True)
        raise
    return path
