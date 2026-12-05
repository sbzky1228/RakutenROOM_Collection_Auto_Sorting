"""
エントリーポイント

    python -m cli.name_collections --seed         導入時に一度だけ。既存データから辞書を作る
    python -m cli.name_collections --dry-run      判定とレポートだけ（シートに書き込まない）
    python -m cli.name_collections                本実行
    python -m cli.name_collections --no-notify    LINE通知を送らずに実行
    python -m cli.name_collections --test-notify  判定をせず、LINEにテストメッセージだけ送る
"""
import argparse
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from collection_naming import line_notifier, service
from collection_naming.config import Settings, apply_env, load_settings
from collection_naming.models import STATUS_FAILED, RunSummary
from repository.sheets_repo import SheetsRepo

LOCK_STALE_SEC = 2 * 60 * 60  # これより古いロックは、異常終了の残りとみなして無視する
logger = logging.getLogger('collection_naming')


def _setup_logging(logs_dir: Path):
    logs_dir.mkdir(parents=True, exist_ok=True)
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='replace')  # cp932のコンソールで表示できない文字があっても止めない
    formatter = logging.Formatter('[%(asctime)s] [%(levelname)s] %(message)s', '%Y-%m-%d %H:%M:%S')
    handlers = [
        logging.StreamHandler(sys.stdout),
        RotatingFileHandler(logs_dir / 'collection_naming_detail.log', maxBytes=1_000_000,
                            backupCount=5, encoding='utf-8'),
    ]
    logger.setLevel(logging.INFO)
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)


def acquire_lock(path: Path) -> bool:
    """ロックファイルを作る。すでに別の実行が動いていれば False"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and time.time() - path.stat().st_mtime > LOCK_STALE_SEC:
        path.unlink(missing_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, 'w') as f:
        f.write(str(os.getpid()))
    return True


def _test_notify(settings: Settings) -> int:
    ok, error = line_notifier.send(line_notifier.build_test_message(), settings)
    if ok:
        logger.info('LINEにテストメッセージを送りました')
        return 0
    logger.error('LINEにテストメッセージを送れませんでした: %s', error)
    return 1


def _config_error(error: Exception, notify: bool) -> int:
    """config.yaml が読めなかったことをログに残し、無人実行でも気づけるようLINEにも送る"""
    settings = apply_env(Settings())
    _setup_logging(settings.logs_dir)
    reason = f'設定を読み込めません: {error}'
    logger.error(reason)
    if notify:
        summary = RunSummary(run_at=service.now_jst(), status=STATUS_FAILED, status_reason=reason)
        ok, send_error = line_notifier.send(line_notifier.build_message(summary), settings)
        if not ok:
            logger.warning('LINE通知を送れませんでした: %s', send_error)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='楽天ROOM コレクション名 自動付与')
    parser.add_argument('--seed', action='store_true', help='既存データから辞書を作る（導入時に一度だけ）')
    parser.add_argument('--dry-run', action='store_true', help='判定とレポートだけ行い、シートに書き込まない')
    parser.add_argument('--no-notify', action='store_true', help='LINE通知を送らない')
    parser.add_argument('--test-notify', action='store_true', help='LINEにテストメッセージだけ送る')
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
    except Exception as e:
        return _config_error(e, notify=not (args.no_notify or args.seed))
    _setup_logging(settings.logs_dir)

    if args.test_notify:
        return _test_notify(settings)

    lock_path = settings.logs_dir / 'collection_naming.lock'
    if not acquire_lock(lock_path):
        logger.warning('すでに別の実行が動いているため終了します（%s）', lock_path)
        return 0
    try:
        def repo_factory():
            return SheetsRepo.connect(settings)

        if args.seed:
            try:
                rules = service.seed(settings, repo_factory, dry_run=args.dry_run)
            except Exception as e:
                logger.error('辞書を作れませんでした: %s', e)
                return 1
            counts = {t: sum(1 for r in rules if r.rule_type == t) for t in ('item_code', 'series')}
            logger.info('辞書に%s: item_code %d件、series %d件',
                        '登録する予定（ドライランのため未登録）' if args.dry_run else '登録しました',
                        counts['item_code'], counts['series'])
            return 0

        summary = service.run(settings, repo_factory, dry_run=args.dry_run, notify=not args.no_notify)
        if summary.report_path:
            logger.info('レポート: %s', settings.base_dir / summary.report_path)
        return 1 if summary.status == STATUS_FAILED else 0
    finally:
        lock_path.unlink(missing_ok=True)


if __name__ == '__main__':
    sys.exit(main())
