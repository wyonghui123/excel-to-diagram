# -*- coding: utf-8 -*-
"""[S3 2026-11-21] 单一发布单元骨架：元数据 + seeds + 依赖闭包。

本批次只产出 manifest 与 dry-run 校验，不接管部署（不做 layering）。

口径：
- `build_manifest(bo_list)`：从 `meta/schemas/*.yaml` 汇总对象、关联文件、
  `seeds` 声明与依赖闭包。闭包锚点（TP-19）：
    1. `document.line_object`
    2. 字段 `object_id` / `value_help.object_id` / `value_help.source.target_bo`
    3. `doc_flow.pools[*].source_bo`
    4. 规则表达式里的 `exists('<bo>'` / `edge_consumed('<bo>'` 字面量
  目标 YAML 存在 → 进闭包；不存在（共享/平台对象）→ 记 `unresolved`（WARN，不阻断）。
- `verify(manifest)`：dry-run 校验——文件必须存在、依赖必须已在闭包内、
  `seeds` 必须是映射；返回问题列表，不抛异常。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import yaml

from meta.core.yaml_loader import get_yaml_schema_dir

ERROR = 'ERROR'
WARN = 'WARN'


@dataclass(frozen=True)
class PackageIssue:
    level: str
    code: str
    object_id: str
    message: str


def _schema_dir(schema_dir: Optional[Any] = None) -> Path:
    return Path(schema_dir) if schema_dir else Path(get_yaml_schema_dir())


def _load(bo: str, directory: Path) -> Optional[Dict[str, Any]]:
    path = directory / '{0}.yaml'.format(bo)
    if not path.exists():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except Exception:  # noqa: BLE001 - 非法 YAML 由加载器负责报错
        return {}
    return data if isinstance(data, dict) else {}


_RULE_ANCHOR_RE = re.compile(
    r"(?:exists|edge_consumed)\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]")


def _as_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def anchors_of(data: Dict[str, Any]) -> List[str]:
    """对象的静态依赖锚点（四类，去重保序）。"""
    anchors: List[str] = []

    def add(name: Any) -> None:
        value = str(name or '')
        if value and value not in anchors:
            anchors.append(value)

    document = data.get('document')
    if isinstance(document, dict):
        add(document.get('line_object'))

    for field in _as_list(data.get('fields')):
        if not isinstance(field, dict):
            continue
        add(field.get('object_id'))
        value_help = field.get('value_help')
        if isinstance(value_help, dict):
            add(value_help.get('object_id'))
            source = value_help.get('source')
            if isinstance(source, dict):
                add(source.get('target_bo'))

    doc_flow = data.get('doc_flow')
    if isinstance(doc_flow, dict):
        for pool in _as_list(doc_flow.get('pools')):
            if isinstance(pool, dict):
                add(pool.get('source_bo'))

    # 规则表达式只认字面量锚点，动态拼接的引用不在静态闭包内。
    rules_text = repr(data.get('rules') or '')
    for name in _RULE_ANCHOR_RE.findall(rules_text):
        add(name)

    return anchors


def dependencies_of(data: Dict[str, Any]) -> List[str]:
    """对象声明的全部依赖锚点（未按 YAML 存在性过滤）。"""
    return anchors_of(data)


def build_manifest(bo_list: Iterable[str],
                   schema_dir: Optional[Any] = None) -> Dict[str, Any]:
    """汇总对象、文件、seeds 与依赖闭包（广度优先）。"""
    directory = _schema_dir(schema_dir)
    queue = [str(bo) for bo in bo_list if bo]
    objects: List[str] = []
    files: Dict[str, str] = {}
    dependencies: Dict[str, List[str]] = {}
    anchors: Dict[str, List[str]] = {}
    unresolved: Dict[str, List[str]] = {}
    seeds: Dict[str, Any] = {}
    missing: List[str] = []
    seen = set()

    while queue:
        bo = queue.pop(0)
        if bo in seen:
            continue
        seen.add(bo)
        data = _load(bo, directory)
        if data is None:
            missing.append(bo)
            continue
        objects.append(bo)
        files[bo] = str(Path('meta/schemas') / '{0}.yaml'.format(bo))
        declared = dependencies_of(data)
        # 目标 YAML 存在才进闭包；其余（共享/平台对象）只记 unresolved。
        resolved = [dep for dep in declared
                    if (directory / '{0}.yaml'.format(dep)).exists()]
        anchors[bo] = declared
        unresolved[bo] = [dep for dep in declared if dep not in resolved]
        dependencies[bo] = resolved
        if data.get('seeds') is not None:
            seeds[bo] = data.get('seeds')
        for dep in resolved:
            if dep not in seen:
                queue.append(dep)

    return {
        'version': 1,
        'objects': objects,
        'files': files,
        'seeds': seeds,
        'dependencies': dependencies,
        'anchors': anchors,
        'unresolved': unresolved,
        'missing': sorted(missing),
    }


def verify(manifest: Dict[str, Any],
           schema_dir: Optional[Any] = None) -> List[PackageIssue]:
    """dry-run 校验；只返回问题，不阻断进程。"""
    directory = _schema_dir(schema_dir)
    objects = list(manifest.get('objects') or [])
    issues: List[PackageIssue] = []

    for bo in objects:
        if not (directory / '{0}.yaml'.format(bo)).exists():
            issues.append(PackageIssue(
                ERROR, 'PACKAGE_FILE_MISSING', bo,
                '对象文件缺失: {0}.yaml'.format(bo)))

    for bo, declared in (manifest.get('dependencies') or {}).items():
        for dep in declared or []:
            if dep not in objects:
                issues.append(PackageIssue(
                    ERROR, 'PACKAGE_DEPENDENCY_MISSING', bo,
                    '依赖未进入闭包: {0} → {1}'.format(bo, dep)))

    for bo, seeds in (manifest.get('seeds') or {}).items():
        if not isinstance(seeds, dict):
            issues.append(PackageIssue(
                ERROR, 'PACKAGE_SEEDS_INVALID', bo,
                'seeds 必须是映射'))

    # 引用对象无 YAML：按共享/平台对象处理，只告警，不阻断 dry-run。
    for bo, names in (manifest.get('unresolved') or {}).items():
        for name in names or []:
            issues.append(PackageIssue(
                WARN, 'PACKAGE_DEPENDENCY_UNRESOLVED', bo,
                '依赖对象无 YAML 声明（按共享/平台对象处理）: {0} → {1}'.format(
                    bo, name)))

    return issues
