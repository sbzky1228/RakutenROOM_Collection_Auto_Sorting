"""データクラス"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

STATUS_SUCCESS = '成功'
STATUS_PARTIAL = '一部未処理'
STATUS_FAILED = '失敗'


@dataclass(frozen=True)
class ItemRow:
    """「リスト」シートの1行"""
    row_number: int          # シート上の行番号（1始まり、見出しは1行目）
    shop_code: str
    item_code: str
    item_name: str           # 整形前
    clean_name: str          # 整形後
    series_key: str | None
    collection_name: str     # 空欄なら ""


@dataclass(frozen=True)
class Rule:
    """「仕分けルール」タブの1行"""
    rule_id: str
    rule_type: Literal['item_code', 'series', 'keyword']
    key: str
    collection_name: str
    enabled: bool
    source: str = 'claude'   # claude / manual / seed
    created_at: str = ''
    note: str = ''
    row_number: int = 0      # 「仕分けルール」タブ上の行番号（まだシートにないルールは 0）


@dataclass(frozen=True)
class Decision:
    """1行に対する判定結果"""
    item_code: str
    row_number: int
    collection_name: str
    method: Literal['furusato', 'rule', 'claude']
    rule_id: str | None
    is_new_collection: bool
    confidence: float        # furusato・rule は 1.0
    reason: str
    keyword_candidates: tuple[str, ...] = ()


@dataclass
class RunSummary:
    """1回の実行の結果（レポートとLINE通知のもと）"""
    run_at: datetime
    dry_run: bool = False
    status: str = STATUS_SUCCESS
    status_reason: str = ''
    targets: list[ItemRow] = field(default_factory=list)
    excluded: list[tuple[ItemRow, str]] = field(default_factory=list)        # 対象外の行と理由
    decisions: list[Decision] = field(default_factory=list)                  # 採用した判定
    written: list[Decision] = field(default_factory=list)                    # 実際に書き込んだ判定
    not_written: list[tuple[ItemRow, str]] = field(default_factory=list)     # 書き込まなかった対象行と理由
    claude_status: str = '呼び出しなし'
    claude_available: bool = True
    added_rules: list[Rule] = field(default_factory=list)
    disabled_rules: list[Rule] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    report_path: str = ''
    rows_by_number: dict[int, ItemRow] = field(default_factory=dict)

    @property
    def effective(self) -> list[Decision]:
        """件数や新規コレクション名の集計に使う判定（ドライランは書き込む予定のもの）"""
        return self.decisions if self.dry_run else self.written

    def new_collections(self) -> dict[str, list[ItemRow]]:
        """新規コレクション名ごとの、付けた商品"""
        result: dict[str, list[ItemRow]] = {}
        for decision in self.effective:
            if decision.is_new_collection and decision.row_number in self.rows_by_number:
                result.setdefault(decision.collection_name, []).append(self.rows_by_number[decision.row_number])
        return result
