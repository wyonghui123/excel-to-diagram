# -*- coding: utf-8 -*-
"""[OD-P2 2026-12-18] 多用途组织层级唯一写手 + 读契约（OrgHierarchyService）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.4 / §2.5 / §3 P2-2~P2-5

契约摘要:
  · 定义 org_hierarchy_def（purpose/scope_entity/is_default/active|inactive）；
  · 版本 draft → published → archived（effects event；半开区间 [from,to) 不重叠、不悬空）；
  · 节点同版本单父/无环/深度≤10/类型矩阵；闭包仅发布事务全量重建；
  · P2 过渡期新表只读回填（ORG_HIERARCHY_WRITE_MODE=readonly），
    写方法默认抛 ORG_HIERARCHY_READ_ONLY(409)，切换后置 new；
  · 按 purpose 切换真源（ORG_HIERARCHY_SOURCE[_PURPOSE]=new）后，发布时把旧
    parent_id 投影为兼容列；旧 org_hierarchy 冻结；
  · 权限读取：仅 can_grant_permission=true 的 security 层级可被
    OrgScopeService / org_scope.py 使用；查询只读闭包，不新增递归 CTE。
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.core import org_domain, org_hierarchy_scope
from meta.core.domain_error import DomainError
from meta.core.tenant_sql_guard import tenant_condition

READ_ONLY_CODE = 'ORG_HIERARCHY_READ_ONLY'
MAX_DEPTH = 10
_CODE_PATTERN = re.compile(r'^[a-z][a-z0-9_]*$')


class OrgHierarchyService:
    def __init__(self, ds):
        self.ds = ds

    # ------------------------------------------------------------------
    # 基础辅助
    # ------------------------------------------------------------------

    @staticmethod
    def _rows_to_dicts(cursor) -> List[Dict[str, Any]]:
        columns = [d[0] for d in cursor.description] if cursor.description else []
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    @staticmethod
    def _now() -> str:
        return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    @staticmethod
    def _assert_writable() -> None:
        if not org_hierarchy_scope.is_writable():
            raise DomainError(
                READ_ONLY_CODE,
                '组织层级新表处于只读回填阶段（ORG_HIERARCHY_WRITE_MODE=readonly）', 409)

    def _ensure_tables(self, *tables: str) -> None:
        for table in tables:
            if not org_hierarchy_scope.table_exists(self.ds, table):
                raise DomainError(
                    'ORG_HIERARCHY_VERSION_INVALID',
                    '缺少组织层级表 %s（请先执行 v626 迁移）' % table, 422)

    def _get_def(self, hierarchy: Any) -> Dict[str, Any]:
        self._ensure_tables('org_hierarchy_defs')
        if isinstance(hierarchy, int):
            sql = 'SELECT * FROM org_hierarchy_defs WHERE id = ?'
            params: List[Any] = [hierarchy]
        else:
            sql = 'SELECT * FROM org_hierarchy_defs WHERE code = ?'
            params = [str(hierarchy)]
        tc, tp = tenant_condition('org_hierarchy_defs', self.ds)
        if tc:
            sql += ' AND ' + tc
            params.extend(tp)
        rows = self._rows_to_dicts(self.ds.execute(sql, params))
        if not rows:
            raise DomainError(
                'ORG_HIERARCHY_DEF_INVALID',
                '组织层级定义不存在: %r' % (hierarchy,), 422)
        return rows[0]

    def _get_version(self, version_id: int) -> Dict[str, Any]:
        self._ensure_tables('org_hierarchy_versions')
        rows = self._rows_to_dicts(self.ds.execute(
            'SELECT * FROM org_hierarchy_versions WHERE id = ?', [version_id]))
        if not rows:
            raise DomainError(
                'ORG_HIERARCHY_VERSION_INVALID',
                '组织层级版本不存在: %r' % (version_id,), 422)
        return rows[0]

    def _validate_purpose_def(self, definition: Dict[str, Any]) -> Dict[str, Any]:
        purpose = definition.get('purpose')
        if not purpose:
            raise DomainError(
                'ORG_HIERARCHY_DEF_INVALID', '层级定义缺少 purpose', 422)
        policy = org_domain.get_purpose_policy(purpose)
        scope_entity = definition.get('scope_entity')
        if scope_entity not in (policy.get('scope_entities') or ()):
            raise DomainError(
                'ORG_HIERARCHY_DEF_INVALID',
                'scope_entity=%r 不被 purpose=%s 允许' % (scope_entity, purpose), 422)
        return policy

    def _assert_single_default(self, purpose: str, exclude_id: Optional[int] = None) -> None:
        sql = ("SELECT id FROM org_hierarchy_defs WHERE purpose = ? "
               "AND status = 'active' AND is_default = 1")
        params: List[Any] = [purpose]
        if exclude_id is not None:
            sql += ' AND id <> ?'
            params.append(exclude_id)
        tc, tp = tenant_condition('org_hierarchy_defs', self.ds)
        if tc:
            sql += ' AND ' + tc
            params.extend(tp)
        rows = self.ds.execute(sql, params).fetchall()
        if rows:
            raise DomainError(
                'ORG_HIERARCHY_DEFAULT_CONFLICT',
                'purpose=%s 已存在 active 默认层级 #%s' % (purpose, rows[0][0]), 422)

    # ------------------------------------------------------------------
    # 定义读取/维护
    # ------------------------------------------------------------------

    def list_hierarchies(self, purpose: Optional[str] = None,
                         scope_entity: Optional[str] = None) -> List[Dict[str, Any]]:
        self._ensure_tables('org_hierarchy_defs')
        sql = 'SELECT * FROM org_hierarchy_defs WHERE 1=1'
        params: List[Any] = []
        if purpose:
            sql += ' AND purpose = ?'
            params.append(purpose)
        if scope_entity:
            sql += ' AND scope_entity = ?'
            params.append(scope_entity)
        tc, tp = tenant_condition('org_hierarchy_defs', self.ds)
        if tc:
            sql += ' AND ' + tc
            params.extend(tp)
        sql += ' ORDER BY purpose, code, id'
        return self._rows_to_dicts(self.ds.execute(sql, params))

    # ------------------------------------------------------------------
    # [OM-UI-P0 2026-12-19] 只读 facade 公共薄封装（仅转发既有私有读取，不新增逻辑）
    # ------------------------------------------------------------------

    def get_definition(self, hierarchy: Any) -> Dict[str, Any]:
        return self._get_def(hierarchy)

    def get_version(self, version_id: int) -> Dict[str, Any]:
        return self._get_version(version_id)

    def list_nodes(self, version_id: int) -> List[Dict[str, Any]]:
        self._ensure_tables('org_hierarchy_versions', 'org_hierarchy_nodes')
        return self._load_nodes(version_id)

    def get_default_hierarchy(self, purpose: str) -> Dict[str, Any]:
        definition = org_hierarchy_scope.get_default_hierarchy(self.ds, purpose)
        self._validate_purpose_def(definition)
        return definition

    def create_hierarchy(self, code: Any, name: Any, purpose: Any,
                         scope_entity: Any, *, is_default: bool = False,
                         description: Optional[str] = None,
                         actor: Optional[Any] = None) -> Dict[str, Any]:
        """新建层级定义（唯一写手；通用 CRUD 已按 read_only 关闭）。"""
        self._assert_writable()
        self._ensure_tables('org_hierarchy_defs')
        code = str(code or '').strip()
        name = str(name or '').strip()
        if not code or not _CODE_PATTERN.match(code):
            raise DomainError(
                'ORG_HIERARCHY_DEF_INVALID',
                '层级编码非法（需匹配 %s）: %r' % (_CODE_PATTERN.pattern, code), 422)
        if not name:
            raise DomainError('ORG_HIERARCHY_DEF_INVALID', '层级名称不能为空', 422)
        self._validate_purpose_def(
            {'purpose': purpose, 'scope_entity': scope_entity})
        tc, tp = tenant_condition('org_hierarchy_defs', self.ds)
        rows = self.ds.execute(
            'SELECT id FROM org_hierarchy_defs WHERE code = ?' + (
                ' AND ' + tc if tc else ''),
            [code] + list(tp) if tc else [code]).fetchall()
        if rows:
            raise DomainError(
                'ORG_HIERARCHY_DEF_INVALID', '层级编码已存在: %s' % code, 422)
        if is_default:
            self._assert_single_default(purpose)
        now = self._now()
        cursor = self.ds.execute(
            'INSERT INTO org_hierarchy_defs (tenant_id, code, name, purpose, '
            'scope_entity, is_default, status, description, created_at, '
            'updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [1, code, name, purpose, scope_entity, 1 if is_default else 0,
             'active', description, now, now])
        return self._get_def(cursor.lastrowid)

    def activate_hierarchy(self, hierarchy_id: Any,
                           actor: Optional[Any] = None) -> Dict[str, Any]:
        self._assert_writable()
        self._ensure_tables('org_hierarchy_defs')
        definition = self._get_def(hierarchy_id)
        if definition.get('status') == 'active':
            return definition
        self._validate_purpose_def(definition)
        if definition.get('is_default'):
            self._assert_single_default(
                definition['purpose'], exclude_id=definition['id'])
        self.ds.execute(
            "UPDATE org_hierarchy_defs SET status = 'active', updated_at = ? "
            'WHERE id = ?', [self._now(), definition['id']])
        return self._get_def(definition['id'])

    def deactivate_hierarchy(self, hierarchy_id: Any,
                             actor: Optional[Any] = None) -> Dict[str, Any]:
        self._assert_writable()
        self._ensure_tables('org_hierarchy_defs')
        definition = self._get_def(hierarchy_id)
        if definition.get('status') == 'inactive':
            return definition
        self.ds.execute(
            "UPDATE org_hierarchy_defs SET status = 'inactive', updated_at = ? "
            'WHERE id = ?', [self._now(), definition['id']])
        return self._get_def(definition['id'])

    def is_grantable(self, hierarchy: Any) -> bool:
        """仅 can_grant_permission=true 且 scope 含 org 的层级可授予权限。"""
        definition = hierarchy if isinstance(hierarchy, dict) else self._get_def(hierarchy)
        policy = (org_domain.get_config().get('hierarchy_purpose_policy') or {}).get(
            definition.get('purpose')) or {}
        return bool(policy.get('can_grant_permission')) and \
            'org' in (policy.get('scope_entities') or [])

    def assert_can_grant_permission(self, hierarchy: Any) -> Dict[str, Any]:
        definition = hierarchy if isinstance(hierarchy, dict) else self._get_def(hierarchy)
        if not self.is_grantable(definition):
            raise DomainError(
                'ORG_PURPOSE_GRANT_FORBIDDEN',
                '层级 purpose=%r 不允许用于权限授予' % (definition.get('purpose'),), 403)
        return definition

    # ------------------------------------------------------------------
    # 版本操作
    # ------------------------------------------------------------------

    def list_versions(self, hierarchy: Any) -> List[Dict[str, Any]]:
        definition = self._get_def(hierarchy) if not isinstance(hierarchy, dict) else hierarchy
        rows = self._rows_to_dicts(self.ds.execute(
            'SELECT * FROM org_hierarchy_versions WHERE hierarchy_id = ? '
            'ORDER BY version_no', [definition['id']]))
        return rows

    def create_draft_version(self, hierarchy_id: int, effective_from: Any,
                             copy_from_version: Optional[int] = None,
                             *, change_note: Optional[str] = None,
                             adjustment_id: Optional[int] = None) -> Dict[str, Any]:
        self._assert_writable()
        self._ensure_tables('org_hierarchy_defs', 'org_hierarchy_versions',
                            'org_hierarchy_nodes')
        definition = self._get_def(hierarchy_id)
        self._validate_purpose_def(definition)
        eff_from = org_hierarchy_scope.as_of_date(effective_from)
        if self.ds.execute(
                'SELECT 1 FROM org_hierarchy_versions WHERE hierarchy_id = ? '
                'AND effective_from = ?', [definition['id'], eff_from]).fetchone():
            raise DomainError(
                'ORG_HIERARCHY_VERSION_INVALID',
                '同层级已存在 effective_from=%s 的版本' % eff_from, 422)
        max_no = self.ds.execute(
            'SELECT COALESCE(MAX(version_no), 0) FROM org_hierarchy_versions '
            'WHERE hierarchy_id = ?', [definition['id']]).fetchone()[0]
        cursor = self.ds.execute(
            'INSERT INTO org_hierarchy_versions (tenant_id, hierarchy_id, '
            'version_no, effective_from, status, change_note, adjustment_id, '
            'created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [definition.get('tenant_id') or 1, definition['id'], int(max_no) + 1,
             eff_from, 'draft', change_note, adjustment_id,
             self._now(), self._now()])
        version_id = cursor.lastrowid
        if not version_id:
            row = self.ds.execute(
                'SELECT id FROM org_hierarchy_versions WHERE hierarchy_id = ? '
                'AND version_no = ?',
                [definition['id'], int(max_no) + 1]).fetchone()
            version_id = row[0]
        if copy_from_version is not None:
            source = self._get_version(copy_from_version)
            if source['hierarchy_id'] != definition['id']:
                raise DomainError(
                    'ORG_HIERARCHY_VERSION_INVALID',
                    'copy_from_version 不属于该层级定义', 422)
            nodes = self.ds.execute(
                'SELECT org_entity, org_id, parent_org_id, tree_order, is_root '
                'FROM org_hierarchy_nodes WHERE version_id = ? ORDER BY id',
                [copy_from_version]).fetchall()
            for entity, org_id, parent_id, tree_order, is_root in nodes:
                self.ds.execute(
                    'INSERT INTO org_hierarchy_nodes (tenant_id, hierarchy_id, '
                    'version_id, org_entity, org_id, parent_org_id, tree_order, '
                    'is_root, created_at, updated_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    [definition.get('tenant_id') or 1, definition['id'], version_id,
                     entity, org_id, parent_id, tree_order, is_root,
                     self._now(), self._now()])
        return self._get_version(version_id)

    def _load_nodes(self, version_id: int) -> List[Dict[str, Any]]:
        return self._rows_to_dicts(self.ds.execute(
            'SELECT * FROM org_hierarchy_nodes WHERE version_id = ? '
            'ORDER BY tree_order, org_id', [version_id]))

    def replace_draft_nodes(self, version_id: int,
                            nodes: Sequence[Any]) -> int:
        """替换草稿版本节点（仅 OrgHierarchyService 写；节点合法性由 validate_draft 判定）。

        nodes 元素可为 dict(org_id, parent_org_id, tree_order?, is_root?) 或
        (org_id, parent_org_id) 二元组。
        """
        self._assert_writable()
        self._ensure_tables('org_hierarchy_versions', 'org_hierarchy_nodes')
        version = self._get_version(version_id)
        if version.get('status') != 'draft':
            raise DomainError(
                'ORG_HIERARCHY_VERSION_INVALID',
                '仅 draft 版本可替换节点', 422)
        defn = self._get_def(version['hierarchy_id'])
        scope_entity = defn['scope_entity']
        self.ds.execute(
            'DELETE FROM org_hierarchy_nodes WHERE version_id = ?', [version_id])
        count = 0
        for index, item in enumerate(nodes, start=1):
            if isinstance(item, dict):
                org_id = item.get('org_id')
                parent = item.get('parent_org_id')
                order = item.get('tree_order', index)
                is_root = item.get('is_root', parent is None)
                entity = item.get('org_entity', scope_entity)
            else:
                org_id, parent = item[0], item[1]
                order = index
                is_root = parent is None
                entity = scope_entity
            self.ds.execute(
                'INSERT INTO org_hierarchy_nodes (tenant_id, hierarchy_id, '
                'version_id, org_entity, org_id, parent_org_id, tree_order, '
                'is_root, created_at, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [version.get('tenant_id') or 1, defn['id'], version_id,
                 entity, org_id, parent, order, 1 if is_root else 0,
                 self._now(), self._now()])
            count += 1
        return count

    def _validate_node_membership(self, defn: Dict[str, Any],
                                  scope_entity: str, org_id: int) -> None:
        policy = org_domain.get_purpose_policy(defn['purpose'])
        if scope_entity == 'org':
            cols = None
            try:
                cols = {row[1] for row in self.ds.execute(
                    'PRAGMA table_info(orgs)').fetchall()}
            except Exception:  # noqa: BLE001
                cols = None
            row = self.ds.execute(
                'SELECT id FROM orgs WHERE id = ?', [org_id]).fetchone()
            if not row:
                raise DomainError(
                    'ORG_HIERARCHY_PARENT_INVALID',
                    '层级节点组织不存在: org#%s' % org_id, 422)
            kind = subtype = None
            try:
                if cols is None or 'org_kind' in cols:
                    krow = self.ds.execute(
                        'SELECT org_kind, org_subtype FROM orgs WHERE id = ?',
                        [org_id]).fetchone()
                    if krow:
                        kind, subtype = krow[0], krow[1]
                if not kind:
                    trow = self.ds.execute(
                        'SELECT org_type FROM orgs WHERE id = ?', [org_id]).fetchone()
                    if trow and trow[0]:
                        inferred = org_domain.infer_classification_from_legacy(trow[0])
                        kind, subtype = inferred['kind'], inferred['subtype']
            except Exception:  # noqa: BLE001
                pass
            if kind and policy.get('allowed_kinds') and kind not in policy['allowed_kinds']:
                raise DomainError(
                    'ORG_HIERARCHY_DEF_INVALID',
                    'node org#%s kind=%r 不被 purpose=%s 允许' % (
                        org_id, kind, defn['purpose']), 422)
            kind_policy = (org_domain.get_config().get('org_kind_policy') or {}).get(
                kind or '') or {}
            if kind_policy.get('in_hierarchy') is False:
                raise DomainError(
                    'ORG_HIERARCHY_DEF_INVALID',
                    'node org#%s kind=%r 不参与层级' % (org_id, kind), 422)
            if subtype and policy.get('allowed_subtypes') and \
                    subtype not in policy['allowed_subtypes']:
                raise DomainError(
                    'ORG_HIERARCHY_DEF_INVALID',
                    'node org#%s subtype=%r 不被 purpose=%s 允许' % (
                        org_id, subtype, defn['purpose']), 422)
            return
        # org_unit
        if not org_hierarchy_scope.table_exists(self.ds, 'org_unit'):
            raise DomainError(
                'ORG_HIERARCHY_PARENT_INVALID',
                'org_unit 表不存在，无法校验节点 org_unit#%s' % org_id, 422)
        row = self.ds.execute(
            'SELECT org_type FROM org_unit WHERE id = ?', [org_id]).fetchone()
        if not row:
            raise DomainError(
                'ORG_HIERARCHY_PARENT_INVALID',
                '层级节点人事组织不存在: org_unit#%s' % org_id, 422)
        subtype = row[0]
        if policy.get('allowed_subtypes') and subtype not in policy['allowed_subtypes']:
            raise DomainError(
                'ORG_HIERARCHY_DEF_INVALID',
                'node org_unit#%s subtype=%r 不被 purpose=%s 允许' % (
                    org_id, subtype, defn['purpose']), 422)

    def _validate_version_nodes(self, version: Dict[str, Any],
                                defn: Dict[str, Any]) -> Dict[str, Any]:
        policy = self._validate_purpose_def(defn)
        scope_entity = defn['scope_entity']
        nodes = self._load_nodes(version['id'])
        by_id = {node['org_id']: node for node in nodes}
        parent_map = {node['org_id']: node.get('parent_org_id') for node in nodes}
        for node in nodes:
            org_id = node['org_id']
            if node.get('org_entity') != scope_entity:
                raise DomainError(
                    'ORG_HIERARCHY_DEF_INVALID',
                    'node#%s org_entity=%r 与 scope_entity=%r 不一致' % (
                        org_id, node.get('org_entity'), scope_entity), 422)
            parent = node.get('parent_org_id')
            if parent is not None:
                if parent == org_id:
                    raise DomainError(
                        'ORG_HIERARCHY_CYCLE',
                        'node#%s 父节点为自身' % org_id, 422)
                if parent not in by_id:
                    raise DomainError(
                        'ORG_HIERARCHY_PARENT_INVALID',
                        'node#%s 父节点 %r 不存在于同一版本' % (org_id, parent), 422)
            if bool(node.get('is_root')) != (parent is None):
                raise DomainError(
                    'ORG_HIERARCHY_PARENT_INVALID',
                    'node#%s is_root 与 parent_org_id 不一致' % org_id, 422)
            self._validate_node_membership(defn, scope_entity, org_id)

        roots = [n['org_id'] for n in nodes if n.get('parent_org_id') is None]
        root_policy = policy.get('root_policy') or 'single_root_allowed'
        if root_policy in ('single_root_allowed', 'single_root_required'):
            if len(roots) > 1:
                raise DomainError(
                    'ORG_HIERARCHY_PARENT_INVALID',
                    '单根策略违例: 根节点 %s' % roots, 422)
            if root_policy == 'single_root_required' and nodes and not roots:
                raise DomainError(
                    'ORG_HIERARCHY_PARENT_INVALID', '缺少根节点', 422)

        max_depth = 0
        for node in nodes:
            org_id = node['org_id']
            seen = set()
            current = org_id
            while current is not None:
                if current in seen:
                    raise DomainError(
                        'ORG_HIERARCHY_CYCLE',
                        '层级存在环: node#%s' % org_id, 422)
                seen.add(current)
                current = parent_map.get(current)
                if len(seen) > MAX_DEPTH + 1:
                    break
            depth = len(seen) - 1
            if depth > MAX_DEPTH:
                raise DomainError(
                    'ORG_HIERARCHY_PARENT_INVALID',
                    '节点深度 %s 超过上限 %s（node#%s）' % (
                        depth, MAX_DEPTH, org_id), 422)
            max_depth = max(max_depth, depth)
        return {'version_id': version['id'], 'valid': True,
                'node_count': len(nodes), 'root_count': len(roots),
                'depth_max': max_depth}

    def validate_draft(self, version_id: int) -> Dict[str, Any]:
        self._ensure_tables('org_hierarchy_defs', 'org_hierarchy_versions',
                            'org_hierarchy_nodes')
        version = self._get_version(version_id)
        if version.get('status') != 'draft':
            raise DomainError(
                'ORG_HIERARCHY_VERSION_INVALID',
                '仅 draft 版本可校验（当前 status=%r）' % (version.get('status'),), 422)
        defn = self._get_def(version['hierarchy_id'])
        return self._validate_version_nodes(version, defn)

    def publish_version(self, version_id: int, effective_from: Any = None,
                        change_note: Optional[str] = None,
                        adjustment_id: Optional[int] = None, *,
                        actor: Optional[Any] = None) -> Dict[str, Any]:
        self._assert_writable()
        self._ensure_tables('org_hierarchy_defs', 'org_hierarchy_versions',
                            'org_hierarchy_nodes', 'org_hierarchy_closures')
        version = self._get_version(version_id)
        if version.get('status') != 'draft':
            raise DomainError(
                'ORG_HIERARCHY_VERSION_INVALID',
                '仅 draft 版本可发布（当前 status=%r）' % (version.get('status'),), 422)
        defn = self._get_def(version['hierarchy_id'])
        new_from = version['effective_from']
        if effective_from is not None:
            new_from = org_hierarchy_scope.as_of_date(effective_from)
        else:
            new_from = org_hierarchy_scope.as_of_date(new_from)
        dup = self.ds.execute(
            'SELECT id FROM org_hierarchy_versions WHERE hierarchy_id = ? '
            'AND effective_from = ? AND id <> ?',
            [defn['id'], new_from, version_id]).fetchone()
        if dup:
            raise DomainError(
                'ORG_HIERARCHY_VERSION_INVALID',
                '同层级已存在 effective_from=%s 的其他版本' % new_from, 422)
        # 校验节点（仍为 draft）
        self._validate_version_nodes(version, defn)

        published = self._rows_to_dicts(self.ds.execute(
            "SELECT * FROM org_hierarchy_versions WHERE hierarchy_id = ? "
            "AND status = 'published' ORDER BY effective_from", [defn['id']]))
        for old in published:
            old_from = str(old.get('effective_from') or '')[:10]
            old_to = old.get('effective_to')
            if old_to is not None:
                old_to = str(old_to)[:10]
            if old_from >= new_from:
                raise DomainError(
                    'ORG_HIERARCHY_VERSION_INVALID',
                    '新版本生效日 %s 必须晚于已有已发布版本 %s 的生效日' % (
                        new_from, old_from), 422)
            if old_to is not None and new_from < old_to:
                raise DomainError(
                    'ORG_HIERARCHY_VERSION_INVALID',
                    '新版本生效日 %s 与已关闭版本区间 [%s,%s) 重叠' % (
                        new_from, old_from, old_to), 422)
        if published:
            latest = published[-1]
            latest_to = latest.get('effective_to')
            if latest_to is None:
                self.ds.execute(
                    'UPDATE org_hierarchy_versions SET effective_to = ?, '
                    'updated_at = ? WHERE id = ?',
                    [new_from, self._now(), latest['id']])
            elif str(latest_to)[:10] != new_from:
                raise DomainError(
                    'ORG_HIERARCHY_VERSION_INVALID',
                    '新版本生效日 %s 与最新版本截止日 %s 不连续' % (
                        new_from, str(latest_to)[:10]), 422)

        self.ds.execute(
            "UPDATE org_hierarchy_versions SET effective_from = ?, "
            "effective_to = NULL, status = 'published', published_at = ?, "
            "published_by = COALESCE(?, published_by), "
            "change_note = COALESCE(?, change_note), "
            "adjustment_id = COALESCE(?, adjustment_id), updated_at = ? "
            "WHERE id = ?",
            [new_from, self._now(), actor, change_note, adjustment_id,
             self._now(), version_id])
        self._rebuild_closure(defn['id'], version_id, defn['scope_entity'])
        if org_hierarchy_scope.is_new_source(defn['purpose']):
            # 仅按当前生效版本投影旧 parent_id；未来生效版本待其生效后再投影
            self.project_legacy_parent(defn['id'], defn['scope_entity'])
        return self._get_version(version_id)

    def archive_version(self, version_id: int) -> Dict[str, Any]:
        self._assert_writable()
        version = self._get_version(version_id)
        if version.get('status') != 'published':
            raise DomainError(
                'ORG_HIERARCHY_VERSION_INVALID',
                '仅 published 版本可归档（当前 status=%r）' % (version.get('status'),), 422)
        self.ds.execute(
            "UPDATE org_hierarchy_versions SET status = 'archived', "
            'updated_at = ? WHERE id = ?', [self._now(), version_id])
        return self._get_version(version_id)

    def _rebuild_closure(self, hierarchy_id: int, version_id: int,
                         scope_entity: str) -> int:
        nodes = self._load_nodes(version_id)
        parents = {node['org_id']: node.get('parent_org_id') for node in nodes}
        self.ds.execute(
            'DELETE FROM org_hierarchy_closures WHERE version_id = ?', [version_id])
        count = 0
        for node in nodes:
            node_id = node['org_id']
            depth = 0
            current = node_id
            seen = set()
            while current is not None and current not in seen:
                seen.add(current)
                self.ds.execute(
                    'INSERT INTO org_hierarchy_closures (tenant_id, hierarchy_id, '
                    'version_id, ancestor_entity, ancestor_id, descendant_entity, '
                    'descendant_id, depth, created_at, updated_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    [node.get('tenant_id') or 1, hierarchy_id, version_id,
                     scope_entity, current, scope_entity, node_id, depth,
                     self._now(), self._now()])
                current = parents.get(current)
                depth += 1
                count += 1
        return count

    # ------------------------------------------------------------------
    # 读取契约（as_of / 树 / 祖先 / 后代）
    # ------------------------------------------------------------------

    def get_active_version(self, hierarchy: Any,
                           as_of: Optional[str] = None) -> Dict[str, Any]:
        definition = self._get_def(hierarchy)
        return org_hierarchy_scope.find_published_version(
            self.ds, definition['id'], as_of)

    def get_active_version_by_purpose(self, purpose: str,
                                      as_of: Optional[str] = None) -> Dict[str, Any]:
        definition = self.get_default_hierarchy(purpose)
        return org_hierarchy_scope.find_published_version(
            self.ds, definition['id'], as_of)

    def as_of_tree(self, hierarchy: Any, as_of: Optional[str] = None,
                   root_id: Optional[int] = None,
                   depth: Optional[int] = None) -> List[Dict[str, Any]]:
        definition = self._get_def(hierarchy)
        version = org_hierarchy_scope.find_published_version(
            self.ds, definition['id'], as_of)
        nodes = self._load_nodes(version['id'])
        by_id = {node['org_id']: dict(node) for node in nodes}
        children: Dict[int, List[int]] = {}
        roots: List[int] = []
        for node in nodes:
            parent = node.get('parent_org_id')
            if parent is None or parent not in by_id:
                roots.append(node['org_id'])
            else:
                children.setdefault(parent, []).append(node['org_id'])

        def build(org_id: int, level: int, visited: set) -> Dict[str, Any]:
            item = by_id[org_id]
            item = {k: item.get(k) for k in (
                'org_id', 'parent_org_id', 'tree_order', 'is_root', 'org_entity')}
            item['children'] = []
            if org_id in visited:
                return item
            visited.add(org_id)
            if depth is None or level < depth:
                for child_id in children.get(org_id, []):
                    item['children'].append(build(child_id, level + 1, visited))
            return item

        if root_id is not None:
            if root_id not in by_id:
                return []
            return [build(root_id, 0, set())]
        return [build(root, 0, set()) for root in roots]

    def get_tree(self, hierarchy: Any, as_of: Optional[str] = None,
                 root_id: Optional[int] = None,
                 depth: Optional[int] = None) -> List[Dict[str, Any]]:
        return self.as_of_tree(hierarchy, as_of=as_of, root_id=root_id, depth=depth)

    def ancestors(self, hierarchy: Any, org_id: int,
                  as_of: Optional[str] = None,
                  include_self: bool = True) -> List[int]:
        definition = self._get_def(hierarchy)
        version = org_hierarchy_scope.find_published_version(
            self.ds, definition['id'], as_of)
        scope_entity = definition['scope_entity']
        result = org_hierarchy_scope.closure_ancestors(
            self.ds, version['id'], scope_entity, org_id, include_self)
        if result:
            return result
        # 闭包缺失时按节点父链计算（非第二套递归 SQL）
        nodes = {n['org_id']: n.get('parent_org_id')
                 for n in self._load_nodes(version['id'])}
        if org_id not in nodes:
            return []
        chain = []
        current = org_id
        seen = set()
        while current is not None and current not in seen:
            seen.add(current)
            chain.append(current)
            current = nodes.get(current)
        if not include_self:
            chain = chain[1:]
        return list(reversed(chain))

    def descendants(self, hierarchy: Any, org_id: int,
                    as_of: Optional[str] = None,
                    include_self: bool = True) -> List[int]:
        definition = self._get_def(hierarchy)
        version = org_hierarchy_scope.find_published_version(
            self.ds, definition['id'], as_of)
        scope_entity = definition['scope_entity']
        result = org_hierarchy_scope.closure_descendants(
            self.ds, version['id'], scope_entity, org_id, include_self)
        if result:
            return result
        nodes = {n['org_id']: n.get('parent_org_id')
                 for n in self._load_nodes(version['id'])}
        if org_id not in nodes:
            return []
        children: Dict[int, List[int]] = {}
        for node_id, parent in nodes.items():
            if parent is not None:
                children.setdefault(parent, []).append(node_id)
        ordered: List[int] = []
        queue = [org_id]
        seen = set()
        while queue:
            current = queue.pop(0)
            if current in seen:
                continue
            seen.add(current)
            if include_self or current != org_id:
                ordered.append(current)
            for child in sorted(children.get(current, [])):
                queue.append(child)
        return ordered

    # ------------------------------------------------------------------
    # 切换/投影/回滚/双读 parity
    # ------------------------------------------------------------------

    def project_legacy_parent(self, hierarchy_id: Any, org_entity: str,
                              version_id: Optional[int] = None) -> int:
        """[内部] 新表权威后把旧 parent_id 列更新为兼容投影；禁止外部直调。"""
        definition = self._get_def(hierarchy_id)
        if not org_hierarchy_scope.is_new_source(definition['purpose']):
            raise DomainError(
                READ_ONLY_CODE,
                '该 purpose 尚未切换新层级真源，禁止投影旧 parent_id', 409)
        if org_entity != definition['scope_entity']:
            raise DomainError(
                'ORG_HIERARCHY_DEF_INVALID',
                'org_entity=%r 与层级 scope_entity=%r 不一致' % (
                    org_entity, definition['scope_entity']), 422)
        if version_id is None:
            version = org_hierarchy_scope.find_published_version(
                self.ds, definition['id'])
        else:
            version = self._get_version(version_id)
        table = 'orgs' if org_entity == 'org' else 'org_unit'
        if not org_hierarchy_scope.table_exists(self.ds, table):
            return 0
        nodes = self._load_nodes(version['id'])
        updated = 0
        for node in nodes:
            self.ds.execute(
                'UPDATE {0} SET parent_id = ? WHERE id = ?'.format(table),
                [node.get('parent_org_id'), node['org_id']])
            updated += 1
        return updated

    def rebuild_legacy_closure(self, hierarchy_code: str = 'hcm_management',
                               as_of: Optional[str] = None) -> int:
        """回滚用：用旧 parent_id 投影重建旧 org_hierarchy（管理用途 HCM）。"""
        if not org_hierarchy_scope.table_exists(self.ds, 'org_hierarchy'):
            return 0
        definition = self._get_def(hierarchy_code)
        if definition.get('scope_entity') != 'org_unit':
            return 0
        if not org_hierarchy_scope.table_exists(self.ds, 'org_unit'):
            return 0
        point = org_hierarchy_scope.as_of_date(as_of)
        cols = set()
        try:
            cols = {row[1] for row in self.ds.execute(
                'PRAGMA table_info(org_unit)').fetchall()}
        except Exception:  # noqa: BLE001
            pass
        if 'parent_id' in cols:
            rows = self.ds.execute(
                'SELECT id, parent_id, tenant_id FROM org_unit ORDER BY id'
            ).fetchall() if 'tenant_id' in cols else [
                (row[0], row[1], 1) for row in self.ds.execute(
                    'SELECT id, parent_id FROM org_unit ORDER BY id').fetchall()]
        else:
            rows = []
        if not rows:
            return 0
        parents = {row[0]: row[1] for row in rows}
        tenants = {row[0]: row[2] for row in rows}
        self.ds.execute(
            'DELETE FROM org_hierarchy WHERE effective_end_date IS NULL '
            'OR effective_start_date = ?', [point])
        count = 0
        for unit_id, _parent in parents.items():
            depth = 0
            current = unit_id
            seen = set()
            while current is not None and current not in seen:
                seen.add(current)
                self.ds.execute(
                    'INSERT INTO org_hierarchy (tenant_id, ancestor_id, '
                    'descendant_id, depth, effective_start_date, '
                    'effective_end_date, effective_sequence) '
                    'VALUES (?, ?, ?, ?, ?, NULL, 1)',
                    [tenants.get(unit_id) or 1, current, unit_id, depth, point])
                current = parents.get(current)
                depth += 1
                count += 1
        return count

    def parity_report(self, hierarchy: Any = None,
                      as_of: Optional[str] = None) -> Dict[str, Any]:
        """双读校验：新层级节点/闭包 vs 旧 parent_id 树。"""
        if hierarchy is None:
            reports = []
            for purpose in ('security', 'management'):
                try:
                    definition = self.get_default_hierarchy(purpose)
                except DomainError:
                    continue
                reports.append(self._parity_for_def(definition, as_of))
            return {
                'ok': all(r['ok'] for r in reports),
                'differences': [d for r in reports for d in r['differences']],
                'hierarchies': reports,
            }
        definition = self._get_def(hierarchy)
        return self._parity_for_def(definition, as_of)

    def _parity_for_def(self, definition: Dict[str, Any],
                        as_of: Optional[str]) -> Dict[str, Any]:
        version = org_hierarchy_scope.find_published_version(
            self.ds, definition['id'], as_of)
        scope_entity = definition['scope_entity']
        nodes = self._load_nodes(version['id'])
        node_map = {node['org_id']: node.get('parent_org_id') for node in nodes}
        differences: List[Dict[str, Any]] = []
        legacy_parent = self._legacy_parent_map(definition, scope_entity)
        for org_id, parent in node_map.items():
            expected = legacy_parent.get(org_id)
            if expected not in node_map:
                expected = None
            if expected != parent:
                differences.append({
                    'type': 'parent', 'org_id': org_id,
                    'legacy_parent': expected, 'new_parent': parent})
        legacy_ids = set(legacy_parent.keys())
        if legacy_ids != set(node_map.keys()):
            differences.append({
                'type': 'membership',
                'legacy_only': sorted(legacy_ids - set(node_map.keys()))[:50],
                'new_only': sorted(set(node_map.keys()) - legacy_ids)[:50],
            })
        # 闭包集合对比（基于 legacy parent map 计算）
        expected_closure = set()
        for org_id in legacy_parent:
            depth = 0
            current = org_id
            seen = set()
            while current is not None and current not in seen and current in legacy_parent:
                seen.add(current)
                expected_closure.add((current, org_id, depth))
                current = legacy_parent.get(current)
                depth += 1
        actual_closure = {
            (r[0], r[1], r[2]) for r in self.ds.execute(
                'SELECT ancestor_id, descendant_id, depth FROM '
                'org_hierarchy_closures WHERE version_id = ?', [version['id']])
        }
        if expected_closure != actual_closure:
            differences.append({
                'type': 'closure',
                'missing_count': len(expected_closure - actual_closure),
                'extra_count': len(actual_closure - expected_closure),
                'sample_missing': sorted(expected_closure - actual_closure)[:10],
                'sample_extra': sorted(actual_closure - expected_closure)[:10],
            })
        return {
            'ok': not differences,
            'hierarchy_code': definition.get('code'),
            'version_id': version['id'],
            'node_count': len(node_map),
            'closure_count': len(actual_closure),
            'differences': differences,
        }

    def _legacy_parent_map(self, definition: Dict[str, Any],
                           scope_entity: str) -> Dict[int, Optional[int]]:
        if not org_hierarchy_scope.table_exists(self.ds, 'orgs') and scope_entity == 'org':
            return {}
        table = 'orgs' if scope_entity == 'org' else 'org_unit'
        if not org_hierarchy_scope.table_exists(self.ds, table):
            return {}
        try:
            cols = {row[1] for row in self.ds.execute(
                'PRAGMA table_info({0})'.format(table)).fetchall()}
        except Exception:  # noqa: BLE001
            cols = set()
        if 'parent_id' not in cols:
            return {}
        if scope_entity == 'org_unit':
            if 'org_type' in cols:
                rows = self.ds.execute(
                    'SELECT id, parent_id, org_type FROM org_unit ORDER BY id').fetchall()
            else:
                rows = [(r[0], r[1], None) for r in self.ds.execute(
                    'SELECT id, parent_id FROM org_unit ORDER BY id').fetchall()]
            policy = org_domain.get_purpose_policy(definition['purpose'])
            allowed_subtypes = set(policy.get('allowed_subtypes') or ())
            result = {}
            for org_id, parent, subtype in rows:
                if allowed_subtypes and subtype not in allowed_subtypes:
                    continue
                result[org_id] = parent
            return result
        # orgs
        select = 'id, parent_id'
        if 'org_kind' in cols and 'org_subtype' in cols:
            select += ', org_kind, org_subtype'
        elif 'org_type' in cols:
            select += ', org_type'
        rows = self.ds.execute(
            'SELECT {0} FROM orgs ORDER BY id'.format(select)).fetchall()
        policy = org_domain.get_purpose_policy(definition['purpose'])
        result = {}
        for row in rows:
            org_id, parent = row[0], row[1]
            if 'org_kind' in cols and 'org_subtype' in cols:
                kind, subtype = row[2], row[3]
            else:
                try:
                    inferred = org_domain.infer_classification_from_legacy(row[2])
                    kind, subtype = inferred['kind'], inferred['subtype']
                except DomainError:
                    continue
            if not kind or not subtype:
                continue
            if policy.get('allowed_kinds') and kind not in policy['allowed_kinds']:
                continue
            kind_policy = (org_domain.get_config().get('org_kind_policy') or {}).get(
                kind) or {}
            if kind_policy.get('in_hierarchy') is False:
                continue
            if policy.get('allowed_subtypes') and subtype not in policy['allowed_subtypes']:
                continue
            result[org_id] = parent
        return result
