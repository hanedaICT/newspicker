import json,os,sys
from pathlib import Path
from check_episode import report

def deliver(path,run,enabled,send):
    try:
        msg=report(json.loads(Path(path).read_text(encoding='utf-8')),run)
    except (ValueError,KeyError,TypeError,OSError):
        if not str(run).isdigit():
            raise ValueError('run ID')
        msg=f'【AIニュース 音声検査未完了】診断結果を確認できません。配信元の実行ID {run}'
    if not msg:
        return '通知対象なし'
    print(msg)
    if not enabled:
        return '試行モード・送信なし'
    try:
        if send(msg):
            return '送信成功'
    except Exception:
        pass
    raise RuntimeError('Discord通知失敗（自動再送なし）') from None

if __name__=='__main__':
    def sender(text):
        from scripts.discord_notify import send_discord_message
        return send_discord_message(text)
    print(deliver(sys.argv[1],os.environ['SOURCE_RUN'],os.getenv('NOTIFY')=='true',sender))
