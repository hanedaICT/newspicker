"""Read one daily artifact. No network calls or credentials needed."""
from pathlib import Path
import re, sys, json
from audio_check import Reader, check, ALERT, REVIEW, UNKNOWN, NONE

PART = re.compile(r'(\d{4}-\d\d-\d\d_\d{6})_part([1-9]\d{0,2})\.wav(?:\.tts\.txt|\.tts_prompt\.txt|\.pcm)?')

def inspect(folder, model, factory=Reader):
    files={}
    stems=set()
    for p in Path(folder).rglob('*'):
        if p.is_symlink():
            raise ValueError('symlink')
        m=PART.fullmatch(p.name)
        if not m or not p.is_file():
            continue
        stem, i=m.groups()
        stems.add(stem)
        if p.name in files:
            raise ValueError('duplicate')
        files[p.name]=p
    if len(stems)!=1:
        raise ValueError('missing or mixed episodes')
    stem=stems.pop()
    count=max(int(PART.fullmatch(n)[2]) for n in files)
    if count>40:
        raise ValueError('unexpected part count')
    reader=factory(model)
    rows=[]
    for i in range(1,count+1):
        base=f'{stem}_part{i}.wav'
        try:
            text=files[base+'.tts.txt'].read_text(encoding='utf-8-sig')
            rows.append(check(reader,files[base],text))
        except (KeyError,OSError,UnicodeError):
            rows.append(UNKNOWN)
    return {'episode':stem,'states':rows}

def report(data,run):
    if not str(run).isdigit():
        raise ValueError('run ID')
    stem=data['episode']
    rows=data['states']
    if not re.fullmatch(r'\d{4}-\d\d-\d\d_\d{6}',stem) or not rows or len(rows)>40:
        raise ValueError('bad result')
    if any(r not in (ALERT,REVIEW,UNKNOWN,NONE) for r in rows):
        raise ValueError('bad status')
    lines=[f'Part {i}　{r}' for i,r in enumerate(rows,1) if r!=NONE]
    if not lines:
        return ''
    title='音声警告' if ALERT in rows else ('音声要確認' if REVIEW in rows else '音声検査未完了')
    return '\n'.join([f'【AIニュース {title}】{stem}',*lines,
                      f'https://github.com/hanedaICT/newspicker/actions/runs/{run}'])

if __name__=='__main__':
    data=inspect(sys.argv[1],sys.argv[2])
    print(data)
    Path(sys.argv[3]).write_text(json.dumps(data),encoding='utf-8')
