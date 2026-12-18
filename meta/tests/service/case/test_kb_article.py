# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 需要直改 expires_at / status 构造过期与可见性边界
"""[B6-T5] 知识文章服务验收（A-8 / A-9 / A-10 / A-17）。

依据: docs/specs/spec-hcm-hr-helpdesk-b6-2026-12-14.md §3.8 / §9 T5

覆盖:
  1) 生命周期：draft → in_review → published → archived；发布 version+1 /
     published_at / reviewed_by / last_reviewed_at / content_hash；发布校验
  2) 可见性：SQL 前置过滤（draft / HR_ONLY / CONFIDENTIAL / 过期 不可见）
  3) 搜索与详情：关键词/分类过滤、上限 50、浏览数 +1、HR 可见被引用工单
  4) 反馈：事件写入、同日同人同文去重、读时聚合有用率/原因分布
  5) 推荐：按 case_type.config.kb_category 取已发布 3 篇
  6) 关联：工单引用文章写 case_link(knowledge_article) 且不重复插入
"""
from __future__ import annotations

import hashlib
import json

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


from meta.services.kb_article_service import (
    KB_ARTICLE_FIELD_REQUIRED,
    KB_ARTICLE_NOT_FOUND,
    KB_ARTICLE_STATE_INVALID,
    KB_FEEDBACK_INVALID,
    KbArticleService,
    KbArticleServiceError,
    ROLE_EMPLOYEE,
    ROLE_HR,
    visible_articles_query,
)
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.schema_subset import create_tables

TABLES = [
    'kb_articles', 'kb_article_feedback', 'case_links', 'cases',
    'case_types', 'number_sequences',
]


@pytest.fixture()
def env(tmp_path):
    from meta.tests import test_db_support as _tds
    ds = _tds.new_compat_conn()
    ds.execute('PRAGMA foreign_keys = OFF')
    create_tables(ds, TABLES, with_indexes=True)
    insert(
        ds, 'number_sequences', tenant_id=1, code='KB', name='知识文章编号',
        pattern='KB-{DATE:yyyymm}-{SEQ:4}', date_field='created_at',
        start_value=1, on_exhaust='error', status='active')
    insert(
        ds, 'case_types', tenant_id=1, code='HR_POLICY_INQUIRY',
        name='人事政策问询', domain='hr',
        source_object_types='["employee","manual"]', stages='["triage"]',
        allowed_action_codes='[]',
        config=json.dumps({'kb_category': 'POLICY'}))
    insert(
        ds, 'case_types', tenant_id=1, code='NO_KB_CATEGORY',
        name='无分类映射', domain='generic',
        source_object_types='["manual"]', stages='["triage"]',
        allowed_action_codes='[]', config='{}')
    ds.commit()
    return {'ds': ds, 'service': KbArticleService(ds)}


def _draft(env, title='年假规则', **extra):
    payload = {
        'title': title,
        'summary': '年假按司龄计算，适用于全体正式员工',
        'body': '# 年假\n每年 5 天起',
        'category_code': 'POLICY',
        'sensitivity': 'PUBLIC',
    }
    payload.update(extra)
    return env['service'].create_article(payload, actor='hr1')


def _published(env, **extra):
    article = _draft(env, **extra)
    env['service'].submit_review(article['id'], actor='hr1')
    return env['service'].publish(article['id'], actor='hr1')


def _row(env, article_id):
    return env['ds'].query(
        'SELECT * FROM kb_articles WHERE id = ?', [article_id])[0]


# ── 1. 生命周期 ─────────────────────────────────────────────────────────────

def test_lifecycle_draft_to_published_to_archived(env):
    service = env['service']
    article = _draft(env)
    assert article['status'] == 'draft'
    assert article['version'] == 1
    assert article['published_at'] is None
    assert article['article_no'].startswith('KB-')

    # 草稿可编辑
    updated = service.update_article(
        article['id'], {'body': '新版正文', 'summary': '新摘要'}, actor='hr1')
    assert updated['body'] == '新版正文'

    # 提交评审（幂等）
    in_review = service.submit_review(article['id'], actor='hr1')
    assert in_review['status'] == 'in_review'
    assert service.submit_review(article['id'], actor='hr1')['status'] == 'in_review'

    # 退回草稿 → 再提交
    assert service.return_to_draft(article['id'], actor='hr1')['status'] == 'draft'
    service.submit_review(article['id'], actor='hr1')

    published = service.publish(article['id'], actor='hr2')
    assert published['status'] == 'published'
    assert published['version'] == 2
    assert published['published_at']
    assert published['last_reviewed_at']
    assert published['reviewed_by'] == 'hr2'
    assert published['content_hash'] == hashlib.sha256(
        '新版正文'.encode('utf-8')).hexdigest()

    # 发布后正文不可再编辑
    with pytest.raises(KbArticleServiceError) as exc:
        service.update_article(article['id'], {'title': '改名'}, actor='hr1')
    assert exc.value.code == KB_ARTICLE_STATE_INVALID

    archived = service.archive(article['id'], actor='hr1')
    assert archived['status'] == 'archived'
    # 归档幂等
    assert service.archive(article['id'], actor='hr1')['status'] == 'archived'


def test_publish_requires_summary_category_and_valid_sensitivity(env):
    service = env['service']
    article = _draft(env, summary='')
    service.submit_review(article['id'], actor='hr1')
    with pytest.raises(KbArticleServiceError) as exc:
        service.publish(article['id'], actor='hr1')
    assert exc.value.code == KB_ARTICLE_FIELD_REQUIRED

    no_category = _draft(env, title='无分类', category_code='')
    service.submit_review(no_category['id'], actor='hr1')
    with pytest.raises(KbArticleServiceError) as exc:
        service.publish(no_category['id'], actor='hr1')
    assert exc.value.code == KB_ARTICLE_FIELD_REQUIRED

    with pytest.raises(KbArticleServiceError) as exc:
        _draft(env, title='非法敏感级', sensitivity='SECRET')
    assert exc.value.code == 'KB_ARTICLE_ENUM_INVALID'


# ── 2. 可见性（SQL 前置）────────────────────────────────────────────────────

def test_visibility_filters_draft_sensitive_and_expired(env):
    service = env['service']
    public = _published(env, title='公开政策')
    hr_only = _published(env, title='HR 专用', sensitivity='HR_ONLY')
    confidential = _published(env, title='机密', sensitivity='CONFIDENTIAL')
    expired = _published(env, title='过期文章')
    draft = _draft(env, title='草稿文章')
    env['ds'].execute(
        'UPDATE kb_articles SET expires_at = ? WHERE id = ? AND tenant_id = ?',
        ['2020-01-01 00:00:00', expired['id'], 1])
    env['ds'].commit()

    employee_ids = {row['id'] for row in service.search_articles(
        role=ROLE_EMPLOYEE, now='2026-12-15 10:00:00')}
    assert public['id'] in employee_ids
    assert hr_only['id'] not in employee_ids
    assert confidential['id'] not in employee_ids
    assert expired['id'] not in employee_ids
    assert draft['id'] not in employee_ids

    # 员工不可见文章详情按不存在处理
    with pytest.raises(KbArticleServiceError) as exc:
        service.get_article(hr_only['id'], role=ROLE_EMPLOYEE,
                            now='2026-12-15 10:00:00')
    assert exc.value.code == KB_ARTICLE_NOT_FOUND

    # HR 角色可见全部已发布敏感级（仍排除草稿/过期）
    hr_ids = {row['id'] for row in service.search_articles(
        role=ROLE_HR, now='2026-12-15 10:00:00')}
    assert hr_only['id'] in hr_ids
    assert confidential['id'] in hr_ids
    assert draft['id'] not in hr_ids
    assert expired['id'] not in hr_ids

    # 可见性条件集中在唯一函数（员工侧带 sensitivity，HR 侧不带）
    employee_where, employee_params = visible_articles_query(ROLE_EMPLOYEE)
    assert "sensitivity IN ('PUBLIC', 'INTERNAL')" in employee_where or \
        'sensitivity IN (?, ?)' in employee_where
    assert 'PUBLIC' in employee_params and 'INTERNAL' in employee_params
    hr_where, hr_params = visible_articles_query(ROLE_HR)
    assert 'sensitivity' not in hr_where
    assert 'PUBLIC' not in hr_params


def test_search_keyword_category_limit_and_view_count(env):
    service = env['service']
    a1 = _published(env, title='考勤打卡说明')
    a2 = _published(env, title='薪资发放日', category_code='PAYROLL')
    a3 = _published(env, title='福利体检')

    by_title = service.search_articles(q='打卡', now='2026-12-15 10:00:00')
    assert [row['id'] for row in by_title] == [a1['id']]
    by_category = service.search_articles(
        category='PAYROLL', now='2026-12-15 10:00:00')
    assert [row['id'] for row in by_category] == [a2['id']]
    limited = service.search_articles(
        limit=2, now='2026-12-15 10:00:00')
    assert len(limited) == 2
    assert len(service.search_articles(
        limit=999, now='2026-12-15 10:00:00')) == 3
    assert len(service.search_articles(
        limit=0, now='2026-12-15 10:00:00')) == 1
    assert a1['id'] in {row['id'] for row in service.search_articles(
        limit=999, now='2026-12-15 10:00:00')}
    assert a3['id'] in {row['id'] for row in service.search_articles(
        limit=999, now='2026-12-15 10:00:00')}

    detail = service.get_article(a1['id'], role=ROLE_EMPLOYEE,
                                 now='2026-12-15 10:00:00')
    assert detail['view_count'] == 1
    assert _row(env, a1['id'])['view_count'] == 1
    detail2 = service.get_article(a1['id'], role=ROLE_EMPLOYEE,
                                  now='2026-12-15 10:00:00',
                                  increment_view=False)
    assert detail2['view_count'] == 1


# ── 3. 反馈事件与读时聚合 ───────────────────────────────────────────────────

def test_feedback_event_dedupe_and_aggregation(env):
    service = env['service']
    article = _published(env, title='报销流程')

    first = service.submit_feedback(
        article['id'], False, reason_code='OUTDATED',
        query_text='报销要几天', source='SEARCH', user_id='emp1',
        now='2026-12-15 09:00:00')
    assert first['deduplicated'] is False
    assert first['helpful'] == 0

    # 同日同人同文只计一次
    second = service.submit_feedback(
        article['id'], True, source='ARTICLE', user_id='emp1',
        now='2026-12-15 18:00:00')
    assert second['deduplicated'] is True
    assert second['id'] == first['id']

    # 不同用户 / 不同日期计新事件
    third = service.submit_feedback(
        article['id'], True, source='ARTICLE', user_id='emp2',
        now='2026-12-15 19:00:00')
    assert third['deduplicated'] is False
    fourth = service.submit_feedback(
        article['id'], True, source='CASE', user_id='emp1',
        now='2026-12-16 08:00:00')
    assert fourth['deduplicated'] is False

    stats = service.feedback_stats(article['id'])
    assert stats['total'] == 3
    assert stats['helpful_count'] == 2
    assert stats['not_helpful_count'] == 1
    assert stats['helpful_rate'] == round(2 / 3, 4)
    assert stats['reasons'] == {'OUTDATED': 1}

    # 有用率读时聚合进列表（不写回文章列）
    row = service.search_articles(
        q='报销', now='2026-12-15 10:00:00')[0]
    assert row['feedback_count'] == 3
    assert row['helpful_rate'] == round(2 / 3, 4)
    article_row = _row(env, article['id'])
    assert 'helpful_rate' not in article_row
    assert 'feedback_count' not in article_row

    # 非法 reason / source / helpful
    with pytest.raises(KbArticleServiceError) as exc:
        service.submit_feedback(article['id'], True, reason_code='BAD',
                                user_id='emp3')
    assert exc.value.code == KB_FEEDBACK_INVALID
    with pytest.raises(KbArticleServiceError) as exc:
        service.submit_feedback(article['id'], True, source='BAD',
                                user_id='emp3')
    assert exc.value.code == KB_FEEDBACK_INVALID
    with pytest.raises(KbArticleServiceError) as exc:
        service.submit_feedback(article['id'], 'maybe', user_id='emp3')
    assert exc.value.code == KB_FEEDBACK_INVALID

    # 不可见文章不能反馈
    hidden = _published(env, title='HR 内部', sensitivity='HR_ONLY')
    with pytest.raises(KbArticleServiceError) as exc:
        service.submit_feedback(hidden['id'], True, user_id='emp1',
                                now='2026-12-15 09:00:00')
    assert exc.value.code == KB_ARTICLE_NOT_FOUND


# ── 4. 建单页推荐（config.kb_category 驱动）──────────────────────────────────

def test_recommend_uses_case_type_config_kb_category(env):
    service = env['service']
    policy_articles = [
        _published(env, title='政策 {0}'.format(i)) for i in range(4)]
    _published(env, title='薪资政策', category_code='PAYROLL')
    _published(env, title='HR 专用政策', sensitivity='HR_ONLY')

    recommended = service.recommend_for_case_type(
        'HR_POLICY_INQUIRY', now='2026-12-15 10:00:00')
    assert len(recommended) == 3
    recommended_ids = {row['id'] for row in recommended}
    assert recommended_ids <= {article['id'] for article in policy_articles}
    # 非 POLICY 与 HR_ONLY 不进入员工推荐
    assert all(row['category_code'] == 'POLICY' for row in recommended)

    assert service.recommend_for_case_type('NO_KB_CATEGORY') == []
    assert service.recommend_for_case_type('NOT_EXISTS') == []


# ── 5. 工单 ↔ 文章关联（A-10）─────────────────────────────────────────────

def test_link_case_article_idempotent_and_cited_by(env):
    service = env['service']
    article = _published(env, title='被引用的政策')
    case_id = insert(
        env['ds'], 'cases', tenant_id=1, case_no='CASE-202612-0001',
        case_type_id=1, case_type_code='HR_POLICY_INQUIRY',
        source_object_type='employee', source_object_id='emp1',
        title='政策咨询', status='open', stage='triage',
        detected_at='2026-12-15 09:00:00', opened_at='2026-12-15 09:00:00',
        opened_by='emp1').lastrowid
    env['ds'].commit()

    link = service.link_case_article(case_id, article['id'], actor='hr1')
    assert link['relation'] == 'knowledge_article'
    assert link['object_type'] == 'kb_article'
    assert link['object_id'] == str(article['id'])

    # 重复引用不重复插入
    again = service.link_case_article(case_id, article['id'], actor='hr1')
    assert again['id'] == link['id']
    rows = env['ds'].query(
        'SELECT * FROM case_links WHERE tenant_id = ? AND case_id = ? '
        "AND relation = 'knowledge_article'", [1, case_id])
    assert len(rows) == 1

    cited = service.cited_by_cases(article['id'])
    assert len(cited) == 1
    assert cited[0]['case_id'] == case_id
    assert cited[0]['case_no'] == 'CASE-202612-0001'

    hr_detail = service.get_article(article['id'], role=ROLE_HR,
                                    now='2026-12-15 10:00:00',
                                    increment_view=False)
    assert hr_detail['cited_by'][0]['case_id'] == case_id
    employee_detail = service.get_article(
        article['id'], role=ROLE_EMPLOYEE, now='2026-12-15 10:00:00',
        increment_view=False)
    assert 'cited_by' not in employee_detail

    with pytest.raises(KbArticleServiceError) as exc:
        service.link_case_article(case_id, 999999, actor='hr1')
    assert exc.value.code == KB_ARTICLE_NOT_FOUND
