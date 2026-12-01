"""单据字段搬运内核 —— 字段白名单 + 默认值 + 派生 + 覆盖，单一实现。

依据: docs/specs/plan-domain-capability-consolidation-2026-11-29.md CAP-39。

主数据 → 业务单据的字段搬运此前在每个转化 / 快照入口手写
`{field: src.get(field) for field in MAP}`，各自决定是否过滤 None、是否补默认值，
属于同构逻辑漂移。本模块只做「按白名单取值」，不读 DB、不写 trace、不做业务判断。
"""

from typing import Any, Callable, Iterable, Mapping, Optional


class TransformError(ValueError):
    """字段搬运失败（缺必填 / 入参非法）。服务层可按需映射为自身错误类型。"""

    def __init__(self, message: str, *, rule: str = 'DOC_TRANSFORM_INVALID',
                 field: Optional[str] = None):
        super().__init__(message)
        self.message = message
        self.rule = rule
        self.field = field


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == '')


def transform(src: Mapping[str, Any],
              mapping: Any,
              *,
              defaults: Optional[Mapping[str, Any]] = None,
              derived: Optional[Mapping[str, Callable[[Mapping[str, Any]], Any]]] = None,
              overrides: Optional[Mapping[str, Any]] = None,
              drop_none: bool = False,
              required: Optional[Iterable[str]] = None,
              error_factory: Optional[Callable[[str], Exception]] = None) -> dict:
    """按白名单把 ``src`` 的字段搬到目标单据载荷。

    :param src: 来源行（报价头 / 订单行等）
    :param mapping: 字段名序列（同名搬运），或 ``{目标字段: 来源字段名 | callable(src)}``
    :param defaults: 仅当来源缺失或为 None 时生效
    :param derived: 派生字段 ``callable(src)``，在 defaults 之后、overrides 之前
    :param overrides: 显式覆盖值，优先级最高
    :param drop_none: True 时移除值为 None 的键（部分更新语义）
    :param required: 必填字段序列，为空 / 缺失时抛错
    :param error_factory: 把缺字段转换为调用方错误类型；缺省抛 TransformError
    """
    if isinstance(mapping, Mapping):
        data = {
            target: (source(src) if callable(source) else src.get(source))
            for target, source in mapping.items()
        }
    else:
        data = {field: src.get(field) for field in mapping}
    if defaults:
        for field, value in defaults.items():
            if data.get(field) is None:
                data[field] = value
    if derived:
        for field, compute in derived.items():
            data[field] = compute(src)
    if overrides:
        data.update(overrides)
    if required:
        for field in required:
            if _is_blank(data.get(field)):
                if error_factory is not None:
                    raise error_factory(field)
                raise TransformError('缺少必填字段 %s' % field, field=field)
    if drop_none:
        return {key: value for key, value in data.items() if value is not None}
    return data