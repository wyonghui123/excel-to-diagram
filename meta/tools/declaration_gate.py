# -*- coding: utf-8 -*-
"""[DP-01B 2026-11-22] 声明闸门：全量 YAML 键校验（后续追加 consumer 覆盖）。

用法::

    python -m meta.tools.declaration_gate
    python -m meta.tools.declaration_gate --schema-dir meta/schemas --json

退出码：0 通过；1 存在 ERROR。pre-commit 与启动自检共用本入口。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional, Tuple

import yaml

from meta.core.declaration_consumers import PLANNED, unconsumed_keys
from meta.core.declaration_schema import ERROR, validate_declaration
from meta.core.yaml_loader import get_yaml_schema_dir


def collect_consumer_errors() -> List[str]:
    """[DP-01C] 白名单键必须有消费者；`PLANNED` 显式挂账的除外。"""
    return ['{0} | {1}'.format(path, reason)
            for path, reason in sorted(unconsumed_keys().items())
            if path not in PLANNED]


def collect_errors(schema_dir: Optional[str] = None) -> List[Tuple[str, str, str]]:
    """遍历 schema 目录，返回 [(文件名, 键路径, 说明), ...]。"""
    directory = Path(schema_dir) if schema_dir else Path(get_yaml_schema_dir())
    errors: List[Tuple[str, str, str]] = []
    for path in sorted(directory.glob('*.yaml')):
        try:
            data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception as exc:  # noqa: BLE001 - 解析失败也属于闸门失败
            errors.append((path.name, '<yaml>', '解析失败: %s' % exc))
            continue
        for item in validate_declaration(data, source=path.name):
            if item.level == ERROR:
                errors.append((path.name, item.path, item.message))
    return errors


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='声明闸门：全量 YAML 键校验')
    parser.add_argument('--schema-dir', default=None, help='默认取 get_yaml_schema_dir()')
    parser.add_argument('--json', action='store_true', help='以 JSON 输出结果')
    args = parser.parse_args(argv)

    errors = collect_errors(args.schema_dir)
    consumer_errors = collect_consumer_errors()
    if args.json:
        print(json.dumps(
            {'yaml': [{'file': name, 'path': path, 'message': message}
                      for name, path, message in errors],
             'consumers': consumer_errors},
            ensure_ascii=False, indent=2))
    else:
        for name, path, message in errors:
            print('ERROR {0} {1} | {2}'.format(name, path, message))
        for item in consumer_errors:
            print('ERROR consumer {0}'.format(item))
        print('YAML 声明错误: {0}；未登记消费者的键: {1}'.format(
            len(errors), len(consumer_errors)))
    return 1 if (errors or consumer_errors) else 0


if __name__ == '__main__':
    sys.exit(main())
