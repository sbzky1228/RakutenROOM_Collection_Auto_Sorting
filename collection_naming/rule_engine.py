"""ルール辞書の評価（item_code → series → keyword）"""
from collection_naming.models import Decision, ItemRow, Rule
from collection_naming.name_cleaner import normalize_text
from collection_naming.name_normalizer import normalize


def rule_matches(rule: Rule, row: ItemRow) -> bool:
    """ルールのキーが行に当てはまるか（有効・無効は見ない）"""
    if not rule.key:
        return False
    if rule.rule_type == 'item_code':
        return row.item_code == rule.key
    if rule.rule_type == 'series':
        return row.series_key is not None and normalize_text(row.series_key) == normalize_text(rule.key)
    if rule.rule_type == 'keyword':
        return normalize_text(rule.key) in normalize_text(row.clean_name)
    return False


def _decision(row: ItemRow, rule: Rule) -> Decision:
    return Decision(
        item_code=row.item_code,
        row_number=row.row_number,
        collection_name=rule.collection_name,
        method='rule',
        rule_id=rule.rule_id,
        is_new_collection=False,
        confidence=1.0,
        reason=f'辞書 {rule.rule_type}「{rule.key}」',
    )


def match(row: ItemRow, rules: list[Rule]) -> Decision | None:
    """
    有効なルールでコレクション名を決める。決まらなければ None
    keyword は、一致したルールがすべて同じコレクションを指すときだけ採用する
    """
    enabled = [rule for rule in rules if rule.enabled and rule.collection_name]

    for rule_type in ('item_code', 'series'):
        for rule in enabled:
            if rule.rule_type == rule_type and rule_matches(rule, row):
                return _decision(row, rule)

    hits = [rule for rule in enabled if rule.rule_type == 'keyword' and rule_matches(rule, row)]
    if hits and len({normalize(rule.collection_name) for rule in hits}) == 1:
        return _decision(row, hits[0])
    return None
