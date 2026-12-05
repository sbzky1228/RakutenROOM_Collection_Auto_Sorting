"""実行レポート（Markdown）の出力"""
from pathlib import Path

from collection_naming.models import RunSummary

NAME_LENGTH = 50


def _cell(text: str) -> str:
    """表のセルに入れられるよう、区切り文字と改行をなくす"""
    return str(text).replace('|', '｜').replace('\n', ' ')


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    if not rows:
        return ['なし', '']
    lines = ['| ' + ' | '.join(header) + ' |', '| ' + ' | '.join('---' for _ in header) + ' |']
    lines += ['| ' + ' | '.join(_cell(value) for value in row) + ' |' for row in rows]
    return lines + ['']


def build(summary: RunSummary, review_confidence: float) -> str:
    """4.8 の順でレポートの本文を作る"""
    rows = summary.rows_by_number

    def name_of(row_number: int) -> str:
        return rows[row_number].clean_name[:NAME_LENGTH] if row_number in rows else ''

    by_method = {method: sum(1 for d in summary.decisions if d.method == method)
                 for method in ('furusato', 'rule', 'claude')}
    title = '楽天ROOM コレクション名付与 実行レポート' + ('（ドライラン）' if summary.dry_run else '')
    lines = [f'# {title}', '', f"実行日時：{summary.run_at.strftime('%Y/%m/%d %H:%M')}", '']

    if not summary.claude_available:
        lines += [
            '> **⚠ Claude Code が使えませんでした。** 辞書とふるさと納税の判別で決まる分だけを処理しています。',
            f'> 理由：{summary.claude_status}',
            '> `claude` を起動してログインし直してから、もう一度実行してください。',
            '',
        ]

    lines += ['## 1. サマリ', '']
    lines += _table(['項目', '値'], [
        ['実行結果', summary.status + (f'（{summary.status_reason}）' if summary.status_reason else '')],
        ['対象件数', f'{len(summary.targets)}件'],
        ['ふるさと納税の判別で決まった件数', f"{by_method['furusato']}件"],
        ['辞書で決まった件数', f"{by_method['rule']}件"],
        ['Claude Code で決まった件数', f"{by_method['claude']}件"],
        ['書き込み件数', 'ドライランのため0件' if summary.dry_run else f'{len(summary.written)}件'],
        ['書き込まなかった件数', f'{len(summary.not_written)}件'],
        ['Claude Code の状態', summary.claude_status],
    ])

    lines += ['## 2. 新しく付けたコレクション名', '']
    new_collections = summary.new_collections()
    if new_collections:
        for name, items in new_collections.items():
            lines.append(f'### {name}')
            lines += [f'- 行{item.row_number} {item.clean_name[:NAME_LENGTH]}' for item in items]
            lines.append('')
    else:
        lines += ['なし', '']

    lines += [f'## 3. 事後確認（確信度{review_confidence}未満）', '']
    lines += _table(['行', '商品', '付けた名前', '確信度', '理由'], [
        [d.row_number, name_of(d.row_number), d.collection_name, f'{d.confidence:.2f}', d.reason]
        for d in summary.effective if d.confidence < review_confidence
    ])

    lines += ['## 4. 対象外の行（商品情報がない行）', '']
    lines += _table(['行', 'ItemCode', 'ItemName', '理由'], [
        [row.row_number, row.item_code, row.item_name[:NAME_LENGTH], reason] for row, reason in summary.excluded
    ])

    lines += ['## 5. 書き込まなかった行', '']
    lines += _table(['行', '商品', '理由'], [
        [row.row_number, row.clean_name[:NAME_LENGTH], reason] for row, reason in summary.not_written
    ])

    suffix = '（ドライランのため未登録）' if summary.dry_run else ''
    lines += ['## 6. 追加・無効化したルール', '', f'### 追加{suffix}', '']
    lines += _table(['rule_id', '種類', 'キー', 'コレクション名'], [
        [r.rule_id, r.rule_type, r.key, r.collection_name] for r in summary.added_rules
    ])
    lines += [f'### 無効化{suffix}', '']
    lines += _table(['rule_id', '種類', 'キー', 'コレクション名', '理由'], [
        [r.rule_id, r.rule_type, r.key, r.collection_name, r.note] for r in summary.disabled_rules
    ])

    lines += ['## 判定の一覧', '']
    lines += _table(['行', '商品', 'コレクション名', '方法', '確信度', '理由'], [
        [d.row_number, name_of(d.row_number), d.collection_name, d.method, f'{d.confidence:.2f}', d.reason]
        for d in summary.decisions
    ])

    if summary.errors:
        lines += ['## エラー・警告', ''] + [f'- {_cell(error)}' for error in summary.errors] + ['']
    return '\n'.join(lines)


def relative_path(summary: RunSummary) -> str:
    return f"reports/{summary.run_at.strftime('%Y%m%d_%H%M')}.md"


def assign_path(summary: RunSummary, base_dir: Path) -> str:
    """
    レポートの出力先を決めて summary.report_path に入れる
    同じ分に2回実行したときは、前のレポートを上書きしないよう _2、_3… を付ける
    """
    base = relative_path(summary)
    path, number = base, 2
    while (base_dir / path).exists():
        path = base.replace('.md', f'_{number}.md')
        number += 1
    summary.report_path = path
    return path


def write(summary: RunSummary, base_dir: Path, review_confidence: float) -> Path:
    """summary.report_path（未設定なら reports/YYYYMMDD_HHMM.md）に出力する"""
    path = base_dir / (summary.report_path or relative_path(summary))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build(summary, review_confidence), encoding='utf-8')
    return path
