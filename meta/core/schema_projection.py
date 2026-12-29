# -*- coding: utf-8 -*-
"""[AIE-01] schema 声明 DDL 投影指纹（供 test_entry 快照复用判定）。

旧实现把每个 YAML 的 ``st_size:st_mtime_ns`` 计入快照指纹：cherry-pick / checkout
只要触碰了 schema 文案（label / description / ui 等），base_test.db 快照就失效，
触发约 6 分钟的快照重建。本模块只投影「影响表结构」的声明字段，文案改动不改变投影。

投影组成（任一解析失败返回空串，调用方按「不可复用」保守处理）：
1. ``generated_schema.sql`` / ``generated_schema_pg.sql``（tracked 生成物，只含 DDL）的 sha256；
2. 每个 YAML 的顶层结构键 + 逐层剔除展示键后的规范化 JSON 的 sha256（防漏生成双保险）。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

try:  # pragma: no cover - yaml 在项目环境必装
    import yaml

    _YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
except Exception:  # pragma: no cover
    yaml = None
    _YAML_LOADER = None

# 顶层结构键：影响建表 / DDL 生成的声明输入。
# 其余顶层键（description/name/semantics/ui_view_config/states/transitions/...）
# 属文案或运行期元数据，不进投影。
_TOP_LEVEL_KEYS = (
    'id', 'table_name', 'fields', 'indexes', 'tenancy', 'aspects', 'nested',
    'persistence', 'org_scope', 'parent_object', 'alternative_keys', 'audit',
)

# 仅展示用途的键：逐层剔除（字段级与 enum_values 项内的 label 等）。
_DISPLAY_KEYS = frozenset({
    'name', 'label', 'description', 'semantics', 'ui', 'value_help',
    'deprecated', 'deprecated_since', 'deprecated_message', 'semantic_role',
    'tooltip', 'placeholder', 'help_text',
})

def _projection_files():
    """DDL 生成物文件名（文案改动不会改变；用于覆盖 YAML 投影未覆盖的约束/索引细节）。

    文件名真源在后端 profile 的 ``schema_snapshot_name`` 声明，禁止在此硬编码。
    """
    from meta.core.backend_contracts import list_backends, schema_snapshot_name

    return tuple(schema_snapshot_name(backend) for backend in list_backends())


def _strip_display(value):
    """递归剔除展示键。"""
    if isinstance(value, dict):
        return {k: _strip_display(v) for k, v in value.items() if k not in _DISPLAY_KEYS}
    if isinstance(value, list):
        return [_strip_display(v) for v in value]
    return value


def _yaml_projection(doc):
    """取顶层结构键并剥离展示键；非 dict 文档返回 None（跳过）。"""
    if not isinstance(doc, dict):
        return None
    return {k: _strip_display(doc[k]) for k in _TOP_LEVEL_KEYS if k in doc}


def schema_projection_hash(schema_dir) -> str:
    """返回 schema 目录的 DDL 投影 sha256；文件缺失/解析失败返回空串。"""
    schema_dir = Path(schema_dir)
    try:
        parts = []
        for name in _projection_files():
            p = schema_dir / name
            if p.is_file():
                digest = hashlib.sha256(p.read_bytes()).hexdigest()
            else:
                digest = 'missing'
            parts.append('%s:%s' % (name, digest))
        if yaml is None:
            return ''
        for p in sorted(schema_dir.rglob('*.yaml')):
            doc = yaml.load(p.read_text(encoding='utf-8'), Loader=_YAML_LOADER)
            proj = _yaml_projection(doc)
            if proj is None:
                continue
            blob = json.dumps(proj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            parts.append('%s:%s' % (
                p.relative_to(schema_dir).as_posix(),
                hashlib.sha256(blob.encode('utf-8')).hexdigest(),
            ))
    except Exception:
        return ''
    return hashlib.sha256('\n'.join(parts).encode('utf-8')).hexdigest()
