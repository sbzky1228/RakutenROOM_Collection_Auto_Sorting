"""LINE通知（Messaging API のプッシュメッセージ）の本文作成と送信"""
import requests

from collection_naming.config import Settings
from collection_naming.models import STATUS_SUCCESS, RunSummary

PUSH_URL = 'https://api.line.me/v2/bot/message/push'
TIMEOUT_SEC = 10
EXAMPLE_NAME_LENGTH = 30
MESSAGE_MAX_LENGTH = 5000
TITLE = '【楽天ROOM コレクション名付与】'


def build_message(summary: RunSummary, max_new_collections: int = 10) -> str:
    """実行結果の通知文を作る"""
    count_label = '書き込む予定の件数' if summary.dry_run else 'コレクション名を書き込んだ件数'
    new_collections = summary.new_collections()

    lines = [
        ('【ドライラン】' if summary.dry_run else '') + TITLE,
        f"{summary.run_at.strftime('%Y/%m/%d %H:%M')} 実行",
        '',
        f'実行結果：{summary.status}',
    ]
    if summary.status != STATUS_SUCCESS and summary.status_reason:
        lines.append(f'理由：{summary.status_reason[:200]}')
    lines.append(f'{count_label}：{len(summary.effective)}件')

    if new_collections:
        lines.append(f'新規コレクション名：あり（{len(new_collections)}件）')
        lines.append('')
        for name, rows in list(new_collections.items())[:max_new_collections]:
            lines.append(f'・{name}')
            lines.append(f'  例：{rows[0].clean_name[:EXAMPLE_NAME_LENGTH]}')
        rest = len(new_collections) - max_new_collections
        if rest > 0:
            lines.append(f'ほか{rest}件（レポート参照）')
    else:
        lines.append('新規コレクション名：なし')

    if summary.report_path:
        lines += ['', f'詳細：{summary.report_path}']
    return '\n'.join(lines)[:MESSAGE_MAX_LENGTH]


def build_test_message() -> str:
    return f'{TITLE}\nテスト通知です。この通知が届いていれば、LINE通知の設定は完了しています。'


def send(message: str, settings: Settings, post=requests.post) -> tuple[bool, str]:
    """
    プッシュメッセージを送る。失敗したら1回だけ再試行する。例外は外に出さない

    Returns:
        (送信できたか, 失敗した理由)
    """
    if not settings.line_channel_access_token or not settings.line_user_id:
        return False, '.env に LINE_CHANNEL_ACCESS_TOKEN と LINE_USER_ID が設定されていません'

    headers = {
        'Authorization': f'Bearer {settings.line_channel_access_token}',
        'Content-Type': 'application/json',
    }
    body = {'to': settings.line_user_id, 'messages': [{'type': 'text', 'text': message}]}

    error = ''
    for _ in range(2):
        try:
            response = post(PUSH_URL, headers=headers, json=body, timeout=TIMEOUT_SEC)
            if response.status_code == 200:
                return True, ''
            error = f'HTTP {response.status_code}: {response.text[:200]}'
        except requests.RequestException as e:
            error = f'{type(e).__name__}'  # 例外の文面にはURLなどが入るため、種類だけ残す
    return False, error
