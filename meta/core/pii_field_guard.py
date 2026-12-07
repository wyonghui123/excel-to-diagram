# -*- coding: utf-8 -*-
"""PII 写路径守卫：虚拟明文字段 → 密文/哈希/末四位（子规格 D-PII-04/05）。

职责:
  · ActionExecutor 的 create/update 在落库前统一调用本守卫；
  · 客户端只提交虚拟明文字段（``id_number`` / ``account_no`` / ``iban_plain``），
    密文列、哈希列、末四位列一律由服务端计算；
  · 客户端直写 ``*_encrypted`` / ``*_hash`` ⇒ ``400 PII_SERVER_COMPUTED``；
  · 必填明文字段缺失 ⇒ ``400 PII_REQUIRED``；
  · 字段声明来自 YAML ``semantics.pii``，本模块不维护第二份字段清单。

明文不进入日志：调用方打印 params 前必须先经 :func:`sanitize_for_log`。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from meta.core import pii_crypto
from meta.core.tenant_context import current_tenant_id


class PiiGuardError(Exception):
    """写路径 PII 契约违例（由 ActionExecutor 转为 ActionResult.fail）。"""

    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _pii_of(field) -> Dict[str, Any]:
    semantics = getattr(field, 'semantics', None)
    pii = getattr(semantics, 'pii', None) if semantics is not None else None
    return dict(pii) if isinstance(pii, dict) else {}


def _is_blank(value) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == '')


def _resolve_normalizer(meta_object, pii: Dict[str, Any], params: Dict[str, Any],
                        data: Dict[str, Any]) -> str:
    """哈希归一化器：证件类型优先，其次 YAML 声明，最后通用文档。"""
    id_type = params.get('id_type') or data.get('id_type')
    if id_type is not None and meta_object.get_field('id_type') is not None:
        mapped = pii_crypto.NORMALIZER_BY_ID_TYPE.get(str(id_type))
        if mapped:
            return mapped
    return pii.get('hash_normalizer') or 'generic_doc_no'


class PiiFieldGuard:
    """按 YAML 声明计算 PII 密文 / 哈希 / 末四位。"""

    def prepare_create(self, meta_object, params: Dict[str, Any],
                       data: Dict[str, Any]) -> Dict[str, Any]:
        return self._apply(meta_object, params, data, is_update=False)

    def prepare_update(self, meta_object, params: Dict[str, Any],
                       data: Dict[str, Any]) -> Dict[str, Any]:
        return self._apply(meta_object, params, data, is_update=True)

    # ────────────────────────────
    def _apply(self, meta_object, params: Dict[str, Any],
               data: Dict[str, Any], *, is_update: bool) -> Dict[str, Any]:
        fields = list(getattr(meta_object, 'fields', None) or [])
        pii_fields = [(f, _pii_of(f)) for f in fields if _pii_of(f)]
        if not pii_fields:
            return data

        table = getattr(meta_object, 'table_name', None) or meta_object.id

        # 1) 服务端计算列禁止客户端直写（含空白值以外的任何值）
        for field, pii in pii_fields:
            server_computed = bool(pii.get('encrypted')) or bool(pii.get('hash_of'))
            if not server_computed:
                continue
            if not _is_blank(params.get(field.id)) and field.id in params:
                raise PiiGuardError(
                    'PII_SERVER_COMPUTED',
                    '字段 %s 由服务端计算，禁止直接写入' % field.id)
            last4_column = pii.get('last4_column')
            if last4_column and not _is_blank(params.get(last4_column)):
                raise PiiGuardError(
                    'PII_SERVER_COMPUTED',
                    '字段 %s 由服务端计算，禁止直接写入' % last4_column)

        # 2) 逐个加密列：明文存在则计算三件套
        for field, pii in pii_fields:
            if not pii.get('encrypted'):
                continue
            plain_id = pii.get('plain_field')
            if not plain_id:
                continue
            plain_present = plain_id in params
            plain_value = params.get(plain_id)

            if not plain_present:
                # 更新：未提交明文 ⇒ 保留原密文/哈希/末四位不动
                if is_update:
                    continue
                # 创建：必填密文列缺失明文 ⇒ fail-closed
                if getattr(field, 'required', False) and _is_blank(data.get(field.id)):
                    display = getattr(field, 'name', None) or field.id
                    raise PiiGuardError(
                        'PII_REQUIRED',
                        '请填写 %s 的明文值（%s）' % (display, plain_id))
                continue

            if _is_blank(plain_value):
                if getattr(field, 'required', False):
                    display = getattr(field, 'name', None) or field.id
                    raise PiiGuardError(
                        'PII_REQUIRED',
                        '请填写 %s 的明文值（%s）' % (display, plain_id))
                # 非必填列允许清空
                data[field.id] = None
                if pii.get('last4_column'):
                    data[pii['last4_column']] = None
                for hash_field, hash_pii in pii_fields:
                    if hash_pii.get('hash_of') == plain_id:
                        data[hash_field.id] = None
                continue

            level = pii.get('level') or 'L3'
            tenant_id = current_tenant_id()
            data[field.id] = pii_crypto.encrypt_field(
                str(plain_value), tenant_id=tenant_id, table=table,
                column=field.id, level=level)

            last4_column = pii.get('last4_column')
            if last4_column:
                data[last4_column] = pii_crypto.last4(str(plain_value))

            for hash_field, hash_pii in pii_fields:
                if hash_pii.get('hash_of') != plain_id:
                    continue
                normalizer = _resolve_normalizer(meta_object, hash_pii, params, data)
                data[hash_field.id] = pii_crypto.hash_field(
                    str(plain_value), field_type=normalizer)

        return data

    # ────────────────────────────
    @staticmethod
    def sanitize_for_log(meta_object, params: Optional[Dict[str, Any]]
                         ) -> Optional[Dict[str, Any]]:
        """返回可安全打印的 params 副本：虚拟明文字段值替换为 [REDACTED]。"""
        if not isinstance(params, dict):
            return params
        plain_ids = set()
        for field in (getattr(meta_object, 'fields', None) or []):
            pii = _pii_of(field)
            if pii.get('encrypted') and pii.get('plain_field'):
                plain_ids.add(pii['plain_field'])
        if not plain_ids:
            return params
        safe = dict(params)
        for key in plain_ids:
            if safe.get(key) not in (None, ''):
                safe[key] = '[REDACTED]'
        return safe