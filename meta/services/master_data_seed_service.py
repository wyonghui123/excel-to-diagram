# -*- coding: utf-8 -*-
"""AI-L4r：主数据种子（L4）独立导入运行时（账本/审批/行级错误/API）。

边界（spec-layered-config-delivery §2 / §14.4）：
  · 只服务 L4 主数据种子导入轨，与 Customizing Package / package_deployments
    分账本（seed_deployments）、分审批（seed-apply）、分事务；
  · 不写 L5 交易/运行数据、不触碰配置表、不安装代码扩展；
  · manifest/seed_ref/行级冲突分类复用 ``master_data_seed_contract``，预测处置词表
    复用 ``upgrade_preview_contract``，不复制第二份词表；
  · 目标主数据表由既有元数据 owner（meta/schemas + schema_metadata）派生并校验
    ``master_data`` 类别与租户归属，不在服务内复制表清单；
  · apply 前必须通过 release_gate ``seed-apply`` 审批环境变量（fail-closed）；
    显式 revert 另需 ``config-revert`` 审批 + approved_reverts 逐键确认。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core import master_data_seed_contract as seed_contract
from meta.core import schema_metadata
from meta.core.upgrade_preview_contract import PREDICTED_DISPOSITIONS
from tools.lib import release_gate
from tools.lib.release_manifest import canonical_json_sha256

logger = logging.getLogger(__name__)

TABLE = seed_contract.SEED_LEDGER_TABLE
BATCH_TABLE = 'seed_manifest_batches'
AUDIT_OBJECT_TYPE = 'seed_deployment'
SEED_APPROVAL_ACTION = 'seed-apply'
SEED_REVERT_APPROVAL_ACTION = 'config-revert'
_TABLE_NAME_RE = re.compile(r'^[a-z_][a-z0-9_]*$')
_SYSTEM_COLUMNS = frozenset({
    'id', 'tenant_id', 'created_at', 'created_by', 'updated_at',
    'updated_by', 'uid',
})

SEED_MANIFEST_INVALID = seed_contract.SEED_CONTRACT_INVALID
SEED_SCOPE_DENIED = 'SEED_SCOPE_DENIED'
SEED_BUSINESS_OBJECT_INVALID = 'SEED_BUSINESS_OBJECT_INVALID'
SEED_HASH_MISMATCH = 'SEED_HASH_MISMATCH'
SEED_APPROVAL_REQUIRED = 'SEED_APPROVAL_REQUIRED'
SEED_REVERT_APPROVAL_REQUIRED = 'SEED_REVERT_APPROVAL_REQUIRED'
SEED_REVERT_TARGET_MISSING = 'SEED_REVERT_TARGET_MISSING'
SEED_LEDGER_NOT_FOUND = 'SEED_LEDGER_NOT_FOUND'
SEED_LEDGER_INVALID = seed_contract.SEED_LEDGER_INVALID
SEED_LEDGER_REPLAY_CONFLICT = 'SEED_LEDGER_REPLAY_CONFLICT'
SEED_LEDGER_STATUS_INVALID = 'SEED_LEDGER_STATUS_INVALID'
SEED_ROW_APPLY_FAILED = 'SEED_ROW_APPLY_FAILED'
SEED_IN_CONFIG_PACKAGE = seed_contract.SEED_IN_CONFIG_PACKAGE
SEED_BATCH_INVALID = 'SEED_BATCH_INVALID'
SEED_BATCH_NOT_FOUND = 'SEED_BATCH_NOT_FOUND'
SEED_COMPENSATION_UNAVAILABLE = 'SEED_COMPENSATION_UNAVAILABLE'


class MasterDataSeedError(RuntimeError):
    """种子导入运行时错误（携带稳定错误码，API 层映射为 4xx/5xx）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _meta_db():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _value_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (Mapping, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value).strip()


def _scope_allows(scope: Any, tenant_id: Any) -> bool:
    if tenant_id in (None, ''):
        return False
    target = str(tenant_id)
    if isinstance(scope, str):
        return scope in ('*', 'all') or scope == target
    if isinstance(scope, (list, tuple)):
        return any(
            str(item) in ('*', 'all') or str(item) == target
            for item in scope)
    if isinstance(scope, Mapping):
        if 'tenants' in scope:
            return _scope_allows(scope.get('tenants'), tenant_id)
        if 'tenant_id' in scope:
            return str(scope.get('tenant_id')) == target
    return False


def _normalize_request_keys(values: Iterable[Any]) -> set:
    result = set()
    for item in values or ():
        if isinstance(item, Mapping):
            item = item.get('key')
        if item in (None, ''):
            continue
        if isinstance(item, (list, tuple)):
            result.add(tuple(str(part) for part in item))
        else:
            result.add((str(item),))
    return result


def _resolve_master_data_target(business_object: str) -> Dict[str, Any]:
    """由元数据 owner 派生主数据表/列/必填字段（只接受 master_data 租户对象）。"""
    name = str(business_object or '').strip()
    if not name:
        raise MasterDataSeedError(
            SEED_BUSINESS_OBJECT_INVALID, 'business_object 不能为空')
    try:
        doc = schema_metadata.load_schema_document(name)
    except FileNotFoundError as exc:
        raise MasterDataSeedError(
            SEED_BUSINESS_OBJECT_INVALID,
            '未知 business_object: %s' % name) from exc
    semantics = doc.get('semantics') if isinstance(doc.get('semantics'), Mapping) else {}
    category = str(
        doc.get('bo_category') or semantics.get('category') or '').strip()
    if category != 'master_data':
        raise MasterDataSeedError(
            SEED_BUSINESS_OBJECT_INVALID,
            'business_object %s 非 L4 主数据对象（category=%r）'
            % (name, category or 'unknown'))
    tenancy = str(doc.get('tenancy') or '').strip()
    if tenancy != 'tenant':
        raise MasterDataSeedError(
            SEED_BUSINESS_OBJECT_INVALID,
            'business_object %s 非租户作用域主数据（tenancy=%r）'
            % (name, tenancy or 'unknown'))
    table_name = str(doc.get('table_name') or doc.get('id') or '').strip()
    if not table_name or not _TABLE_NAME_RE.match(table_name):
        raise MasterDataSeedError(
            SEED_BUSINESS_OBJECT_INVALID,
            'business_object %s 表名非法: %r' % (name, table_name))
    fields = schema_metadata.schema_fields(name)
    id_to_column: Dict[str, str] = {}
    columns: List[str] = []
    field_types: Dict[str, str] = {}
    required: List[str] = []
    for item in fields:
        field_id = str(item.get('id') or '')
        column = str(item.get('db_column') or field_id)
        if not field_id or not column:
            continue
        id_to_column[field_id] = column
        field_semantics = item.get('semantics') if isinstance(
            item.get('semantics'), Mapping) else {}
        if (column in _SYSTEM_COLUMNS or field_id in _SYSTEM_COLUMNS
                or bool(field_semantics.get('primary_key'))
                or bool(field_semantics.get('audit_field'))):
            continue
        if column not in columns:
            columns.append(column)
            field_types[column] = str(item.get('type') or 'string')
        if (bool(item.get('required'))
                and not bool(item.get('nullable'))
                and 'default' not in item):
            required.append(column)
    if not columns:
        raise MasterDataSeedError(
            SEED_BUSINESS_OBJECT_INVALID,
            'business_object %s 无可用主数据字段' % name)
    return {
        'business_object': name,
        'table_name': table_name,
        'columns': tuple(columns),
        'required': tuple(dict.fromkeys(required)),
        'id_to_column': id_to_column,
        'field_types': field_types,
        'tenancy': tenancy,
    }


def _reject_package_like_manifest(manifest: Mapping[str, Any]) -> None:
    """种子服务只接受独立 seed manifest；拒绝配置包/扩展包 payload 混入。"""
    forbidden_keys = (
        'components', 'package_format_version', 'package_code',
        'master_data_seed_refs', 'seed_rows', 'seed_template', 'seed_data',
    )
    hits = [key for key in forbidden_keys if key in manifest]
    if hits:
        raise MasterDataSeedError(
            SEED_IN_CONFIG_PACKAGE,
            '种子导入只接受独立 seed manifest，检测到配置包/内嵌种子字段: %s'
            % ','.join(hits))


def _seed_sha256(normalized_manifest: Mapping[str, Any],
                 rows: Sequence[Mapping[str, Any]]) -> str:
    payload = {
        'seed_code': normalized_manifest['seed_code'],
        'version': normalized_manifest['version'],
        'business_object': normalized_manifest['business_object'],
        'scope': normalized_manifest['scope'],
        'conflict_strategy': normalized_manifest['conflict_strategy'],
        'business_key_fields': list(normalized_manifest['business_key_fields']),
        'columns': list(normalized_manifest.get('columns') or ()),
        'rows': [dict(row) for row in rows],
    }
    return canonical_json_sha256(payload)


def _canonicalize_rows(rows: Iterable[Any],
                       id_to_column: Mapping[str, str]
                       ) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for row in rows or ():
        if not isinstance(row, Mapping):
            result.append(row)  # type: ignore[arg-type]
            continue
        mapped: Dict[str, Any] = {}
        for name, value in row.items():
            mapped[id_to_column.get(str(name), str(name))] = value
        result.append(mapped)
    return result


def _coerce_for_write(column: str, field_types: Mapping[str, str],
                      value: Any) -> Any:
    if value is None:
        return None
    ftype = field_types.get(column, 'string')
    if ftype in ('json', 'object', 'array') and isinstance(
            value, (Mapping, list, tuple)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return 1 if value else 0
    return value


class MasterDataSeedService:
    """L4 种子导入账本与 plan/apply 运行时。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            self._ds = _meta_db()
        return self._ds

    # ------------------------------------------------------------------
    # 账本记录
    # ------------------------------------------------------------------

    def _decode_row(self, row: Mapping[str, Any]) -> Dict[str, Any]:
        record = dict(row)
        raw = record.get('result')
        if not raw and record.get('result_json') not in (None, ''):
            raw = record.get('result_json')
        if raw in (None, ''):
            result: Any = {}
        elif isinstance(raw, (Mapping, list, tuple)):
            result = raw
        else:
            try:
                result = json.loads(raw)
            except (TypeError, ValueError):
                result = {}
        record['result'] = result
        return record

    def _find_by_release(self, tenant_id: int, env: str, seed_code: str,
                         version: str, seed_sha256: str
                         ) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE tenant_id = ? AND env = ? AND '
            'seed_code = ? AND version = ? AND seed_sha256 = ? '
            'ORDER BY id DESC LIMIT 1'.format(TABLE),
            (int(tenant_id), env, seed_code, version, seed_sha256))
        return self._decode_row(rows[0]) if rows else None

    def record_deployment(self, record: Mapping[str, Any], *,
                          user_id: Any = None, user_name: str = None
                          ) -> Dict[str, Any]:
        """幂等写入种子账本：同发布键同 plan_hash 复用；不同 plan_hash 拒绝。"""
        try:
            validated = seed_contract.validate_seed_deployment_record(record)
        except seed_contract.SeedContractError as exc:
            raise MasterDataSeedError(SEED_LEDGER_INVALID, exc.message) from exc
        tenant_id = int(validated.get('tenant_id') or 0)
        env = str(validated.get('env') or 'default')
        seed_code = str(validated['seed_code'])
        version = str(validated['version'])
        seed_sha256 = str(validated['seed_sha256'])
        plan_hash = str(validated['plan_hash'])
        existing = self._find_by_release(
            tenant_id, env, seed_code, version, seed_sha256)
        if existing is not None:
            if existing.get('plan_hash') != plan_hash:
                raise MasterDataSeedError(
                    SEED_LEDGER_REPLAY_CONFLICT,
                    '同一种子发布键已存在不同 plan_hash 的账本记录: '
                    '%s@%s env=%s tenant=%s'
                    % (seed_code, version, env, tenant_id))
            return {'record': existing, 'created': False, 'idempotent': True}

        result = validated.get('result')
        if result is None:
            result = {}
        result_json = json.dumps(
            result, ensure_ascii=False, sort_keys=True)
        now = _now()
        applied_at = validated.get('applied_at') or now
        code_release_id = validated.get('code_release_id')
        with self.ds.transaction():
            self.ds.execute(
                'INSERT INTO {0} (tenant_id, env, seed_code, version, '
                'seed_sha256, plan_hash, status, approval, applied_by, '
                'applied_at, result_json, code_release_id, created_at, '
                'updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
                .format(TABLE),
                (
                    tenant_id,
                    env,
                    seed_code,
                    version,
                    seed_sha256,
                    plan_hash,
                    str(validated['status']),
                    str(validated.get('approval') or ''),
                    str(validated.get('applied_by') or ''),
                    applied_at,
                    result_json,
                    None if code_release_id in (None, '') else str(code_release_id),
                    now,
                    now,
                ),
            )
            created = self._find_by_release(
                tenant_id, env, seed_code, version, seed_sha256)
        if created is None:
            raise MasterDataSeedError(
                SEED_LEDGER_INVALID, '种子账本记录写入后未能读回')
        self._audit('CREATE', created, user_id=user_id, user_name=user_name)
        return {'record': created, 'created': True, 'idempotent': False}

    def update_status(self, deployment_id: Any, status: str, *,
                      result: Optional[Mapping[str, Any]] = None,
                      user_id: Any = None, user_name: str = None
                      ) -> Dict[str, Any]:
        if str(status) not in seed_contract.SEED_LEDGER_STATUSES:
            raise MasterDataSeedError(
                SEED_LEDGER_STATUS_INVALID,
                'status 非法: %r（合法: %s）'
                % (status, '/'.join(seed_contract.SEED_LEDGER_STATUSES)))
        existing = self.get_deployment(deployment_id)
        if existing is None:
            raise MasterDataSeedError(
                SEED_LEDGER_NOT_FOUND,
                '种子账本记录不存在: %r' % (deployment_id,))
        result_value = dict(result) if result is not None else dict(
            existing.get('result') or {})
        result_json = json.dumps(
            result_value, ensure_ascii=False, sort_keys=True)
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET status = ?, result_json = ?, updated_at = ? '
                'WHERE id = ?'.format(TABLE),
                (str(status), result_json, _now(), existing['id']),
            )
        updated = self.get_deployment(deployment_id)
        if updated is None:
            raise MasterDataSeedError(
                SEED_LEDGER_NOT_FOUND,
                '种子账本记录更新后未找到: %r' % (deployment_id,))
        self._audit('UPDATE', updated, user_id=user_id, user_name=user_name,
                    old_data=existing)
        return updated

    def get_deployment(self, deployment_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(TABLE), (deployment_id,))
        return self._decode_row(rows[0]) if rows else None

    def list_deployments(self, *, tenant_id: Optional[int] = None,
                         env: Optional[str] = None,
                         seed_code: Optional[str] = None,
                         limit: int = 100) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if tenant_id is not None:
            clauses.append('tenant_id = ?')
            params.append(int(tenant_id))
        if env not in (None, ''):
            clauses.append('env = ?')
            params.append(str(env))
        if seed_code not in (None, ''):
            clauses.append('seed_code = ?')
            params.append(str(seed_code))
        sql = 'SELECT * FROM {0}'.format(TABLE)
        if clauses:
            sql += ' WHERE ' + ' AND '.join(clauses)
        sql += ' ORDER BY id DESC LIMIT ?'
        params.append(max(1, int(limit)))
        return [self._decode_row(row)
                for row in self.ds.query(sql, tuple(params))]

    # ------------------------------------------------------------------
    # 不可变种子清单批次（ExecutionRef resolver_type=seed_manifest_batch）
    # ------------------------------------------------------------------
    @staticmethod
    def _content_digest(content: Mapping[str, Any]) -> str:
        canonical = json.dumps(
            content, sort_keys=True, ensure_ascii=False,
            separators=(',', ':'), default=str)
        return hashlib.sha256(canonical.encode('utf-8')).hexdigest()

    def create_manifest_batch(
            self, manifest: Mapping[str, Any], rows: Iterable[Any], *,
            tenant_id: Any, env: str = 'default', actor: str = ''
            ) -> Dict[str, Any]:
        """固化不可变种子批次（规范化校验 + 内容摘要），供执行引用解析。"""
        raw_rows = [dict(row) if isinstance(row, Mapping) else row
                    for row in (rows or ())]
        normalized = self._normalize_seed_request(manifest, raw_rows, tenant_id)
        raw_manifest = dict(normalized['raw_manifest'])
        content = {'manifest': raw_manifest, 'rows': raw_rows}
        digest = self._content_digest(content)
        env_text = str(env or 'default').lower()
        batch_code = 'sb-%s-%s' % (
            datetime.now().strftime('%Y%m%d'), secrets.token_hex(4))
        now = _now()
        record = {
            'batch_code': batch_code,
            'tenant_id': int(normalized['tenant_id']),
            'env': env_text,
            'seed_code': str(normalized['manifest'].get('seed_code') or ''),
            'version': str(normalized['manifest'].get('version') or ''),
            'manifest_sha256': str(normalized['seed_sha256']),
            'content_digest': digest,
            'content_json': json.dumps(
                content, ensure_ascii=False, sort_keys=True),
            'created_at': now,
        }
        with self.ds.transaction():
            self.ds.insert(BATCH_TABLE, record)
        return {
            'batch_code': batch_code,
            'tenant_id': record['tenant_id'],
            'env': env_text,
            'seed_code': record['seed_code'],
            'version': record['version'],
            'manifest_sha256': record['manifest_sha256'],
            'content_digest': digest,
            'created_at': now,
        }

    def get_manifest_batch(self, batch_code: Any) -> Dict[str, Any]:
        code = str(batch_code or '').strip()
        if not code:
            raise MasterDataSeedError(SEED_BATCH_INVALID, 'batch_code 不能为空')
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE batch_code = ?'.format(BATCH_TABLE),
            (code,))
        if not rows:
            raise MasterDataSeedError(
                SEED_BATCH_NOT_FOUND, '种子批次不存在: %s' % code)
        record = dict(rows[0])
        try:
            content = json.loads(record.get('content_json') or '{}')
        except (TypeError, ValueError):
            raise MasterDataSeedError(SEED_BATCH_INVALID, '种子批次内容损坏')
        record['content'] = content
        record['computed_digest'] = self._content_digest(content)
        return record

    def compensate_deployment(
            self, deployment_id: Any, manifest: Mapping[str, Any], *,
            tenant_id: Any, env: Optional[str] = None,
            user_id: Any = None, user_name: str = None) -> Dict[str, Any]:
        """补偿已生效种子导入：仅支持纯 insert 行删除；含 update/revert 需基线快照 fail-closed。"""
        ledger = self.get_deployment(deployment_id)
        if ledger is None:
            raise MasterDataSeedError(
                SEED_LEDGER_NOT_FOUND, '种子账本不存在: %r' % (deployment_id,))
        if int(ledger.get('tenant_id') or 0) != int(tenant_id or 0):
            raise MasterDataSeedError(
                SEED_SCOPE_DENIED, '种子账本不属于租户 %r' % tenant_id)
        current = str(ledger.get('status') or '')
        if current == 'reverted':
            return {'reverted': True, 'idempotent': True, 'ledger': ledger,
                    'deleted_rows': 0}
        if current not in ('applied', 'partial'):
            raise MasterDataSeedError(
                SEED_LEDGER_STATUS_INVALID,
                '仅 applied/partial 账本可补偿: %r' % current)
        normalized = self._normalize_seed_request(manifest, (), tenant_id)
        target = normalized['target']
        key_fields = tuple(
            target['id_to_column'].get(field, field)
            for field in normalized['manifest']['business_key_fields'])
        items = list((ledger.get('result') or {}).get('items') or ())
        unsupported = [
            item for item in items
            if item.get('result') == 'applied'
            and item.get('action') != 'insert']
        if unsupported:
            raise MasterDataSeedError(
                SEED_COMPENSATION_UNAVAILABLE,
                '种子补偿仅支持纯新增行回退；存在 update/revert（需基线快照恢复）')
        inserted = [
            item for item in items
            if item.get('result') == 'applied' and item.get('action') == 'insert']
        table = target['table_name']
        deleted = 0
        with self.ds.transaction():
            for item in inserted:
                key = tuple(item.get('key') or ())
                if len(key) != len(key_fields):
                    continue
                where = ' AND '.join('%s = ?' % field for field in key_fields)
                self.ds.execute(
                    'DELETE FROM %s WHERE tenant_id = ? AND %s'
                    % (table, where),
                    (int(tenant_id),) + key)
                deleted += 1
        updated = self.update_status(
            ledger['id'], 'reverted',
            result={
                'items': items,
                'compensation': {
                    'mode': 'compensate',
                    'deleted_rows': deleted,
                    'key_fields': list(key_fields),
                },
            },
            user_id=user_id, user_name=user_name)
        return {'reverted': True, 'idempotent': False, 'ledger': updated,
                'deleted_rows': deleted}

    def _audit(self, action: str, record: Mapping[str, Any], *,
               user_id: Any = None, user_name: str = None,
               old_data: Optional[Mapping[str, Any]] = None) -> None:
        try:
            from meta.core.audit_service import AuditService
            AuditService(self.ds).log(
                object_type=AUDIT_OBJECT_TYPE,
                object_id='%s:%s:%s' % (
                    record.get('seed_code'), record.get('version'),
                    record.get('id')),
                action=action,
                user_id=user_id if user_id not in (None, '') else 'system',
                user_name=user_name or record.get('applied_by') or 'system',
                old_data=dict(old_data) if old_data is not None else None,
                new_data=dict(record),
                extra_data={
                    'tenant_id': record.get('tenant_id'),
                    'env': record.get('env'),
                    'plan_hash': record.get('plan_hash'),
                    'status': record.get('status'),
                    'seed_code': record.get('seed_code'),
                },
            )
        except Exception:  # noqa: BLE001 - 审计失败不阻断业务结果
            logger.exception('[seed-import] 写审计失败: %s',
                             record.get('seed_code'))

    # ------------------------------------------------------------------
    # 种子 plan（零写入 dry-run）
    # ------------------------------------------------------------------

    def _normalize_seed_request(
            self, manifest: Mapping[str, Any], rows: Iterable[Any],
            tenant_id: Any) -> Dict[str, Any]:
        if not isinstance(manifest, Mapping):
            raise MasterDataSeedError(
                SEED_MANIFEST_INVALID, 'seed manifest 必须为对象')
        _reject_package_like_manifest(manifest)
        try:
            seed_contract.validate_config_package_seed_isolation((), manifest)
            normalized = seed_contract.validate_seed_manifest(manifest)
        except seed_contract.SeedContractError as exc:
            raise MasterDataSeedError(exc.code, exc.message) from exc
        if not _scope_allows(normalized['scope'], tenant_id):
            raise MasterDataSeedError(
                SEED_SCOPE_DENIED,
                '租户 %r 未命中种子 scope: %r'
                % (tenant_id, normalized['scope']))
        target = _resolve_master_data_target(normalized['business_object'])
        id_to_column = target['id_to_column']
        canonical_rows = _canonicalize_rows(rows or (), id_to_column)
        key_fields = tuple(
            id_to_column.get(field, field)
            for field in normalized['business_key_fields'])
        manifest_for_plan = dict(manifest)
        manifest_for_plan['business_key_fields'] = list(key_fields)
        manifest_for_plan['columns'] = list(target['columns'])
        manifest_for_plan.pop('hash', None)
        try:
            canonical_manifest = seed_contract.validate_seed_manifest(
                manifest_for_plan)
        except seed_contract.SeedContractError as exc:
            raise MasterDataSeedError(exc.code, exc.message) from exc
        numeric_rows = [row for row in canonical_rows
                        if isinstance(row, Mapping)]
        digest = _seed_sha256(canonical_manifest, numeric_rows)
        declared_hash = manifest.get('hash')
        if isinstance(declared_hash, str) and seed_contract.SEED_HASH_PATTERN.match(
                declared_hash) and declared_hash != digest:
            raise MasterDataSeedError(
                SEED_HASH_MISMATCH,
                'seed manifest.hash 与种子内容摘要不一致: %s != %s'
                % (declared_hash, digest))
        return {
            'manifest': canonical_manifest,
            'raw_manifest': dict(manifest),
            'target': target,
            'rows': canonical_rows,
            'key_fields': key_fields,
            'seed_sha256': digest,
            'tenant_id': int(tenant_id),
        }

    def _fetch_existing(self, target: Mapping[str, Any], tenant_id: int
                        ) -> List[Dict[str, Any]]:
        table = target['table_name']
        rows = self.ds.query(
            'SELECT * FROM %s WHERE tenant_id = ?' % table,
            (int(tenant_id),)) or []
        return [dict(row) for row in rows]

    def plan_import(
            self, manifest: Mapping[str, Any], rows: Iterable[Any], *,
            tenant_id: Any, env: str = 'default',
            existing_rows: Optional[Iterable[Mapping[str, Any]]] = None,
            revert_requests: Iterable[Any] = (),
            approved_reverts: Iterable[Any] = ()) -> Dict[str, Any]:
        """零写入 dry-run：行级校验 + 冲突策略 + 预测处置 + 行级错误。"""
        normalized = self._normalize_seed_request(manifest, rows, tenant_id)
        target = normalized['target']
        canonical_manifest = normalized['manifest']
        key_fields = normalized['key_fields']
        tenant_key = normalized['tenant_id']
        if existing_rows is not None:
            existing = _canonicalize_rows(
                existing_rows, target['id_to_column'])
            existing = [dict(row) for row in existing
                        if isinstance(row, Mapping)]
        else:
            existing = self._fetch_existing(target, tenant_key)
        # 只保留本租户现有行（防调用方传入跨租户 existing_rows）
        existing = [
            row for row in existing
            if 'tenant_id' not in row or row.get('tenant_id') in (None, tenant_key)
        ]
        try:
            base_plan = seed_contract.plan_seed_import(
                canonical_manifest, normalized['rows'], existing, dry_run=True)
        except seed_contract.SeedContractError as exc:
            raise MasterDataSeedError(exc.code, exc.message) from exc

        rows_by_no = {
            index + 1: row for index, row in enumerate(normalized['rows'])
        }
        errors: List[Dict[str, Any]] = list(base_plan.get('errors') or ())
        revert_keys = _normalize_request_keys(revert_requests)
        existing_keys = {
            tuple(_value_text(row.get(field)) for field in key_fields)
            for row in existing
        }
        items: List[Dict[str, Any]] = []
        for raw_item in base_plan.get('plan') or ():
            row_no = int(raw_item.get('row_no') or 0)
            key = tuple(str(part) for part in raw_item.get('key') or ())
            row = rows_by_no.get(row_no) or {}
            missing_required = [
                field for field in target['required']
                if _value_text(row.get(field)) == ''
            ]
            if missing_required:
                errors.append({
                    'row_no': row_no,
                    'code': seed_contract.SEED_ROW_INVALID,
                    'message': '缺少必填字段: %s' % ','.join(missing_required),
                    'fields': missing_required,
                    'key': list(key),
                })
                continue
            action = str(raw_item.get('action'))
            requires_approval = False
            if key in revert_keys:
                if key not in existing_keys:
                    errors.append({
                        'row_no': row_no,
                        'code': SEED_REVERT_TARGET_MISSING,
                        'message': 'revert 目标在主数据中不存在: %s' % (key,),
                        'key': list(key),
                    })
                    continue
                action = 'revert'
                requires_approval = True
            if action not in PREDICTED_DISPOSITIONS:
                raise MasterDataSeedError(
                    SEED_MANIFEST_INVALID,
                    '预测处置不在 owner 词表内: %r' % action)
            items.append({
                'row_no': row_no,
                'key': list(key),
                'action': action,
                'changed_fields': list(raw_item.get('changed_fields') or ()),
                'requires_approval': requires_approval,
            })

        counts = {name: 0 for name in PREDICTED_DISPOSITIONS}
        for item in items:
            counts[item['action']] += 1
        plan_hash = canonical_json_sha256({
            'seed_code': canonical_manifest['seed_code'],
            'version': canonical_manifest['version'],
            'seed_sha256': normalized['seed_sha256'],
            'business_object': canonical_manifest['business_object'],
            'tenant_id': tenant_key,
            'env': str(env or 'default'),
            'conflict_strategy': canonical_manifest['conflict_strategy'],
            'items': items,
            'errors': errors,
        })
        approval_env = release_gate.APPROVAL_ENV_VARS[SEED_APPROVAL_ACTION]
        return {
            'seed_code': canonical_manifest['seed_code'],
            'version': canonical_manifest['version'],
            'seed_sha256': normalized['seed_sha256'],
            'business_object': canonical_manifest['business_object'],
            'table_name': target['table_name'],
            'conflict_strategy': canonical_manifest['conflict_strategy'],
            'scope': canonical_manifest['scope'],
            'tenant_id': tenant_key,
            'env': str(env or 'default'),
            'dry_run': True,
            'applied': False,
            'write_count': 0,
            'action': SEED_APPROVAL_ACTION,
            'approval_env': approval_env,
            'plan_hash': plan_hash,
            'items': items,
            'errors': errors,
            'summary': {
                'total': len(normalized['rows']),
                'planned': len(items),
                'error_count': len(errors),
                **counts,
            },
            'digest': normalized,
        }

    # ------------------------------------------------------------------
    # 种子 apply（审批 → 逐行业务键 upsert → 行级结果账本）
    # ------------------------------------------------------------------

    def _row_lookup(self, existing: Sequence[Mapping[str, Any]],
                    key_fields: Sequence[str]) -> Dict[Tuple[str, ...], Mapping[str, Any]]:
        index: Dict[Tuple[str, ...], Mapping[str, Any]] = {}
        for row in existing:
            key = tuple(_value_text(row.get(field)) for field in key_fields)
            if any(part == '' for part in key):
                continue
            index.setdefault(key, row)
        return index

    def _apply_seed_row(self, target: Mapping[str, Any], row: Mapping[str, Any],
                        action: str, existing: Optional[Mapping[str, Any]],
                        tenant_id: int) -> int:
        table = target['table_name']
        columns = target['columns']
        field_types = target['field_types']
        data = {
            column: _coerce_for_write(column, field_types, row.get(column))
            for column in columns
            if column in row
        }
        if action == 'insert':
            payload = dict(data)
            payload['tenant_id'] = int(tenant_id)
            names = list(payload.keys())
            placeholders = ', '.join('?' for _ in names)
            self.ds.execute(
                'INSERT INTO %s (%s) VALUES (%s)'
                % (table, ', '.join(names), placeholders),
                tuple(payload[name] for name in names),
            )
            return 1
        if existing is None:
            raise MasterDataSeedError(
                SEED_ROW_APPLY_FAILED,
                '更新目标行不存在: %s' % (row,))
        update_columns = [
            column for column in columns
            if column in data and column != 'id'
        ]
        if not update_columns:
            return 0
        assignments = ', '.join('%s = ?' % column for column in update_columns)
        self.ds.execute(
            'UPDATE %s SET %s WHERE id = ? AND tenant_id = ?'
            % (table, assignments),
            tuple(data[column] for column in update_columns)
            + (existing.get('id'), int(tenant_id)),
        )
        return 1

    def apply_import(
            self, manifest: Mapping[str, Any], rows: Iterable[Any], *,
            tenant_id: Any, env: str = 'default', operator: str = '',
            user_id: Any = None, user_name: str = None,
            existing_rows: Optional[Iterable[Mapping[str, Any]]] = None,
            revert_requests: Iterable[Any] = (),
            approved_reverts: Iterable[Any] = (),
            approval_env: Optional[Mapping[str, str]] = None,
            approval_ref: Optional[Any] = None,
            change_code: Optional[str] = None,
            code_release_id: Optional[str] = None) -> Dict[str, Any]:
        """执行种子导入：审批闸门 → 行级幂等 upsert → 独立账本记录。"""
        plan = self.plan_import(
            manifest, rows, tenant_id=tenant_id, env=env,
            existing_rows=existing_rows,
            revert_requests=revert_requests,
            approved_reverts=approved_reverts)
        digest = plan.pop('digest')
        approval_env_map = dict(approval_env) if approval_env is not None else None
        from meta.services.governance_authorization import (
            merge_approval_env, resolve_execution_approval)
        try:
            resolved = resolve_execution_approval(
                plan['action'], plan_hash=plan.get('plan_hash'),
                approval_ref=approval_ref, change_code=change_code,
                env=approval_env_map, data_source=self.ds,
                tenant_id=tenant_id, target_env=env,
                actor=user_id or operator or None)
            approval_env_map = merge_approval_env(approval_env_map, resolved)
            approval_label = str(
                resolved.get('approval_label') or plan['approval_env'])
            release_gate.require_approval(
                plan['action'], plan['approval_env'],
                env=approval_env_map)
        except release_gate.ReleaseGateError as exc:
            raise MasterDataSeedError(SEED_APPROVAL_REQUIRED, str(exc)) from exc

        revert_items = [
            item for item in plan['items']
            if item.get('action') == 'revert'
        ]
        if revert_items:
            approved_keys = _normalize_request_keys(approved_reverts)
            missing = [
                item['key'] for item in revert_items
                if tuple(item['key']) not in approved_keys
            ]
            if missing:
                raise MasterDataSeedError(
                    SEED_REVERT_APPROVAL_REQUIRED,
                    'revert 需显式逐键审批（approved_reverts 缺少: %s）'
                    % ','.join(':'.join(key) for key in missing))
            revert_env = release_gate.APPROVAL_ENV_VARS[
                SEED_REVERT_APPROVAL_ACTION]
            try:
                resolved_revert = resolve_execution_approval(
                    SEED_REVERT_APPROVAL_ACTION,
                    plan_hash=plan.get('plan_hash'),
                    approval_ref=approval_ref, change_code=change_code,
                    env=approval_env_map, data_source=self.ds,
                    tenant_id=tenant_id, target_env=env,
                    actor=user_id or operator or None)
                approval_env_map = merge_approval_env(
                    approval_env_map, resolved_revert)
                release_gate.require_approval(
                    SEED_REVERT_APPROVAL_ACTION, revert_env,
                    env=approval_env_map)
            except release_gate.ReleaseGateError as exc:
                raise MasterDataSeedError(
                    SEED_REVERT_APPROVAL_REQUIRED, str(exc)) from exc

        canonical_manifest = digest['manifest']
        target = digest['target']
        key_fields = digest['key_fields']
        tenant_key = digest['tenant_id']
        existing_env = str(env or 'default')

        existing_ledger = self._find_by_release(
            tenant_key, existing_env, plan['seed_code'], plan['version'],
            plan['seed_sha256'])
        if existing_ledger is not None:
            if existing_ledger.get('status') in ('applied', 'partial', 'reverted'):
                return {
                    'plan': plan,
                    'ledger': existing_ledger,
                    'applied': False,
                    'write_count': 0,
                    'component_results': list(
                        (existing_ledger.get('result') or {}).get('items') or []),
                    'row_results': list(
                        (existing_ledger.get('result') or {}).get('items') or []),
                    'idempotent': True,
                }
            if existing_ledger.get('plan_hash') != plan['plan_hash']:
                raise MasterDataSeedError(
                    SEED_LEDGER_REPLAY_CONFLICT,
                    '同一种子发布键已存在不同 plan_hash 的账本记录: %s@%s'
                    % (plan['seed_code'], plan['version']))

        if existing_rows is not None:
            existing = _canonicalize_rows(existing_rows, target['id_to_column'])
            existing = [dict(row) for row in existing
                        if isinstance(row, Mapping)]
            existing = [
                row for row in existing
                if 'tenant_id' not in row
                or row.get('tenant_id') in (None, tenant_key)
            ]
        else:
            existing = self._fetch_existing(target, tenant_key)
        existing_index = self._row_lookup(existing, key_fields)
        rows_by_no = {
            index + 1: row for index, row in enumerate(digest['rows'])
        }

        row_results: List[Dict[str, Any]] = []
        apply_errors: List[Dict[str, Any]] = []
        written = 0
        for item in plan['items']:
            row_no = int(item['row_no'])
            key = tuple(item['key'])
            action = str(item['action'])
            base = {'row_no': row_no, 'key': item['key'], 'action': action}
            if action in ('skip', 'preserve', 'manual_merge'):
                row_results.append({**base, 'result': 'skipped'})
                continue
            row = rows_by_no.get(row_no) or {}
            existing_row = existing_index.get(key)
            if action in ('update', 'revert') and existing_row is None:
                detail = {
                    **base, 'result': 'failed',
                    'code': SEED_ROW_APPLY_FAILED,
                    'message': '更新目标行不存在',
                }
                row_results.append(detail)
                apply_errors.append({
                    'row_no': row_no, 'key': list(key),
                    'code': SEED_ROW_APPLY_FAILED,
                    'message': '更新目标行不存在',
                })
                continue
            try:
                with self.ds.transaction():
                    count = self._apply_seed_row(
                        target, row, action, existing_row, tenant_key)
                written += count
                row_results.append({**base, 'result': 'applied', 'rows': count})
                if action == 'insert':
                    existing_index[key] = dict(row)
                elif existing_row is not None:
                    merged = dict(existing_row)
                    merged.update({
                        column: row.get(column)
                        for column in target['columns'] if column in row
                    })
                    existing_index[key] = merged
            except Exception as exc:  # noqa: BLE001 - 行级失败记录后继续
                logger.exception(
                    '[seed-import] 行 apply 失败: %s row=%s', key, row_no)
                code = getattr(exc, 'code', None) or SEED_ROW_APPLY_FAILED
                message = getattr(exc, 'message', None) or str(exc)
                row_results.append({
                    **base, 'result': 'failed', 'code': code,
                    'message': message,
                })
                apply_errors.append({
                    'row_no': row_no, 'key': list(key),
                    'code': code, 'message': message,
                })

        all_errors = list(plan.get('errors') or ()) + apply_errors
        if not all_errors:
            status = 'applied'
        elif written > 0:
            status = 'partial'
        else:
            status = 'failed'

        result_payload = {
            'items': row_results,
            'errors': all_errors,
            'summary': {
                'total': plan['summary']['total'],
                'written': written,
                'skipped': sum(1 for item in row_results
                               if item.get('result') == 'skipped'),
                'failed': sum(1 for item in row_results
                              if item.get('result') == 'failed'),
                'error_count': len(all_errors),
            },
        }
        applied_by = str(operator or user_name or 'system')
        if existing_ledger is not None:
            ledger = self.update_status(
                existing_ledger['id'], status, result=result_payload,
                user_id=user_id, user_name=user_name)
        else:
            ledger = self.record_deployment({
                'tenant_id': tenant_key,
                'env': existing_env,
                'seed_code': plan['seed_code'],
                'version': plan['version'],
                'seed_sha256': plan['seed_sha256'],
                'plan_hash': plan['plan_hash'],
                'status': status,
                'approval': approval_label,
                'applied_by': applied_by,
                'applied_at': _now(),
                'result': result_payload,
                'code_release_id': code_release_id or '',
            }, user_id=user_id, user_name=user_name)['record']

        return {
            'plan': plan,
            'ledger': ledger,
            'applied': True,
            'write_count': written,
            'row_results': row_results,
            'component_results': row_results,
            'errors': all_errors,
            'idempotent': False,
        }


_default_service: Optional[MasterDataSeedService] = None


def get_master_data_seed_service() -> MasterDataSeedService:
    """API 层懒取默认服务（测试可 monkeypatch 本函数或传入 data_source）。"""
    global _default_service
    if _default_service is None:
        _default_service = MasterDataSeedService()
    return _default_service


def reset_master_data_seed_service() -> None:
    global _default_service
    _default_service = None


__all__ = [
    'TABLE',
    'AUDIT_OBJECT_TYPE',
    'SEED_APPROVAL_ACTION',
    'SEED_REVERT_APPROVAL_ACTION',
    'SEED_MANIFEST_INVALID',
    'SEED_SCOPE_DENIED',
    'SEED_BUSINESS_OBJECT_INVALID',
    'SEED_HASH_MISMATCH',
    'SEED_APPROVAL_REQUIRED',
    'SEED_REVERT_APPROVAL_REQUIRED',
    'SEED_REVERT_TARGET_MISSING',
    'SEED_LEDGER_NOT_FOUND',
    'SEED_LEDGER_INVALID',
    'SEED_LEDGER_REPLAY_CONFLICT',
    'SEED_LEDGER_STATUS_INVALID',
    'SEED_ROW_APPLY_FAILED',
    'SEED_IN_CONFIG_PACKAGE',
    'MasterDataSeedError',
    'MasterDataSeedService',
    'get_master_data_seed_service',
    'reset_master_data_seed_service',
]
