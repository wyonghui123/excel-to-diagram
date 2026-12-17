# -*- coding: utf-8 -*-
"""技能治理服务（HCM 技能与能力域）：别名 / 关系 / 等级描述 / 合并 / 废弃 / 外部映射。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §5.1 / §6.3 / §6.6 / §6.7
口径:
  · 本模块只读写、不提交事务，调用方负责 commit / rollback；
  · 合并/废弃为终态：status='inactive' + deprecated_at 非空，不可再启用。
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Optional

from meta.core.coercion import now_iso
from meta.core.tenant_context import current_tenant_id
from meta.core.event_outbox import emit_platform_event
from meta.services.skill_service import (
    REQUIREMENT_TABLE,
    SKILL_TABLE,
    PERSON_SKILL_TABLE,
    SkillServiceError,
    _date_text,
    _execute,
    _fetch,
    _fetch_first,
    _has_column,
    _insert_row,
    _load_skill,
    _require_int,
    _table_exists,
    DEFAULT_PROFICIENCY_LEVELS,
    get_skill_level_description,
    list_skill_requirements,
)

ALIAS_TABLE = 'skill_aliases'
RELATION_TABLE = 'skill_relations'
PROFICIENCY_TABLE = 'skill_proficiency_levels'
EXTERNAL_MAP_TABLE = 'skill_external_mappings'

RELATION_TYPES = ('prerequisite', 'related', 'adjacent', 'alternative')
ALIAS_SOURCES = ('manual', 'import', 'ai')
TAXONOMIES = ('lightcast', 'esco', 'onet', 'custom')


def normalize_alias(text: Any) -> str:
    """别名规范化：去首尾空格、转小写、全角转半角（NFKC）。"""
    import unicodedata
    raw = unicodedata.normalize('NFKC', str(text or '')).strip().lower()
    return ' '.join(raw.split())


def _audit(conn, object_type: str, object_id: int, action: str,
           *, before: Any = None, after: Any = None,
           actor: Any = None, reason: Optional[str] = None) -> None:
    if not _table_exists(conn, 'audit_logs'):
        return
    try:
        conn.execute(
            'INSERT INTO audit_logs (log_category, log_level, object_type, '
            'object_id, action, old_value, new_value, user_id, created_at, '
            'reason_code, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            ('business', 'INFO', object_type, int(object_id), action,
             json.dumps(before, ensure_ascii=False, default=str)
             if before is not None else None,
             json.dumps(after, ensure_ascii=False, default=str)
             if after is not None else None,
             actor if isinstance(actor, int) else None, now_iso(), reason,
             current_tenant_id()))
    except Exception:  # noqa: BLE001 - 审计失败不阻断业务
        pass


def _emit(conn, event_name: str, entity: str, entity_id: int,
          payload: Dict[str, Any]) -> None:
    try:
        emit_platform_event(conn, event_name, entity, entity_id, payload=payload)
    except Exception:  # noqa: BLE001
        pass


# ── 别名 ─────────────────────────────────────────────────────────────────
def add_alias(conn, skill_id: int, alias: str, *, locale: Optional[str] = None,
              source: str = 'manual') -> Dict[str, Any]:
    skill_id = _require_int(skill_id, 'skill_id_invalid', '技能 ID')
    if _load_skill(conn, skill_id) is None:
        raise SkillServiceError('skill_not_found', '技能不存在: %s' % skill_id)
    text = str(alias or '').strip()
    if not text or len(text) > 128:
        raise SkillServiceError('skill_alias_invalid', '别名不能为空且不超过 128 字')
    normalized = normalize_alias(text)
    if not normalized:
        raise SkillServiceError('skill_alias_invalid', '别名规范化后为空')
    source = str(source or 'manual').strip().lower()
    if source not in ALIAS_SOURCES:
        raise SkillServiceError('skill_alias_source_invalid',
                                '别名来源必须是 %s' % ' / '.join(ALIAS_SOURCES))
    existing = _fetch_first(
        conn,
        'SELECT id, skill_id FROM skill_aliases WHERE normalized_alias = ?',
        [normalized], ALIAS_TABLE)
    if existing:
        if int(existing['skill_id']) == skill_id:
            raise SkillServiceError('skill_alias_conflict', '该技能已存在同名别名')
        raise SkillServiceError(
            'skill_alias_conflict', '别名已指向其他技能（id=%s）' % existing['skill_id'])
    now = now_iso()
    alias_id = _insert_row(conn, ALIAS_TABLE, {
        'skill_id': skill_id,
        'alias': text,
        'normalized_alias': normalized,
        'locale': locale,
        'source': source,
        'created_at': now,
        'updated_at': now,
    })
    return {'alias_id': alias_id, 'skill_id': skill_id,
            'alias': text, 'normalized_alias': normalized}


def delete_alias(conn, alias_id: int) -> Dict[str, Any]:
    alias_id = _require_int(alias_id, 'skill_alias_id_invalid', '别名 ID')
    row = _fetch_first(conn, 'SELECT id FROM skill_aliases WHERE id = ?',
                       [alias_id], ALIAS_TABLE)
    if row is None:
        raise SkillServiceError('skill_alias_not_found', '技能别名不存在: %s' % alias_id)
    _execute(conn, 'DELETE FROM skill_aliases WHERE id = ?', [alias_id], ALIAS_TABLE)
    return {'alias_id': alias_id, 'deleted': True}


def list_aliases(conn, skill_id: Optional[int] = None) -> List[Dict[str, Any]]:
    if skill_id is None:
        return _fetch(conn, 'SELECT * FROM skill_aliases ORDER BY id',
                      [], ALIAS_TABLE)
    return _fetch(
        conn, 'SELECT * FROM skill_aliases WHERE skill_id = ? ORDER BY id',
        [_require_int(skill_id, 'skill_id_invalid', '技能 ID')], ALIAS_TABLE)


# ── 关系 ─────────────────────────────────────────────────────────────────
def _check_relation_type(relation_type: Any) -> str:
    text = str(relation_type or '').strip().lower()
    if text not in RELATION_TYPES:
        raise SkillServiceError(
            'skill_relation_type_invalid',
            '关系类型必须是 %s' % ' / '.join(RELATION_TYPES))
    return text


def _prerequisite_edges(conn) -> List[tuple]:
    if not _table_exists(conn, RELATION_TABLE):
        return []
    rows = _fetch(
        conn,
        "SELECT from_skill_id, to_skill_id FROM skill_relations "
        "WHERE relation_type = 'prerequisite'", [], RELATION_TABLE)
    return [(int(r['from_skill_id']), int(r['to_skill_id'])) for r in rows]


def _has_cycle(edges: List[tuple]) -> bool:
    graph: Dict[int, List[int]] = {}
    nodes = set()
    for a, b in edges:
        graph.setdefault(a, []).append(b)
        nodes.update((a, b))
    visiting, visited = set(), set()

    def _dfs(node: int) -> bool:
        if node in visiting:
            return True
        if node in visited:
            return False
        visiting.add(node)
        for nxt in graph.get(node, []):
            if _dfs(nxt):
                return True
        visiting.remove(node)
        visited.add(node)
        return False

    return any(_dfs(node) for node in nodes)


def add_relation(conn, from_skill_id: int, to_skill_id: int, relation_type: str,
                 *, strength: Optional[float] = None,
                 description: Optional[str] = None) -> Dict[str, Any]:
    from_skill_id = _require_int(from_skill_id, 'skill_id_invalid', '源技能 ID')
    to_skill_id = _require_int(to_skill_id, 'skill_id_invalid', '目标技能 ID')
    relation_type = _check_relation_type(relation_type)
    if from_skill_id == to_skill_id:
        raise SkillServiceError('skill_relation_self', '技能关系不能自引用')
    for sid, label in ((from_skill_id, '源技能'), (to_skill_id, '目标技能')):
        if _load_skill(conn, sid) is None:
            raise SkillServiceError('skill_not_found', '%s不存在: %s' % (label, sid))
    if relation_type != 'prerequisite' and from_skill_id > to_skill_id:
        from_skill_id, to_skill_id = to_skill_id, from_skill_id
    existing = _fetch_first(
        conn,
        'SELECT id FROM skill_relations WHERE from_skill_id = ? '
        'AND to_skill_id = ? AND relation_type = ?',
        [from_skill_id, to_skill_id, relation_type], RELATION_TABLE)
    if existing:
        raise SkillServiceError('skill_relation_duplicate', '同类型关系已存在')
    if relation_type == 'prerequisite':
        edges = _prerequisite_edges(conn)
        edges.append((from_skill_id, to_skill_id))
        if _has_cycle(edges):
            raise SkillServiceError('skill_relation_cycle', '先修关系不能成环')
    value = 1.0 if strength in (None, '') else float(strength)
    now = now_iso()
    try:
        relation_id = _insert_row(conn, RELATION_TABLE, {
            'from_skill_id': from_skill_id,
            'to_skill_id': to_skill_id,
            'relation_type': relation_type,
            'strength': value,
            'description': description,
            'created_at': now,
            'updated_at': now,
        })
    except sqlite3.IntegrityError:
        raise SkillServiceError('skill_relation_duplicate', '同类型关系已存在')
    return {'relation_id': relation_id, 'from_skill_id': from_skill_id,
            'to_skill_id': to_skill_id, 'relation_type': relation_type}


def remove_relation(conn, relation_id: int) -> Dict[str, Any]:
    relation_id = _require_int(relation_id, 'skill_relation_id_invalid', '关系 ID')
    row = _fetch_first(conn, 'SELECT id FROM skill_relations WHERE id = ?',
                       [relation_id], RELATION_TABLE)
    if row is None:
        raise SkillServiceError('skill_relation_not_found',
                                '技能关系不存在: %s' % relation_id)
    _execute(conn, 'DELETE FROM skill_relations WHERE id = ?',
             [relation_id], RELATION_TABLE)
    return {'relation_id': relation_id, 'deleted': True}


def list_relations(conn, skill_id: int) -> List[Dict[str, Any]]:
    skill_id = _require_int(skill_id, 'skill_id_invalid', '技能 ID')
    if not _table_exists(conn, RELATION_TABLE):
        return []
    return _fetch(
        conn,
        'SELECT * FROM skill_relations WHERE from_skill_id = ? OR to_skill_id = ? '
        'ORDER BY relation_type, id',
        [skill_id, skill_id], RELATION_TABLE)


# ── 等级描述 ─────────────────────────────────────────────────────────────
def set_proficiency_levels(conn, skill_id: int,
                           levels: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    skill_id = _require_int(skill_id, 'skill_id_invalid', '技能 ID')
    if _load_skill(conn, skill_id) is None:
        raise SkillServiceError('skill_not_found', '技能不存在: %s' % skill_id)
    items = list(levels or [])
    seen: Dict[int, Dict[str, Any]] = {}
    for item in items:
        level = _require_int(
            (item or {}).get('level'), 'skill_level_description_invalid', '等级')
        if level < 1 or level > 5 or level in seen:
            raise SkillServiceError(
                'skill_level_description_invalid', '等级描述必须覆盖 1–5 且不重复')
        label = str((item or {}).get('label') or '').strip()
        if not label or len(label) > 40:
            raise SkillServiceError(
                'skill_level_description_invalid', '等级 %s 的标签必填且不超过 40 字' % level)
        seen[level] = {
            'level': level,
            'label': label,
            'description': (item or {}).get('description'),
            'behavior_indicators': (item or {}).get('behavior_indicators'),
        }
    if set(seen) != {1, 2, 3, 4, 5}:
        raise SkillServiceError(
            'skill_level_description_invalid', '等级描述必须覆盖 1–5 且不重复')
    now = now_iso()
    result: List[Dict[str, Any]] = []
    for level in range(1, 6):
        payload = seen[level]
        existing = _fetch_first(
            conn,
            'SELECT id FROM skill_proficiency_levels WHERE skill_id = ? AND level = ?',
            [skill_id, level], PROFICIENCY_TABLE)
        if existing:
            _execute(
                conn,
                'UPDATE skill_proficiency_levels SET label = ?, description = ?, '
                'behavior_indicators = ?, updated_at = ? WHERE id = ?',
                [payload['label'], payload['description'],
                 payload['behavior_indicators'], now, int(existing['id'])],
                PROFICIENCY_TABLE)
            row_id = int(existing['id'])
        else:
            row_id = _insert_row(conn, PROFICIENCY_TABLE, dict(
                payload, skill_id=skill_id, created_at=now, updated_at=now))
        result.append(dict(payload, id=row_id, skill_id=skill_id))
    return result


def list_proficiency_levels(conn, skill_id: int) -> List[Dict[str, Any]]:
    skill_id = _require_int(skill_id, 'skill_id_invalid', '技能 ID')
    rows = _fetch(
        conn,
        'SELECT * FROM skill_proficiency_levels WHERE skill_id = ? ORDER BY level',
        [skill_id], PROFICIENCY_TABLE)
    if rows:
        return rows
    return [get_skill_level_description(conn, skill_id, level)
            for level in range(1, 6)]


# ── 合并 / 废弃 ──────────────────────────────────────────────────────────
def _is_descendant(conn, node_id: int, ancestor_id: int) -> bool:
    """node_id 是否为 ancestor_id 的后代（沿 parent 链向上）。"""
    cursor = node_id
    seen = set()
    while cursor is not None and cursor not in seen:
        if cursor == ancestor_id:
            return True
        seen.add(cursor)
        row = _load_skill(conn, cursor)
        if not row or row.get('parent_id') is None:
            return False
        cursor = int(row['parent_id'])
    return False


def merge_skill(conn, from_skill_id: int, to_skill_id: int,
                actor: Any = None) -> Dict[str, Any]:
    """合并技能（单事务内迁移持有/要求/关系/别名/等级描述，from 置终态）。"""
    from_skill_id = _require_int(from_skill_id, 'skill_id_invalid', '源技能 ID')
    to_skill_id = _require_int(to_skill_id, 'skill_id_invalid', '目标技能 ID')
    if from_skill_id == to_skill_id:
        raise SkillServiceError('skill_merge_target_invalid', '合并目标不能是自身')
    source = _load_skill(conn, from_skill_id)
    target = _load_skill(conn, to_skill_id)
    if source is None:
        raise SkillServiceError('skill_not_found', '技能不存在: %s' % from_skill_id)
    if target is None:
        raise SkillServiceError('skill_not_found', '合并目标不存在: %s' % to_skill_id)
    if source.get('deprecated_at') not in (None, ''):
        raise SkillServiceError('skill_deprecated', '源技能已合并/废弃（终态）')
    if str(target.get('status')) != 'active':
        raise SkillServiceError('skill_merge_target_invalid', '合并目标必须为启用技能')
    if _is_descendant(conn, to_skill_id, from_skill_id) \
            or _is_descendant(conn, from_skill_id, to_skill_id):
        raise SkillServiceError(
            'skill_merge_target_invalid', '合并目标不能是源技能的上级或下级')
    if _table_exists(conn, RELATION_TABLE):
        edges = [(to_skill_id if a == from_skill_id else a,
                  to_skill_id if b == from_skill_id else b)
                 for a, b in _prerequisite_edges(conn)]
        edges = [(a, b) for a, b in set(edges) if a != b]
        if _has_cycle(edges):
            raise SkillServiceError('skill_relation_cycle', '合并后先修关系成环')
    now = now_iso()

    # 1) 人员技能持有迁移
    moved_person_skills = 0
    revoked_duplicates = 0
    holdings = _fetch(
        conn, 'SELECT * FROM person_skills WHERE skill_id = ? ORDER BY id',
        [from_skill_id], PERSON_SKILL_TABLE)
    for holding in holdings:
        holder = int(holding['holder_party_id'])
        existing = _fetch_first(
            conn,
            'SELECT * FROM person_skills WHERE holder_party_id = ? AND skill_id = ? '
            'ORDER BY level DESC, substr(acquired_date, 1, 10) ASC, id ASC LIMIT 1',
            [holder, to_skill_id], PERSON_SKILL_TABLE)
        if existing:
            existing_level = int(existing.get('level') or 0)
            source_level = int(holding.get('level') or 0)
            if source_level > existing_level:
                sets = ['level = ?']
                params: List[Any] = [source_level]
                if _has_column(conn, PERSON_SKILL_TABLE, 'declared_level'):
                    sets.append('declared_level = ?')
                    params.append(int(holding.get('declared_level') or source_level))
                sets.append('updated_at = ?')
                params.extend([now, int(existing['id'])])
                _execute(
                    conn, 'UPDATE person_skills SET %s WHERE id = ?' % ', '.join(sets),
                    params, PERSON_SKILL_TABLE)
            _execute(
                conn,
                'UPDATE person_skills SET status = ?, updated_at = ? WHERE id = ?',
                ['revoked', now, int(holding['id'])], PERSON_SKILL_TABLE)
            revoked_duplicates += 1
            _audit(conn, 'person_skill', int(holding['id']), 'SKILL_MERGE_REVOKED',
                   before={'skill_id': from_skill_id, 'level': source_level},
                   after={'skill_id': from_skill_id, 'status': 'revoked',
                          'kept_skill_id': to_skill_id,
                          'kept_person_skill_id': int(existing['id'])},
                   actor=actor)
            continue
        try:
            _execute(
                conn,
                'UPDATE person_skills SET skill_id = ?, updated_at = ? WHERE id = ?',
                [to_skill_id, now, int(holding['id'])], PERSON_SKILL_TABLE)
            moved_person_skills += 1
        except sqlite3.IntegrityError:
            _execute(
                conn,
                'UPDATE person_skills SET status = ?, updated_at = ? WHERE id = ?',
                ['revoked', now, int(holding['id'])], PERSON_SKILL_TABLE)
            revoked_duplicates += 1

    # 2) 技能要求迁移
    moved_requirements = 0
    requirements = _fetch(
        conn, 'SELECT * FROM skill_requirements WHERE skill_id = ? ORDER BY id',
        [from_skill_id], REQUIREMENT_TABLE)
    has_critical = _has_column(conn, REQUIREMENT_TABLE, 'is_critical')
    for req in requirements:
        existing = _fetch_first(
            conn,
            'SELECT * FROM skill_requirements WHERE skill_id = ? AND scope_type = ? '
            'AND scope_id = ? AND effective_start_date = ?',
            [to_skill_id, req['scope_type'], req['scope_id'],
             req['effective_start_date']], REQUIREMENT_TABLE)
        if existing:
            levels = [int(v) for v in (existing.get('min_level'), req.get('min_level'))
                      if v is not None]
            merged_level = max(levels) if levels else None
            sets = ['min_level = ?', 'is_mandatory = ?', 'is_require_valid = ?']
            params: List[Any] = [
                merged_level,
                1 if (bool(existing.get('is_mandatory'))
                      or bool(req.get('is_mandatory'))) else 0,
                1 if (existing.get('is_require_valid') in (None, 1)
                      or req.get('is_require_valid') in (None, 1)) else 0,
            ]
            if has_critical:
                sets.append('is_critical = ?')
                params.append(
                    1 if (bool(existing.get('is_critical'))
                          or bool(req.get('is_critical'))) else 0)
            sets.append('updated_at = ?')
            params.append(now)
            params.append(int(existing['id']))
            _execute(
                conn,
                'UPDATE skill_requirements SET %s WHERE id = ?' % ', '.join(sets),
                params, REQUIREMENT_TABLE)
            _execute(conn, 'DELETE FROM skill_requirements WHERE id = ?',
                     [int(req['id'])], REQUIREMENT_TABLE)
        else:
            _execute(
                conn,
                'UPDATE skill_requirements SET skill_id = ?, updated_at = ? WHERE id = ?',
                [to_skill_id, now, int(req['id'])], REQUIREMENT_TABLE)
        moved_requirements += 1

    # 3) 关系改向（去自环/重复）
    if _table_exists(conn, RELATION_TABLE):
        _execute(
            conn,
            'UPDATE skill_relations SET from_skill_id = ?, updated_at = ? '
            'WHERE from_skill_id = ?',
            [to_skill_id, now, from_skill_id], RELATION_TABLE)
        _execute(
            conn,
            'UPDATE skill_relations SET to_skill_id = ?, updated_at = ? '
            'WHERE to_skill_id = ?',
            [to_skill_id, now, from_skill_id], RELATION_TABLE)
        _execute(conn, 'DELETE FROM skill_relations WHERE from_skill_id = to_skill_id',
                 [], RELATION_TABLE)
        duplicate_rows = _fetch(
            conn,
            'SELECT from_skill_id, to_skill_id, relation_type, MIN(id) AS keep_id '
            'FROM skill_relations GROUP BY from_skill_id, to_skill_id, relation_type '
            'HAVING COUNT(*) > 1', [], RELATION_TABLE)
        for dup in duplicate_rows:
            _execute(
                conn,
                'DELETE FROM skill_relations WHERE from_skill_id = ? '
                'AND to_skill_id = ? AND relation_type = ? AND id != ?',
                [dup['from_skill_id'], dup['to_skill_id'], dup['relation_type'],
                 int(dup['keep_id'])], RELATION_TABLE)
        if _has_cycle(_prerequisite_edges(conn)):
            raise SkillServiceError('skill_relation_cycle', '合并后先修关系成环')

    # 4) 别名并入
    if _table_exists(conn, ALIAS_TABLE):
        target_aliases = {
            str(r.get('normalized_alias')) for r in _fetch(
                conn, 'SELECT normalized_alias FROM skill_aliases WHERE skill_id = ?',
                [to_skill_id], ALIAS_TABLE)}
        other_aliases = {
            str(r.get('normalized_alias')) for r in _fetch(
                conn, 'SELECT normalized_alias FROM skill_aliases WHERE skill_id NOT IN (?, ?)',
                [from_skill_id, to_skill_id], ALIAS_TABLE)}
        for alias_row in _fetch(
                conn, 'SELECT * FROM skill_aliases WHERE skill_id = ?',
                [from_skill_id], ALIAS_TABLE):
            norm = str(alias_row.get('normalized_alias') or '')
            if norm in target_aliases or norm in other_aliases:
                _execute(conn, 'DELETE FROM skill_aliases WHERE id = ?',
                         [int(alias_row['id'])], ALIAS_TABLE)
                continue
            _execute(
                conn,
                'UPDATE skill_aliases SET skill_id = ?, updated_at = ? WHERE id = ?',
                [to_skill_id, now, int(alias_row['id'])], ALIAS_TABLE)
            target_aliases.add(norm)
        source_name = normalize_alias(source.get('name'))
        if source_name and source_name not in target_aliases \
                and source_name not in other_aliases:
            _insert_row(conn, ALIAS_TABLE, {
                'skill_id': to_skill_id,
                'alias': str(source.get('name')),
                'normalized_alias': source_name,
                'locale': None,
                'source': 'manual',
                'created_at': now,
                'updated_at': now,
            })

    # 5) 等级描述迁移
    if _table_exists(conn, PROFICIENCY_TABLE):
        target_levels = {
            int(r['level']) for r in _fetch(
                conn, 'SELECT level FROM skill_proficiency_levels WHERE skill_id = ?',
                [to_skill_id], PROFICIENCY_TABLE)}
        for row in _fetch(
                conn, 'SELECT * FROM skill_proficiency_levels WHERE skill_id = ?',
                [from_skill_id], PROFICIENCY_TABLE):
            if int(row['level']) in target_levels:
                _execute(conn, 'DELETE FROM skill_proficiency_levels WHERE id = ?',
                         [int(row['id'])], PROFICIENCY_TABLE)
            else:
                _execute(
                    conn,
                    'UPDATE skill_proficiency_levels SET skill_id = ?, updated_at = ? '
                    'WHERE id = ?',
                    [to_skill_id, now, int(row['id'])], PROFICIENCY_TABLE)
                target_levels.add(int(row['level']))

    # 6) from 置终态
    sets = ['status = ?', 'deprecated_at = ?', 'updated_at = ?']
    params = ['inactive', now, now]
    if _has_column(conn, SKILL_TABLE, 'merged_into_skill_id'):
        sets.insert(1, 'merged_into_skill_id = ?')
        params.insert(1, to_skill_id)
    _execute(conn, 'UPDATE skills SET %s WHERE id = ?' % ', '.join(sets),
             params + [from_skill_id], SKILL_TABLE)

    payload = {
        'from_skill_id': from_skill_id,
        'to_skill_id': to_skill_id,
        'moved_person_skills': moved_person_skills,
        'revoked_duplicates': revoked_duplicates,
        'moved_requirements': moved_requirements,
        'actor': actor if isinstance(actor, int) else None,
    }
    _audit(conn, 'skill', from_skill_id, 'SKILL_MERGED',
           before={'status': source.get('status')}, after=payload, actor=actor)
    _emit(conn, 'skill.merged', 'skill', from_skill_id, payload)
    return payload


def retire_skill(conn, skill_id: int, reason: str,
                 actor: Any = None) -> Dict[str, Any]:
    """废弃技能（终态）：存在生效中要求或 active 子技能时拒绝。"""
    skill_id = _require_int(skill_id, 'skill_id_invalid', '技能 ID')
    skill = _load_skill(conn, skill_id)
    if skill is None:
        raise SkillServiceError('skill_not_found', '技能不存在: %s' % skill_id)
    reason_text = str(reason or '').strip()
    if not reason_text:
        raise SkillServiceError('skill_retire_reason_required', '废弃原因必填')
    if skill.get('deprecated_at') not in (None, ''):
        raise SkillServiceError('skill_deprecated', '技能已合并/废弃（终态）')
    today = _date_text(None, default_today=True)
    for req in list_skill_requirements(conn, skill_id=skill_id):
        end = req.get('effective_end_date')
        if end in (None, '') or str(end)[:10] >= today:
            raise SkillServiceError(
                'skill_retire_has_active_references', '存在生效中的技能要求，不能废弃')
    children = _fetch(
        conn, "SELECT id FROM skills WHERE parent_id = ? AND status = 'active'",
        [skill_id], SKILL_TABLE)
    if children:
        raise SkillServiceError(
            'skill_retire_has_active_references', '存在启用的子技能，不能废弃')
    now = now_iso()
    _execute(
        conn,
        "UPDATE skills SET status = 'inactive', deprecated_at = ?, updated_at = ? "
        'WHERE id = ?', [now, now, skill_id], SKILL_TABLE)
    payload = {'skill_id': skill_id, 'reason': reason_text}
    _audit(conn, 'skill', skill_id, 'SKILL_RETIRED',
           before={'status': skill.get('status')},
           after={'status': 'inactive', 'reason': reason_text}, actor=actor)
    _emit(conn, 'skill.retired', 'skill', skill_id, payload)
    return {'skill_id': skill_id, 'status': 'inactive', 'deprecated_at': now}


# ── 外部税则映射（P1） ───────────────────────────────────────────────────
def add_external_mapping(conn, skill_id: int, taxonomy: str,
                         external_code: str, *,
                         external_name: Optional[str] = None,
                         confidence: Optional[float] = None,
                         mapped_at: Optional[str] = None) -> Dict[str, Any]:
    skill_id = _require_int(skill_id, 'skill_id_invalid', '技能 ID')
    if _load_skill(conn, skill_id) is None:
        raise SkillServiceError('skill_not_found', '技能不存在: %s' % skill_id)
    tax = str(taxonomy or '').strip().lower()
    if tax not in TAXONOMIES:
        raise SkillServiceError(
            'skill_external_taxonomy_invalid',
            '外部税则必须是 %s' % ' / '.join(TAXONOMIES))
    code = str(external_code or '').strip()
    if not code or len(code) > 64:
        raise SkillServiceError('skill_external_code_invalid',
                                '外部编码不能为空且不超过 64 字符')
    existing = _fetch_first(
        conn,
        'SELECT id FROM skill_external_mappings WHERE skill_id = ? '
        'AND taxonomy = ? AND external_code = ?',
        [skill_id, tax, code], EXTERNAL_MAP_TABLE)
    if existing:
        raise SkillServiceError('skill_external_mapping_duplicate', '外部映射已存在')
    now = now_iso()
    mapping_id = _insert_row(conn, EXTERNAL_MAP_TABLE, {
        'skill_id': skill_id,
        'taxonomy': tax,
        'external_code': code,
        'external_name': external_name,
        'confidence': confidence,
        'mapped_at': mapped_at or now,
        'created_at': now,
        'updated_at': now,
    })
    return {'mapping_id': mapping_id, 'skill_id': skill_id,
            'taxonomy': tax, 'external_code': code}


def delete_external_mapping(conn, mapping_id: int) -> Dict[str, Any]:
    mapping_id = _require_int(mapping_id, 'skill_external_mapping_id_invalid', '映射 ID')
    row = _fetch_first(conn, 'SELECT id FROM skill_external_mappings WHERE id = ?',
                       [mapping_id], EXTERNAL_MAP_TABLE)
    if row is None:
        raise SkillServiceError('skill_external_mapping_not_found',
                                '外部映射不存在: %s' % mapping_id)
    _execute(conn, 'DELETE FROM skill_external_mappings WHERE id = ?',
             [mapping_id], EXTERNAL_MAP_TABLE)
    return {'mapping_id': mapping_id, 'deleted': True}


def list_external_mappings(conn, skill_id: int) -> List[Dict[str, Any]]:
    if not _table_exists(conn, EXTERNAL_MAP_TABLE):
        return []
    return _fetch(
        conn, 'SELECT * FROM skill_external_mappings WHERE skill_id = ? ORDER BY id',
        [_require_int(skill_id, 'skill_id_invalid', '技能 ID')], EXTERNAL_MAP_TABLE)
