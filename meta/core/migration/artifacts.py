# -*- coding: utf-8 -*-
"""迁移工件落盘（spec FR-009 / M2-10）。

约定:
  · 目录 `.runtime/migration/<tenant_id>/<run_key>/`，租户隔离；
  · `task_runs.result` 只存指针（name/path/sha256/size），大文本不进表；
  · 组件（租户、run_key、文件名）一律消毒，拒绝路径穿越；
  · 默认保留 `days=30` 天，按 run_key 目录整体清理。
"""

import hashlib
import json
import logging
import os
import re
import shutil
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

#: 路径组件中的非法字符（含分隔符、Windows 保留字符、空白）。
_UNSAFE = re.compile(r'[\\/:*?"<>|\s]+')


def _safe_component(value: Any, fallback: str = '_') -> str:
    """消毒单个路径组件：去穿越、替换非法字符、空值兜底。"""
    text = str(value if value is not None else '')
    text = text.replace('..', '')
    text = _UNSAFE.sub('_', text).strip(' ._')
    if not text or text in ('.', '..'):
        return fallback
    return text


class ArtifactStore:
    """按租户 + run_key 存放迁移工件的本地目录实现。"""

    def __init__(self, root: Optional[str] = None):
        self.root = root or os.path.join(os.getcwd(), '.runtime', 'migration')

    # ── 路径 ──────────────────────────────────────────────────────────────
    def path_for(self, tenant_id: Any, run_key: Any) -> str:
        """返回 `<root>/<tenant_id>/<run_key>` 的绝对路径（防穿越）。"""
        tenant = _safe_component(tenant_id, '0')
        run = _safe_component(run_key, 'run')
        base = os.path.abspath(self.root)
        target = os.path.abspath(os.path.join(base, tenant, run))
        if target != base and not target.startswith(base + os.sep):
            raise ValueError('非法工件路径: %s/%s' % (tenant_id, run_key))
        return target

    def _file_path(self, tenant_id: Any, run_key: Any, name: Any) -> str:
        base = self.path_for(tenant_id, run_key)
        filename = _safe_component(name, 'artifact')
        path = os.path.abspath(os.path.join(base, filename))
        if not path.startswith(base + os.sep):
            raise ValueError('非法工件文件名: %s' % name)
        return path

    # ── 写 / 读 ───────────────────────────────────────────────────────────
    def write(self, tenant_id: Any, run_key: Any, name: Any,
              payload: Any) -> Dict[str, Any]:
        """写入工件，返回 `{name, path, sha256, size}`。"""
        if isinstance(payload, (dict, list)):
            text = json.dumps(payload, ensure_ascii=False, indent=2,
                              default=str)
            if not str(name).lower().endswith('.json'):
                name = '%s.json' % name
        else:
            text = '' if payload is None else str(payload)

        path = self._file_path(tenant_id, run_key, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = text.encode('utf-8')
        with open(path, 'wb') as handle:
            handle.write(data)
        return {
            'name': os.path.basename(path),
            'path': path,
            'sha256': hashlib.sha256(data).hexdigest(),
            'size': len(data),
        }

    def read(self, tenant_id: Any, run_key: Any, name: Any) -> Any:
        """读取工件；JSON 优先，反序列化失败返回文本，文件缺失返回 None。"""
        candidates = [name]
        if not str(name).lower().endswith('.json'):
            candidates.append('%s.json' % name)
        for candidate in candidates:
            path = self._file_path(tenant_id, run_key, candidate)
            if not os.path.isfile(path):
                continue
            with open(path, 'r', encoding='utf-8') as handle:
                text = handle.read()
            try:
                return json.loads(text)
            except (TypeError, ValueError):
                return text
        return None

    # ── 保留期 ────────────────────────────────────────────────────────────
    def cleanup(self, days: int = 30, now=None) -> int:
        """删除 mtime 早于 cutoff 的 run_key 目录，返回删除目录数。"""
        if not os.path.isdir(self.root):
            return 0
        now_dt = now or datetime.now()
        if isinstance(now_dt, str):
            now_dt = datetime.fromisoformat(now_dt)
        cutoff = (now_dt - timedelta(days=max(0, int(days)))).timestamp()

        removed = 0
        for tenant in os.listdir(self.root):
            tenant_dir = os.path.join(self.root, tenant)
            if not os.path.isdir(tenant_dir):
                continue
            for run_key in os.listdir(tenant_dir):
                run_dir = os.path.join(tenant_dir, run_key)
                if not os.path.isdir(run_dir):
                    continue
                try:
                    mtime = os.path.getmtime(run_dir)
                except OSError:
                    continue
                if mtime < cutoff:
                    shutil.rmtree(run_dir, ignore_errors=True)
                    removed += 1
        if removed:
            logger.info('[migration] artifacts cleanup 删除 %d 个 run 目录', removed)
        return removed
