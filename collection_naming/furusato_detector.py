"""ふるさと納税の返礼品の判別"""
import re

from collection_naming.models import ItemRow


def is_furusato(row: ItemRow, name_patterns: list[str], shop_regex: str) -> bool:
    """商品名にふるさと納税の表記があるか、ショップコードが自治体ショップの形式なら True"""
    if any(pattern and pattern in row.item_name for pattern in name_patterns):
        return True
    shop_code = row.shop_code or row.item_code.split(':', 1)[0]
    return bool(shop_regex and shop_code and re.search(shop_regex, shop_code))
