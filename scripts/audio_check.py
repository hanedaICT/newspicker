"""Offline prototype. An unavailable check must never imply a pass."""
from pathlib import Path
import argparse, hashlib, re, subprocess, unicodedata
from difflib import SequenceMatcher

MODEL_SHA256 = '1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b'
ALERT, REVIEW, NONE, UNKNOWN = '指示文混入の疑い', '冒頭要確認', '該当兆候なし', '判定不能'

def normalize(s):
    text = re.sub(r'[\W_]', '', unicodedata.normalize('NFKC',s).lower())
    return text.replace('エーアイ', 'ai').replace('ウォッチ', 'watch').replace('アイティー', 'it')

def judge(script, heard):
    expected, actual = normalize(script)[:180], normalize(heard)
    if min(len(expected),len(actual)) < 8:
        return UNKNOWN
    clues = ('あなたは日本語ニュース番組','女性ラジオパーソナリティ',
             '明るく聞き取りやすい声','日本語で読み上げてください',
             '指示文は読み上げず','台本部分のみを音声に')
    hits = sum(x in actual and x not in expected for x in clues)
    if hits >= 2:
        return ALERT
    if hits or re.match(r'^(リクエストアイディー|requestid|リクエストid)',actual) and not expected.startswith(('リクエスト','requestid')):
        return REVIEW
    pos = actual.find(expected[:8])
    if pos >= 2:
        return REVIEW
    if pos == 0:
        return NONE
    # 先頭の余分な発話を許容しない。完全一致しない場合のみ、先頭6文字を固定して比較。
    if pos == -1 and min(len(expected), len(actual)) >= 16 and expected[:6] == actual[:6]:
        if SequenceMatcher(None, expected[:16], actual[:16], autojunk=False).ratio() >= 0.90:
            return NONE
    return UNKNOWN

class Reader:
    def __init__(self,path):
        from pywhispercpp.model import Model
        with open(path,'rb') as f:
            if hashlib.file_digest(f,'sha256').hexdigest() != MODEL_SHA256:
                raise ValueError('model mismatch')
        self.m=Model(str(Path(path).resolve()),language='ja',n_threads=4,no_context=True,
                     print_progress=False,print_realtime=False,redirect_whispercpp_logs_to=None,
                     temperature_inc=0.0)
    def hear(self,path):
        import numpy as np
        p=Path(path).resolve(strict=True)
        if not p.is_file() or p.suffix.lower()!='.wav':
            raise ValueError('WAV required')
        raw=subprocess.check_output(['ffmpeg','-nostdin','-loglevel','error','-protocol_whitelist','file',
            '-f','wav','-i',str(p),'-t','12','-ar','16000','-ac','1','-f','f32le','-'],timeout=15)
        x=np.frombuffer(raw,dtype=np.float32).copy()
        if len(x)<16000 or np.max(np.abs(x))<0.001:
            return ''
        return ''.join(s.text for s in self.m.transcribe(x))

def check(reader, wav, script):
    try:
        return judge(script,reader.hear(wav))
    except Exception:
        return UNKNOWN

def notify_once(rows,send):
    flagged=[f'{i} {state}' for i,state in enumerate(rows,1) if state in (ALERT,REVIEW)]
    if not flagged:
        return '通知対象なし'
    try:
        return '送信成功' if send('【AIニュース音声確認】\n'+'\n'.join('Part '+s for s in flagged)) else '通知失敗'
    except Exception:
        return '通知失敗'

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('model')
    parser.add_argument('folder',type=Path)
    args=parser.parse_args()
    files=sorted(args.folder.glob('*_part*.wav'),key=lambda p:int(re.search(r'_part(\d+)\.wav$',p.name)[1]) if re.search(r'_part(\d+)\.wav$',p.name) else 0)
    if not files:
        parser.error('No part WAV files')
    try:
        reader=Reader(args.model)
    except Exception as exc:
        print(UNKNOWN,type(exc).__name__)
        raise SystemExit(2)
    for wav in files:
        try:
            script=Path(str(wav)+'.tts.txt').read_text(encoding='utf-8-sig')
            state=check(reader,wav,script)
        except Exception:
            state=UNKNOWN
        print(wav.name,state,flush=True)
