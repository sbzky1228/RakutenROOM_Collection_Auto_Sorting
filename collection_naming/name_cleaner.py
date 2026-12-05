"""商品名の整形と、シリーズ名の抽出"""
import re
import unicodedata

_MARKET_PREFIX = '【楽天市場】'
_STORE_PREFIXES = ('楽天ブックス:', '楽天Kobo電子書籍ストア:')

_BRACKETS = re.compile(r'【[^】]*】')
_AUTHOR_PART = re.compile(r'\s+-\s+.*$')
# 末尾の巻数（上から順に試す）
_VOLUME_PATTERNS = (
    re.compile(r'\s*[(（]\s*第?\d{1,3}巻?\s*[)）]$'),   # (1) （1） (第1巻)
    re.compile(r'\s*第\d{1,3}巻$'),                      # 第1巻
    re.compile(r'\s*\d{1,3}巻$'),                        # 1巻
    re.compile(r'\s+\d{1,3}$'),                          # 末尾の「 1」（空白で区切られたものだけ）
    re.compile(r'\s*[(（]\s*[上中下]\s*[)）]$'),         # (上) （下）
    re.compile(r'\s+[上中下]巻?$'),                      # 「 上」「 下巻」
)


def normalize_text(text: str) -> str:
    """比較用に、全角半角と大文字小文字の違いをなくす"""
    return unicodedata.normalize('NFKC', text or '').lower()


def clean(item_name: str) -> str:
    """
    商品名（ページタイトル）から、商品名以外の部分を除く

    例）【楽天市場】貝印 ターナー：キッチン雑貨のお店 ⇒ 貝印 ターナー
        楽天ブックス: カグラバチ 11 - 外薗健 - 4970000000000 ⇒ カグラバチ 11 - 外薗健 - 4970000000000
    """
    name = (item_name or '').strip()
    if name.startswith(_MARKET_PREFIX):
        name = name[len(_MARKET_PREFIX):].strip()
        # 「：ショップ名」が付くのは楽天市場のページタイトルだけ。本の題名の「：」は残す
        last_colon = name.rfind('：')
        if last_colon > 0:
            name = name[:last_colon].strip()

    for prefix in _STORE_PREFIXES:
        if name.startswith(prefix):
            name = name[len(prefix):].strip()
            break
    return name


def series_key(clean_name: str) -> str | None:
    """
    整形済みの商品名から、シリーズ名（作品名から巻数を除いたもの）を作る
    巻数が見つからなければシリーズ物ではないとみなして None を返す
    """
    name = unicodedata.normalize('NFKC', clean_name or '')
    name = _BRACKETS.sub(' ', name)
    name = _AUTHOR_PART.sub('', name)
    name = ' '.join(name.split())

    for pattern in _VOLUME_PATTERNS:
        if pattern.search(name):
            key = pattern.sub('', name).strip()
            return key or None
    return None


def is_book(item_name: str) -> bool:
    """楽天ブックス・楽天Koboの本か（ページタイトルの先頭で判断する）"""
    name = (item_name or '').strip()
    if name.startswith(_MARKET_PREFIX):
        name = name[len(_MARKET_PREFIX):].strip()
    return name.startswith(_STORE_PREFIXES)


def book_series_key(item_name: str) -> str | None:
    """
    本のシリーズ名。本以外は None
    （「スニーカー 25」「Tシャツ 160」のようなサイズの数字を巻数と取り違えないよう、本に限る）
    """
    return series_key(clean(item_name)) if is_book(item_name) else None
