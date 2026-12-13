"""STEP134-4 candidate rules for reviewed source-list and feed-health data.
Every other static path remains pinned. Rules are proposals, not production approval.
Requires independent review of consumers and explicit production approval.
"""
from hashlib import sha256
from datetime import datetime
import json, math, re
from urllib.parse import urlsplit
import yaml
from yaml.events import AliasEvent, CollectionStartEvent, CollectionEndEvent
from episode_cleanup_preview import normalized, require

SOURCES='config/sources.yml'
POLICY='source-list-v1'
HEALTH='config/feed_health.json'
HEALTH_POLICY='feed-health-v1'
MAX_BYTES=512*1024
MAX_FEEDS=1000

class StrictLoader(yaml.SafeLoader):
    pass

def mapping(loader,node):
    result={}
    for kn,vn in node.value:
        key=loader.construct_object(kn,deep=True)
        require(type(key) is str and key not in result and key!='<<', 'Duplicate/non-string YAML key or merge')
        result[key]=loader.construct_object(vn,deep=True)
    return result

StrictLoader.add_constructor('tag:yaml.org,2002:map',mapping)

def valid_url(value):
    require(type(value) is str and 0<len(value)<=4096 and value.isascii() and not any(c.isspace() or ord(c)<32 or ord(c)==127 for c in value) and '\\' not in value, 'Invalid source URL')
    url=urlsplit(value)
    require(url.scheme in ('http','https') and bool(url.hostname) and url.username is None and url.password is None and url.port in (None,80,443),'Invalid source URL')
    decoded=normalized(value.encode()).casefold()
    require(url.hostname.lower().rstrip('.')!='hanedaict.github.io' and 'hanedaict/newspicker' not in decoded and not re.search(r'\d{4}-\d{2}-\d{2}_\d{6}\.(?:mp3|srt)',decoded),'Source URL references own published media')

def projection(path):
    require(path.stat().st_size<=MAX_BYTES,'Source configuration too large')
    raw=path.read_bytes()
    require(len(raw)<=MAX_BYTES,'Source configuration too large')
    text=raw.decode('utf-8-sig');depth=0
    for event in yaml.parse(text,Loader=StrictLoader):
        require(not isinstance(event,AliasEvent) and getattr(event,'anchor',None) is None and getattr(event,'tag',None) is None,'YAML aliases, anchors and explicit tags not allowed')
        if isinstance(event,CollectionStartEvent):
            depth+=1;require(depth<=12,'Source YAML nesting too deep')
        elif isinstance(event,CollectionEndEvent):depth-=1
    data=yaml.load(text,Loader=StrictLoader)
    require(type(data) is dict and type(data.get('rss_feeds')) is list,'Invalid source configuration')
    feeds=data.pop('rss_feeds')
    require(len(feeds)<=MAX_FEEDS,'Too many source entries')
    for f in feeds:
        require(type(f) is dict and set(f)=={'name','url','language','weight'},'Unexpected source entry fields')
        name=f['name'];require(type(name) is str and bool(name.strip()) and len(name)<=256 and not any(ord(c)<32 or ord(c)==127 for c in name),'Invalid source name')
        require(f['language'] in ('ja','en','zh'),'Unexpected source language')
        w=f['weight'];require(type(w) in (float,int) and math.isfinite(w) and 0<w<=100,'Invalid source weight')
        valid_url(f['url'])
        require(not re.search(r'\d{4}-\d{2}-\d{2}_\d{6}\.(?:mp3|srt)',normalized(name.encode()).casefold()),'Source name references published media')
    # All other settings remain exactly the reviewed semantic values.
    return sha256(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def strict_json_pairs(pairs):
    result={}
    for key,value in pairs:
        require(key not in result, 'Duplicate health JSON key')
        result[key]=value
    return result

def health_time(value, *, nullable=False):
    if nullable and value is None: return
    require(type(value) is str and len(value)<=64, 'Invalid health timestamp')
    timestamp=datetime.fromisoformat(value)
    require(timestamp.tzinfo is not None and timestamp.utcoffset() is not None, 'Health timestamp requires timezone')

def validate_health(file):
    require(file.stat().st_size<=MAX_BYTES,'Health configuration too large')
    data=json.loads(file.read_text(encoding='utf-8-sig'),object_pairs_hook=strict_json_pairs)
    require(type(data) is dict and len(data)<=10000,'Invalid health records')
    for url,record in data.items():
        valid_url(url)
        require(type(record) is dict and {'name','fail_count','last_success'}<=set(record)<= {'name','fail_count','last_success','last_failure'},'Unexpected health fields')
        name=record['name']
        require(type(name) is str and 0<len(name)<=256 and bool(name.strip()) and not any(ord(c)<32 or ord(c)==127 for c in name),'Invalid health name')
        require(not re.search(r'\d{4}-\d{2}-\d{2}_\d{6}\.(?:mp3|srt)',normalized(name.encode()).casefold()),'Health name references published media')
        require(type(record['fail_count']) is int and 0<=record['fail_count']<=1000000,'Invalid health fail_count')
        health_time(record['last_success'],nullable=True)
        if 'last_failure' in record: health_time(record['last_failure'])

def verify_policy(file,path,entry):
    if path==HEALTH:
        require(type(entry) is dict and entry=={'policy':HEALTH_POLICY},'Unreviewed health policy')
        validate_health(file)
        return
    require(path==SOURCES and type(entry) is dict and set(entry)=={'policy','fixed_sha256'} and entry['policy']==POLICY and type(entry['fixed_sha256']) is str and re.fullmatch(r'[a-f0-9]{64}',entry['fixed_sha256']) is not None,'Unreviewed dynamic policy: '+path)
    require(projection(file)==entry['fixed_sha256'],'Unreviewed fixed source settings: '+path)
