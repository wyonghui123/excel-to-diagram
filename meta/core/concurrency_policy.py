# -*- coding: utf-8 -*-
"""[P4-5a 2026-11-23] 状态动作乐观锁声明（T4）。

对象 YAML 顶层声明并发策略，缺省 = 关闭（存量行为零变化）：

    concurrency:
      strategy: optimistic   # optimistic | none
      required: false        # true = 状态动作入参缺 version 直接拒绝
      field: version         # 可省略，默认取 document.version_field

为什么单独成文件而不是给 ``yaml_loader`` 建模：``MetaObject`` 会丢弃未建模的键，
新增模型字段会影响全部对象的构造路径；本声明只服务 ``apply_state`` 与检查器，
沿用 ``action_runtime_loader`` 的独立读取方式。

字段必须是整型自增列。业务版本号（如 BOM ``version`` 对象）不得声明本块。
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from meta.core import yaml_compat as yaml  # 全量 schema 扫描走 libyaml

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'

STRATEGIES = frozenset({'optimistic', 'none'})
ALLOWED_KEYS = frozenset({'field', 'strategy', 'required'})
INTEGER_TYPES = frozenset({'integer', 'int', 'bigint'})


class ConcurrencyDeclarationError(ValueError):
    """并发策略声明非法（未知键 / 策略取值 / 字段不可用）。"""


@dataclass(frozen=True)
class ConcurrencyPolicy:
    """一个对象的状态动作并发策略。"""

    object_type: str
    field: str
    strategy: str = 'optimistic'
    required: bool = False

    @property
    def enabled(self) -> bool:
        return self.strategy == 'optimistic'


def _read_document(object_type: str) -> Optional[Dict[str, Any]]:
    path = SCHEMA_DIR / '{0}.yaml'.format(object_type)
    if not path.exists():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except Exception:  # noqa: BLE001 - 解析失败由 platform_check 的 schema 机制报告
        return None
    return data if isinstance(data, dict) else None


@lru_cache(maxsize=None)
def _cached_document(object_type: str) -> Optional[Dict[str, Any]]:
    return _read_document(object_type)


def clear_cache() -> None:
    """清空声明缓存（测试与长驻进程热加载使用）。"""
    _cached_document.cache_clear()


def _field_types(data: Dict[str, Any]) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for field in data.get('fields') or []:
        if isinstance(field, dict) and field.get('id'):
            result[str(field['id'])] = str(field.get('type') or '')
    return result


def _validate(data: Dict[str, Any], raw: Any) -> List[str]:
    """返回声明错误列表；空列表表示合法。"""
    if not isinstance(raw, dict):
        return ['concurrency 必须是映射']

    errors: List[str] = []
    unknown = sorted(set(raw) - ALLOWED_KEYS)
    if unknown:
        errors.append('concurrency 含未知键 {0}'.format(', '.join(unknown)))

    strategy = raw.get('strategy', 'optimistic')
    if strategy not in STRATEGIES:
        errors.append('strategy 取值必须是 {0}'.format('/'.join(sorted(STRATEGIES))))

    required = raw.get('required', False)
    if not isinstance(required, bool):
        errors.append('required 必须是布尔值')
    elif required and strategy == 'none':
        errors.append('strategy=none 时不允许 required=true')

    field = raw.get('field')
    if field is None:
        document = data.get('document') or {}
        field = document.get('version_field')
        if not field:
            errors.append('未声明 field，且对象缺少 document.version_field')
    if field is not None:
        field = str(field)
        types = _field_types(data)
        if field not in types:
            errors.append('字段 {0} 未在 fields 中声明'.format(field))
        elif types[field] not in INTEGER_TYPES:
            errors.append('字段 {0} 必须是整型（当前 {1}）'.format(field, types[field]))
    return errors


def _resolve_field(data: Dict[str, Any], raw: Dict[str, Any]) -> str:
    field = raw.get('field')
    if field is None:
        field = (data.get('document') or {}).get('version_field')
    return str(field)


def get_policy(object_type: str) -> Optional[ConcurrencyPolicy]:
    """读取对象并发策略；未声明返回 None（= 关闭）。

    声明非法时抛 ConcurrencyDeclarationError：运行期不能静默降级为无锁。
    """
    data = _cached_document(object_type)
    if not data:
        return None
    raw = data.get('concurrency')
    if raw is None:
        return None
    errors = _validate(data, raw)
    if errors:
        raise ConcurrencyDeclarationError(
            '{0}: {1}'.format(object_type, '; '.join(errors)))
    return ConcurrencyPolicy(
        object_type=object_type,
        field=_resolve_field(data, raw),
        strategy=str(raw.get('strategy', 'optimistic')),
        required=bool(raw.get('required', False)),
    )


#: platform_check 使用的别名：沿用 load_policy 语义更直观
load_policy = get_policy


def collect_errors() -> List[Tuple[str, str, str]]:
    """供 platform_check 的 schema 机制消费：(bo, path, message)。"""
    issues: List[Tuple[str, str, str]] = []
    for path in sorted(SCHEMA_DIR.glob('*.yaml'), key=lambda p: p.name):
        if path.name.startswith('_'):
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception:  # noqa: BLE001 - 结构错误由 declaration_gate 报告
            continue
        if not isinstance(data, dict):
            continue
        object_type = data.get('id')
        raw = data.get('concurrency')
        if not object_type or raw is None:
            continue
        for message in _validate(data, raw):
            issues.append((str(object_type), str(path), message))
    return issues
