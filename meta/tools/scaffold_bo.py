# -*- coding: utf-8 -*-
"""[P4-3 2026-11-23] BO 服务脚手架（spec-bo-generalization-p4 §5 G5）。

与 `meta.tools.new_bo`（新建空声明）互补：本工具针对**已有 YAML 声明**的
对象，生成「最小可直接运行」的服务层与一致性测试，避免每接一个 BO 就手写
事务包装、错误映射、状态写入样板。

生成物：
  1. `meta/services/{id}_service.py` —— 事务 + `apply_state` + 域错误类，
     每个声明动作一个方法（复杂动作另给 handler 骨架）；
  2. `meta/tests/test_{id}_service.py` —— 复用 `transition_conformance`
     按声明生成成功边 / 非边用例，保证 YAML 与执行侧同源。

复杂动作（需要算法 / 跨表副作用）用 `--complex-actions a,b` 声明：工具会
打印对应的 `action_runtime` 片段（带 reason 占位），由人工确认后写入 YAML，
避免脚本擅自改声明。

用法::

    python -m meta.tools.scaffold_bo --id demo_bo
    python -m meta.tools.scaffold_bo --id demo_bo --complex-actions close
    python -m meta.tools.scaffold_bo --id demo_bo --dry-run
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# [TEST-EFF 2026-12-11] C 实现 libyaml：按 YAML 声明生成服务层。
from meta.core import yaml_compat as yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = PROJECT_ROOT / 'meta' / 'schemas'
SERVICE_DIR = PROJECT_ROOT / 'meta' / 'services'
TEST_DIR = PROJECT_ROOT / 'meta' / 'tests'

#: 对象 id 只允许小写字母开头的 snake_case（与 new_bo 同口径）
_ID_PATTERN = re.compile(r'^[a-z][a-z0-9_]*$')


class ScaffoldError(ValueError):
    """脚手架输入不合法（对象不存在 / 未声明 transitions / id 非法）。"""


def _load_schema(object_id: str, schema_dir: Optional[Path] = None) -> Dict[str, Any]:
    base = Path(schema_dir) if schema_dir else SCHEMA_DIR
    for path in sorted(base.glob('*.yaml'), key=lambda p: p.name):
        if path.name.startswith('_'):
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception:  # noqa: BLE001 - 解析失败交给声明闸门
            continue
        if isinstance(data, dict) and str(data.get('id')) == object_id:
            return data
    raise ScaffoldError('未找到对象声明: {0}（目录 {1}）'.format(object_id, base))


def _class_name(object_id: str) -> str:
    return ''.join(part.capitalize() for part in object_id.split('_'))


def _status_values(data: Dict[str, Any]) -> List[str]:
    for field in data.get('fields') or []:
        if isinstance(field, dict) and field.get('id') == 'status':
            return [str(item.get('value')) for item in (field.get('enum_values') or [])
                    if isinstance(item, dict) and item.get('value') not in (None, '')]
    return []


def _actions(data: Dict[str, Any]) -> List[str]:
    actions: List[str] = []
    for item in data.get('transitions') or []:
        if isinstance(item, dict) and item.get('action'):
            action = str(item['action'])
            if action not in actions:
                actions.append(action)
    return actions


def render_service(object_id: str, table: str, actions: List[str],
                   complex_actions: Optional[List[str]] = None,
                   line_object: Optional[str] = None) -> str:
    """生成服务层：仓储 + 事务 + apply_state + 域错误类。"""
    class_name = _class_name(object_id)
    complex_set = set(complex_actions or [])
    methods: List[str] = []
    for action in actions:
        body = [
            '    def {0}(self, record_id, values=None):'.format(action),
            '        """数据驱动：目标状态与门控/校验/派生全部来自 transitions 声明。"""',
        ]
        if action in complex_set:
            body.extend([
                '        raise NotImplementedError(',
                "            '{0} 为复杂动作，需先在 handler 中实现业务算法')".format(action),
            ])
        else:
            body.extend([
                '        with self.repo.transaction():',
                '            return apply_state(',
                '                self.ds, OBJECT_TYPE, self.repo.table, {0!r}, record_id,'.format(action),
                '                extra_fields=values, error_factory=_error)',
            ])
        methods.extend(body + [''])

    lines = [
        '# -*- coding: utf-8 -*-',
        '"""[scaffold] {0} 服务层（由 meta/tools/scaffold_bo.py 生成）。'.format(object_id),
        '',
        '只保留领域特有内容；状态写入、事务边界、错误映射全部复用平台层。',
        '"""',
        'from meta.core.bo_error import BoDomainError',
        'from meta.core.meta_repository import MetaRepository',
        'from meta.core.state_action import apply_state',
    ]
    if line_object:
        lines.append('from meta.core.line_items import LineItems')
    lines.extend([
        '',
        "OBJECT_TYPE = '{0}'".format(object_id),
        '',
        '',
        'class {0}Error(BoDomainError):'.format(class_name),
        '    """领域错误：保留既有 code，HTTP 状态由平台映射表决定。"""',
        '',
        "    code = '{0}_INVALID'".format(object_id.upper()),
        '',
        '',
        'def _error(exc):',
        '    return {0}Error(str(exc), code=exc.code)'.format(class_name),
        '',
        '',
        'class {0}Service:'.format(class_name),
        '    def __init__(self, data_source):',
        '        self.ds = data_source',
        '        self.repo = MetaRepository(data_source, OBJECT_TYPE)',
    ])
    if line_object:
        lines.append('        self.lines = LineItems(data_source, OBJECT_TYPE)')
    lines.append('')
    lines.extend(methods)
    return '\n'.join(lines).rstrip() + '\n'


def render_test(object_id: str, status_values: List[str],
                table: Optional[str] = None,
                line_object: Optional[str] = None) -> str:
    class_name = _class_name(object_id)
    extra_import = ''
    wiring = ''
    if table:
        extra_import = 'from meta.services.{0}_service import {1}Service\n'.format(
            object_id, class_name)
        wiring = (
            '\n\ndef test_service_uses_repository():\n'
            '    service = {1}Service(data_source=None)\n'
            '    assert service.repo.table == {2!r}\n'
        ).format(object_id, class_name, table)
        if line_object:
            wiring += '    assert service.lines.line_object_id == {0!r}\n'.format(
                line_object)
    return '''# -*- coding: utf-8 -*-
"""[scaffold] {object_id} 声明一致性测试（由 meta/tools/scaffold_bo.py 生成）。

不手写边用例：直接按 YAML transitions 生成成功边 / 非边，保证声明即测试。
"""
from meta.core.transition_engine import load_transitions
from meta.tools.transition_conformance import run_object
{extra_import}
OBJECT_ID = '{object_id}'
STATUS_VALUES = {status_values!r}


def test_declared_edges_conform():
    transitions = load_transitions().get(OBJECT_ID) or []
    assert transitions, '对象未声明 transitions'

    result = run_object(OBJECT_ID, transitions, STATUS_VALUES)

    assert not result['failures'], result['failures']
{wiring}'''.format(object_id=object_id, status_values=status_values,
                   extra_import=extra_import, wiring=wiring)


def render_action_runtime(object_id: str, complex_actions: List[str]) -> str:
    """打印复杂动作的 action_runtime 片段（人工确认后写入对象 YAML）。"""
    module = 'meta.services.{0}_service'.format(object_id)
    lines = ['action_runtime:']
    for action in complex_actions:
        lines.extend([
            '  - action: {0}'.format(action),
            '    handler: {0}:{1}'.format(module, action),
            '    reason: 需补充「为何不能由通用执行器完成」（算法 / 跨表副作用）',
        ])
    return '\n'.join(lines)


def build_files(object_id: str, *, out_dir: Optional[Path] = None,
                schema_dir: Optional[Path] = None,
                complex_actions: Optional[List[str]] = None
                ) -> List[Tuple[Path, str]]:
    """返回 [(目标路径, 内容)]；不落盘，便于测试与 --dry-run。"""
    if not _ID_PATTERN.match(object_id):
        raise ScaffoldError('对象 id 必须是 snake_case（小写字母开头）: {0}'.format(object_id))
    root = Path(out_dir) if out_dir else PROJECT_ROOT
    data = _load_schema(object_id, schema_dir)
    actions = _actions(data)
    if not actions:
        raise ScaffoldError('对象 {0} 未声明 transitions，无需生成服务层'.format(object_id))
    table = str(data.get('table_name') or '{0}s'.format(object_id))
    line_object = (data.get('document') or {}).get('line_object')
    return [
        (root / 'meta' / 'services' / '{0}_service.py'.format(object_id),
         render_service(object_id, table, actions, complex_actions, line_object)),
        (root / 'meta' / 'tests' / 'test_{0}_service.py'.format(object_id),
         render_test(object_id, _status_values(data), table, line_object)),
    ]


def _parse_args(argv: Optional[List[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='按已有 YAML 生成 BO 服务层与一致性测试')
    parser.add_argument('--id', required=True, help='对象 id（snake_case）')
    parser.add_argument('--complex-actions', default='',
                        help='逗号分隔的复杂动作（生成 handler 骨架 + action_runtime 片段）')
    parser.add_argument('--schema-dir', default=None, help='对象 YAML 目录（测试用）')
    parser.add_argument('--out-dir', default=None, help='输出根目录（测试用）')
    parser.add_argument('--dry-run', action='store_true', help='只打印路径，不写文件')
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = _parse_args(argv)
    complex_actions = [item.strip() for item in args.complex_actions.split(',')
                       if item.strip()]
    try:
        files = build_files(
            args.id,
            out_dir=Path(args.out_dir) if args.out_dir else None,
            schema_dir=Path(args.schema_dir) if args.schema_dir else None,
            complex_actions=complex_actions)
    except ScaffoldError as exc:
        print('ERROR {0}'.format(exc))
        return 2

    existing = [str(path) for path, _ in files if path.exists()]
    if existing:
        print('ERROR 目标文件已存在，拒绝覆盖：')
        for path in existing:
            print('  {0}'.format(path))
        return 1

    for path, content in files:
        print('{0} {1}'.format('[dry-run]' if args.dry_run else 'create', path))
        if not args.dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8')

    if complex_actions:
        print('\n复杂动作需人工确认以下片段后写入对象 YAML：')
        print(render_action_runtime(args.id, complex_actions))
    if not args.dry_run:
        print('\n下一步：python -m meta.tools.platform_check --strict')
    return 0


if __name__ == '__main__':
    sys.exit(main())
