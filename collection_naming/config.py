"""
設定の読み込み

- しきい値やタブ名などは config.yaml（プロジェクト直下）で変えられる。書いていない項目は下の初期値を使う
- スプレッドシートのID、サービスアカウントの鍵、LINEのトークンとユーザーIDは .env で管理する
"""
import os
from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# .env でだけ指定する項目（config.yaml に書いても読まない）
_ENV_ONLY = ('spreadsheet_id', 'service_account_path', 'line_channel_access_token', 'line_user_id')


@dataclass
class Settings:
    base_dir: Path = BASE_DIR

    # --- .env ---
    spreadsheet_id: str = ''
    service_account_path: str = ''
    line_channel_access_token: str = ''
    line_user_id: str = ''

    # --- config.yaml ---
    sheet_name: str = 'リスト'
    rules_sheet_name: str = '仕分けルール'
    log_sheet_name: str = '仕分けログ'
    claude_command: str = 'claude'
    claude_model: str = 'sonnet'
    claude_batch_size: int = 50
    claude_timeout_sec: int = 600
    examples_per_collection: int = 5
    review_confidence: float = 0.7
    max_collection_name_length: int = 50
    non_item_contains: list[str] = field(default_factory=lambda: ['お探しのページが見つかりません'])
    non_item_prefixes: list[str] = field(default_factory=lambda: ['楽天市場 |', '楽天市場｜'])
    keyword_stopwords: list[str] = field(default_factory=lambda: [
        '送料無料', '公式', '楽天1位', 'ポイント', 'クーポン', 'セット', 'おしゃれ', '人気', 'ランキング',
        '日本製', 'ふるさと納税', '返礼品', '楽天', '正規品', '限定', 'あす楽', '新品', '即納', '最安値',
    ])
    furusato_collection: str = 'ふるさと納税で頼んでよかった返礼品｜食材から日用品まで'
    furusato_name_patterns: list[str] = field(default_factory=lambda: ['【ふるさと納税】', 'ふるさと納税'])
    furusato_shop_regex: str = r'^f\d{6}-'
    line_notify_enabled: bool = True
    line_max_new_collections: int = 10

    @property
    def reports_dir(self) -> Path:
        return self.base_dir / 'reports'

    @property
    def logs_dir(self) -> Path:
        return self.base_dir / 'logs'


def load_settings(base_dir: Path = BASE_DIR) -> Settings:
    """config.yaml と .env から設定を作る。config.yaml に知らない項目や型の違う値があれば ValueError"""
    settings = Settings(base_dir=base_dir)
    by_name = {f.name: f for f in fields(Settings)}

    config_path = base_dir / 'config.yaml'
    if config_path.exists():
        data = yaml.safe_load(config_path.read_text(encoding='utf-8')) or {}
        if not isinstance(data, dict):
            raise ValueError('config.yaml は「キー: 値」の形式で書いてください')
        for key, value in data.items():
            name = str(key).lower()
            if name in _ENV_ONLY:
                raise ValueError(f'{key} は config.yaml ではなく .env に書いてください')
            if name not in by_name or name == 'base_dir':
                raise ValueError(f'config.yaml に不明な項目があります: {key}')
            expected = type(getattr(settings, name))
            if expected is float and isinstance(value, int) and not isinstance(value, bool):
                value = float(value)
            if type(value) is not expected:
                raise ValueError(f'config.yaml の {key} は {expected.__name__} で指定してください')
            if expected is list:
                value = [str(v) for v in value]
            setattr(settings, name, value)

    return apply_env(settings)


def apply_env(settings: Settings) -> Settings:
    """.env の値を設定に入れる（config.yaml が読めないときも、失敗を通知できるよう単独で呼べる）"""
    base_dir = settings.base_dir
    load_dotenv(base_dir / '.env')
    settings.spreadsheet_id = os.getenv('SPREADSHEET_ID', '').strip()
    settings.line_channel_access_token = os.getenv('LINE_CHANNEL_ACCESS_TOKEN', '').strip()
    settings.line_user_id = os.getenv('LINE_USER_ID', '').strip()
    key_path = os.getenv('SERVICE_ACCOUNT_PATH', '').strip()
    if key_path and not Path(key_path).is_absolute():
        key_path = str((base_dir / key_path).resolve())  # 相対パスはプロジェクト直下から
    settings.service_account_path = key_path
    return settings
