"""ルールの安全チェック（登録時）と自動無効化（実行の最初）"""
import re
from dataclasses import replace

from collection_naming.models import Decision, ItemRow, Rule
from collection_naming.name_cleaner import normalize_text
from collection_naming.name_normalizer import normalize
from collection_naming.rule_engine import rule_matches

_RULE_ID = re.compile(r'^R(\d+)$')


def disable_conflicts(rules: list[Rule], rows: list[ItemRow]) -> tuple[list[Rule], list[Rule]]:
    """
    既存データ（人の手修正を含む）と矛盾する有効なルールを無効にする

    Args:
        rules: 全ルール
        rows: CollectionName が入っている行（ふるさと納税の行は呼び出し側で除いておく）
    Returns:
        (無効化を反映した全ルール, 今回無効にしたルール)
    """
    updated, disabled = [], []
    for rule in rules:
        conflict = None
        if rule.enabled:
            for row in rows:
                if (row.collection_name and rule_matches(rule, row)
                        and normalize(row.collection_name) != normalize(rule.collection_name)):
                    conflict = row
                    break
        if conflict is None:
            updated.append(rule)
            continue
        note = f'自動無効化: 行{conflict.row_number}（{conflict.item_code}）が「{conflict.collection_name}」のため'
        rule = replace(rule, enabled=False, note=f'{rule.note} / {note}' if rule.note else note)
        updated.append(rule)
        disabled.append(rule)
    return updated, disabled


def next_rule_number(rules: list[Rule]) -> int:
    numbers = [int(m.group(1)) for rule in rules if (m := _RULE_ID.match(rule.rule_id))]
    return max(numbers, default=0) + 1


def make_rules(decisions: list[Decision], rows_by_number: dict[int, ItemRow], existing_rows: list[ItemRow],
               all_decisions: list[Decision], rules: list[Rule], stopwords: list[str],
               created_at: str, source: str = 'claude') -> list[Rule]:
    """
    Claude Code の判定から、辞書に登録するルールを作る

    Args:
        decisions: ルールのもとにする判定（Claude Code が決めたもの）
        rows_by_number: 行番号 → 行
        existing_rows: CollectionName が入っている既存の行（ふるさと納税の行を除く）
        all_decisions: 今回の実行で採用したすべての判定（キーワードの矛盾チェック用）
        rules: 登録済みの全ルール（無効なものも含む）
    """
    registered = {(r.rule_type, normalize_text(r.key), normalize(r.collection_name)) for r in rules}
    active_keys = {(r.rule_type, normalize_text(r.key)) for r in rules if r.enabled}
    stop = {normalize_text(word) for word in stopwords}
    this_run = [(rows_by_number[d.row_number], d.collection_name)
                for d in all_decisions if d.row_number in rows_by_number]
    number = next_rule_number(rules)
    new_rules: list[Rule] = []

    def consistent(rule_type: str, key: str, collection: str, need_existing: bool) -> bool:
        """キーに当てはまる既存の行・今回の判定が、すべて同じコレクションか"""
        probe = Rule('', rule_type, key, collection, True)
        target = normalize(collection)
        hits = [row for row in existing_rows if rule_matches(probe, row)]
        if need_existing and not hits:
            return False
        if any(normalize(row.collection_name) != target for row in hits):
            return False
        return all(normalize(name) == target for row, name in this_run if rule_matches(probe, row))

    def add(rule_type: str, key: str, collection: str, need_existing: bool = False):
        nonlocal number
        identity = (rule_type, normalize_text(key))
        if not key or identity in active_keys or identity + (normalize(collection),) in registered:
            return  # 同じキーの有効なルールがある／同じ内容を登録済み（人が無効にしたものを復活させない）
        if not consistent(rule_type, key, collection, need_existing):
            return
        new_rules.append(Rule(f'R{number:04d}', rule_type, key, collection, True, source, created_at))
        number += 1
        active_keys.add(identity)

    for decision in decisions:
        row = rows_by_number.get(decision.row_number)
        if row is None:
            continue
        add('item_code', row.item_code, decision.collection_name)
        if row.series_key:
            add('series', row.series_key, decision.collection_name)
        for keyword in decision.keyword_candidates:
            keyword = keyword.strip()
            word = normalize_text(keyword)
            if len(word) < 2 or word in stop or word not in normalize_text(row.clean_name):
                continue
            add('keyword', keyword, decision.collection_name, need_existing=True)
    return new_rules


def make_seed_rules(existing_rows: list[ItemRow], rules: list[Rule], created_at: str) -> list[Rule]:
    """既存の行から初回の辞書（item_code と series）を作る。同じキーが別のコレクションにまたがるものは作らない"""
    decisions = [
        Decision(row.item_code, row.row_number, row.collection_name, 'rule', None, False, 1.0, 'seed')
        for row in existing_rows
    ]
    rows_by_number = {row.row_number: row for row in existing_rows}
    return make_rules(decisions, rows_by_number, existing_rows, decisions, rules, [], created_at, source='seed')
