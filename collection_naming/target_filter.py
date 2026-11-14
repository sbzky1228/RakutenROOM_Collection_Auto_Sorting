"""対象行（商品情報があり CollectionName が空欄の行）の抽出"""
from collection_naming.models import ItemRow

_MARKET_PREFIX = '【楽天市場】'


def _non_item_reason(row: ItemRow, contains: list[str], prefixes: list[str]) -> str | None:
    if not row.item_code or not row.item_name.strip():
        return '商品情報がない（ItemCode または ItemName が空）'

    name = row.item_name.strip()
    for text in contains:
        if text and text in name:
            return f'商品ページではない（「{text}」を含む）'

    # ショップのトップページのタイトル形式。「【楽天市場】」が付いている場合も同じ扱いにする
    body = name[len(_MARKET_PREFIX):].strip() if name.startswith(_MARKET_PREFIX) else name
    for prefix in prefixes:
        if prefix and (name.startswith(prefix) or body.startswith(prefix)):
            return f'商品ページではない（「{prefix}」で始まる）'
    return None


def select(rows: list[ItemRow], contains: list[str], prefixes: list[str]
           ) -> tuple[list[ItemRow], list[tuple[ItemRow, str]]]:
    """
    CollectionName が空欄の行を、対象行と対象外の行（理由つき）に分ける
    CollectionName に値がある行はどちらにも含めない
    """
    targets: list[ItemRow] = []
    excluded: list[tuple[ItemRow, str]] = []
    for row in rows:
        if row.collection_name.strip():
            continue
        if not row.item_code and not row.item_name.strip():
            continue  # 完全な空行
        reason = _non_item_reason(row, contains, prefixes)
        if reason:
            excluded.append((row, reason))
        else:
            targets.append(row)
    return targets, excluded
