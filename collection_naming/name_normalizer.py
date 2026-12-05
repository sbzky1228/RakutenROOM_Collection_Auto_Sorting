"""コレクション名の正規化と重複統合"""
import unicodedata
from dataclasses import replace

from collection_naming.models import Decision


def normalize(name: str) -> str:
    """全角半角の統一、空白・記号の除去、小文字化をした比較用の名前"""
    text = unicodedata.normalize('NFKC', name or '').lower()
    key = ''.join(ch for ch in text if ch.isalnum())
    # 記号だけの名前は、空白を除いただけの形で比べる（別々の名前が「空」として同じとみなされないように）
    return key or ''.join(text.split())


def unify(decisions: list[Decision], collections: list[str]) -> list[Decision]:
    """
    コレクション名の表記をそろえる
    - 正規化して既存と一致する名前は、既存の表記に置き換えて既存扱いにする
    - 既存にない名前は新規扱いにし、同じ回に表記違いで出たものは最初の表記にまとめる
    """
    existing = {}
    for name in collections:
        existing.setdefault(normalize(name), name)

    new_names: dict[str, str] = {}
    result = []
    for decision in decisions:
        key = normalize(decision.collection_name)
        if key in existing:
            result.append(replace(decision, collection_name=existing[key], is_new_collection=False))
        else:
            name = new_names.setdefault(key, decision.collection_name.strip())
            result.append(replace(decision, collection_name=name, is_new_collection=True))
    return result
