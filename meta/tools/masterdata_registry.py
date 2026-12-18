# -*- coding: utf-8 -*-
"""[EM-P0-4 2026-12-18] 主数据登记表 manifest 生成/校验工具。

用法：
    python -m meta.tools.masterdata_registry --generate
    python -m meta.tools.masterdata_registry --check
    python -m meta.tools.masterdata_registry --json

数据全部派生自 schema 声明与 ``meta/config/masterdata_scope.yaml``；
不写入任何业务表，不在本工具内硬编码任何对象的 domain/kind/owner/sharing。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.core.masterdata_registry import (  # noqa: E402
    REGISTRY_MANIFEST_PATH,
    MasterDataScopeError,
    build_manifest,
    load_scope_config,
    validate_registry,
)

SCHEMAS_DIR = Path(__file__).resolve().parents[1] / 'schemas'


def _load_objects() -> List[Any]:
    from meta.core.yaml_loader import load_yaml_directory
    return load_yaml_directory(str(SCHEMAS_DIR))


def render_manifest(manifest: Dict[str, Any]) -> str:
    return json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=False) + '\n'


def generate(objects: Optional[List[Any]] = None,
             path: Optional[Path] = None) -> Dict[str, Any]:
    scope = load_scope_config()
    objs = objects if objects is not None else _load_objects()
    manifest = build_manifest(objs, scope)
    target = Path(path) if path is not None else REGISTRY_MANIFEST_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_manifest(manifest), encoding='utf-8', newline='\n')
    return manifest


def check(objects: Optional[List[Any]] = None,
          path: Optional[Path] = None) -> List[str]:
    """返回漂移/配置问题列表（空 = 通过）。"""
    problems: List[str] = []
    try:
        scope = load_scope_config()
    except MasterDataScopeError as exc:
        return ['L10: %s' % exc]
    objs = objects if objects is not None else _load_objects()
    target = Path(path) if path is not None else REGISTRY_MANIFEST_PATH
    fresh = build_manifest(objs, scope)
    fresh_text = render_manifest(fresh)
    if not target.is_file():
        problems.append('registry manifest 不存在: %s' % target)
    else:
        actual_text = target.read_text(encoding='utf-8').replace('\r\n', '\n')
        if actual_text != fresh_text:
            problems.append('registry manifest 与 schema 声明漂移: %s' % target)
    violations = validate_registry(objs, rules=None, scope=scope,
                                   manifest=fresh['objects'])
    for label, where, message in violations:
        problems.append('%s [%s]: %s' % (label, where, message))
    return problems


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description='主数据治理登记表 manifest 生成/校验')
    parser.add_argument('--generate', action='store_true',
                        help='重新生成 meta/generated/masterdata_registry.json')
    parser.add_argument('--check', action='store_true',
                        help='校验 manifest 是否与 schema 声明一致且无违规')
    parser.add_argument('--json', action='store_true',
                        help='输出 manifest JSON 到 stdout')
    args = parser.parse_args(argv)
    if not (args.generate or args.check or args.json):
        parser.print_help()
        return 2
    try:
        if args.json:
            manifest = build_manifest(_load_objects(), load_scope_config())
            sys.stdout.write(render_manifest(manifest))
            return 0
        if args.generate:
            manifest = generate()
            print('ok masterdata_registry: %d objects -> %s' % (
                manifest['object_count'], REGISTRY_MANIFEST_PATH))
        if args.check:
            problems = check()
            if problems:
                for problem in problems:
                    print(problem, file=sys.stderr)
                return 1
            print('ok masterdata_registry --check')
        return 0
    except MasterDataScopeError as exc:
        print('ERROR: %s' % exc, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
