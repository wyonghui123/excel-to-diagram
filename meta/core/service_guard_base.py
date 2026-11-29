# -*- coding: utf-8 -*-
"""领域守卫基类 —— 统一守卫错误语义与 DataSource 读写骨架。

背景：
  `meta/services` 下 41 个 `*Guard*` 各自复制同一套骨架
  （`XxxGuardError` + `__init__(ds)` + `_one/_all/_execute` + `_load_type`），
  差异属于无意漂移。本模块提供唯一基类，存量守卫按批迁移，
  未迁移的守卫不受影响（继承关系单向，无反向依赖）。

SSOT 裁决（2026-11-29，详见
`docs/specs/plan-domain-capability-consolidation-2026-11-29.md` §12.3）：
  1. `DomainGuardError` 继承 `ValueError` 而非规范骨架中的 `Exception`：
     存量 5 个守卫错误本就是 `ValueError` 子类，改为 `Exception` 会让
     `except ValueError` 失效（语义回退）；本类同时补齐 `status_code` 属性。
  2. `rule` 缺省保留基类默认值（`GUARD_VIOLATION`），显式传入时以入参为准；
     子类错误码（如 `PO_*` / `C-PC-*`）由调用方显式传入，语义不变。

本模块只做骨架，不含任何业务规则；不读全局配置、不 fail-open。
"""

from typing import Any, Dict, List, NoReturn, Optional


class DomainGuardError(ValueError):
    """领域守卫拒绝写入的统一错误。

    `field_name` / `rule` 供前端定位字段与规则；`status_code` 为声明值，
    实际 HTTP 状态由上层（拦截器 → `ValidationFailedError`）决定。
    """

    rule = 'GUARD_VIOLATION'
    status_code = 422

    def __init__(self, message: str, field_name: str = '', rule: Optional[str] = None,
                 *, status_code: Optional[int] = None,
                 details: Optional[Any] = None):
        super().__init__(message)
        self.message = message
        self.field_name = field_name
        if rule:
            self.rule = rule
        if status_code is not None:
            self.status_code = status_code
        self.details = details


class ServiceGuard:
    """守卫服务骨架：持有 DataSource，提供统一的读写原语与抛错入口。

    子类可覆写 `_one/_all/_execute`（现有守卫已各自覆写时保持其实现），
    并设置 `error_class` 以让 `fail()` 抛出具名守卫错误。
    """

    #: 守卫对应的业务对象类型（如 'sales_order'），供日志 / 错误详情使用
    object_type = ''
    #: `_load_type` 使用的类型表名；留空时 `_load_type` 视为不可用
    type_table = ''
    #: `fail()` 抛出的错误类型，子类可覆盖为具名 GuardError
    error_class = DomainGuardError

    def __init__(self, data_source):
        self.ds = data_source

    # ---------- 读取 / 写入原语 ----------

    def _one(self, sql: str, params: Any = ()) -> Optional[Dict[str, Any]]:
        """返回首行，无行返回 None。"""
        rows = self.ds.query(sql, list(params) if params else [])
        return rows[0] if rows else None

    def _all(self, sql: str, params: Any = ()) -> List[Dict[str, Any]]:
        """返回全部行（空集合返回 []）。"""
        return list(self.ds.query(sql, list(params) if params else []) or [])

    def _execute(self, sql: str, params: Any = ()) -> int:
        """执行写语句，返回受影响行数（DataSource 语义）。"""
        return self.ds.execute(sql, list(params) if params else [])

    def _load_type(self, type_id: Any) -> Optional[Dict[str, Any]]:
        """按主键加载类型定义行；未声明 `type_table` 时抛 NotImplementedError。"""
        if not self.type_table:
            raise NotImplementedError(
                f'{type(self).__name__} 未声明 type_table，不能使用 _load_type')
        if type_id is None or type_id == '':
            return None
        return self._one(f'SELECT * FROM {self.type_table} WHERE id = ?', [type_id])

    # ---------- 抛错入口 ----------

    def fail(self, message: str, *, field_name: str = '', rule: str = '') -> NoReturn:
        """以本守卫的错误类型拒绝写入（供新守卫 / 迁移中的守卫统一使用）。"""
        raise self.error_class(message, field_name=field_name, rule=rule)