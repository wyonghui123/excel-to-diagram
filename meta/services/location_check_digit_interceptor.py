# -*- coding: utf-8 -*-
"""location.check_digit 派生拦截器（MD-F2）。

- 仅作用于 location 的 crud_create / crud_update；
- check_digit 永远由 code 按 mod97_2 重算并覆盖入参，写接口手填无效；
- code 未变且已有 check_digit 时不重复写；历史空值在更新其他字段时补算；
- 优先级 46，早于声明式守卫 (48) 与持久化 (95)。
"""
from __future__ import annotations

from meta.core.interceptors.base import Interceptor
from meta.services.location_masterdata_service import (
    compute_location_check_digit,
)


class LocationCheckDigitInterceptor(Interceptor):
    @property
    def priority(self) -> int:
        return 46

    def should_execute(self, context) -> bool:
        obj = getattr(context, 'meta_object', None)
        obj_id = str(getattr(obj, 'id', '') or '')
        action = str(getattr(context, 'action', '') or '')
        return obj_id == 'location' and action in ('crud_create', 'crud_update')

    def before_action(self, context) -> None:
        params = dict(getattr(context, 'params', None) or {})
        old = dict(getattr(context, 'old_data', None) or {})
        action = str(getattr(context, 'action', '') or '')
        code = params.get('code')
        if (code is None or str(code).strip() == '') and action == 'crud_update':
            code = old.get('code')
            if code is None:
                row_id = getattr(context, 'object_id', None)
                data_source = getattr(context, 'data_source', None)
                if row_id is not None and data_source is not None:
                    try:
                        from meta.core.tenant_sql_guard import (
                            tenant_scoped_query,
                        )
                        rows = tenant_scoped_query(
                            data_source,
                            'SELECT code FROM locations WHERE id = ?', [row_id])
                        if rows:
                            first = rows[0]
                            code = (first.get('code') if isinstance(first, dict)
                                    else first[0])
                    except Exception:  # noqa: BLE001 - 旧库/测试 stub 容错
                        code = None
        if code is None or str(code).strip() == '':
            return
        # 更新且 code 未变化、旧行已有 check_digit、请求未手填 check_digit：
        # 不重复写（保持既有派生值）。
        old_code = old.get('code')
        old_digit = str(old.get('check_digit') or '').strip()
        if action == 'crud_update' and old_code is not None \
                and str(old_code).strip() == str(code).strip() \
                and old_digit and 'check_digit' not in params:
            return
        params['check_digit'] = compute_location_check_digit(code)
        context.params = params

    def after_action(self, context) -> None:
        return None
