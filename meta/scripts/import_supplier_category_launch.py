# -*- coding: utf-8 -*-
"""供应商品类上线导入脚本（T4-2）。

三个子命令::

    # 1. 品类树导入（按 code 幂等 upsert，父子按 parent_code 解析）
    python meta/scripts/import_supplier_category_launch.py categories \
        --file categories.csv [--db meta/architecture.db] [--dry-run]

    # 2. 物料组映射（item_group.code -> supplier_category.code）
    python meta/scripts/import_supplier_category_launch.py item-groups \
        --file item_groups.csv [--db meta/architecture.db] [--dry-run]

    # 3. 存量 ASL 补录模板（仅生成表头，供业务填写后走审批流程）
    python meta/scripts/import_supplier_category_launch.py asl-template \
        --out supplier_asl_backfill_template.csv

    # 4. 回滚（按导入时生成的 manifest 恢复/删除）
    python meta/scripts/import_supplier_category_launch.py rollback \
        --manifest .runtime/supplier_category_categories_20261205_101500.json

幂等与回滚口径：
- 品类按 ``code`` 唯一识别：已存在则只更新有差异的字段，无差异记为 unchanged；
- 物料组按 ``item_group.code`` 唯一识别，映射一致时不写库；
- 每次实际写库都会生成 manifest（.runtime/ 下），记录新建 id、
  更新前快照与物料组原映射，``rollback`` 据此精确撤销；
- 文件内任一行校验失败 → 整体回滚，不做部分导入；
- ``--dry-run`` 只校验与打印计划，不落库、不写 manifest。

模板列：
- categories.csv: code,name,parent_code,category_type,
  is_contract_required,is_temporary_vendor_allowed,description
- item_groups.csv: item_group_code,supplier_category_code
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sqlite3
import sys
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from meta.core.db_path import get_meta_db_path  # noqa: E402
from meta.services.supplier_category_service import (  # noqa: E402
    CATEGORY_TYPES,
    TABLE as CATEGORY_TABLE,
    SupplierCategoryError,
    SupplierCategoryService,
)

ITEM_GROUP_TABLE = 'item_groups'
ITEM_GROUP_COLUMNS = 'id, code, name, supplier_category_id'
CATEGORY_COLUMNS = (
    'id, code, name, parent_id, path, status, category_type, '
    'is_contract_required, is_temporary_vendor_allowed, '
    'category_manager_employee_id, description'
)

CATEGORY_HEADERS = (
    'code', 'name', 'parent_code', 'category_type',
    'is_contract_required', 'is_temporary_vendor_allowed', 'description',
)
ITEM_GROUP_HEADERS = ('item_group_code', 'supplier_category_code')
ASL_TEMPLATE_HEADERS = (
    'vendor_relation_id', 'party_code', 'party_name',
    'supplier_category_code', 'valid_from', 'valid_to',
    'source', 'is_preferred', 'remark',
)

MANIFEST_VERSION = 1
DEFAULT_MANIFEST_DIR = os.path.join(_PROJECT_ROOT, '.runtime')


class ImportAbort(Exception):
    """整批导入被拒绝（任一行校验失败）。"""

    def __init__(self, errors: List[str]):
        super().__init__('; '.join(errors[:3]))
        self.errors = errors


class SqliteDS:
    """服务层需要的最小 DataSource 适配（query / execute / insert / 事务）。"""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def query(self, sql: str, params: Optional[Iterable[Any]] = None):
        cursor = self._conn.execute(sql, list(params or []))
        columns = [item[0] for item in cursor.description or []]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql: str, params: Optional[Iterable[Any]] = None):
        return self._conn.execute(sql, list(params or []))

    def insert(self, table: str, data: Dict[str, Any]) -> int:
        columns = list(data)
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            table, ', '.join(columns), ', '.join(['?'] * len(columns)))
        cursor = self._conn.execute(sql, [data[key] for key in columns])
        return cursor.lastrowid

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()


# ----------------------------------------------------------------------
# CSV 工具
# ----------------------------------------------------------------------
def read_csv(path: str) -> Tuple[List[str], List[Dict[str, str]]]:
    with open(path, 'r', encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle)
        headers = [item.strip() for item in (reader.fieldnames or [])]
        rows = []
        for raw in reader:
            row = {(key or '').strip(): (value or '').strip()
                   for key, value in raw.items()}
            if any(row.values()):
                rows.append(row)
        return headers, rows


def _as_bool(value: Any) -> int:
    text = str(value or '').strip().lower()
    return 1 if text in ('1', 'true', 'yes', 'y', 'on') else 0


def _stamp() -> str:
    return datetime.now().strftime('%Y%m%d_%H%M%S')


def _manifest_path(action: str) -> str:
    os.makedirs(DEFAULT_MANIFEST_DIR, exist_ok=True)
    return os.path.join(
        DEFAULT_MANIFEST_DIR, 'supplier_category_%s_%s.json'
        % (action, _stamp()))


def _write_manifest(manifest: Dict[str, Any], path: Optional[str]) -> str:
    target = path or _manifest_path(manifest['action'])
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    with open(target, 'w', encoding='utf-8') as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
    return target


# ----------------------------------------------------------------------
# 品类树导入
# ----------------------------------------------------------------------
def _load_categories(ds: SqliteDS) -> Dict[str, Dict[str, Any]]:
    rows = ds.query('SELECT %s FROM %s' % (CATEGORY_COLUMNS, CATEGORY_TABLE))
    return {str(row['code']): dict(row) for row in rows}


def _category_payload(headers: List[str], row: Dict[str, str]) -> Dict[str, Any]:
    payload: Dict[str, Any] = {}
    if 'name' in headers:
        payload['name'] = row.get('name', '')
    if 'category_type' in headers and row.get('category_type'):
        payload['category_type'] = row['category_type']
    for flag in ('is_contract_required', 'is_temporary_vendor_allowed'):
        if flag in headers and row.get(flag) != '':
            payload[flag] = _as_bool(row[flag])
    if 'description' in headers:
        payload['description'] = row.get('description') or None
    return payload


def import_categories(ds: SqliteDS, headers: List[str], rows: List[Dict[str, str]],
                      *, dry_run: bool = False) -> Dict[str, Any]:
    """按 code 幂等导入品类树；任一行失败抛 ImportAbort（无写入）。"""
    if 'code' not in headers or 'name' not in headers:
        raise ImportAbort(['categories.csv 必须包含 code,name 两列'])

    service = SupplierCategoryService(ds)
    existing = _load_categories(ds)
    by_code = {str(row.get('code', '')): row for row in rows}
    resolved: Dict[str, int] = {
        code: int(row['id']) for code, row in existing.items()}
    created: List[Dict[str, Any]] = []
    updated: List[Dict[str, Any]] = []
    unchanged: List[str] = []
    errors: List[str] = []
    visiting: set = set()
    created_codes: set = set()
    processed: set = set()

    def ensure(code: str) -> int:
        """确保 code 对应节点存在（不存在则按 parent_code 创建），返回 id。"""
        if code in resolved:
            return resolved[code]
        row = by_code.get(code)
        if row is None:
            raise SupplierCategoryError(
                'SUPPLIER_CATEGORY_PARENT_NOT_FOUND',
                '父品类 %s 既不在库中也不在导入文件内' % code, 'parent_code')
        if code in visiting:
            raise SupplierCategoryError(
                'SUPPLIER_CATEGORY_CYCLE',
                '品类父子关系成环: %s' % code, 'parent_code')
        visiting.add(code)
        try:
            parent_id = None
            parent_code = row.get('parent_code', '')
            if parent_code:
                parent_id = ensure(parent_code)

            payload = _category_payload(headers, row)
            if not payload.get('name'):
                raise SupplierCategoryError(
                    'SUPPLIER_CATEGORY_INVALID_FIELD',
                    'name 必填: %s' % code, 'name')
            payload['code'] = code
            payload['parent_id'] = parent_id

            if dry_run:
                category_type = str(payload.get('category_type') or 'direct')
                if category_type not in CATEGORY_TYPES:
                    raise SupplierCategoryError(
                        'SUPPLIER_CATEGORY_INVALID_FIELD',
                        'category_type 非法: %s' % category_type,
                        'category_type')
                service.validate_parent(parent_id)
                resolved[code] = -(len(created) + 1)
                created.append({'id': None, 'code': code})
            else:
                record = service.create(payload)
                resolved[code] = int(record['id'])
                created.append({'id': int(record['id']), 'code': code})
            created_codes.add(code)
            return resolved[code]
        finally:
            visiting.discard(code)

    def apply_update(code: str, cid: int) -> None:
        """已存在的节点：只更新 CSV 声明的差异字段。"""
        current = existing.get(code)
        if current is None:
            return
        row = by_code.get(code) or {}
        payload = _category_payload(headers, row)
        if 'name' in headers and not payload.get('name'):
            raise SupplierCategoryError(
                'SUPPLIER_CATEGORY_INVALID_FIELD',
                'name 必填: %s' % code, 'name')

        changes: Dict[str, Any] = {}
        for key, value in payload.items():
            if key == 'description':
                old = current.get('description') or None
            elif key in ('is_contract_required', 'is_temporary_vendor_allowed'):
                old = int(current.get(key) or 0)
            else:
                old = current.get(key)
            if value != old:
                changes[key] = value

        if 'parent_code' in headers:
            parent_code = row.get('parent_code', '')
            new_parent = ensure(parent_code) if parent_code else None
            old_parent = current.get('parent_id')
            if (old_parent or None) != (new_parent or None):
                changes['parent_id'] = new_parent
                if dry_run:
                    service.validate_parent(new_parent, exclude_id=cid)

        if not changes:
            unchanged.append(code)
            return

        before = {key: current.get(key) for key in changes}
        if 'parent_id' in changes:
            # 回滚重挂时 path 必须一起恢复，否则子孙 path 与父链不一致
            before['path'] = current.get('path')
        updated.append({'id': cid, 'code': code, 'before': before,
                        'after': dict(changes)})
        if not dry_run:
            service.update(cid, changes)

    for row in rows:
        code = str(row.get('code', '')).strip()
        if not code:
            errors.append('存在 code 为空的行')
            continue
        if code in processed:
            continue
        try:
            cid = ensure(code)
            if code not in created_codes:
                apply_update(code, cid)
            processed.add(code)
        except SupplierCategoryError as error:
            errors.append('%s: %s' % (code, error))

    if errors:
        raise ImportAbort(errors)
    return {
        'version': MANIFEST_VERSION,
        'action': 'categories',
        'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'dry_run': dry_run,
        'created': created,
        'updated': updated,
        'unchanged': unchanged,
    }


# ----------------------------------------------------------------------
# 物料组映射导入
# ----------------------------------------------------------------------
def import_item_groups(ds: SqliteDS, headers: List[str],
                       rows: List[Dict[str, str]], *,
                       dry_run: bool = False) -> Dict[str, Any]:
    """按 item_group.code 幂等写入 supplier_category 映射。"""
    if 'item_group_code' not in headers or 'supplier_category_code' not in headers:
        raise ImportAbort([
            'item_groups.csv 必须包含 item_group_code,supplier_category_code 两列'])

    groups = {str(row['code']): dict(row) for row in ds.query(
        'SELECT %s FROM %s' % (ITEM_GROUP_COLUMNS, ITEM_GROUP_TABLE))}
    categories = {str(row['code']): dict(row) for row in ds.query(
        'SELECT id, code, status FROM %s' % CATEGORY_TABLE)}

    updated: List[Dict[str, Any]] = []
    unchanged: List[str] = []
    errors: List[str] = []

    for row in rows:
        group_code = str(row.get('item_group_code', '')).strip()
        category_code = str(row.get('supplier_category_code', '')).strip()
        if not group_code or not category_code:
            errors.append('物料组编码与品类编码均必填: %r' % (row,))
            continue
        group = groups.get(group_code)
        if group is None:
            errors.append('物料组不存在: %s' % group_code)
            continue
        category = categories.get(category_code)
        if category is None:
            errors.append('品类不存在: %s' % category_code)
            continue
        if str(category.get('status')) != 'active':
            errors.append('品类已停用，不能新增映射: %s' % category_code)
            continue

        target_id = int(category['id'])
        before = group.get('supplier_category_id')
        if before is not None and int(before) == target_id:
            unchanged.append(group_code)
            continue
        updated.append({
            'item_group_id': int(group['id']),
            'code': group_code,
            'before': None if before is None else int(before),
            'after': target_id,
        })
        if not dry_run:
            ds.execute(
                'UPDATE %s SET supplier_category_id = ? WHERE id = ?'
                % ITEM_GROUP_TABLE, [target_id, int(group['id'])])

    if errors:
        raise ImportAbort(errors)
    return {
        'version': MANIFEST_VERSION,
        'action': 'item-groups',
        'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'dry_run': dry_run,
        'updated': updated,
        'unchanged': unchanged,
    }


# ----------------------------------------------------------------------
# ASL 补录模板
# ----------------------------------------------------------------------
def write_asl_template(path: str) -> str:
    """生成存量 ASL 补录模板（仅表头）。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, 'w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(ASL_TEMPLATE_HEADERS)
    return os.path.abspath(path)


# ----------------------------------------------------------------------
# 回滚
# ----------------------------------------------------------------------
def rollback(ds: SqliteDS, manifest: Dict[str, Any], *,
             dry_run: bool = False) -> Dict[str, Any]:
    """按 manifest 精确撤销一次导入。"""
    action = manifest.get('action')
    restored: List[Any] = []
    removed: List[Any] = []
    failed: List[str] = []

    if action == 'categories':
        for item in manifest.get('updated', []):
            cid = item.get('id')
            before = item.get('before') or {}
            if not before:
                continue
            fields = [key for key in before
                      if key in ('name', 'parent_id', 'path', 'category_type',
                                 'is_contract_required',
                                 'is_temporary_vendor_allowed',
                                 'category_manager_employee_id', 'description')]
            if not fields:
                continue
            if not dry_run:
                ds.execute(
                    'UPDATE %s SET %s WHERE id = ?' % (
                        CATEGORY_TABLE,
                        ', '.join('%s = ?' % key for key in fields)),
                    [before[key] for key in fields] + [cid])
            restored.append(item.get('code') or cid)
        service = SupplierCategoryService(ds)
        for item in reversed(manifest.get('created', [])):
            try:
                if not dry_run:
                    service.delete(item.get('id'))
                removed.append(item.get('code') or item.get('id'))
            except SupplierCategoryError as error:
                failed.append('%s: %s' % (item.get('code'), error))
    elif action == 'item-groups':
        for item in manifest.get('updated', []):
            if not dry_run:
                ds.execute(
                    'UPDATE %s SET supplier_category_id = ? WHERE id = ?'
                    % ITEM_GROUP_TABLE,
                    [item.get('before'), item.get('item_group_id')])
            restored.append(item.get('code') or item.get('item_group_id'))
    else:
        raise ImportAbort(['不支持的 manifest action: %r' % action])

    return {'action': action, 'restored': restored,
            'removed': removed, 'failed': failed, 'dry_run': dry_run}


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------
def _open_ds(db_path: str) -> Tuple[sqlite3.Connection, SqliteDS]:
    conn = sqlite3.connect(db_path)
    return conn, SqliteDS(conn)


def _print_summary(manifest: Dict[str, Any]) -> None:
    print('[%s] %s' % ('DRY-RUN' if manifest.get('dry_run') else 'DONE',
                       manifest.get('action')))
    print('  created=%d updated=%d unchanged=%d' % (
        len(manifest.get('created', [])),
        len(manifest.get('updated', [])),
        len(manifest.get('unchanged', []))))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description='供应商品类上线导入（幂等、可回滚）')
    parser.add_argument('--db', default=get_meta_db_path(),
                        help='SQLite 库路径（默认 meta/architecture.db）')
    sub = parser.add_subparsers(dest='command', required=True)

    categories = sub.add_parser('categories', help='导入品类树')
    categories.add_argument('--file', required=True)
    categories.add_argument('--dry-run', action='store_true')
    categories.add_argument('--manifest', default='')

    item_groups = sub.add_parser('item-groups', help='导入物料组映射')
    item_groups.add_argument('--file', required=True)
    item_groups.add_argument('--dry-run', action='store_true')
    item_groups.add_argument('--manifest', default='')

    template = sub.add_parser('asl-template', help='生成存量 ASL 补录模板')
    template.add_argument('--out', default='supplier_asl_backfill_template.csv')

    rollback_cmd = sub.add_parser('rollback', help='按 manifest 回滚导入')
    rollback_cmd.add_argument('--manifest', required=True)
    rollback_cmd.add_argument('--dry-run', action='store_true')

    args = parser.parse_args(argv)

    if args.command == 'asl-template':
        print('template: %s' % write_asl_template(args.out))
        return 0

    if args.command == 'rollback':
        with open(args.manifest, 'r', encoding='utf-8') as handle:
            manifest = json.load(handle)
        conn, ds = _open_ds(args.db)
        try:
            summary = rollback(ds, manifest, dry_run=args.dry_run)
            if args.dry_run:
                conn.rollback()
            else:
                conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        print('[%s] rollback %s' % (
            'DRY-RUN' if args.dry_run else 'DONE', summary['action']))
        print('  restored=%d removed=%d failed=%d' % (
            len(summary['restored']), len(summary['removed']),
            len(summary['failed'])))
        for message in summary['failed']:
            print('  ! %s' % message)
        return 0 if not summary['failed'] else 2

    headers, rows = read_csv(args.file)
    conn, ds = _open_ds(args.db)
    try:
        if args.command == 'categories':
            manifest = import_categories(
                ds, headers, rows, dry_run=args.dry_run)
        else:
            manifest = import_item_groups(
                ds, headers, rows, dry_run=args.dry_run)
        if args.dry_run:
            conn.rollback()
        else:
            conn.commit()
    except ImportAbort as error:
        conn.rollback()
        print('[FAILED] 未写入任何数据：')
        for message in error.errors:
            print('  - %s' % message)
        return 2
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    _print_summary(manifest)
    if not args.dry_run:
        path = _write_manifest(manifest, args.manifest or None)
        print('  manifest=%s' % path)
    return 0


if __name__ == '__main__':
    sys.exit(main())