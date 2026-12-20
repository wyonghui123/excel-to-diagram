# -*- coding: utf-8 -*-
"""迁移声明链（Migration Declaration Chain）纯契约解析器（TG-0.6）。

边界（spec-saas-transport-agent-governance §10.5/§17.2）：
  · 只解析迁移文件中可选的模块级声明 ``MIGRATION_DECLARATION``（或
    ``DECLARATION``）字典，复用 ``release_train_contract`` 的
    ``chain_id/phase/release_version/depends_on`` 三阶段约束；
  · 补充 ``rollback_strategy`` 词表校验与文件映射；
  · 不修改历史迁移、不读写 DB、不执行迁移。
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

MIGRATION_DECLARATION_OWNER = 'meta/core/migration_declaration.py'
RELEASE_TRAIN_OWNER = 'meta/core/release_train_contract.py'

#: 可选的迁移回滚策略（owner 常量；默认 forward_only）
ROLLBACK_STRATEGIES: Tuple[str, ...] = (
    'forward_only', 'inverse_ddl', 'snapshot_restore', 'manual')
DEFAULT_ROLLBACK_STRATEGY = 'forward_only'

#: 迁移文件中的声明变量名（按优先级）
DECLARATION_VARIABLE_NAMES: Tuple[str, ...] = (
    'MIGRATION_DECLARATION', 'DECLARATION')

MIGRATION_DECLARATION_INVALID = 'MIGRATION_DECLARATION_INVALID'
MIGRATION_DECLARATION_ROLLBACK_INVALID = 'MIGRATION_DECLARATION_ROLLBACK_INVALID'
MIGRATION_DECLARATION_DUPLICATE_ID = 'MIGRATION_DECLARATION_DUPLICATE_ID'
MIGRATION_DECLARATION_ERROR_CODES: Tuple[str, ...] = (
    MIGRATION_DECLARATION_INVALID,
    MIGRATION_DECLARATION_ROLLBACK_INVALID,
    MIGRATION_DECLARATION_DUPLICATE_ID,
)


class MigrationDeclarationError(ValueError):
    """迁移声明链错误（携带稳定错误码；链约束复用 release_train 错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> MigrationDeclarationError:
    return MigrationDeclarationError(code, message)


def _text(value: Any) -> str:
    return str(value or '').strip()


def _default_migrations_dir() -> Path:
    return Path(__file__).resolve().parents[1] / 'migrations'


def validate_declarations(
    declarations: Sequence[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """校验声明链（contract 晚于 expand 且不得同版本；id 唯一）。"""
    from meta.core import release_train_contract as rt
    if not isinstance(declarations, (list, tuple)):
        raise _fail(MIGRATION_DECLARATION_INVALID, '声明序列必须为列表')
    prepared: List[Dict[str, Any]] = []
    seen_ids = set()
    for index, item in enumerate(declarations):
        if not isinstance(item, Mapping):
            raise _fail(
                MIGRATION_DECLARATION_INVALID,
                '第 %d 条声明必须为对象' % index)
        record = dict(item)
        declaration_id = _text(record.get('id'))
        if not declaration_id:
            raise _fail(
                MIGRATION_DECLARATION_INVALID,
                '第 %d 条声明缺少 id' % index)
        if declaration_id in seen_ids:
            raise _fail(
                MIGRATION_DECLARATION_DUPLICATE_ID,
                '声明 id 重复: %s' % declaration_id)
        seen_ids.add(declaration_id)
        rollback = _text(
            record.get('rollback_strategy') or DEFAULT_ROLLBACK_STRATEGY)
        if rollback not in ROLLBACK_STRATEGIES:
            raise _fail(
                MIGRATION_DECLARATION_ROLLBACK_INVALID,
                'rollback_strategy 非法: %r（合法: %s）'
                % (record.get('rollback_strategy'),
                   '/'.join(ROLLBACK_STRATEGIES)))
        record['rollback_strategy'] = rollback
        prepared.append(record)
    try:
        normalized = rt.validate_migration_sequence(prepared)
    except rt.ReleaseTrainError as exc:
        raise MigrationDeclarationError(exc.code, exc.message) from exc
    by_id = {item['id']: item for item in prepared}
    result: List[Dict[str, Any]] = []
    for item in normalized:
        source = by_id[item['id']]
        entry = dict(item)
        entry['rollback_strategy'] = source['rollback_strategy']
        entry['file'] = _text(source.get('file')) or None
        result.append(entry)
    return result


def _extract_declaration(path: Path) -> Optional[Dict[str, Any]]:
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except (SyntaxError, UnicodeDecodeError):
        return None
    found: Dict[str, Any] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
            value_node = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value_node = node.value
        else:
            continue
        if value_node is None:
            continue
        for target in targets:
            if not isinstance(target, ast.Name):
                continue
            if target.id not in DECLARATION_VARIABLE_NAMES:
                continue
            try:
                value = ast.literal_eval(value_node)
            except (ValueError, SyntaxError):
                continue
            if isinstance(value, Mapping):
                found[target.id] = dict(value)
    for name in DECLARATION_VARIABLE_NAMES:
        if name in found:
            return found[name]
    return None


def parse_declarations(
    migrations_dir: Any = None,
    *,
    declarations: Optional[Sequence[Mapping[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """解析并校验迁移声明链（可传 declarations 或扫描迁移目录）。"""
    if declarations is not None:
        return validate_declarations(declarations)
    directory = Path(migrations_dir) if migrations_dir is not None \
        else _default_migrations_dir()
    if not directory.exists():
        return []
    collected: List[Dict[str, Any]] = []
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix != '.py':
            continue
        if path.name.startswith('_') or path.name.startswith('.'):
            continue
        declaration = _extract_declaration(path)
        if declaration is None:
            continue
        record = dict(declaration)
        if not _text(record.get('id')):
            record['id'] = path.stem
        record['file'] = path.name
        collected.append(record)
    if not collected:
        return []
    return validate_declarations(collected)


__all__ = [
    'MIGRATION_DECLARATION_OWNER',
    'RELEASE_TRAIN_OWNER',
    'ROLLBACK_STRATEGIES',
    'DEFAULT_ROLLBACK_STRATEGY',
    'DECLARATION_VARIABLE_NAMES',
    'MIGRATION_DECLARATION_ERROR_CODES',
    'MigrationDeclarationError',
    'validate_declarations',
    'parse_declarations',
]
