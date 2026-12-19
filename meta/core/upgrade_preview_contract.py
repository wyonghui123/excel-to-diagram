# -*- coding: utf-8 -*-
"""升级预览与兼容性评估纯契约（AI-L7 / spec-layered-config-delivery §6.1 / §7）。

唯一持有 ``predicted_disposition``、冲突优先级与审阅状态词表；提供零写入的
逐项处置预测、可导出报告与纯内存 apply/回滚辅助。本模块不建表、不写库、
不提供 API/UI；运行时 apply/账本由 CD-4/AI-L8 门禁触发后接入。
"""
from __future__ import annotations

import copy
import json
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from tools.lib.release_manifest import canonical_json_sha256

#: 统一升级预览处置（§6.1 唯一代码 owner）
PREDICTED_DISPOSITIONS: Tuple[str, ...] = (
    'insert', 'update', 'skip', 'preserve', 'manual_merge', 'revert',
)
#: 人工审阅状态
REVIEW_STATUSES: Tuple[str, ...] = (
    'unreviewed', 'reviewed', 'preserved', 'reverted',
)
DEFAULT_REVIEW_STATUS = 'unreviewed'
#: 冲突/影响分级（供报告排序与 UI/审计消费）
CONFLICT_PRIORITIES: Tuple[str, ...] = (
    'none', 'baseline_update', 'tenant_override', 'both_modified',
    'tenant_new', 'explicit_revert',
)

UPGRADE_PREVIEW_INVALID = 'UPGRADE_PREVIEW_INVALID'
UPGRADE_APPROVAL_REQUIRED = 'UPGRADE_APPROVAL_REQUIRED'
UPGRADE_REVIEW_INVALID = 'UPGRADE_REVIEW_INVALID'
UPGRADE_PREVIEW_ERROR_CODES: Tuple[str, ...] = (
    UPGRADE_PREVIEW_INVALID,
    UPGRADE_APPROVAL_REQUIRED,
    UPGRADE_REVIEW_INVALID,
)


class UpgradePreviewError(ValueError):
    """升级预览契约错误（携带稳定错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> UpgradePreviewError:
    return UpgradePreviewError(code, message)


def _value_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (Mapping, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(',', ':'))
    return str(value).strip()


def _same_value(left: Any, right: Any) -> bool:
    return _value_text(left) == _value_text(right)


def row_key(row: Mapping[str, Any],
            key_fields: Sequence[str]) -> Tuple[str, ...]:
    """按业务键字段取规范化键（空键允许由调用方判错）。"""
    if not isinstance(row, Mapping):
        raise _fail(UPGRADE_PREVIEW_INVALID, '行必须为对象')
    return tuple(_value_text(row.get(field)) for field in key_fields)


def _same_row(left: Mapping[str, Any], right: Mapping[str, Any],
              fields: Sequence[str]) -> bool:
    return all(
        _same_value(left.get(field), right.get(field)) for field in fields)


def _compare_fields(incoming: Optional[Mapping[str, Any]],
                    existing: Optional[Mapping[str, Any]],
                    base: Optional[Mapping[str, Any]],
                    compare_fields: Optional[Sequence[str]]) -> Tuple[str, ...]:
    if compare_fields is not None:
        return tuple(str(field) for field in compare_fields)
    names = set()
    for row in (incoming, existing, base):
        if isinstance(row, Mapping):
            names.update(row.keys())
    return tuple(sorted(names))


def classify_row_disposition(
        incoming: Optional[Mapping[str, Any]],
        existing: Optional[Mapping[str, Any]],
        base: Optional[Mapping[str, Any]] = None,
        *,
        compare_fields: Optional[Sequence[str]] = None,
        approved_revert: bool = False) -> Dict[str, Any]:
    """纯函数：判断单行预测处置（默认 preserve/skip，不自动删除/覆盖保留）。

    - 目标不存在 → ``insert``；
    - 包不再包含该行（incoming 为空）→ ``preserve``（保留租户新增）；
    - 两侧相同 → ``skip``；
    - 显式审批 revert → ``revert``（``requires_approval=True``）；
    - 有基线可比：仅包侧变化 → ``update``；仅目标侧变化（租户覆盖）→ ``skip``；
      两侧都变 → ``manual_merge``；
    - 无基线可比且内容不同 → 保守 ``skip``（保留目标现有值）。
    """
    fields = _compare_fields(incoming, existing, base, compare_fields)
    if incoming is None and existing is None:
        return {
            'predicted_disposition': 'skip',
            'conflict_priority': 'none',
            'review_status': DEFAULT_REVIEW_STATUS,
            'requires_approval': False,
            'changed_fields': (),
        }
    if incoming is None:
        return {
            'predicted_disposition': 'preserve',
            'conflict_priority': 'tenant_new',
            'review_status': DEFAULT_REVIEW_STATUS,
            'requires_approval': False,
            'changed_fields': (),
        }
    if existing is None:
        return {
            'predicted_disposition': 'insert',
            'conflict_priority': 'none',
            'review_status': DEFAULT_REVIEW_STATUS,
            'requires_approval': False,
            'changed_fields': tuple(
                field for field in fields if incoming.get(field) is not None),
        }
    changed = tuple(
        field for field in fields
        if not _same_value(incoming.get(field), existing.get(field)))
    if not changed:
        return {
            'predicted_disposition': 'skip',
            'conflict_priority': 'none',
            'review_status': DEFAULT_REVIEW_STATUS,
            'requires_approval': False,
            'changed_fields': (),
        }
    if approved_revert:
        return {
            'predicted_disposition': 'revert',
            'conflict_priority': 'explicit_revert',
            'review_status': 'reviewed',
            'requires_approval': True,
            'changed_fields': changed,
        }
    if base is not None:
        target_changed = not _same_row(existing, base, fields)
        incoming_changed = not _same_row(incoming, base, fields)
        if target_changed and incoming_changed:
            disposition, priority = 'manual_merge', 'both_modified'
        elif target_changed:
            disposition, priority = 'skip', 'tenant_override'
        elif incoming_changed:
            disposition, priority = 'update', 'baseline_update'
        else:
            disposition, priority = 'skip', 'none'
    else:
        disposition, priority = 'skip', 'tenant_override'
    return {
        'predicted_disposition': disposition,
        'conflict_priority': priority,
        'review_status': DEFAULT_REVIEW_STATUS,
        'requires_approval': False,
        'changed_fields': changed,
    }


def _normalize_key(key: Any) -> Tuple[str, ...]:
    if isinstance(key, (list, tuple)):
        return tuple(str(part) for part in key)
    return (str(key),)


def _normalize_item(item: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(item, Mapping):
        raise _fail(UPGRADE_PREVIEW_INVALID, '预览项必须为对象')
    for required in ('component', 'entity', 'predicted_disposition'):
        if item.get(required) in (None, ''):
            raise _fail(
                UPGRADE_PREVIEW_INVALID,
                '预览项缺少字段 %s' % required)
    disposition = str(item.get('predicted_disposition'))
    if disposition not in PREDICTED_DISPOSITIONS:
        raise _fail(
            UPGRADE_PREVIEW_INVALID,
            'predicted_disposition 非法: %r（合法: %s）'
            % (disposition, '/'.join(PREDICTED_DISPOSITIONS)))
    review_status = str(
        item.get('review_status') or DEFAULT_REVIEW_STATUS)
    if review_status not in REVIEW_STATUSES:
        raise _fail(
            UPGRADE_REVIEW_INVALID,
            'review_status 非法: %r（合法: %s）'
            % (review_status, '/'.join(REVIEW_STATUSES)))
    priority = str(item.get('conflict_priority') or 'none')
    if priority not in CONFLICT_PRIORITIES:
        raise _fail(
            UPGRADE_PREVIEW_INVALID,
            'conflict_priority 非法: %r（合法: %s）'
            % (priority, '/'.join(CONFLICT_PRIORITIES)))
    requires_approval = bool(item.get('requires_approval'))
    if disposition == 'revert' and not requires_approval:
        raise _fail(
            UPGRADE_APPROVAL_REQUIRED,
            'revert 必须标记显式审批（requires_approval=True）: %s'
            % item.get('rule_key', item.get('key')))
    changed = item.get('changed_fields') or ()
    if not isinstance(changed, (list, tuple)):
        raise _fail(UPGRADE_PREVIEW_INVALID, 'changed_fields 必须为字段列表')
    result = {
        'component': str(item.get('component')),
        'entity': str(item.get('entity')),
        'key': list(_normalize_key(item.get('key'))),
        'predicted_disposition': disposition,
        'conflict_priority': priority,
        'review_status': review_status,
        'requires_approval': requires_approval,
        'changed_fields': [str(field) for field in changed],
    }
    for optional in ('schema_version', 'note'):
        if item.get(optional) not in (None, ''):
            result[optional] = str(item.get(optional))
    return result


def _summary(items: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    dispositions = {name: 0 for name in PREDICTED_DISPOSITIONS}
    reviews = {name: 0 for name in REVIEW_STATUSES}
    priorities = {name: 0 for name in CONFLICT_PRIORITIES}
    for item in items:
        dispositions[item['predicted_disposition']] += 1
        reviews[item['review_status']] += 1
        priorities[item['conflict_priority']] += 1
    return {
        'total': len(items),
        'by_disposition': dispositions,
        'by_review_status': reviews,
        'by_conflict_priority': priorities,
        'requires_approval': sum(
            1 for item in items if item.get('requires_approval')),
    }


def _report_hash(report: Mapping[str, Any]) -> str:
    payload = {key: value for key, value in report.items()
               if key != 'report_hash'}
    return canonical_json_sha256(payload)


def build_preview_report(
        items: Iterable[Mapping[str, Any]],
        *,
        package_code: str,
        version: str,
        previous_version: Optional[str] = None) -> Dict[str, Any]:
    """构造零写入升级预览报告（按 component/entity/key 稳定排序）。"""
    if not str(package_code or '').strip():
        raise _fail(UPGRADE_PREVIEW_INVALID, 'package_code 不能为空')
    if not str(version or '').strip():
        raise _fail(UPGRADE_PREVIEW_INVALID, 'version 不能为空')
    normalized = [_normalize_item(item) for item in (items or ())]
    normalized.sort(key=lambda item: (
        item['component'], item['entity'], tuple(item['key'])))
    report: Dict[str, Any] = {
        'package_code': str(package_code),
        'version': str(version),
        'previous_version': str(previous_version or ''),
        'dry_run': True,
        'applied': False,
        'write_count': 0,
        'items': normalized,
        'summary': _summary(normalized),
    }
    report['report_hash'] = _report_hash(report)
    return report


def verify_preview_report(report: Mapping[str, Any]) -> bool:
    """校验报告结构、零写入标记与 hash（fail-closed）。"""
    if not isinstance(report, Mapping):
        raise _fail(UPGRADE_PREVIEW_INVALID, '预览报告必须为对象')
    if report.get('dry_run') is not True:
        raise _fail(UPGRADE_PREVIEW_INVALID, '升级预览必须为 dry_run=True')
    if report.get('applied') is not False or report.get('write_count') != 0:
        raise _fail(UPGRADE_PREVIEW_INVALID, '升级预览必须零写入（applied=False/write_count=0）')
    expected = _report_hash(report)
    if str(report.get('report_hash') or '') != expected:
        raise _fail(UPGRADE_PREVIEW_INVALID, '预览报告 hash 不一致')
    for item in report.get('items') or ():
        _normalize_item(item)
    return True


def update_review_status(
        report: Mapping[str, Any],
        *,
        component: str,
        entity: str,
        key: Any,
        status: str) -> Dict[str, Any]:
    """返回更新审阅状态后的新报告（不修改入参，重算 summary/hash）。"""
    verify_preview_report(report)
    if status not in REVIEW_STATUSES:
        raise _fail(
            UPGRADE_REVIEW_INVALID,
            'review_status 非法: %r（合法: %s）'
            % (status, '/'.join(REVIEW_STATUSES)))
    target_key = list(_normalize_key(key))
    updated = copy.deepcopy(dict(report))
    matched = False
    for item in updated['items']:
        if (item['component'] == component and item['entity'] == entity
                and item['key'] == target_key):
            if status == 'reverted' and item['predicted_disposition'] != 'revert':
                raise _fail(
                    UPGRADE_REVIEW_INVALID,
                    '仅 revert 处置项可标记 reverted: %s/%s/%s'
                    % (component, entity, target_key))
            item['review_status'] = status
            matched = True
            break
    if not matched:
        raise _fail(
            UPGRADE_REVIEW_INVALID,
            '未找到预览项: %s/%s/%s' % (component, entity, target_key))
    updated['summary'] = _summary(updated['items'])
    updated['report_hash'] = _report_hash(updated)
    return updated


def preview_report_to_json(report: Mapping[str, Any]) -> str:
    """导出规范化 UTF-8 JSON 文本（无时间戳，可归档/审计）。"""
    verify_preview_report(report)
    import json as _json
    return _json.dumps(
        report, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


__all__ = [
    'PREDICTED_DISPOSITIONS',
    'REVIEW_STATUSES',
    'DEFAULT_REVIEW_STATUS',
    'CONFLICT_PRIORITIES',
    'UPGRADE_PREVIEW_INVALID',
    'UPGRADE_APPROVAL_REQUIRED',
    'UPGRADE_REVIEW_INVALID',
    'UPGRADE_PREVIEW_ERROR_CODES',
    'UpgradePreviewError',
    'row_key',
    'classify_row_disposition',
    'build_preview_report',
    'verify_preview_report',
    'update_review_status',
    'preview_report_to_json',
]
