# -*- coding: utf-8 -*-
"""技能域服务（HCM P1-1 技能 / 人员技能持有 / 技能要求）。

依据: docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md
      §3.2 / §11.2 P1 验收 / §14 SS9

口径:
  · 技能目录唯一真源 = ``skills``（业务键 code）；本服务只做生命周期与引用校验，
    不复制资质（``qualification_def.skill_id → skills`` 单向关联）。
  · ``person_skills`` 统一挂 party(person)，内部员工与外部人员同表；唯一键
    ``(holder_party_id, skill_id, acquired_date)`` 由服务层给出机器可读错误码。
  · ``skill_requirements`` 按作用域声明要求；scope_id 为软引用，服务层按
    ``SCOPE_TABLES`` 校验目标存在性（平台无 job 主数据 / 最小测试库缺表时跳过）。
  · 匹配评估实时读取 ``person_skills``，不落第二份匹配表（SS9）；只有
    ``is_mandatory`` 要求参与 allowed 判定，可选要求以 ``blocking=False`` 返回。
  · 本模块只读写、不提交事务，调用方负责 commit / rollback（与合规服务同口径）。
"""
import sqlite3
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.resource_matching_service import _fetch_all, _fetch_one

SKILL_TABLE = 'skills'
PERSON_SKILL_TABLE = 'person_skills'
REQUIREMENT_TABLE = 'skill_requirements'

#: 技能树最大层级（根 = 1）
MAX_SKILL_DEPTH = 3
#: 人员技能等级 1–5
MIN_SKILL_LEVEL = 1
MAX_SKILL_LEVEL = 5

SKILL_CATEGORIES = ('trade', 'certification', 'language', 'soft')
SKILL_STATUSES = ('active', 'inactive')

PERSON_SKILL_STATUSES = (
    'unverified', 'valid', 'expiring', 'expired', 'revoked', 'suspended')
#: 匹配时认可的持有状态（过期由到期日兜底）
VALID_HOLDING_STATUSES = ('valid', 'expiring')
#: 直接判定失效的持有状态
INVALID_HOLDING_STATUSES = ('expired', 'revoked', 'suspended')
VERIFICATION_STATUSES = ('not_verified', 'pending', 'verified', 'failed')
PERSON_SKILL_SOURCES = (
    'self_report', 'recruiting', 'training', 'interface', 'migration')

#: 技能要求作用域（与 qualification_requirement 同口径）
SCOPE_TYPES = ('job', 'position', 'assignment', 'org', 'project',
               'external_engagement')
#: scope_type → 目标表；``None`` 表示平台无对应主数据，软引用不校验（偏差登记：
#: 平台暂无 job（职位）主数据，job_family 为职务族，语义不同，不做替代校验）。
SCOPE_TABLES = {
    'job': None,
    'position': 'position',
    'assignment': 'assignment',
    'org': 'orgs',
    'project': 'projects',
    'external_engagement': 'engagements',
}


class SkillServiceError(ValueError):
    """技能域校验失败（带机器可读 code）。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ── 基础工具 ─────────────────────────────────────────────────────────────
def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _scoped(conn, sql: str, params: List[Any], table: str):
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, params, table, data_source=conn)
    return scoped_sql, tuple(scoped_params)


def _fetch(conn, sql: str, params: List[Any], table: str):
    scoped_sql, scoped_params = _scoped(conn, sql, params, table)
    return _fetch_all(conn, scoped_sql, scoped_params)


def _fetch_first(conn, sql: str, params: List[Any], table: str):
    scoped_sql, scoped_params = _scoped(conn, sql, params, table)
    return _fetch_one(conn, scoped_sql, scoped_params)


def _execute(conn, sql: str, params: List[Any], table: str):
    scoped_sql, scoped_params = _scoped(conn, sql, params, table)
    return conn.execute(scoped_sql, scoped_params)


def _insert_row(conn, table: str, data: Dict[str, Any]) -> int:
    # 显式带 tenant_id，既完成租户盖章，也让守卫识别为已治理 SQL（INSERT 无 WHERE）。
    values = dict(data)
    values.setdefault('tenant_id', current_tenant_id())
    columns = ', '.join(values.keys())
    placeholders = ', '.join('?' for _ in values)
    cursor = _execute(
        conn,
        'INSERT INTO %s (%s) VALUES (%s)' % (table, columns, placeholders),
        list(values.values()), table)
    return int(cursor.lastrowid)


def _table_exists(conn, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone()
    return bool(row)


def _require_int(value: Any, code: str, label: str) -> int:
    try:
        if isinstance(value, bool):
            raise ValueError
        return int(value)
    except (TypeError, ValueError):
        raise SkillServiceError(code, '%s 必须为整数' % label)


def _date_text(value: Any, *, default_today: bool = False,
               label: str = '日期') -> Optional[str]:
    """规范为 YYYY-MM-DD；空值按 ``default_today`` 返回今天或 None。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return date.today().isoformat() if default_today else None
    if isinstance(value, datetime):
        text = value.date().isoformat()
    elif isinstance(value, date):
        text = value.isoformat()
    else:
        text = str(value).strip()[:10]
    try:
        date.fromisoformat(text)
    except ValueError:
        raise SkillServiceError(
            'skill_invalid_date', '%s 格式非法(需 YYYY-MM-DD): %r' % (label, value))
    return text


# ── 技能主数据 ───────────────────────────────────────────────────────────
def _load_skill(conn, skill_id: int) -> Optional[Dict[str, Any]]:
    return _fetch_first(
        conn, 'SELECT * FROM skills WHERE id = ?', [skill_id], SKILL_TABLE)


def get_skill(conn, skill_id: int) -> Optional[Dict[str, Any]]:
    """读取技能主数据行（不存在返回 None）。"""
    return _load_skill(conn, skill_id)


def _check_code(code: Any) -> str:
    text = str(code or '').strip()
    if not text or len(text) > 40:
        raise SkillServiceError(
            'skill_code_invalid', '技能编码不能为空且长度不超过 40')
    if not (text[0].isalpha() and text[0].isupper()):
        raise SkillServiceError(
            'skill_code_invalid', '技能编码必须以大写字母开头')
    if not all(ch.isupper() or ch.isdigit() or ch == '_' for ch in text):
        raise SkillServiceError(
            'skill_code_invalid', '技能编码只允许大写字母 / 数字 / 下划线')
    return text


def _check_name(name: Any) -> str:
    text = str(name or '').strip()
    if not text or len(text) > 128:
        raise SkillServiceError(
            'skill_name_invalid', '技能名称不能为空且长度不超过 128')
    return text


def _check_category(category: Any) -> str:
    text = str(category or 'trade').strip().lower()
    if text not in SKILL_CATEGORIES:
        raise SkillServiceError(
            'skill_category_invalid',
            '技能分类必须是 %s' % ' / '.join(SKILL_CATEGORIES))
    return text


def _check_status(status: Any) -> str:
    text = str(status or 'active').strip().lower()
    if text not in SKILL_STATUSES:
        raise SkillServiceError(
            'skill_status_invalid', '技能状态必须是 active / inactive')
    return text


def _check_validity_months(value: Any) -> Optional[int]:
    if value in (None, ''):
        return None
    number = _require_int(value, 'skill_validity_months_invalid', '默认有效期（月）')
    if number < 1:
        raise SkillServiceError(
            'skill_validity_months_invalid', '默认有效期（月）必须 ≥ 1')
    return number


def _skill_depth(conn, skill_id: int) -> int:
    """节点层级（根 = 1）；父链断裂时按可达层数返回。"""
    depth = 1
    current = _load_skill(conn, skill_id)
    seen = {int(skill_id)}
    while current and current.get('parent_id') is not None:
        parent_id = int(current['parent_id'])
        if parent_id in seen:
            break
        seen.add(parent_id)
        depth += 1
        current = _load_skill(conn, parent_id)
    return depth


def _skill_height(conn, skill_id: int) -> int:
    """以该节点为根的子树高度（叶子 = 1）。"""
    rows = _fetch(
        conn, 'SELECT id FROM skills WHERE parent_id = ?', [skill_id], SKILL_TABLE)
    if not rows:
        return 1
    return 1 + max(_skill_height(conn, int(row['id'])) for row in rows)


def _validate_parent(conn, parent_id: Optional[int],
                     skill_id: Optional[int] = None) -> None:
    """校验父节点存在、非自身 / 后代（防环）、且新层级 ≤ 3。"""
    if parent_id is None:
        return
    parent_id = _require_int(parent_id, 'skill_parent_invalid', '上级技能')
    if skill_id is not None and parent_id == int(skill_id):
        raise SkillServiceError('skill_parent_cycle', '上级技能不能是自身')
    parent = _load_skill(conn, parent_id)
    if parent is None:
        raise SkillServiceError('skill_parent_not_found', '上级技能不存在: %s' % parent_id)
    if skill_id is not None:
        cursor_id: Optional[int] = parent_id
        seen = set()
        while cursor_id is not None and cursor_id not in seen:
            if cursor_id == int(skill_id):
                raise SkillServiceError(
                    'skill_parent_cycle', '上级技能不能是自身的下级（会形成环）')
            seen.add(cursor_id)
            row = _load_skill(conn, cursor_id)
            cursor_id = int(row['parent_id']) if row and row.get('parent_id') is not None else None
    height = _skill_height(conn, int(skill_id)) if skill_id is not None else 1
    if _skill_depth(conn, parent_id) + height > MAX_SKILL_DEPTH:
        raise SkillServiceError(
            'skill_hierarchy_too_deep',
            '技能层级最多 %d 级' % MAX_SKILL_DEPTH)


def create_skill(conn, code: str, name: str, *, category: str = 'trade',
                 parent_id: Optional[int] = None,
                 requires_certification: bool = False,
                 default_validity_months: Optional[int] = None,
                 description: Optional[str] = None,
                 status: str = 'active') -> Dict[str, Any]:
    """新建技能（code 全局唯一，父子层级 ≤ 3）。"""
    code = _check_code(code)
    name = _check_name(name)
    category = _check_category(category)
    status = _check_status(status)
    validity = _check_validity_months(default_validity_months)
    parent = None if parent_id in (None, '') else _require_int(
        parent_id, 'skill_parent_invalid', '上级技能')
    _validate_parent(conn, parent)

    if _fetch_first(conn, 'SELECT id FROM skills WHERE code = ?', [code],
                    SKILL_TABLE):
        raise SkillServiceError('skill_code_duplicate', '技能编码已存在: %s' % code)

    now = _now()
    try:
        skill_id = _insert_row(conn, SKILL_TABLE, {
            'code': code,
            'name': name,
            'category': category,
            'parent_id': parent,
            'requires_certification': 1 if requires_certification else 0,
            'default_validity_months': validity,
            'status': status,
            'description': description,
            'created_at': now,
            'updated_at': now,
        })
    except sqlite3.IntegrityError:
        raise SkillServiceError('skill_code_duplicate', '技能编码已存在: %s' % code)
    return {'skill_id': skill_id, 'code': code, 'status': status}


#: update 允许字段（code 为外部稳定键，不可改）
SKILL_UPDATABLE_FIELDS = (
    'name', 'category', 'parent_id', 'requires_certification',
    'default_validity_months', 'description', 'status')


def update_skill(conn, skill_id: int, **changes: Any) -> Dict[str, Any]:
    """更新技能（不可改 code；父节点防环 + 层级校验）。"""
    skill_id = _require_int(skill_id, 'skill_id_invalid', '技能 ID')
    if _load_skill(conn, skill_id) is None:
        raise SkillServiceError('skill_not_found', '技能不存在: %s' % skill_id)
    unknown = set(changes) - set(SKILL_UPDATABLE_FIELDS)
    if unknown:
        raise SkillServiceError(
            'skill_field_not_updatable',
            '字段不可更新: %s' % ', '.join(sorted(unknown)))

    normalized: Dict[str, Any] = {}
    if 'name' in changes:
        normalized['name'] = _check_name(changes['name'])
    if 'category' in changes:
        normalized['category'] = _check_category(changes['category'])
    if 'status' in changes:
        normalized['status'] = _check_status(changes['status'])
    if 'requires_certification' in changes:
        normalized['requires_certification'] = (
            1 if changes['requires_certification'] else 0)
    if 'default_validity_months' in changes:
        normalized['default_validity_months'] = _check_validity_months(
            changes['default_validity_months'])
    if 'description' in changes:
        normalized['description'] = changes['description']
    if 'parent_id' in changes:
        parent = changes['parent_id']
        parent = None if parent in (None, '') else _require_int(
            parent, 'skill_parent_invalid', '上级技能')
        _validate_parent(conn, parent, skill_id=skill_id)
        normalized['parent_id'] = parent

    if not normalized:
        return {'skill_id': skill_id, 'changed': False}
    assignments = ', '.join('%s = ?' % field for field in normalized)
    _execute(
        conn,
        'UPDATE skills SET %s, updated_at = ? WHERE id = ?' % assignments,
        list(normalized.values()) + [_now(), skill_id], SKILL_TABLE)
    return {'skill_id': skill_id, 'changed': True}


def deactivate_skill(conn, skill_id: int) -> Dict[str, Any]:
    """停用技能（幂等；停用后不再进入新候选）。"""
    skill_id = _require_int(skill_id, 'skill_id_invalid', '技能 ID')
    row = _load_skill(conn, skill_id)
    if row is None:
        raise SkillServiceError('skill_not_found', '技能不存在: %s' % skill_id)
    if str(row.get('status')) == 'inactive':
        return {'skill_id': skill_id, 'status': 'inactive', 'changed': False}
    _execute(
        conn, 'UPDATE skills SET status = ?, updated_at = ? WHERE id = ?',
        ['inactive', _now(), skill_id], SKILL_TABLE)
    return {'skill_id': skill_id, 'status': 'inactive', 'changed': True}


def list_skills(conn, *, category: Optional[str] = None,
                status: Optional[str] = None) -> List[Dict[str, Any]]:
    """按分类 / 状态查询技能目录（按 code 排序）。"""
    sql = 'SELECT * FROM skills'
    clauses: List[str] = []
    params: List[Any] = []
    if category:
        clauses.append('category = ?')
        params.append(_check_category(category))
    if status:
        clauses.append('status = ?')
        params.append(_check_status(status))
    if clauses:
        sql += ' WHERE ' + ' AND '.join(clauses)
    sql += ' ORDER BY code'
    return _fetch(conn, sql, params, SKILL_TABLE)


# ── 人员技能持有 ─────────────────────────────────────────────────────────
def _check_person_skill_status(status: Any) -> str:
    text = str(status or 'unverified').strip().lower()
    if text not in PERSON_SKILL_STATUSES:
        raise SkillServiceError(
            'person_skill_status_invalid',
            '持有状态必须是 %s' % ' / '.join(PERSON_SKILL_STATUSES))
    return text


def add_person_skill(conn, holder_party_id: int, skill_id: int, *,
                     level: int = 1,
                     acquired_date: Any = None,
                     expiry_date: Any = None,
                     status: str = 'unverified',
                     verification_status: str = 'not_verified',
                     source: str = 'self_report',
                     holder_ref_id: Optional[int] = None,
                     evidence_ref: Optional[str] = None) -> Dict[str, Any]:
    """新增人员技能持有（同人同技能同取得日唯一）。"""
    holder_party_id = _require_int(
        holder_party_id, 'person_skill_holder_invalid', '持有人 party ID')
    if holder_party_id <= 0:
        raise SkillServiceError(
            'person_skill_holder_invalid', '持有人 party ID 必须为正整数')
    skill_id = _require_int(skill_id, 'skill_id_invalid', '技能 ID')
    if _load_skill(conn, skill_id) is None:
        raise SkillServiceError('skill_not_found', '技能不存在: %s' % skill_id)

    level = _require_int(level, 'person_skill_level_invalid', '技能等级')
    if level < MIN_SKILL_LEVEL or level > MAX_SKILL_LEVEL:
        raise SkillServiceError(
            'person_skill_level_invalid',
            '技能等级必须在 %d–%d' % (MIN_SKILL_LEVEL, MAX_SKILL_LEVEL))

    acquired = _date_text(acquired_date, default_today=True, label='取得日期')
    expiry = _date_text(expiry_date, label='到期日期')
    if expiry and expiry < acquired:
        raise SkillServiceError(
            'person_skill_expiry_before_acquired', '到期日期不能早于取得日期')

    status = _check_person_skill_status(status)
    verification_status = str(verification_status or 'not_verified').strip().lower()
    if verification_status not in VERIFICATION_STATUSES:
        raise SkillServiceError(
            'person_skill_verification_invalid',
            '验证状态必须是 %s' % ' / '.join(VERIFICATION_STATUSES))
    source = str(source or 'self_report').strip().lower()
    if source not in PERSON_SKILL_SOURCES:
        raise SkillServiceError(
            'person_skill_source_invalid',
            '数据来源必须是 %s' % ' / '.join(PERSON_SKILL_SOURCES))

    exists = _fetch_first(
        conn,
        'SELECT id FROM person_skills '
        'WHERE holder_party_id = ? AND skill_id = ? AND acquired_date = ?',
        [holder_party_id, skill_id, acquired], PERSON_SKILL_TABLE)
    if exists:
        raise SkillServiceError(
            'person_skill_duplicate',
            '该人员在此取得日期已登记同一技能（id=%s）' % exists['id'])

    now = _now()
    try:
        person_skill_id = _insert_row(conn, PERSON_SKILL_TABLE, {
            'holder_party_id': holder_party_id,
            'holder_ref_id': holder_ref_id,
            'skill_id': skill_id,
            'level': level,
            'acquired_date': acquired,
            'expiry_date': expiry,
            'status': status,
            'verification_status': verification_status,
            'source': source,
            'evidence_ref': evidence_ref,
            'created_at': now,
            'updated_at': now,
        })
    except sqlite3.IntegrityError:
        raise SkillServiceError(
            'person_skill_duplicate', '该人员在此取得日期已登记同一技能')
    return {
        'person_skill_id': person_skill_id,
        'holder_party_id': holder_party_id,
        'skill_id': skill_id,
        'status': status,
    }


def revoke_person_skill(conn, person_skill_id: int) -> Dict[str, Any]:
    """撤销一条技能持有（幂等；撤销后不参与匹配）。"""
    person_skill_id = _require_int(
        person_skill_id, 'person_skill_id_invalid', '持有记录 ID')
    row = _fetch_first(
        conn, 'SELECT * FROM person_skills WHERE id = ?', [person_skill_id],
        PERSON_SKILL_TABLE)
    if row is None:
        raise SkillServiceError(
            'person_skill_not_found', '技能持有记录不存在: %s' % person_skill_id)
    if str(row.get('status')) == 'revoked':
        return {'person_skill_id': person_skill_id, 'status': 'revoked',
                'changed': False}
    _execute(
        conn, 'UPDATE person_skills SET status = ?, updated_at = ? WHERE id = ?',
        ['revoked', _now(), person_skill_id], PERSON_SKILL_TABLE)
    return {'person_skill_id': person_skill_id, 'status': 'revoked',
            'changed': True}


def list_person_skills(conn, holder_party_id: int, *,
                       as_of: Any = None,
                       only_valid: bool = False) -> List[Dict[str, Any]]:
    """查询人员技能持有；``only_valid`` 只返回匹配认可的有效持有。"""
    holder_party_id = _require_int(
        holder_party_id, 'person_skill_holder_invalid', '持有人 party ID')
    sql = 'SELECT * FROM person_skills WHERE holder_party_id = ?'
    params: List[Any] = [holder_party_id]
    if only_valid:
        as_of_text = _date_text(as_of, default_today=True)
        placeholders = ', '.join('?' for _ in VALID_HOLDING_STATUSES)
        sql += (' AND status IN (%s) AND (expiry_date IS NULL '
                "OR expiry_date = '' OR substr(expiry_date, 1, 10) >= ?)"
                % placeholders)
        params.extend(VALID_HOLDING_STATUSES)
        params.append(as_of_text)
    sql += ' ORDER BY skill_id, acquired_date DESC, id DESC'
    return _fetch(conn, sql, params, PERSON_SKILL_TABLE)


def _latest_skill_holding(conn, holder_party_id: int, skill_id: int,
                          as_of: str) -> Optional[Dict[str, Any]]:
    """取 as_of 时点已取得的最新一条持有记录。"""
    return _fetch_first(
        conn,
        'SELECT * FROM person_skills '
        'WHERE holder_party_id = ? AND skill_id = ? '
        'AND substr(acquired_date, 1, 10) <= ? '
        'ORDER BY substr(acquired_date, 1, 10) DESC, id DESC LIMIT 1',
        [holder_party_id, skill_id, as_of], PERSON_SKILL_TABLE)


# ── 技能要求 ─────────────────────────────────────────────────────────────
def _check_scope_type(scope_type: Any) -> str:
    text = str(scope_type or '').strip().lower()
    if text not in SCOPE_TYPES:
        raise SkillServiceError(
            'skill_requirement_scope_type_invalid',
            '作用域类型必须是 %s' % ' / '.join(SCOPE_TYPES))
    return text


def _scope_exists(conn, scope_type: str, scope_id: int) -> bool:
    """软引用目标存在性校验；无主数据 / 无该表时跳过（偏差登记）。"""
    table = SCOPE_TABLES.get(scope_type)
    if not table:
        return True
    if not _table_exists(conn, table):
        return True
    row = _fetch_first(
        conn, 'SELECT id FROM %s WHERE id = ? LIMIT 1' % table, [scope_id], table)
    return row is not None


def add_skill_requirement(conn, skill_id: int, scope_type: str, scope_id: int,
                          *, min_level: Optional[int] = None,
                          is_mandatory: bool = True,
                          is_require_valid: bool = True,
                          effective_start_date: Any = None,
                          effective_end_date: Any = None) -> Dict[str, Any]:
    """新增技能要求（同一作用域同生效日唯一）。"""
    skill_id = _require_int(skill_id, 'skill_id_invalid', '技能 ID')
    skill = _load_skill(conn, skill_id)
    if skill is None:
        raise SkillServiceError('skill_not_found', '技能不存在: %s' % skill_id)
    if str(skill.get('status')) == 'inactive':
        raise SkillServiceError(
            'skill_inactive', '技能已停用，不能新增要求: %s' % skill.get('code'))

    scope_type = _check_scope_type(scope_type)
    scope_id = _require_int(
        scope_id, 'skill_requirement_scope_id_invalid', '作用域对象 ID')
    if scope_id <= 0:
        raise SkillServiceError(
            'skill_requirement_scope_id_invalid', '作用域对象 ID 必须为正整数')
    if not _scope_exists(conn, scope_type, scope_id):
        raise SkillServiceError(
            'skill_requirement_scope_not_found',
            '作用域对象不存在: %s#%s' % (scope_type, scope_id))

    if min_level not in (None, ''):
        min_level = _require_int(
            min_level, 'skill_requirement_min_level_invalid', '最低等级')
        if min_level < MIN_SKILL_LEVEL or min_level > MAX_SKILL_LEVEL:
            raise SkillServiceError(
                'skill_requirement_min_level_invalid',
                '最低等级必须在 %d–%d' % (MIN_SKILL_LEVEL, MAX_SKILL_LEVEL))
    else:
        min_level = None

    start = _date_text(
        effective_start_date, default_today=True, label='生效起始日')
    end = _date_text(effective_end_date, label='生效结束日')
    if end and end < start:
        raise SkillServiceError(
            'skill_requirement_date_range_invalid', '生效结束日不能早于生效起始日')

    exists = _fetch_first(
        conn,
        'SELECT id FROM skill_requirements WHERE skill_id = ? AND scope_type = ? '
        'AND scope_id = ? AND effective_start_date = ?',
        [skill_id, scope_type, scope_id, start], REQUIREMENT_TABLE)
    if exists:
        raise SkillServiceError(
            'skill_requirement_duplicate',
            '同一作用域在该生效起始日已有要求（id=%s）' % exists['id'])

    now = _now()
    try:
        requirement_id = _insert_row(conn, REQUIREMENT_TABLE, {
            'skill_id': skill_id,
            'scope_type': scope_type,
            'scope_id': scope_id,
            'min_level': min_level,
            'is_mandatory': 1 if is_mandatory else 0,
            'is_require_valid': 1 if is_require_valid else 0,
            'effective_start_date': start,
            'effective_end_date': end,
            'created_at': now,
            'updated_at': now,
        })
    except sqlite3.IntegrityError:
        raise SkillServiceError(
            'skill_requirement_duplicate', '同一作用域在该生效起始日已有要求')
    return {'requirement_id': requirement_id, 'skill_id': skill_id}


def remove_skill_requirement(conn, requirement_id: int) -> Dict[str, Any]:
    """删除技能要求（不存在时报错）。"""
    requirement_id = _require_int(
        requirement_id, 'skill_requirement_id_invalid', '技能要求 ID')
    row = _fetch_first(
        conn, 'SELECT id FROM skill_requirements WHERE id = ?',
        [requirement_id], REQUIREMENT_TABLE)
    if row is None:
        raise SkillServiceError(
            'skill_requirement_not_found', '技能要求不存在: %s' % requirement_id)
    _execute(
        conn, 'DELETE FROM skill_requirements WHERE id = ?', [requirement_id],
        REQUIREMENT_TABLE)
    return {'requirement_id': requirement_id, 'deleted': True}


def list_skill_requirements(conn, *, skill_id: Optional[int] = None,
                            scope_type: Optional[str] = None,
                            scope_id: Optional[int] = None,
                            as_of: Any = None) -> List[Dict[str, Any]]:
    """查询技能要求；给 ``as_of`` 时只返回该时点生效的要求。"""
    sql = 'SELECT * FROM skill_requirements'
    clauses: List[str] = []
    params: List[Any] = []
    if skill_id is not None:
        clauses.append('skill_id = ?')
        params.append(_require_int(skill_id, 'skill_id_invalid', '技能 ID'))
    if scope_type is not None:
        clauses.append('scope_type = ?')
        params.append(_check_scope_type(scope_type))
    if scope_id is not None:
        clauses.append('scope_id = ?')
        params.append(_require_int(
            scope_id, 'skill_requirement_scope_id_invalid', '作用域对象 ID'))
    if as_of is not None:
        as_of_text = _date_text(as_of, default_today=True)
        clauses.append('substr(effective_start_date, 1, 10) <= ?')
        params.append(as_of_text)
        clauses.append(
            "(effective_end_date IS NULL OR effective_end_date = '' "
            'OR substr(effective_end_date, 1, 10) >= ?)')
        params.append(as_of_text)
    if clauses:
        sql += ' WHERE ' + ' AND '.join(clauses)
    sql += ' ORDER BY skill_id, scope_type, scope_id, effective_start_date'
    return _fetch(conn, sql, params, REQUIREMENT_TABLE)


# ── 匹配评估 ─────────────────────────────────────────────────────────────
def _reason(code: str, skill_id: int, mandatory: bool,
            message: str) -> Dict[str, Any]:
    return {
        'code': code,
        'skill_id': skill_id,
        'message': message,
        'blocking': mandatory,
        'mandatory': mandatory,
    }


def evaluate_skill_match(conn, holder_party_id: int, scope_type: str,
                         scope_id: int, as_of: Any = None) -> Dict[str, Any]:
    """评估人员在指定作用域、时点的技能满足度。

    只有 ``is_mandatory`` 要求参与 ``allowed`` 判定；可选要求以
    ``blocking=False`` 的 reasons 返回提示。返回::

        {holder_party_id, scope_type, scope_id, as_of, allowed,
         matched_skill_ids, missing_skill_ids, reasons}
    """
    holder_party_id = _require_int(
        holder_party_id, 'person_skill_holder_invalid', '持有人 party ID')
    scope_type = _check_scope_type(scope_type)
    scope_id = _require_int(
        scope_id, 'skill_requirement_scope_id_invalid', '作用域对象 ID')
    as_of_text = _date_text(as_of, default_today=True, label='评估日期')

    requirements = list_skill_requirements(
        conn, scope_type=scope_type, scope_id=scope_id, as_of=as_of_text)

    matched: List[int] = []
    missing: List[int] = []
    reasons: List[Dict[str, Any]] = []
    for requirement in requirements:
        skill_id = int(requirement['skill_id'])
        mandatory = bool(requirement.get('is_mandatory'))
        holding = _latest_skill_holding(
            conn, holder_party_id, skill_id, as_of_text)
        if holding is None:
            reasons.append(_reason(
                'skill_missing', skill_id, mandatory,
                '缺少技能（skill_id=%s）' % skill_id))
            missing.append(skill_id)
            continue

        status = str(holding.get('status') or '').lower()
        if status in INVALID_HOLDING_STATUSES:
            reasons.append(_reason(
                'skill_%s' % status, skill_id, mandatory,
                '技能持有状态为 %s（skill_id=%s）' % (status, skill_id)))
            missing.append(skill_id)
            continue

        is_require_valid = requirement.get('is_require_valid')
        if is_require_valid is None or int(is_require_valid) != 0:
            expiry = _date_text(holding.get('expiry_date'))
            if expiry and expiry < as_of_text:
                reasons.append(_reason(
                    'skill_expired', skill_id, mandatory,
                    '技能已过期（skill_id=%s，到期 %s）' % (skill_id, expiry)))
                missing.append(skill_id)
                continue

        min_level = requirement.get('min_level')
        if min_level is not None and int(holding.get('level') or 0) < int(min_level):
            reasons.append(_reason(
                'skill_level_insufficient', skill_id, mandatory,
                '技能等级不足（skill_id=%s，当前 %s，要求 %s）'
                % (skill_id, holding.get('level'), min_level)))
            missing.append(skill_id)
            continue

        matched.append(skill_id)

    return {
        'holder_party_id': holder_party_id,
        'scope_type': scope_type,
        'scope_id': scope_id,
        'as_of': as_of_text,
        'allowed': not any(item['blocking'] for item in reasons),
        'matched_skill_ids': matched,
        'missing_skill_ids': missing,
        'reasons': reasons,
    }