#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ci_backend_matrix.py - CI 后端核心测试矩阵派生器（Phase 1.6 WP11.1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP11.1

职责:
- 只读消费已注册 profile（``meta.core.backend_contracts``）与 per-backend manifest
  （``meta.core.backend_manifests``），派生 CI 后端核心测试矩阵；
- 矩阵条目包含 backend / label / status / test_files，job 名称与文件清单不再手写；
- 确定性输出，供 GitHub Actions prepare job 写入 ``$GITHUB_OUTPUT``。

边界:
- 不修改任何生成物或 manifest；源数据变更请运行 ``scripts/gen_backend_manifests.py --write``；
- 不 import ``meta.tests``，不读取测试命名空间 env。

退出码:
  0 - 成功 / ``--check`` 通过
  1 - ``--check`` 发现派生不变量违规（缺失文件/重复/空清单）
  2 - 用法或后端参数错误

用法:
  python scripts/ci_backend_matrix.py --files pg
  python scripts/ci_backend_matrix.py --json
  python scripts/ci_backend_matrix.py --github-output "$GITHUB_OUTPUT"
  python scripts/ci_backend_matrix.py --check
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meta.core import backend_contracts as contracts  # noqa: E402
from meta.core import backend_manifests as manifests  # noqa: E402

SCHEMA_VERSION = 1
MATRIX_OUTPUT_NAME = 'backend_matrix'


def _profile_label(profile: contracts.BackendProfile) -> str:
    label = (profile.display_name or '').strip()
    return label or profile.name


def _core_files(backend: str) -> Tuple[str, ...]:
    files = tuple(manifests.ci_core_test_files(backend))
    if len(files) != len(set(files)):
        raise ValueError('后端 %s ci_core_test_files 含重复项' % backend)
    return files


def build_matrix(root: Optional[Path] = None) -> Dict[str, Any]:
    """从 profile + manifest 构建确定性矩阵载荷（矩阵仅含非空核心文件列表的后端）。"""
    repo_root = Path(root).resolve() if root is not None else PROJECT_ROOT
    entries: List[Dict[str, str]] = []
    backends: Dict[str, Dict[str, Any]] = {}
    for name in contracts.list_backends():
        profile = contracts.get_profile(name)
        files = _core_files(name)
        backends[name] = {
            'backend': name,
            'label': _profile_label(profile),
            'status': profile.status,
            'test_files': list(files),
        }
        if not files:
            continue
        entries.append({
            'backend': name,
            'label': _profile_label(profile),
            'status': profile.status,
            'test_files': ' '.join(files),
        })
    matrix = {'include': entries}
    return {
        'schema_version': SCHEMA_VERSION,
        'root': str(repo_root),
        'backends': backends,
        'matrix': matrix,
        'lines': {
            MATRIX_OUTPUT_NAME: json.dumps(matrix, ensure_ascii=False, separators=(',', ':')),
        },
    }


def check_matrix(root: Optional[Path] = None) -> List[str]:
    """校验派生不变量，返回错误列表（空列表表示通过）。"""
    repo_root = Path(root).resolve() if root is not None else PROJECT_ROOT
    errors: List[str] = []
    for name in contracts.list_backends():
        profile = contracts.get_profile(name)
        if not _profile_label(profile):
            errors.append('后端 %s 缺少展示名称（display_name/name）' % name)
        try:
            files = _core_files(name)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if profile.status == contracts.STATUS_SUPPORTED and not files:
            errors.append('supported 后端 %s 的 ci_core_test_files 不能为空' % name)
        for rel in files:
            path = repo_root / rel
            if not path.is_file():
                errors.append('后端 %s CI 核心测试文件不存在: %s' % (name, rel))
    try:
        data = build_matrix(repo_root)
    except Exception as exc:  # noqa: BLE001 - 汇总派生失败为检查错误
        errors.append('矩阵派生失败: %s' % exc)
        return errors
    entry_count = len(data['matrix']['include'])
    if not entry_count:
        errors.append('派生矩阵为空（无任何后端声明 ci_core_test_files）')
    return errors


def _format_files(backend: str) -> str:
    return ' '.join(_core_files(backend))


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description='从 profile + manifest 派生 CI 后端核心测试矩阵（Phase 1.6 WP11.1）',
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        '--files',
        metavar='BACKEND',
        help='打印指定后端的 CI 核心测试文件（空格分隔）',
    )
    mode.add_argument(
        '--json',
        action='store_true',
        help='打印完整矩阵 JSON',
    )
    mode.add_argument(
        '--github-output',
        metavar='FILE',
        help='将矩阵写入 GitHub Actions $GITHUB_OUTPUT 文件',
    )
    mode.add_argument(
        '--check',
        action='store_true',
        help='只读校验派生不变量（文件存在/非空/唯一）',
    )
    parser.add_argument(
        '--root',
        default=None,
        help='项目根目录（默认脚本上级目录；测试/工具可用）',
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    root = Path(args.root).resolve() if args.root else PROJECT_ROOT
    if args.check:
        errors = check_matrix(root)
        if errors:
            for error in errors:
                print('[ERROR] %s' % error, file=sys.stderr)
            return 1
        data = build_matrix(root)
        labels = ', '.join(
            '%s=%s' % (entry['backend'], entry['label'])
            for entry in data['matrix']['include']
        )
        print('[MATRIX] ok (%s)' % labels)
        return 0
    if args.files is not None:
        try:
            normalized = contracts.normalize_backend_name(args.files)
        except contracts.BackendConfigError as exc:
            print('[ERROR] %s' % exc, file=sys.stderr)
            return 2
        print(_format_files(normalized))
        return 0
    data = build_matrix(root)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False))
        return 0
    if args.github_output is not None:
        target = Path(args.github_output)
        try:
            with target.open('a', encoding='utf-8') as handle:
                for key in sorted(data['lines']):
                    handle.write('%s=%s\n' % (key, data['lines'][key]))
        except OSError as exc:
            print('[ERROR] 无法写入 github output: %s' % exc, file=sys.stderr)
            return 2
        return 0
    print(data['lines'][MATRIX_OUTPUT_NAME])
    return 0


if __name__ == '__main__':
    sys.exit(main())
