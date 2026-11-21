# -*- coding: utf-8 -*-
"""[S3 2026-11-21] 单一发布单元骨架：元数据 + seeds + 依赖闭包。

本批次只产出 manifest 与 dry-run 校验，不接管部署（不做 layering）。

口径：
- `build_manifest(bo_list)`：从 `meta/schemas/*.yaml` 汇总对象、关联文件、
  `seeds` 声明与依赖闭包（当前闭包只跟 `document.line_object`，规则表达式
  里的动态引用不在静态闭包内）。
- `verify(manifest)`：dry-run 校验——文件必须存在、依赖必须已在闭包内、
  `seeds` 必须是映射；返回问题列表，不抛异常。
"""
from __future__ import annotations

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


def dependencies_of(data: Dict[str, Any]) -> List[str]:
    """静态依赖：行子对象（`document.line_object`），后续可扩展更多锚点。"""
    document = data.get('document') or {}
    if not isinstance(document, dict):
        return []
    line_object = str(document.get('line_object') or '')
    return [line_object] if line_object else []


def build_manifest(bo_list: Iterable[str],
                   schema_dir: Optional[Any] = None) -> Dict[str, Any]:
    """汇总对象、文件、seeds 与依赖闭包（广度优先）。"""
    directory = _schema_dir(schema_dir)
    queue = [str(bo) for bo in bo_list if bo]
    objects: List[str] = []
    files: Dict[str, str] = {}
    dependencies: Dict[str, List[str]] = {}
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
        dependencies[bo] = declared
        if data.get('seeds') is not None:
            seeds[bo] = data.get('seeds')
        for dep in declared:
            if dep not in seen:
                queue.append(dep)

    return {
        'version': 1,
        'objects': objects,
        'files': files,
        'seeds': seeds,
        'dependencies': dependencies,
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

    return issues
