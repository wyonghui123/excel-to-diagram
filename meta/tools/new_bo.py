# -*- coding: utf-8 -*-
"""[DP-08 2026-11-22] BO 脚手架：生成"默认合法"的新对象骨架。

目的（spec-domain-platformization-2026-11-22 §「写」）：
  让"正确路径比错误路径更省力"——新建 BO 时默认拿到的声明只包含
  `declaration_schema.KNOWN_KEYS` 中已登记的键，无需事后 audit。

用法::

    python -m meta.tools.new_bo --id demo_bo --name 演示对象 --kind entity
    python -m meta.tools.new_bo --id demo_doc --name 演示单据 --kind document
    python -m meta.tools.new_bo --id demo_bo --name 演示对象 --dry-run

生成物：
  1. `meta/schemas/<id>.yaml`
  2. `meta/migrations/vNNN__<id>_init.py`（空迁移，版本号取当前最大值 +1）
  3. `meta/tests/test_<id>_declaration.py`（闸门断言）

安全策略：目标文件已存在时整体拒绝，不覆盖任何人工内容。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = PROJECT_ROOT / 'meta' / 'schemas'
MIGRATION_DIR = PROJECT_ROOT / 'meta' / 'migrations'
TEST_DIR = PROJECT_ROOT / 'meta' / 'tests'

#: 对象 id 只允许小写字母开头的 snake_case。
_ID_PATTERN = re.compile(r'^[a-z][a-z0-9_]*$')
_VERSION_PATTERN = re.compile(r'^v(\d+)')

KINDS = ('entity', 'document')


def next_migration_version(migration_dir: Path) -> int:
    """扫描 `vNNN__*.py`，返回当前最大版本号 +1（无迁移时从 1 开始）。"""
    current = 0
    for path in migration_dir.glob('v*.py'):
        match = _VERSION_PATTERN.match(path.name)
        if match:
            current = max(current, int(match.group(1)))
    return current + 1


def render_yaml(object_id: str, name: str, kind: str,
                table_name: Optional[str] = None) -> str:
    """生成只含已登记键的对象声明骨架。"""
    table = table_name or '{0}s'.format(object_id)
    permissions = '\n'.join(
        '    {0}: {1}:{0}'.format(action, object_id)
        for action in ('read', 'list', 'create', 'update', 'delete'))
    audit = """audit:
  enabled: true
  create:
    enabled: true
    fields: all
  update:
    enabled: true
    fields: changed_only
    exclude: [id, created_at, updated_at]
  delete:
    enabled: true
    fields: business_only
    exclude: [id, created_at, updated_at]"""

    lines: List[str] = [
        '# 由 meta/tools/new_bo.py 生成（kind={0}）。'.format(kind),
        '# 新增声明键前，先登记 declaration_schema.KNOWN_KEYS 与',
        '# declaration_consumers.CONSUMERS，再跑 python -m meta.tools.declaration_gate。',
        '',
        'id: {0}'.format(object_id),
        'name: {0}'.format(name),
        'table_name: {0}'.format(table),
        'description: {0}'.format(name),
        'display_name_field: {0}'.format(
            'name' if kind == 'entity' else '{0}_no'.format(object_id)),
        '',
        'authorization:',
        '  check: true',
        '  permissions:',
        permissions,
        '',
        audit,
    ]

    if kind == 'document':
        number_field = '{0}_no'.format(object_id)
        lines.extend([
            '',
            'document:',
            '  number_field: {0}'.format(number_field),
            '  business_date_field: business_date',
            '  state_field: status',
            '',
            'states:',
            '  - code: draft',
            '    label: 草稿',
            '    category: draft',
            '    seq: 10',
            '  - code: posted',
            '    label: 已过账',
            '    category: active',
            '    seq: 20',
        ])
        lines.extend(_document_actions(object_id, table))
        # 单据字段：技术主键 + 单号 + 业务日期 + 状态 + 审计
        lines.extend([
            '',
            'fields:',
            _field_id(),
            _field_string(number_field, '单号', extra='    max_length: 50\n'),
            _field_date('business_date', '业务日期'),
            _field_status(),
            _field_datetime('created_at', '创建时间'),
            _field_datetime('updated_at', '更新时间'),
        ])
    else:
        lines.extend([
            '',
            'fields:',
            _field_id(),
            _field_string('name', '名称'),
            _field_datetime('created_at', '创建时间'),
            _field_datetime('updated_at', '更新时间'),
        ])

    return '\n'.join(lines) + '\n'


def _field_id() -> str:
    return ('  - id: id\n'
            '    name: ID\n'
            '    type: integer\n'
            '    db_column: id\n'
            '    required: true\n'
            '    unique: true\n'
            '    description: 技术主键')


def _field_string(field: str, label: str, extra: str = '') -> str:
    return ('  - id: {0}\n'
            '    name: {1}\n'
            '    type: string\n'
            '    db_column: {0}\n'
            '    required: true\n'
            '{2}'
            '    description: {1}').format(field, label, extra)


def _field_date(field: str, label: str) -> str:
    return ('  - id: {0}\n'
            '    name: {1}\n'
            '    type: date\n'
            '    db_column: {0}\n'
            '    required: true\n'
            '    description: {1}').format(field, label)


def _field_status() -> str:
    return ('  - id: status\n'
            '    name: 状态\n'
            '    type: string\n'
            '    db_column: status\n'
            '    required: true\n'
            '    default: draft\n'
            '    max_length: 20\n'
            '    description: 单据状态\n'
            '    enum_values:\n'
            '      - value: draft\n'
            '        label: 草稿\n'
            '      - value: posted\n'
            '        label: 已过账')


def _field_datetime(field: str, label: str) -> str:
    return ('  - id: {0}\n'
            '    name: {1}\n'
            '    type: datetime\n'
            '    db_column: {0}\n'
            '    nullable: true\n'
            '    description: {1}').format(field, label)


def _document_actions(object_id: str, table: str) -> List[str]:
    """生成 4 条 CRUD 路由声明；必须通过 api_action_contract 契约。"""
    base = '/api/v1/{0}'.format(table)
    return [
        '',
        'actions:',
        '  - id: {0}_read\n'
        '    name: 查询{0}\n'
        '    type: crud\n'
        '    method: GET\n'
        '    path: "{1}/{{id}}"\n'
        '    description: 查询单条记录'.format(object_id, base),
        '  - id: {0}_list\n'
        '    name: 查询{0}列表\n'
        '    type: crud\n'
        '    method: GET\n'
        '    path: "{1}"\n'
        '    description: 查询列表'.format(object_id, base),
        '  - id: {0}_create\n'
        '    name: 创建{0}\n'
        '    type: crud\n'
        '    method: POST\n'
        '    path: "{1}"\n'
        '    description: 创建记录'.format(object_id, base),
        '  - id: {0}_update\n'
        '    name: 编辑{0}\n'
        '    type: crud\n'
        '    method: PUT\n'
        '    path: "{1}/{{id}}"\n'
        '    description: 编辑记录'.format(object_id, base),
    ]


def render_migration(object_id: str, version: int) -> str:
    """生成空迁移：表结构由 schema 同步创建，本文件预留数据回填。"""
    return '''# -*- coding: utf-8 -*-
"""[scaffold] {object_id} 初始化迁移（由 meta/tools/new_bo.py 生成）。

表结构由 schema 同步（meta/tools/sync_schema.py）根据 YAML 创建；
本文件预留给数据回填 / 索引 / 权限初始化。默认无操作，可安全重复执行。
"""


def migrate(db_path, skip_backup=True) -> bool:
    """空迁移：无 schema 变更。"""
    return True


def verify(db_path) -> bool:
    """空迁移无需校验。"""
    return True
'''.format(object_id=object_id)


def render_test(object_id: str, name: str) -> str:
    """生成声明闸门测试：确保新对象不会被未知键污染。"""
    return '''# -*- coding: utf-8 -*-
"""[scaffold] {name} 声明闸门测试（由 meta/tools/new_bo.py 生成）。"""
from pathlib import Path

import yaml

from meta.core.declaration_schema import ERROR, validate_declaration

SCHEMA = Path(__file__).resolve().parents[1] / 'schemas' / '{object_id}.yaml'


def test_declaration_clean():
    data = yaml.safe_load(SCHEMA.read_text(encoding='utf-8')) or {{}}
    errors = [i for i in validate_declaration(data, source=SCHEMA.name)
              if i.level == ERROR]
    assert not errors, [(e.path, e.message) for e in errors]
'''.format(object_id=object_id, name=name)


def build_files(object_id: str, name: str, kind: str,
                table_name: Optional[str] = None,
                migration_version: Optional[int] = None
                ) -> List[Tuple[Path, str]]:
    """返回 [(目标路径, 内容)]；不落盘，便于测试与 --dry-run。"""
    version = migration_version or next_migration_version(MIGRATION_DIR)
    return [
        (SCHEMA_DIR / '{0}.yaml'.format(object_id),
         render_yaml(object_id, name, kind, table_name)),
        (MIGRATION_DIR / 'v{0}__{1}_init.py'.format(version, object_id),
         render_migration(object_id, version)),
        (TEST_DIR / 'test_{0}_declaration.py'.format(object_id),
         render_test(object_id, name)),
    ]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='生成合法 BO 声明骨架')
    parser.add_argument('--id', required=True, help='对象 id（snake_case）')
    parser.add_argument('--name', required=True, help='对象中文名')
    parser.add_argument('--kind', choices=KINDS, default='entity', help='对象类型')
    parser.add_argument('--table-name', default=None, help='默认 <id>s')
    parser.add_argument('--dry-run', action='store_true', help='只打印路径，不写文件')
    args = parser.parse_args(argv)

    if not _ID_PATTERN.match(args.id):
        print('ERROR 对象 id 必须是 snake_case（小写字母开头）: {0}'.format(args.id))
        return 2

    files = build_files(args.id, args.name, args.kind, args.table_name)
    existing = [str(path) for path, _ in files if path.exists()]
    if existing:
        print('ERROR 目标文件已存在，拒绝覆盖：')
        for path in existing:
            print('  {0}'.format(path))
        return 1

    for path, content in files:
        print('{0} {1}'.format('[dry-run]' if args.dry_run else 'create', path))
        if args.dry_run:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    if not args.dry_run:
        print('下一步：python -m meta.tools.declaration_gate')
    return 0


if __name__ == '__main__':
    sys.exit(main())
