# -*- coding: utf-8 -*-
"""[Spec 2026-11-18 FR-001 / FR-012 / FR-P03] 元数据行为契约检查器。

把「YAML 声明」与「运行时注册表」的绑定做成机器可校验：

  C1  ui_view_config 里 `action:` 指向的动作必须已注册（error）；
      无 `action:` 的声明式按钮视为 client_only（不报错）。
  C2  states.rules 的状态迁移必须能对应到一个动作，或显式 system_managed
      （当前为 warning：存量对象未标注，先告警不阻断）。
  C3  UI 动作声明的权限码必须存在于权限声明/种子（error）。
  C4  引用动作的 object_type 必须与 YAML 对象 id 一致（error）。
  C6  中心敏感字段清单中的字段不得出现在列表默认列（error，见 FR-P03）。

CLI:
    python -m meta.core.metadata_contract --check [--bo <id>] [--json] [--strict]
退出码：存在 error 时为 1；--strict 时存在 warning 也为 1。

边界：只读 YAML/注册表，不加载业务库、不写库。
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

logger = logging.getLogger(__name__)

ERROR = 'error'
WARNING = 'warning'

# 前端本地按钮（无 action: 字段）的已知 id；不在表内但无 action 的只告警。
CLIENT_ONLY_ACTIONS = frozenset({
    'create', 'update', 'edit', 'delete', 'batch_delete', 'export', 'import',
    'print',
    'refresh', 'save', 'cancel_edit', 'copy_link', 'assign', 'unassign',
    'list', 'view', 'submit_for_approval',
})


@dataclass
class Issue:
    level: str
    object_id: str
    code: str
    message: str
    suggestion: str = ''

    def to_dict(self) -> Dict[str, Any]:
        return {
            'level': self.level,
            'object_id': self.object_id,
            'code': self.code,
            'message': self.message,
            'suggestion': self.suggestion,
        }


# ─────────────────────────────────────────────────────────────────────────────
# 数据装载
# ─────────────────────────────────────────────────────────────────────────────

def load_objects() -> List[Any]:
    """加载全部 YAML 元数据对象（优先复用 registry 缓存）。"""
    from meta import get_meta_object, registry
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory

    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())
    objects = []
    for object_id in registry.list_objects():
        obj = get_meta_object(object_id)
        if obj is not None:
            objects.append(obj)
    return objects


def _iter_action_entries(obj: Any) -> Iterable[Dict[str, Any]]:
    """遍历 list / detail / facets / tabs 中声明的动作项。"""
    ui = getattr(obj, 'ui_view_config', None)
    if ui is None:
        return
    list_cfg = getattr(ui, 'list', None)
    for entry in getattr(list_cfg, 'actions', []) or []:
        yield _as_entry(entry)
    detail = getattr(ui, 'detail', None)
    if detail is None:
        return
    for entry in getattr(detail, 'actions', []) or []:
        yield _as_entry(entry)
    for group in ('facets', 'tabs'):
        for section in getattr(detail, group, []) or []:
            for entry in getattr(section, 'actions', []) or []:
                yield _as_entry(entry)


def _as_entry(entry: Any) -> Dict[str, Any]:
    if isinstance(entry, dict):
        return entry
    return {'id': str(entry)}


def _action_target(entry: Dict[str, Any]) -> Optional[str]:
    """UI 动作项指向的注册动作 id；None 表示声明式本地按钮。"""
    target = entry.get('action')
    if target:
        return str(target)
    return None


def _collect_strings(node: Any) -> Iterable[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _collect_strings(value)
    elif isinstance(node, (list, tuple, set)):
        for value in node:
            yield from _collect_strings(value)


def _migration_text_cache() -> str:
    global _MIGRATION_TEXT
    try:
        return _MIGRATION_TEXT  # type: ignore[name-defined]
    except NameError:
        pass
    root = Path(__file__).resolve().parents[1] / 'migrations'
    chunks: List[str] = []
    for path in sorted(root.glob('*.py')):
        try:
            chunks.append(path.read_text(encoding='utf-8', errors='ignore'))
        except OSError:
            continue
    _MIGRATION_TEXT = '\n'.join(chunks)  # type: ignore[name-defined]
    return _MIGRATION_TEXT  # type: ignore[name-defined]


def declared_permission_codes(objects: List[Any]) -> Set[str]:
    """权限码全集：YAML 声明 + 每个对象的 canonical CRUD + 迁移脚本字面量。

    canonical 四码由 permission_sync 自动播种，不依赖迁移脚本里的 f-string。
    """
    codes: Set[str] = set()
    for obj in objects:
        object_id = str(getattr(obj, 'id', '') or '')
        authorization = getattr(obj, 'authorization', None)
        if isinstance(authorization, dict):
            codes.update(_collect_strings(authorization))
        for entry in _iter_action_entries(obj):
            if entry.get('permission'):
                codes.add(str(entry['permission']))
        for action in ('create', 'read', 'update', 'delete'):
            if object_id:
                codes.add('%s:%s' % (object_id, action))
    text = _migration_text_cache()
    return codes, text


def _sensitive_field_ids() -> Set[str]:
    try:
        from meta.core.security.sensitive_fields import UI_HIDDEN_IDS
        return {str(item) for item in UI_HIDDEN_IDS}
    except Exception:  # noqa: BLE001 - 清单缺失时跳过 C6
        return set()


# ─────────────────────────────────────────────────────────────────────────────
# 规则
# ─────────────────────────────────────────────────────────────────────────────

def check_object(obj: Any, registry: Any, allowed_permissions: Optional[Set[str]] = None,
                 permission_text: Optional[str] = None,
                 sensitive_ids: Optional[Set[str]] = None) -> List[Issue]:
    """检查单个对象，返回问题清单。"""
    object_id = str(getattr(obj, 'id', '') or '')
    issues: List[Issue] = []
    referenced: Dict[str, Any] = {}

    # C1 / C3 / C4
    for entry in _iter_action_entries(obj):
        action_id = _action_target(entry)
        if not action_id:
            local_id = str(entry.get('id') or '')
            if local_id and local_id not in CLIENT_ONLY_ACTIONS:
                issues.append(Issue(
                    WARNING, object_id, 'C1_CLIENT_ONLY',
                    '本地按钮 %r 未声明 action，且不在已知客户端动作清单' % local_id,
                    '确认是否纯前端按钮；若是，加入 CLIENT_ONLY_ACTIONS'))
            continue

        if action_id in CLIENT_ONLY_ACTIONS:
            continue

        if not registry.has(action_id):
            issues.append(Issue(
                ERROR, object_id, 'C1_ACTION_MISSING',
                'YAML 声明的动作 %r 未在 BO action registry 注册' % action_id,
                '在对应 BO YAML 的 action_runtime 声明该动作（大 schema 用 *_ref 外置），'
                '或从 YAML 移除'))
            continue

        meta = registry.get(action_id)
        referenced[action_id] = meta
        if str(getattr(meta, 'object_type', '') or '') != object_id:
            # 跨对象动作（如 sales_order_schedule → customer_invoice.create_from_schedule）
            # 是既有合法模式，只告警；同对象前缀的错注册才是 error。
            level = ERROR if action_id.split('.')[0] == object_id else WARNING
            issues.append(Issue(
                level, object_id, 'C4_OBJECT_TYPE',
                '动作 %r 的 object_type=%r 与 YAML 对象 %r 不一致'
                % (action_id, getattr(meta, 'object_type', None), object_id),
                '跨对象动作确认是否为有意的转化/联动动作；同对象动作请修正 object_type'))

        perm = entry.get('permission')
        if perm:
            issues.extend(_check_permission(
                object_id, str(perm), allowed_permissions, permission_text))

    # 动作注册自身声明的权限码
    for action_id, meta in referenced.items():
        perm = getattr(meta, 'permission_required', None)
        if perm:
            issues.extend(_check_permission(
                object_id, str(perm), allowed_permissions, permission_text))

    # C2 状态迁移 ↔ 动作
    register = getattr(obj, 'rules', []) or []
    for rule in register:
        if getattr(rule, 'type', None) != 'state_transition' and \
                getattr(getattr(rule, 'rule_type', None), 'value', '') != 'state_transition':
            continue
        if getattr(rule, 'system_managed', False):
            continue
        rule_id = str(getattr(rule, 'id', '') or '')
        candidates = _transition_candidates(object_id, rule_id)
        if any(registry.has(candidate) for candidate in candidates):
            continue
        issues.append(Issue(
            WARNING, object_id, 'C2_TRANSITION_UNBOUND',
            '状态迁移 %r 未找到对应动作（候选：%s）'
            % (rule_id, ', '.join(sorted(candidates))),
            '注册对应动作，或在 YAML 该条规则声明 system_managed: true'))

    # C6 敏感字段不得出现在列表默认列
    if sensitive_ids:
        list_cfg = getattr(getattr(obj, 'ui_view_config', None), 'list', None)
        for column in getattr(list_cfg, 'columns', []) or []:
            field = column.get('field') if isinstance(column, dict) else getattr(
                column, 'field', None)
            if field and str(field) in sensitive_ids:
                issues.append(Issue(
                    ERROR, object_id, 'C6_SENSITIVE_IN_LIST',
                    '敏感字段 %r 出现在列表默认列' % field,
                    '从 ui_view_config.list.columns 移除，或申请从敏感清单豁免'))

    return issues


def _check_permission(object_id: str, code: str, allowed: Optional[Set[str]],
                      text: Optional[str]) -> List[Issue]:
    if allowed is None and text is None:
        return []
    if allowed is not None and code in allowed:
        return []
    if text is not None and code in text:
        return []
    return [Issue(
        ERROR, object_id, 'C3_PERMISSION_UNDECLARED',
        '权限码 %r 未在 YAML 声明或权限种子中出现' % code,
        '在 YAML authorization 声明该码，或在迁移中播种 permissions')]


def _transition_candidates(object_id: str, rule_id: str) -> Set[str]:
    short = rule_id
    for suffix in ('_quotation', '_order', '_contract', '_invoice',
                   '_requisition', '_return'):
        if short.endswith(suffix):
            short = short[:-len(suffix)]
            break
    return {'%s.%s' % (object_id, short), '%s.%s' % (object_id, rule_id)}


# ─────────────────────────────────────────────────────────────────────────────
# 入口
# ─────────────────────────────────────────────────────────────────────────────

def collect_issues(objects: Optional[List[Any]] = None,
                   registry: Any = None,
                   only: Optional[str] = None) -> List[Issue]:
    if registry is None:
        from meta.core.bo_action_registry import BoActionRegistry
        registry = BoActionRegistry()
        # 注册在应用启动时完成；CLI 需显式触发一次。
        try:
            from meta.services.bo_action_registrations import register_all_bo_actions
            register_all_bo_actions(registry)
        except Exception as error:  # noqa: BLE001 - 注册失败交由后续 C1 暴露
            logger.warning('[metadata_contract] 动作注册加载失败: %s', error)
    objects = objects if objects is not None else load_objects()
    codes, text = declared_permission_codes(objects)
    sensitive = _sensitive_field_ids()
    issues: List[Issue] = []
    for obj in objects:
        if only and str(getattr(obj, 'id', '')) != only:
            continue
        issues.extend(check_object(obj, registry, codes, text, sensitive))
    return issues


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='元数据行为契约检查')
    parser.add_argument('--check', action='store_true', help='执行检查（默认）')
    parser.add_argument('--bo', default=None, help='只检查指定对象 id')
    parser.add_argument('--json', action='store_true', help='输出 JSON')
    parser.add_argument('--strict', action='store_true', help='warning 也视为失败')
    args = parser.parse_args(argv)

    issues = collect_issues(only=args.bo)
    errors = [item for item in issues if item.level == ERROR]
    warnings = [item for item in issues if item.level == WARNING]

    if args.json:
        print(json.dumps({
            'errors': [item.to_dict() for item in errors],
            'warnings': [item.to_dict() for item in warnings],
            'checked_objects': len({item.object_id for item in issues}) or None,
        }, ensure_ascii=False, indent=2))
    else:
        for item in errors + warnings:
            print('[%s] %s %s: %s' % (
                item.level.upper(), item.object_id, item.code, item.message))
        print('检查完成：error=%d, warning=%d' % (len(errors), len(warnings)))

    if errors or (args.strict and warnings):
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
