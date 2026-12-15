# -*- coding: utf-8 -*-
"""[B6-T5 2026-12-15] 知识文章服务：生命周期 / 检索前置可见性 / 反馈事件 / 读时聚合 / 知识关联。

依据: docs/specs/spec-hcm-hr-helpdesk-b6-2026-12-14.md §3.8 / §9 T5
      （验收 A-8 / A-9 / A-10 / A-17 / A-18）

单一出口:
  · 可见性唯一出口 = `visible_articles_query(role)`：SQL 前置 status='published'
    + 未过期 + 员工侧 sensitivity IN ('PUBLIC','INTERNAL')；搜索/详情/推荐共用。
  · 敏感级/分类/反馈原因/来源的合法值读取 `kb_article` / `kb_article_feedback`
    BO 声明（D-B6-26），代码不维护第二份分类白名单。
  · 生命周期 draft → in_review → published → archived 经动作调用本服务
    （提交评审/发布/归档）；发布写 published_at / version+1 / reviewed_by /
    last_reviewed_at / content_hash。
  · 有用率/原因分布只从 `kb_article_feedback` 读时聚合（D-B6-18），不写回文章列。
  · 工单引用文章写 `case_link(relation='knowledge_article', object_type='kb_article')`，
    复用 `CaseService.add_link`，重复引用幂等返回既有链接。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from meta.core.coercion import now_str
from meta.core.declaration_loader import load_declaration
from meta.core.sql_predicates import in_clause
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.case_service import CaseError, CaseService
from meta.services.document_number_service import (
    DocumentNumberError,
    DocumentNumberService,
)

# ─────────────────────────────────────────────────────────────────────────────
# 错误码
# ─────────────────────────────────────────────────────────────────────────────

KB_ARTICLE_NOT_FOUND = 'KB_ARTICLE_NOT_FOUND'
KB_ARTICLE_STATE_INVALID = 'KB_ARTICLE_STATE_INVALID'
KB_ARTICLE_FIELD_REQUIRED = 'KB_ARTICLE_FIELD_REQUIRED'
KB_ARTICLE_ENUM_INVALID = 'KB_ARTICLE_ENUM_INVALID'
KB_ARTICLE_NUMBER_FAILED = 'KB_ARTICLE_NUMBER_FAILED'
KB_FEEDBACK_INVALID = 'KB_FEEDBACK_INVALID'

#: 生命周期状态（与 kb_article.yaml status 内联枚举一致）
STATUS_DRAFT = 'draft'
STATUS_IN_REVIEW = 'in_review'
STATUS_PUBLISHED = 'published'
STATUS_ARCHIVED = 'archived'

#: 可编辑正文的状态（spec §2.8：正文编辑仅限 draft/in_review）
EDITABLE_STATUSES = (STATUS_DRAFT, STATUS_IN_REVIEW)

#: 角色：员工自助 / HR 代理（未知角色按员工最小权限处理）
ROLE_EMPLOYEE = 'employee'
ROLE_HR = 'hr'

#: 员工侧可见敏感级（A-9 / A-17；条件只在 visible_articles_query 一处出现）
EMPLOYEE_SENSITIVITIES = ('PUBLIC', 'INTERNAL')

#: 反馈来源默认值（kb_article_feedback.yaml source 默认 ARTICLE）
DEFAULT_FEEDBACK_SOURCE = 'ARTICLE'

#: 关联关系（与 case_link.relation 内联枚举一致）
RELATION_KNOWLEDGE_ARTICLE = 'knowledge_article'
OBJECT_TYPE_KB_ARTICLE = 'kb_article'

#: 搜索上限（spec §3.8：上限 50 条）
MAX_SEARCH_LIMIT = 50

#: 建单页推荐条数（spec §3.8：取已发布 3 篇）
RECOMMEND_LIMIT = 3

#: 可经 update_article 编辑的字段（状态/版本/时间戳只能走动作）
EDITABLE_FIELDS = (
    'title', 'summary', 'body', 'category_code', 'sensitivity',
    'owner_user_id', 'expires_at', 'ai_generated',
)

_DECLARED_ENUM_CACHE: Dict[Tuple[str, str], Tuple[str, ...]] = {}


class KbArticleServiceError(Exception):
    """知识文章服务错误（携带 KB_* 业务错误码）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__('{0}: {1}'.format(code, message))


# ─────────────────────────────────────────────────────────────────────────────
# 声明读取：枚举合法值只读 BO YAML（不维护第二份白名单）
# ─────────────────────────────────────────────────────────────────────────────

def _declared_enum_values(object_type: str, field_id: str) -> Tuple[str, ...]:
    """读取 BO 声明中字段的内联枚举合法值（模块级缓存）。"""
    key = (object_type, field_id)
    if key in _DECLARED_ENUM_CACHE:
        return _DECLARED_ENUM_CACHE[key]
    declaration = load_declaration(object_type) or {}
    values: List[str] = []
    for item in declaration.get('fields') or ():
        if not isinstance(item, dict) or item.get('id') != field_id:
            continue
        for entry in item.get('enum_values') or ():
            value = entry.get('value') if isinstance(entry, dict) else entry
            if value not in (None, ''):
                values.append(str(value))
        break
    result = tuple(values)
    _DECLARED_ENUM_CACHE[key] = result
    return result


def _declared_enum_entries(object_type: str, field_id: str) -> List[Dict[str, str]]:
    """读取 BO 声明中字段的内联枚举 value/label（管理面板展示用）。"""
    declaration = load_declaration(object_type) or {}
    entries: List[Dict[str, str]] = []
    for item in declaration.get('fields') or ():
        if not isinstance(item, dict) or item.get('id') != field_id:
            continue
        for entry in item.get('enum_values') or ():
            if isinstance(entry, dict):
                value = entry.get('value')
                if value not in (None, ''):
                    entries.append({'value': str(value),
                                    'label': str(entry.get('label') or value)})
            elif entry not in (None, ''):
                entries.append({'value': str(entry), 'label': str(entry)})
        break
    return entries


def _assert_in_declared_enum(object_type: str, field_id: str, value: Any,
                             code: str, label: str) -> str:
    text = str(value if value is not None else '').strip()
    allowed = _declared_enum_values(object_type, field_id)
    if allowed and text not in allowed:
        raise KbArticleServiceError(
            code, '{0} 非法: {1!r}（合法值: {2}）'.format(
                label, text, ', '.join(allowed)))
    return text


# ─────────────────────────────────────────────────────────────────────────────
# 可见性唯一出口（spec §3.8 / A-9 / A-17 / A-18）
# ─────────────────────────────────────────────────────────────────────────────

def _now_text(value: Any = None) -> str:
    if value is None:
        return now_str()
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    return str(value)


def visible_articles_query(role: str = ROLE_EMPLOYEE, now: Any = None,
                           tenant_id: Optional[int] = None
                           ) -> Tuple[str, List[Any]]:
    """返回已发布文章可见性的 (WHERE 片段, 参数)；检索/详情/推荐共用。

    条件全部在 SQL 前置（不做前端遮蔽）：
      · tenant_id 隔离；
      · status='published'；
      · 未过期（expires_at IS NULL OR expires_at > now）；
      · 员工角色再加 sensitivity IN ('PUBLIC', 'INTERNAL')
        （HR_ONLY / CONFIDENTIAL 永不对员工返回）。
    HR 角色（`role='hr'`）可见全部已发布敏感级；其他未知角色按员工最小权限。
    """
    tenant = int(tenant_id if tenant_id is not None else (current_tenant_id() or 1))
    clauses = [
        'tenant_id = ?',
        "status = 'published'",
        '(expires_at IS NULL OR expires_at > ?)',
    ]
    params: List[Any] = [tenant, _now_text(now)]
    if role != ROLE_HR:
        placeholders = ', '.join(['?'] * len(EMPLOYEE_SENSITIVITIES))
        clauses.append('sensitivity IN ({0})'.format(placeholders))
        params.extend(EMPLOYEE_SENSITIVITIES)
    return ' AND '.join(clauses), params


class KbArticleService:
    """知识文章服务（动作签名与 kb_article.yaml arg_map 对齐）。"""

    def __init__(self, data_source: Optional[Any] = None):
        self.data_source = data_source
        self._ds = data_source

    # ──────────────────────────────────────────────────────────────
    # 内部：租户 / 事务 / 读取
    # ──────────────────────────────────────────────────────────────

    @property
    def _tenant_id(self) -> int:
        return int(current_tenant_id() or 1)

    def _transaction(self, commit: bool) -> bool:
        started = not self._ds.in_transaction
        if started:
            self._ds.begin_transaction()
        return started

    def _load_article(self, article_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM kb_articles WHERE id = ? AND tenant_id = ?',
            [article_id, self._tenant_id])
        if not rows:
            raise KbArticleServiceError(
                KB_ARTICLE_NOT_FOUND, '知识文章不存在: {0!r}'.format(article_id))
        return rows[0]

    def _require_status(self, article: Dict[str, Any], allowed: Tuple[str, ...],
                        action: str) -> None:
        status = str(article.get('status') or '')
        if status not in allowed:
            raise KbArticleServiceError(
                KB_ARTICLE_STATE_INVALID,
                '文章状态 {0!r} 不允许 {1}'.format(status, action))

    # ──────────────────────────────────────────────────────────────
    # 1. 生命周期：创建 / 编辑 / 提交评审 / 发布 / 退回 / 归档
    # ──────────────────────────────────────────────────────────────

    def create_article(self, payload: Dict[str, Any], actor: str = '',
                       commit: bool = True) -> Dict[str, Any]:
        """创建草稿（status=draft, version=1）；article_no 由编号序列 KB 生成。"""
        payload = dict(payload or {})
        title = str(payload.get('title') or '').strip()
        if not title:
            raise KbArticleServiceError(
                KB_ARTICLE_FIELD_REQUIRED, '文章标题不能为空')
        sensitivity = _assert_in_declared_enum(
            'kb_article', 'sensitivity',
            payload.get('sensitivity') or 'INTERNAL',
            KB_ARTICLE_ENUM_INVALID, '敏感级')
        category_code = str(payload.get('category_code') or '').strip()
        if category_code:
            _assert_in_declared_enum(
                'kb_article', 'category_code', category_code,
                KB_ARTICLE_ENUM_INVALID, '文章分类')

        now = now_str()
        article_no = str(payload.get('article_no') or '').strip()
        # 取号必须在事务外（NumberSequenceEngine 硬约束）
        if not article_no:
            try:
                article_no = DocumentNumberService(self._ds).allocate_for(
                    'kb_article',
                    {'article_no': '', 'created_at': now},
                    required=True) or ''
            except DocumentNumberError as exc:
                raise KbArticleServiceError(
                    KB_ARTICLE_NUMBER_FAILED, '文章编号生成失败: {0}'.format(exc))
        if not article_no:
            raise KbArticleServiceError(
                KB_ARTICLE_NUMBER_FAILED, '文章编号为空（序列 KB 未配置）')

        body = payload.get('body')
        data = {
            'tenant_id': self._tenant_id,
            'article_no': article_no,
            'title': title,
            'summary': str(payload.get('summary') or '').strip(),
            'body': body if body is not None else '',
            'category_code': category_code or None,
            'sensitivity': sensitivity,
            'status': STATUS_DRAFT,
            'version': 1,
            'content_hash': None,
            'owner_user_id': payload.get('owner_user_id') or actor or None,
            'published_at': None,
            'expires_at': payload.get('expires_at') or None,
            'last_reviewed_at': None,
            'reviewed_by': None,
            'ai_generated': 1 if _to_bool(payload.get('ai_generated')) else 0,
            'view_count': 0,
            'created_at': now,
            'created_by': actor or None,
            'updated_at': now,
            'updated_by': actor or None,
        }
        started = self._transaction(commit)
        try:
            article_id = self._ds.insert('kb_articles', data)
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return self._load_article(article_id)

    def update_article(self, article_id: Any, payload: Dict[str, Any],
                       actor: str = '', commit: bool = True) -> Dict[str, Any]:
        """编辑草稿/评审中的文章字段（状态/版本/时间戳只能走动作）。"""
        article = self._load_article(article_id)
        self._require_status(article, EDITABLE_STATUSES, '编辑')
        payload = dict(payload or {})
        updates: Dict[str, Any] = {}
        for field in EDITABLE_FIELDS:
            if field not in payload:
                continue
            value = payload.get(field)
            if field == 'title':
                value = str(value or '').strip()
                if not value:
                    raise KbArticleServiceError(
                        KB_ARTICLE_FIELD_REQUIRED, '文章标题不能为空')
            elif field == 'summary':
                value = str(value or '').strip()
            elif field == 'category_code':
                value = str(value or '').strip()
                if value:
                    _assert_in_declared_enum(
                        'kb_article', 'category_code', value,
                        KB_ARTICLE_ENUM_INVALID, '文章分类')
            elif field == 'sensitivity':
                value = _assert_in_declared_enum(
                    'kb_article', 'sensitivity', value or article.get('sensitivity'),
                    KB_ARTICLE_ENUM_INVALID, '敏感级')
            elif field == 'ai_generated':
                value = 1 if _to_bool(value) else 0
            elif field == 'expires_at':
                value = value or None
            elif field == 'owner_user_id':
                value = value or None
            updates[field] = value
        if not updates:
            return article
        updates['updated_at'] = now_str()
        updates['updated_by'] = actor or None
        # 显式带 version：避免 ds.update 对 version 列自动 +1（发布才 +1）
        updates['version'] = article.get('version') or 1
        self._ds.update('kb_articles', article.get('id'), updates)
        return self._load_article(article.get('id'))

    def submit_review(self, article_id: Any, actor: str = '',
                      commit: bool = True) -> Dict[str, Any]:
        """提交评审：draft → in_review（幂等：已 in_review 直接返回）。"""
        article = self._load_article(article_id)
        if str(article.get('status')) == STATUS_IN_REVIEW:
            return article
        self._require_status(article, (STATUS_DRAFT,), '提交评审')
        now = now_str()
        self._ds.update('kb_articles', article.get('id'), {
            'status': STATUS_IN_REVIEW,
            'version': article.get('version') or 1,
            'updated_at': now,
            'updated_by': actor or None,
        })
        return self._load_article(article.get('id'))

    def return_to_draft(self, article_id: Any, actor: str = '',
                        commit: bool = True) -> Dict[str, Any]:
        """退回草稿：in_review → draft（spec §3.8 生命周期允许退回）。"""
        article = self._load_article(article_id)
        self._require_status(article, (STATUS_IN_REVIEW,), '退回草稿')
        now = now_str()
        self._ds.update('kb_articles', article.get('id'), {
            'status': STATUS_DRAFT,
            'version': article.get('version') or 1,
            'updated_at': now,
            'updated_by': actor or None,
        })
        return self._load_article(article.get('id'))

    def publish(self, article_id: Any, actor: str = '',
                commit: bool = True) -> Dict[str, Any]:
        """发布：in_review → published；写 published_at / version+1 /
        reviewed_by / last_reviewed_at / content_hash。

        发布前校验（A-17）：summary 非空、category_code 合法非空、
        sensitivity 为声明内合法值。
        """
        article = self._load_article(article_id)
        self._require_status(article, (STATUS_IN_REVIEW,), '发布')
        summary = str(article.get('summary') or '').strip()
        if not summary:
            raise KbArticleServiceError(
                KB_ARTICLE_FIELD_REQUIRED, '发布前必须填写摘要（summary）')
        category_code = str(article.get('category_code') or '').strip()
        if not category_code:
            raise KbArticleServiceError(
                KB_ARTICLE_FIELD_REQUIRED, '发布前必须选择文章分类')
        _assert_in_declared_enum(
            'kb_article', 'category_code', category_code,
            KB_ARTICLE_ENUM_INVALID, '文章分类')
        _assert_in_declared_enum(
            'kb_article', 'sensitivity', article.get('sensitivity') or '',
            KB_ARTICLE_ENUM_INVALID, '敏感级')

        now = now_str()
        body = article.get('body') or ''
        self._ds.update('kb_articles', article.get('id'), {
            'status': STATUS_PUBLISHED,
            'version': int(article.get('version') or 1) + 1,
            'published_at': now,
            'last_reviewed_at': now,
            'reviewed_by': actor or None,
            'content_hash': hashlib.sha256(str(body).encode('utf-8')).hexdigest(),
            'updated_at': now,
            'updated_by': actor or None,
        })
        return self._load_article(article.get('id'))

    def archive(self, article_id: Any, actor: str = '',
                commit: bool = True) -> Dict[str, Any]:
        """归档：published → archived（幂等：已 archived 直接返回）。"""
        article = self._load_article(article_id)
        if str(article.get('status')) == STATUS_ARCHIVED:
            return article
        self._require_status(article, (STATUS_PUBLISHED,), '归档')
        now = now_str()
        self._ds.update('kb_articles', article.get('id'), {
            'status': STATUS_ARCHIVED,
            'version': article.get('version') or 1,
            'updated_at': now,
            'updated_by': actor or None,
        })
        return self._load_article(article.get('id'))

    # ──────────────────────────────────────────────────────────────
    # 2. 检索 / 详情 / 推荐（全部经 visible_articles_query）
    # ──────────────────────────────────────────────────────────────

    def search_articles(self, q: str = '', category: str = '',
                        limit: int = MAX_SEARCH_LIMIT,
                        role: str = ROLE_EMPLOYEE, now: Any = None
                        ) -> List[Dict[str, Any]]:
        """搜索已发布可见文章（标题/摘要/正文/分类关键词，上限 50 条）。"""
        try:
            limit_value = int(limit)
        except (TypeError, ValueError):
            limit_value = MAX_SEARCH_LIMIT
        limit_value = max(1, min(limit_value, MAX_SEARCH_LIMIT))
        where, params = visible_articles_query(
            role, now=now, tenant_id=self._tenant_id)
        if category:
            where += ' AND category_code = ?'
            params.append(str(category).strip())
        keyword = str(q or '').strip()
        if keyword:
            pattern = '%{0}%'.format(keyword)
            where += (' AND (title LIKE ? OR summary LIKE ? '
                      'OR body LIKE ? OR category_code LIKE ?)')
            params.extend([pattern, pattern, pattern, pattern])
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM kb_articles WHERE {0} '
            'ORDER BY view_count DESC, updated_at DESC, id DESC LIMIT ?'.format(where),
            params + [limit_value])
        return self._attach_feedback_stats(rows)

    def get_article(self, article_id: Any, role: str = ROLE_EMPLOYEE,
                    now: Any = None, increment_view: bool = True
                    ) -> Dict[str, Any]:
        """文章详情（可见性经同一函数；浏览数缓存 +1；HR 附被引用工单）。"""
        where, params = visible_articles_query(
            role, now=now, tenant_id=self._tenant_id)
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM kb_articles WHERE id = ? AND {0}'.format(where),
            [article_id] + params)
        if not rows:
            # 不可见与不存在同样返回 NOT_FOUND（不泄露 HR_ONLY/CONFIDENTIAL 存在性）
            raise KbArticleServiceError(
                KB_ARTICLE_NOT_FOUND, '知识文章不存在: {0!r}'.format(article_id))
        article = dict(rows[0])
        if increment_view:
            # view_count 是缓存口径（可重建），随详情读取 +1；显式 version 防自动 +1
            self._ds.update('kb_articles', article.get('id'), {
                'view_count': int(article.get('view_count') or 0) + 1,
                'version': article.get('version') or 1,
            })
            article['view_count'] = int(article.get('view_count') or 0) + 1
        enriched = self._attach_feedback_stats([article])[0]
        if role == ROLE_HR:
            enriched['cited_by'] = self.cited_by_cases(article.get('id'))
        return enriched

    def recommend_for_case_type(self, case_type_code: str,
                                limit: int = RECOMMEND_LIMIT,
                                role: str = ROLE_EMPLOYEE,
                                now: Any = None) -> List[Dict[str, Any]]:
        """建单页推荐：按 case_type.config.kb_category 取已发布文章 3 篇。

        映射只读 `case_type.config`（D-B6-23），不在服务端硬编码。
        """
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM case_types WHERE code = ? AND tenant_id = ?',
            [str(case_type_code or '').strip(), self._tenant_id])
        if not rows:
            return []
        config = rows[0].get('config')
        if isinstance(config, str):
            try:
                config = json.loads(config)
            except (TypeError, ValueError):
                config = {}
        kb_category = str((config or {}).get('kb_category') or '').strip()
        if not kb_category:
            return []
        try:
            limit_value = int(limit)
        except (TypeError, ValueError):
            limit_value = RECOMMEND_LIMIT
        limit_value = max(1, min(limit_value, MAX_SEARCH_LIMIT))
        where, params = visible_articles_query(
            role, now=now, tenant_id=self._tenant_id)
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM kb_articles WHERE {0} AND category_code = ? '
            'ORDER BY view_count DESC, updated_at DESC, id DESC LIMIT ?'.format(where),
            params + [kb_category, limit_value])
        return self._attach_feedback_stats(rows)

    # ──────────────────────────────────────────────────────────────
    # 3. 反馈事件 + 读时聚合
    # ──────────────────────────────────────────────────────────────

    def list_feedback(self, article_id: Any) -> Dict[str, Any]:
        """管理侧反馈面板：读时聚合 + 明细（原因/来源 label 来自 YAML）。"""
        self._load_article(article_id)
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM kb_article_feedback WHERE tenant_id = ? '
            'AND article_id = ? ORDER BY created_at DESC, id DESC',
            [self._tenant_id, article_id])
        reason_labels = {
            entry['value']: entry['label']
            for entry in _declared_enum_entries(
                'kb_article_feedback', 'reason_code')
        }
        source_labels = {
            entry['value']: entry['label']
            for entry in _declared_enum_entries(
                'kb_article_feedback', 'source')
        }
        items: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            code = str(item.get('reason_code') or '')
            item['reason_label'] = reason_labels.get(code, code)
            source = str(item.get('source') or '')
            item['source_label'] = source_labels.get(source, source)
            items.append(item)
        return {
            'stats': self.feedback_stats(article_id),
            'items': items,
            'reason_options': [
                {'value': key, 'label': value}
                for key, value in reason_labels.items()
            ],
        }

    def submit_feedback(self, article_id: Any, helpful: Any,
                        reason_code: Optional[str] = None,
                        query_text: str = '', source: str = DEFAULT_FEEDBACK_SOURCE,
                        user_id: str = '', commit: bool = True,
                        now: Any = None) -> Dict[str, Any]:
        """写反馈事件（同日同人同文只计一次；不写回文章汇总列）。"""
        helpful_value = _to_helpful(helpful)
        source_value = _assert_in_declared_enum(
            'kb_article_feedback', 'source', source or DEFAULT_FEEDBACK_SOURCE,
            KB_FEEDBACK_INVALID, '反馈来源')
        reason_value = str(reason_code or '').strip() or None
        if reason_value:
            _assert_in_declared_enum(
                'kb_article_feedback', 'reason_code', reason_value,
                KB_FEEDBACK_INVALID, '反馈原因')
        now_text = _now_text(now)
        # 只有可见文章才能反馈（不可见文章按不存在处理）
        where, params = visible_articles_query(
            ROLE_EMPLOYEE, now=now_text, tenant_id=self._tenant_id)
        exists = tenant_scoped_query(self._ds, 
            'SELECT id FROM kb_articles WHERE id = ? AND {0}'.format(where),
            [article_id] + params)
        if not exists:
            raise KbArticleServiceError(
                KB_ARTICLE_NOT_FOUND, '知识文章不存在: {0!r}'.format(article_id))

        user = str(user_id or '').strip()
        if user:
            day_start, day_end = _day_bounds(now_text)
            duplicated = tenant_scoped_query(self._ds, 
                'SELECT * FROM kb_article_feedback '
                'WHERE tenant_id = ? AND article_id = ? AND user_id = ? '
                'AND created_at >= ? AND created_at < ? ORDER BY id LIMIT 1',
                [self._tenant_id, article_id, user, day_start, day_end])
            if duplicated:
                result = dict(duplicated[0])
                result['deduplicated'] = True
                return result

        data = {
            'tenant_id': self._tenant_id,
            'article_id': article_id,
            'helpful': helpful_value,
            'reason_code': reason_value,
            'query_text': str(query_text or '').strip()[:300] or None,
            'source': source_value,
            'user_id': user or None,
            'created_at': now_text,
        }
        started = self._transaction(commit)
        try:
            feedback_id = self._ds.insert('kb_article_feedback', data)
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM kb_article_feedback WHERE id = ? AND tenant_id = ?',
            [feedback_id, self._tenant_id])
        result = dict(rows[0]) if rows else dict(data, id=feedback_id)
        result['deduplicated'] = False
        return result

    def feedback_stats(self, article_id: Any) -> Dict[str, Any]:
        """读时聚合：有用率 + 原因分布（不从文章列读汇总，D-B6-18）。"""
        rows = tenant_scoped_query(self._ds, 
            'SELECT helpful, reason_code FROM kb_article_feedback '
            'WHERE tenant_id = ? AND article_id = ?',
            [self._tenant_id, article_id])
        total = len(rows)
        helpful_count = sum(1 for row in rows if int(row.get('helpful') or 0) == 1)
        reasons: Dict[str, int] = {}
        for row in rows:
            code = row.get('reason_code')
            if code:
                reasons[str(code)] = reasons.get(str(code), 0) + 1
        return {
            'article_id': article_id,
            'total': total,
            'helpful_count': helpful_count,
            'not_helpful_count': total - helpful_count,
            'helpful_rate': round(helpful_count / total, 4) if total else None,
            'reasons': reasons,
        }

    def _attach_feedback_stats(self, rows: List[Dict[str, Any]]
                               ) -> List[Dict[str, Any]]:
        """为文章列表批量附加读时聚合字段（helpful_rate / feedback_count）。"""
        result = [dict(row) for row in rows]
        ids = [row.get('id') for row in result if row.get('id') is not None]
        if not ids:
            return result
        stats_rows = tenant_scoped_query(self._ds, 
            'SELECT article_id, COUNT(*) AS total, '
            'SUM(CASE WHEN helpful = 1 THEN 1 ELSE 0 END) AS helpful_count '
            'FROM kb_article_feedback WHERE tenant_id = ? AND {0} '
            'GROUP BY article_id'.format(
                in_clause('article_id', ids)),
            [self._tenant_id] + ids)
        stats = {row.get('article_id'): row for row in stats_rows}
        for row in result:
            stat = stats.get(row.get('id')) or {}
            total = int(stat.get('total') or 0)
            helpful_count = int(stat.get('helpful_count') or 0)
            row['feedback_count'] = total
            row['helpful_rate'] = round(helpful_count / total, 4) if total else None
        return result

    # ──────────────────────────────────────────────────────────────
    # 4. 工单 ↔ 知识文章关联（A-10）
    # ──────────────────────────────────────────────────────────────

    def link_case_article(self, case_id: Any, article_id: Any, actor: str = '',
                          remark: str = '', commit: bool = True) -> Dict[str, Any]:
        """工单引用文章：写 case_link(knowledge_article)；重复引用幂等不重复插入。"""
        article = self._load_article(article_id)
        existing = tenant_scoped_query(self._ds, 
            'SELECT * FROM case_links WHERE tenant_id = ? AND case_id = ? '
            'AND relation = ? AND object_type = ? AND object_id = ? LIMIT 1',
            [self._tenant_id, case_id, RELATION_KNOWLEDGE_ARTICLE,
             OBJECT_TYPE_KB_ARTICLE, str(article.get('id'))])
        if existing:
            return existing[0]
        payload = {
            'relation': RELATION_KNOWLEDGE_ARTICLE,
            'object_type': OBJECT_TYPE_KB_ARTICLE,
            'object_id': str(article.get('id')),
            'direction': 'out',
            'remark': remark or None,
        }
        try:
            return CaseService(self._ds).add_link(
                case_id, payload, actor=actor, commit=commit)
        except CaseError:
            # 并发/重复：回查既有链接，幂等返回
            rows = tenant_scoped_query(self._ds, 
                'SELECT * FROM case_links WHERE tenant_id = ? AND case_id = ? '
                'AND relation = ? AND object_type = ? AND object_id = ? LIMIT 1',
                [self._tenant_id, case_id, RELATION_KNOWLEDGE_ARTICLE,
                 OBJECT_TYPE_KB_ARTICLE, str(article.get('id'))])
            if rows:
                return rows[0]
            raise

    def cited_by_cases(self, article_id: Any) -> List[Dict[str, Any]]:
        """文章被哪些工单引用（仅 HR 详情展示）。"""
        rows = tenant_scoped_query(self._ds, 
            'SELECT cl.case_id AS case_id, c.case_no AS case_no, '
            'c.title AS title, c.status AS status '
            'FROM case_links cl '
            'LEFT JOIN cases c ON c.id = cl.case_id AND c.tenant_id = cl.tenant_id '
            'WHERE cl.tenant_id = ? AND cl.relation = ? AND cl.object_type = ? '
            'AND cl.object_id = ? ORDER BY cl.id',
            [self._tenant_id, RELATION_KNOWLEDGE_ARTICLE,
             OBJECT_TYPE_KB_ARTICLE, str(article_id)])
        return [dict(row) for row in rows]


# ─────────────────────────────────────────────────────────────────────────────
# [B6-T8] 管理侧动作可用性（状态约束 + 动态原因选项）
# ─────────────────────────────────────────────────────────────────────────────

def register_kb_article_availability() -> None:
    """注册 kb_article 动作可用性 provider（幂等）。"""
    from meta.services.ui_action_availability import register_availability
    register_availability('kb_article', kb_article_availability)


def kb_article_availability(record: Dict[str, Any], action_id: str,
                            base: Dict[str, Any], data_source
                            ) -> Optional[Dict[str, Any]]:
    status = str(record.get('status') or '')
    if action_id == 'kb_article.submit_review':
        if status != STATUS_DRAFT:
            return {'enabled': status == STATUS_IN_REVIEW,
                    'reason': ('' if status == STATUS_IN_REVIEW
                               else '仅草稿可提交评审')}
        return {'enabled': True, 'reason': ''}
    if action_id == 'kb_article.publish':
        if status != STATUS_IN_REVIEW:
            return {'enabled': False, 'reason': '仅评审中文章可发布'}
        return {'enabled': True, 'reason': ''}
    if action_id == 'kb_article.archive':
        if status != STATUS_PUBLISHED:
            return {'enabled': status == STATUS_ARCHIVED,
                    'reason': ('' if status == STATUS_ARCHIVED
                               else '仅已发布文章可归档')}
        return {'enabled': True, 'reason': ''}
    return None


# ─────────────────────────────────────────────────────────────────────────────
# 小工具
# ─────────────────────────────────────────────────────────────────────────────

def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return int(value) == 1
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _to_helpful(value: Any) -> int:
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, float)) and int(value) in (0, 1):
        return int(value)
    text = str(value if value is not None else '').strip().lower()
    if text in ('1', 'true', 'yes'):
        return 1
    if text in ('0', 'false', 'no'):
        return 0
    raise KbArticleServiceError(
        KB_FEEDBACK_INVALID, 'helpful 必须为 true/false 或 1/0，实际 {0!r}'.format(value))


def _day_bounds(now_text: str) -> Tuple[str, str]:
    """返回 now 所在自然日的 [起, 止) 时间串（同日去重用）。"""
    day = now_text[:10]
    try:
        start = datetime.strptime(day, '%Y-%m-%d')
    except ValueError:
        start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    day_start = start.strftime('%Y-%m-%d %H:%M:%S')
    day_end = (start + timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
    return day_start, day_end
