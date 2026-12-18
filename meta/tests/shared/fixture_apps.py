# -*- coding: utf-8 -*-
"""测试夹具应用（原 apps/warehouse、apps/tms demo 包）的装载辅助。

真实产品目录 apps/ 仅保留 hello_world；PoC 2/4 所需的 warehouse/tms
作为测试夹具放在 meta/tests/fixtures/apps/，测试时复制到临时 apps 根目录
并通过 patch get_apps_root 生效，避免污染产品目录。
"""
import importlib
import shutil
from contextlib import contextmanager
from pathlib import Path

FIXTURE_APPS_DIR = Path(__file__).resolve().parents[1] / 'fixtures' / 'apps'
REPO_APPS_DIR = Path(__file__).resolve().parents[3] / 'apps'
_IGNORE = shutil.ignore_patterns('__pycache__', '*.pyc', '.cache')
_PATCH_MODULES = (
    'meta.core.app_loader',
    'meta.core.app_registry',
    'meta.core.app_installer',
    'meta.core.app_package',
)


def stage_test_apps(dest, app_ids):
    """把指定应用（夹具优先，其次真实 apps/）复制到 dest 并返回 dest。"""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    for app_id in app_ids:
        src = FIXTURE_APPS_DIR / app_id
        if not src.is_dir():
            src = REPO_APPS_DIR / app_id
        target = dest / app_id
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(src, target, ignore=_IGNORE)
    return dest


@contextmanager
def override_apps_root(root):
    """在上下文内让 get_apps_root() 返回临时应用根目录。"""
    root = Path(root)
    saved = []
    for name in _PATCH_MODULES:
        mod = importlib.import_module(name)
        if hasattr(mod, 'get_apps_root'):
            saved.append((mod, mod.get_apps_root))
            mod.get_apps_root = lambda: root
    try:
        yield root
    finally:
        for mod, original in saved:
            mod.get_apps_root = original
