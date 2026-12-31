# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 建表/加列/索引/业务种子迁移按平台既有口径直写 DDL 与播种表。
"""v569 —— HCM B6 HR 工单（T1）：3 张表 + 7 列 + 4 条业务索引 + 4 个 case_type
+ 3 个原因枚举 + 2 个控制参数 + 1 个编号序列 + 10 个权限镜像。

依据:
  docs/specs/spec-hcm-hr-helpdesk-b6-2026-12-14.md §2（对象模型）/ §6（权限）/
  §7（迁移与播种）/ §7.1（声明位置矩阵）

口径（D-B6-21/22/24/26）:
  · 复用 `case` 内核，不建 `hr_ticket`；HR 类型以 `case_type.domain='hr'` 识别，
    因此本迁移只把 `case_types.domain` 与 `case_links.relation` 的列级 CHECK
    扩到新值（整表重建，复用 schema_generator.rebuild_table_with_checks）；
  · 字段/枚举/权限/动作/UI 的唯一声明位置是 BO YAML（case / case_message /
    kb_article / kb_article_feedback），本迁移**不新增字段事实**；权限码列表
    只是把 YAML `seeds.permissions` 镜像进 permissions 表，一致性由
    meta/tests/api/test_helpdesk_metadata_contract.py 断言；
  · 表/列/索引/业务种子（case_type 行、控制参数、编号序列、可管理字典）的唯一
    声明位置是本迁移；建表 DDL 与 generated_schema.sql 逐字一致；
  · SLA/关闭/重开/首响天数只写在每个 HR 类型的 `config`，全局参数仅
    HR_SLA_SCAN_MINUTES / HR_CSAT_ENABLED（D-B6-24）；
  · 生成器不输出外键（与 case_links 同口径），级联删除由 deletion_policy
    + 服务层执行，这里不手写 FK 以避免与快照漂移。

幂等: 加列按 PRAGMA 判重；建表/索引 IF NOT EXISTS；枚举按主键判重；
      case_type 按 (tenant_id, code) 判重；权限按 code 判重；
      参数按 (tenant_id, code) 判重；序列按 code 判重。
回滚: cases 引用任一 HR 类型时拒绝；否则删 3 表 + 4 类型 + 枚举/参数/序列/
      权限镜像 + 还原两条 CHECK + 尝试 DROP 新增列。
"""

import json
import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    extend_check_constraint,
    has_table,
    index_names,
    table_columns,
)

MIGRATION_NAME = 'v569__hcm_hr_helpdesk_metadata'

TENANT_ID = 1

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PERMISSION_TABLE = 'permissions'
PARAM_TABLE = 'control_parameter_defs'
SEQUENCE_TABLE = 'number_sequences'
CASE_TYPE_TABLE = 'case_types'
CASE_TABLE = 'cases'
CASE_LINK_TABLE = 'case_links'

TABLE_MESSAGE = 'case_messages'
TABLE_ARTICLE = 'kb_articles'
TABLE_FEEDBACK = 'kb_article_feedback'

#: 建表顺序（真实依赖：文章 → 反馈）
TABLE_ORDER = (TABLE_MESSAGE, TABLE_ARTICLE, TABLE_FEEDBACK)

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: case_message.yaml）
TABLE_MESSAGE_SQL = """CREATE TABLE IF NOT EXISTS case_messages (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL,
    visibility VARCHAR(16) NOT NULL DEFAULT 'PUBLIC' CHECK (visibility IN ('PUBLIC', 'INTERNAL')),
    direction VARCHAR(16) NOT NULL DEFAULT 'EMPLOYEE' CHECK (direction IN ('EMPLOYEE', 'AGENT', 'SYSTEM')),
    body TEXT NOT NULL,
    author_user_id VARCHAR(64),
    author_name VARCHAR(120),
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

#: DDL 与快照一致（YAML: kb_article.yaml）
TABLE_ARTICLE_SQL = """CREATE TABLE IF NOT EXISTS kb_articles (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_no VARCHAR(32) NOT NULL,
    title VARCHAR(200) NOT NULL,
    summary VARCHAR(300) NOT NULL,
    body TEXT,
    category_code VARCHAR(40) CHECK (category_code IN ('POLICY', 'BENEFITS', 'PAYROLL', 'ATTENDANCE', 'TRAINING', 'OTHER')),
    sensitivity VARCHAR(16) NOT NULL DEFAULT 'INTERNAL' CHECK (sensitivity IN ('PUBLIC', 'INTERNAL', 'HR_ONLY', 'CONFIDENTIAL')),
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'in_review', 'published', 'archived')),
    version INTEGER NOT NULL DEFAULT 1,
    content_hash VARCHAR(64),
    owner_user_id VARCHAR(64),
    published_at DATETIME,
    expires_at DATETIME,
    last_reviewed_at DATETIME,
    reviewed_by VARCHAR(64),
    ai_generated INTEGER NOT NULL DEFAULT 0,
    view_count INTEGER NOT NULL DEFAULT 0,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, article_no)
)"""

#: DDL 与快照一致（YAML: kb_article_feedback.yaml）
TABLE_FEEDBACK_SQL = """CREATE TABLE IF NOT EXISTS kb_article_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL,
    helpful INTEGER NOT NULL,
    reason_code VARCHAR(32) CHECK (reason_code IN ('OUTDATED', 'NOT_APPLICABLE', 'UNCLEAR', 'NOT_FOUND', 'OTHER')),
    query_text VARCHAR(300),
    source VARCHAR(16) NOT NULL DEFAULT 'ARTICLE' CHECK (source IN ('SEARCH', 'ARTICLE', 'CASE')),
    user_id VARCHAR(64),
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

#: cases 新增列：与快照逐字一致（全部可空/带默认，其他域零行为变化）
CASE_COLUMNS = (
    ('channel', "VARCHAR(16) CHECK (channel IN ('PORTAL', 'AGENT', 'IMPORT', 'API'))"),
    ('confidential', 'INTEGER NOT NULL DEFAULT 0'),
    ('first_response_due_at', 'DATETIME'),
    ('first_responded_at', 'DATETIME'),
    ('csat_score', 'INTEGER'),
    ('csat_comment', 'TEXT'),
    ('csat_submitted_at', 'DATETIME'),
)

INDEX_SQLS = {
    TABLE_MESSAGE: (
        'CREATE INDEX IF NOT EXISTS idx_case_messages_case '
        'ON case_messages(case_id, created_at)',
        'CREATE INDEX IF NOT EXISTS idx_case_messages_tenant '
        'ON case_messages(tenant_id)',
    ),
    TABLE_ARTICLE: (
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_kb_articles_no '
        'ON kb_articles(tenant_id, article_no)',
        'CREATE INDEX IF NOT EXISTS idx_kb_articles_status_category '
        'ON kb_articles(status, category_code, updated_at)',
        'CREATE INDEX IF NOT EXISTS idx_kb_articles_expires '
        'ON kb_articles(expires_at)',
        'CREATE INDEX IF NOT EXISTS idx_kb_articles_tenant '
        'ON kb_articles(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_kb_articles_uid '
        'ON kb_articles(uid)',
    ),
    TABLE_FEEDBACK: (
        'CREATE INDEX IF NOT EXISTS idx_kb_article_feedback_article '
        'ON kb_article_feedback(article_id, created_at)',
        'CREATE INDEX IF NOT EXISTS idx_kb_article_feedback_tenant '
        'ON kb_article_feedback(tenant_id)',
    ),
}

CASE_FIRST_RESPONSE_INDEX_SQL = (
    'CREATE INDEX IF NOT EXISTS idx_cases_first_response '
    'ON cases(status, first_response_due_at)')

REQUIRED_COLUMNS = {
    TABLE_MESSAGE: (
        'case_id', 'visibility', 'direction', 'body', 'author_user_id',
        'author_name', 'created_at', 'updated_at', 'tenant_id',
    ),
    TABLE_ARTICLE: (
        'article_no', 'title', 'summary', 'body', 'category_code',
        'sensitivity', 'status', 'version', 'content_hash', 'owner_user_id',
        'published_at', 'expires_at', 'last_reviewed_at', 'reviewed_by',
        'ai_generated', 'view_count', 'created_at', 'updated_at',
        'tenant_id', 'uid',
    ),
    TABLE_FEEDBACK: (
        'article_id', 'helpful', 'reason_code', 'query_text', 'source',
        'user_id', 'created_at', 'tenant_id',
    ),
}

REQUIRED_INDEXES = {
    TABLE_MESSAGE: ('idx_case_messages_case',),
    TABLE_ARTICLE: (
        'uq_kb_articles_no',
        'idx_kb_articles_status_category',
        'idx_kb_articles_expires',
    ),
    TABLE_FEEDBACK: ('idx_kb_article_feedback_article',),
}

#: 业务域 CHECK 扩展（D-B6-01：case_type.domain 新增 hr）
DOMAIN_VALUES = ('quality', 'delivery', 'service', 'audit', 'compliance',
                 'maintenance', 'hr', 'generic')
DOMAIN_VALUES_LEGACY = ('quality', 'delivery', 'service', 'audit', 'compliance',
                        'maintenance', 'generic')

#: 关联类型 CHECK 扩展（D-B6-14：case_link.relation 新增 knowledge_article）
RELATION_VALUES = ('counterparty_document', 'finance_document', 'claim',
                   'inventory_txn', 'service_request', 'work_order',
                   'knowledge_article', 'sales_order', 'channel_after_sale',
                   'refund_record', 'other')
RELATION_VALUES_LEGACY = ('counterparty_document', 'finance_document', 'claim',
                          'inventory_txn', 'service_request', 'work_order',
                          'other')

#: 新增枚举类型: (enum_type_id, 中文名, ((code, 中文名, name_en), ...))
NEW_ENUMS = (
    ('HR_CASE_REASON', '人事问询原因', (
        ('POLICY_UNCLEAR', '政策口径不清', 'POLICY_UNCLEAR'),
        ('BENEFIT_RULE', '福利规则', 'BENEFIT_RULE'),
        ('PAYROLL_DISCREPANCY', '薪资差异', 'PAYROLL_DISCREPANCY'),
        ('ATTENDANCE_RECORD', '考勤记录', 'ATTENDANCE_RECORD'),
        ('LEAVE_BALANCE', '假期余额', 'LEAVE_BALANCE'),
        ('OTHER', '其他', 'OTHER'),
    )),
    ('HR_COMPLAINT_REASON', '员工投诉原因', (
        ('SERVICE_ATTITUDE', '服务态度', 'SERVICE_ATTITUDE'),
        ('PROCESS_FAIRNESS', '流程公平', 'PROCESS_FAIRNESS'),
        ('DELAY', '处理拖延', 'DELAY'),
        ('DISCRIMINATION', '差别对待', 'DISCRIMINATION'),
        ('OTHER', '其他', 'OTHER'),
    )),
    ('HR_APPEAL_REASON', '人事申诉原因', (
        ('DISCIPLINE', '纪律处理', 'DISCIPLINE'),
        ('PERFORMANCE', '绩效评价', 'PERFORMANCE'),
        ('PROMOTION', '晋升结果', 'PROMOTION'),
        ('TRANSFER', '调岗结果', 'TRANSFER'),
        ('OTHER', '其他', 'OTHER'),
    )),
)

#: HR 工单阶段顺序（§2.6；lint L3：首=初始、末=验证）
HR_STAGES = ('triage', 'assigned', 'in_progress', 'waiting_employee', 'resolved')

#: 6 个服务台通用动作码（与 case.yaml action_runtime 声明一致；HR/IT/财务共用）。
#: 注意：写 config.allowed_actions，**不写** allowed_action_codes ——
#: 后者语义是「可提出的 case_action 执行器码」（lint L12 要求注册执行器），
#: 服务台动作是 BO 动作而非处置动作，两者不是同一事实（D-B6-26）。
HR_ACTIONS = ('claim', 'assign', 'escalate', 'helpdesk_resolve',
              'helpdesk_close', 'helpdesk_reopen')

#: 4 个 HR case_type（§7 步 8）；SLA/关闭/重开口径只在 config（D-B6-24）。
#: close_codes 取值必须是 case.close_code 的内联枚举值（列级 CHECK 不扩）。
CASE_TYPES = (
    {
        'code': 'HR_POLICY_INQUIRY',
        'name': '人事政策咨询',
        'domain': 'hr',
        'source_object_types': ['employee', 'manual'],
        'default_severity': 'minor',
        'stages': HR_STAGES,
        'reason_enum_type_id': 'HR_CASE_REASON',
        'allowed_action_codes': [],
        'due_days': 5,
        'action_due_days': 2,
        'verification_days': 7,
        'sort_order': 60,
        'config': {
            'first_response_hours': 8,
            'close_after_days': 7,
            'reopen_days': 7,
            'csat_enabled': True,
            'close_codes': ['resolved_no_action', 'accepted', 'other'],
            'kb_category': 'POLICY',
            'eligible_org_types': [],
            'reply_templates': [],
            'work_calendar': 'MON_FRI_9_18',
        },
        'description': '人事政策/制度问询（HR_POLICY_INQUIRY）：员工自助建单，'
                       '首响 8 小时、解决 5 天；答复后按政策口径关闭。',
    },
    {
        'code': 'HR_TRANSACTION_ISSUE',
        'name': '人事事务异常',
        'domain': 'hr',
        'source_object_types': ['employee', 'manual'],
        'default_severity': 'major',
        'stages': HR_STAGES,
        'reason_enum_type_id': 'HR_CASE_REASON',
        'allowed_action_codes': [],
        'due_days': 3,
        'action_due_days': 2,
        'verification_days': 7,
        'sort_order': 61,
        'config': {
            'first_response_hours': 4,
            'close_after_days': 7,
            'reopen_days': 7,
            'csat_enabled': True,
            'close_codes': ['repaired', 'resolved_no_action', 'other'],
            'kb_category': 'PAYROLL',
            'eligible_org_types': [],
            'reply_templates': [],
            'work_calendar': 'MON_FRI_9_18',
        },
        'description': '薪资/考勤/假期等事务异常（HR_TRANSACTION_ISSUE）：'
                       '首响 4 小时、解决 3 天；修正后按 repaired 关闭。',
    },
    {
        'code': 'HR_COMPLAINT',
        'name': '员工投诉',
        'domain': 'hr',
        'source_object_types': ['employee', 'manual'],
        'default_severity': 'major',
        'stages': HR_STAGES,
        'reason_enum_type_id': 'HR_COMPLAINT_REASON',
        'allowed_action_codes': [],
        'due_days': 5,
        'action_due_days': 2,
        'verification_days': 7,
        'sort_order': 62,
        'config': {
            'first_response_hours': 4,
            'close_after_days': 7,
            'reopen_days': 7,
            'csat_enabled': True,
            'close_codes': ['accepted', 'resolved_no_action', 'other'],
            'kb_category': 'POLICY',
            'eligible_org_types': [],
            'reply_templates': [],
            'work_calendar': 'MON_FRI_9_18',
        },
        'description': '员工投诉（HR_COMPLAINT）：仅受理服务/流程类投诉；'
                       '首响 4 小时、解决 5 天，结论以 accepted/other 关闭。',
    },
    {
        'code': 'HR_CASE_APPEAL',
        'name': '人事申诉',
        'domain': 'hr',
        'source_object_types': ['employee', 'manual'],
        'default_severity': 'major',
        'stages': HR_STAGES,
        'reason_enum_type_id': 'HR_APPEAL_REASON',
        'allowed_action_codes': [],
        'due_days': 10,
        'action_due_days': 3,
        'verification_days': 7,
        'sort_order': 63,
        'config': {
            'first_response_hours': 8,
            'close_after_days': 7,
            'reopen_days': 7,
            'csat_enabled': True,
            'close_codes': ['accepted', 'other'],
            'kb_category': 'POLICY',
            'eligible_org_types': [],
            'reply_templates': [],
            'work_calendar': 'MON_FRI_9_18',
        },
        'description': '人事申诉（HR_CASE_APPEAL）：纪律/绩效/晋升/调岗结果申诉；'
                       '首响 8 小时、解决 10 天，需 HR 主管参与结论。',
    },
)

#: 服务台动作白名单写 config.allowed_actions；allowed_action_codes 保持空
#: （后者只承载 case_action 执行器码，服务台没有处置动作，D-B6-26）
for _case_type_spec in CASE_TYPES:
    _case_type_spec['config']['allowed_actions'] = list(HR_ACTIONS)

CASE_TYPE_CODES = tuple(item['code'] for item in CASE_TYPES)
ENUM_IDS = tuple(item[0] for item in NEW_ENUMS)

#: 控制参数（§7 步 7：只有扫描间隔与 CSAT 总开关，不设第二套 SLA 默认值）
PARAMS = (
    ('HR_SLA_SCAN_MINUTES', 'HR 工单 SLA 扫描间隔（分钟）', 'hcm', 'int', '15',
     'hr_helpdesk_sla_scan 作业的调度间隔；仅控制扫描频率，不影响任何 SLA 天数'),
    ('HR_CSAT_ENABLED', 'HR 工单满意度总开关', 'hcm', 'bool', 'true',
     '满意度邀请作业总开关；单类型是否邀请仍以 case_type.config.csat_enabled 为准'),
)

#: 编号序列（§2.7：前缀 KB，宽度 6）
SEQUENCES = (
    ('KB', '知识文章编号', 'KB-{DATE:yyyymm}-{SEQ:6}', 'created_at', 1,
     'error', '知识文章取号：KB-年月-6 位流水，按月复位'),
)

#: 权限码镜像（唯一声明位置 = BO YAML seeds.permissions；本表只是落库镜像）。
#: (code, 中文名, 声明文件)
PERMISSION_SEED = (
    ('case:process', '处理服务台工单', 'case.yaml'),
    ('case:assign', '分派服务台工单', 'case.yaml'),
    ('case:escalate', '升级服务台工单', 'case.yaml'),
    ('case:view_confidential', '查看机密服务台工单', 'case.yaml'),
    ('kb_article:read', '读取知识文章', 'kb_article.yaml'),
    ('kb_article:manage', '管理知识文章', 'kb_article.yaml'),
    ('kb_article:publish', '发布/归档知识文章', 'kb_article.yaml'),
    ('case_message:read', '读取工单消息', 'case_message.yaml'),
    ('case_message:create', '写入工单消息', 'case_message.yaml'),
    ('case_message:read_internal', '读取工单内部备注', 'case_message.yaml'),
)

#: 配置键白名单（A-18：config 不得变成第二套 DSL）
CONFIG_KEYS = frozenset({
    'first_response_hours', 'close_after_days', 'reopen_days', 'csat_enabled',
    'close_codes', 'kb_category', 'eligible_org_types', 'reply_templates',
    'work_calendar',
    # 服务台动作白名单（BO 动作码；与 case_action 执行器码 allowed_action_codes 分离）
    'allowed_actions',
})

KB_CATEGORIES = frozenset({
    'POLICY', 'BENEFITS', 'PAYROLL', 'ATTENDANCE', 'TRAINING', 'OTHER',
})

#: case.close_code 的内联枚举值域（cases.close_code 列级 CHECK，不在本迁移扩）
PLATFORM_CLOSE_CODES = frozenset({
    'resolved_no_action', 'accepted', 'repaired', 'scrapped', 'returned', 'other',
})


def _has_table(conn, name):
    return has_table(conn, name)


def _column_names(conn, table):
    return table_columns(conn, table)


def _index_names(conn, table):
    return index_names(conn, table)


def _column_exists(conn, table, column):
    return column in set(_column_names(conn, table))


# ─────────────────────────────────────────────────────────────────────────────
# 迁移主体
# ─────────────────────────────────────────────────────────────────────────────

def _add_case_columns(conn):
    """cases 加 7 列（可空/带默认），已存在则跳过。"""
    if not _has_table(conn, CASE_TABLE):
        print('  - [SKIP] cases 不存在（新库走快照建表）')
        return
    for column, ddl in CASE_COLUMNS:
        if _column_exists(conn, CASE_TABLE, column):
            print('  - [SKIP] cases.%s 已存在' % column)
            continue
        conn.execute('ALTER TABLE cases ADD COLUMN %s %s' % (column, ddl))
        print('  + ALTER TABLE cases ADD COLUMN %s' % column)
    conn.execute(CASE_FIRST_RESPONSE_INDEX_SQL)
    print('  + CREATE INDEX idx_cases_first_response')


def _create_tables(conn):
    ddl_by_table = {
        TABLE_MESSAGE: TABLE_MESSAGE_SQL,
        TABLE_ARTICLE: TABLE_ARTICLE_SQL,
        TABLE_FEEDBACK: TABLE_FEEDBACK_SQL,
    }
    for table in TABLE_ORDER:
        conn.execute(ddl_by_table[table])
        for sql in INDEX_SQLS[table]:
            conn.execute(sql)
        print('  + CREATE TABLE %s（含 %d 条索引）'
              % (table, len(INDEX_SQLS[table])))


def _do_enums(conn):
    if not (_has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in NEW_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                "description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, ?, "
                "datetime('now'))" % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)

        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
                "datetime('now'))" % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order))
            print('  + INSERT enum_value %s.%s' % (enum_type_id, code))


def _case_sequence_id(conn):
    row = conn.execute(
        'SELECT id FROM %s WHERE code=?' % SEQUENCE_TABLE, ('CASE_NO',)).fetchone()
    if not row:
        raise RuntimeError('缺少 CASE_NO 编号序列（需先执行 v316）')
    return int(row[0])


def _do_case_types(conn):
    if not _has_table(conn, CASE_TYPE_TABLE):
        print('  - [SKIP] case_types 不存在')
        return
    sequence_id = _case_sequence_id(conn)
    for spec in CASE_TYPES:
        if conn.execute(
                'SELECT 1 FROM %s WHERE tenant_id=? AND code=?' % CASE_TYPE_TABLE,
                (TENANT_ID, spec['code'])).fetchone():
            print('  - [SKIP] 案例类型 %s 已存在' % spec['code'])
            continue
        conn.execute(
            'INSERT INTO case_types (code, name, domain, source_object_types, '
            ' default_severity, stages, reason_enum_type_id, defect_enum_type_id, '
            ' allowed_action_codes, default_action_by_reason, liability_mode, '
            ' liability_party_types, approval_action_codes, approval_rules, '
            ' due_days, action_due_days, verification_days, '
            ' close_requires_verification, allow_close_with_open_order, '
            ' close_evidence_required, is_close_code_required, '
            ' workflow_key, workflow_version, number_sequence_id, config, '
            ' status, sort_order, description, tenant_id, created_at) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, '{}', 'none', '[]', '[]', '[]', "
            " ?, ?, ?, 0, 0, 0, 0, NULL, NULL, ?, ?, 'active', ?, ?, ?, datetime('now'))",
            (
                spec['code'], spec['name'], spec['domain'],
                json.dumps(spec['source_object_types'], ensure_ascii=False),
                spec['default_severity'],
                json.dumps(list(spec['stages']), ensure_ascii=False),
                spec['reason_enum_type_id'],
                json.dumps(list(spec['allowed_action_codes']), ensure_ascii=False),
                spec['due_days'], spec['action_due_days'],
                spec['verification_days'], sequence_id,
                json.dumps(spec['config'], ensure_ascii=False),
                spec['sort_order'], spec['description'], TENANT_ID,
            ))
        print('  + INSERT 案例类型 %s' % spec['code'])


def _do_permissions(conn):
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] permissions 不存在')
        return
    for code, name, _source in PERMISSION_SEED:
        resource_type, action = code.split(':', 1)
        cur = conn.execute(
            'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)', (code, name, resource_type, action))
        if cur.rowcount and cur.rowcount > 0:
            print('  + INSERT 权限 %s' % code)
        else:
            print('  - [SKIP] 权限 %s' % code)


def _do_params(conn):
    if not _has_table(conn, PARAM_TABLE):
        print('  - [SKIP] control_parameter_defs 不存在')
        return
    for code, name, domain, value_type, default_value, description in PARAMS:
        row = conn.execute(
            'SELECT id FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
            (TENANT_ID, code)).fetchone()
        if row:
            conn.execute(
                'UPDATE %s SET name=?, domain=?, value_type=?, default_value=?, '
                "status='active', description=? WHERE id=?" % PARAM_TABLE,
                (name, domain, value_type, default_value, description, row[0]))
            print('  - [SKIP] 参数 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, default_value, status, '
            'description, tenant_id, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))" % PARAM_TABLE,
            (code, name, domain, value_type, default_value, description, TENANT_ID))
        print('  + INSERT 参数 %s' % code)


def _do_sequences(conn):
    if not _has_table(conn, SEQUENCE_TABLE):
        print('  - [SKIP] number_sequences 不存在')
        return
    for code, name, pattern, date_field, start_value, on_exhaust, desc in SEQUENCES:
        row = conn.execute('SELECT id FROM %s WHERE code=?' % SEQUENCE_TABLE,
                           (code,)).fetchone()
        if row:
            conn.execute(
                'UPDATE %s SET name=?, pattern=?, date_field=?, start_value=?, '
                "on_exhaust=?, status='active', description=? WHERE id=?"
                % SEQUENCE_TABLE,
                (name, pattern, date_field, start_value, on_exhaust, desc, row[0]))
            print('  - [SKIP] 序列 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, pattern, scope_fields, date_field, '
            ' start_value, on_exhaust, preview, status, description, created_at) '
            "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))"
            % SEQUENCE_TABLE,
            (code, name, pattern, date_field, start_value, on_exhaust, desc))
        print('  + INSERT 序列 %s' % code)


def _rebuild_checks(db_path):
    """扩列级 CHECK：case_types.domain + hr、case_links.relation + knowledge_article。

    rebuild_table_with_checks 自管 BEGIN / COMMIT（PRAGMA foreign_keys=OFF），
    必须在主事务之外调用；值域已一致时返回 False 不重建。
    """
    from meta.core.schema_generator import rebuild_table_with_checks

    rebuilt = rebuild_table_with_checks(
        str(db_path), CASE_TYPE_TABLE, {'domain': list(DOMAIN_VALUES)})
    if rebuilt:
        print('  + 重建 case_types 对齐 domain CHECK（%d 值）' % len(DOMAIN_VALUES))
    else:
        print('  - [SKIP] case_types.domain CHECK 无需重建')

    rebuilt = rebuild_table_with_checks(
        str(db_path), CASE_LINK_TABLE, {'relation': list(RELATION_VALUES)})
    if rebuilt:
        print('  + 重建 case_links 对齐 relation CHECK（%d 值）'
              % len(RELATION_VALUES))
    else:
        print('  - [SKIP] case_links.relation CHECK 无需重建')


def migrate_conn(conn):
    """在已打开连接上建表/加列/播种（内存库 / 测试用；事务由调用方控制）。

    注意: CHECK 扩展的整表重建需要独立事务，只在 migrate(db_path) 中执行。
    """
    _add_case_columns(conn)
    _create_tables(conn)
    if _has_table(conn, CASE_TYPE_TABLE):
        extend_check_constraint(conn, CASE_TYPE_TABLE, 'domain', DOMAIN_VALUES)
    if _has_table(conn, CASE_LINK_TABLE):
        extend_check_constraint(conn, CASE_LINK_TABLE, 'relation', RELATION_VALUES)
    _do_enums(conn)
    _do_case_types(conn)
    _do_permissions(conn)
    _do_params(conn)
    _do_sequences(conn)
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v569] DB 不存在: %s' % path)
        return False
    _rebuild_checks(path)
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v569] 开始: HR 工单 3 表 + 7 列 + 4 类型 + 3 枚举 + 2 参数 + 1 序列')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v569] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ─────────────────────────────────────────────────────────────────────────────
# 校验
# ─────────────────────────────────────────────────────────────────────────────

def _verify_config(conn):
    """case_type.config 结构 + lint（A-18 的迁移侧断言；L12 执行器留 T2）。"""
    from meta.core.case_kernel.config import CaseTypeConfig, lint_config

    def enum_type_exists(enum_type_id):
        return bool(conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                                 (enum_type_id,)).fetchone())

    def enum_value_exists(enum_type_id, code):
        return bool(conn.execute(
            'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=? '
            'AND is_active=1', (enum_type_id, code)).fetchone())

    def sequence_exists(sequence_id):
        return bool(conn.execute(
            "SELECT 1 FROM number_sequences WHERE id=? AND status='active'",
            (sequence_id,)).fetchone())

    problems = []
    columns = (
        'id, tenant_id, code, name, domain, source_object_types, default_severity, '
        'stages, reason_enum_type_id, defect_enum_type_id, allowed_action_codes, '
        'default_action_by_reason, liability_mode, liability_party_types, '
        'approval_action_codes, approval_rules, due_days, action_due_days, '
        'verification_days, close_requires_verification, close_evidence_required, '
        'workflow_key, workflow_version, number_sequence_id, config, status, '
        'sort_order, description')
    keys = [part.strip() for part in columns.split(',')]
    for spec in CASE_TYPES:
        row = conn.execute(
            'SELECT %s FROM case_types WHERE tenant_id=? AND code=?' % columns,
            (TENANT_ID, spec['code'])).fetchone()
        if not row:
            problems.append('缺案例类型 %s' % spec['code'])
            continue
        record = dict(zip(keys, row))
        try:
            cfg = CaseTypeConfig.from_row(record)
            lint_config(cfg, sequence_exists=sequence_exists,
                        enum_type_exists=enum_type_exists,
                        enum_value_exists=enum_value_exists, action_exists=None)
        except Exception as exc:  # noqa: BLE001 - verify 汇总为 FAIL
            problems.append('%s lint 失败: %s' % (spec['code'], exc))
            continue
        if cfg.domain != 'hr':
            problems.append('%s domain=%r（期望 hr）' % (spec['code'], cfg.domain))
        if tuple(cfg.stages) != tuple(HR_STAGES):
            problems.append('%s stages=%r（期望 %r）'
                            % (spec['code'], cfg.stages, list(HR_STAGES)))
        if cfg.allowed_action_codes:
            problems.append('%s allowed_action_codes 应为空（服务台无处置动作）'
                            % spec['code'])
        declared_actions = set((cfg.config or {}).get('allowed_actions') or [])
        missing_actions = [code for code in HR_ACTIONS
                           if code not in declared_actions]
        if missing_actions:
            problems.append('%s config.allowed_actions 缺 %s'
                            % (spec['code'], missing_actions))
        config = dict(cfg.config or {})
        unknown = sorted(set(config) - CONFIG_KEYS)
        if unknown:
            problems.append('%s config 含未知键 %s' % (spec['code'], unknown))
        if config.get('kb_category') not in KB_CATEGORIES:
            problems.append('%s config.kb_category=%r 非法'
                            % (spec['code'], config.get('kb_category')))
        close_codes = config.get('close_codes') or []
        if not close_codes:
            problems.append('%s config.close_codes 不能为空' % spec['code'])
        for code in close_codes:
            if code not in PLATFORM_CLOSE_CODES:
                problems.append('%s config.close_codes 含 %r（不在 case.close_code 枚举内）'
                                % (spec['code'], code))
    return problems


def verify_conn(conn):
    if not any(_has_table(conn, t) for t in TABLE_ORDER):
        print('[v569 verify] [SKIP] 3 张表均不存在（新库走快照建表）')
        return True

    problems = []
    for table in TABLE_ORDER:
        if not _has_table(conn, table):
            problems.append('缺表: %s' % table)
            continue
        columns = set(_column_names(conn, table))
        missing = [c for c in REQUIRED_COLUMNS[table] if c not in columns]
        if missing:
            problems.append('%s 缺列: %s' % (table, ', '.join(missing)))
        indexes = set(_index_names(conn, table))
        miss_idx = [i for i in REQUIRED_INDEXES[table] if i not in indexes]
        if miss_idx:
            problems.append('%s 缺索引: %s' % (table, ', '.join(miss_idx)))

    if _has_table(conn, CASE_TABLE):
        columns = set(_column_names(conn, CASE_TABLE))
        missing = [c for c, _ in CASE_COLUMNS if c not in columns]
        if missing:
            problems.append('cases 缺列: %s' % ', '.join(missing))
        if 'idx_cases_first_response' not in set(_index_names(conn, CASE_TABLE)):
            problems.append('cases 缺索引: idx_cases_first_response')

    if _has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, _name, values in NEW_ENUMS:
            if not conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                                (enum_type_id,)).fetchone():
                problems.append('缺枚举类型: %s' % enum_type_id)
                continue
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?',
                (enum_type_id,)).fetchall()}
            miss = [v[0] for v in values if v[0] not in codes]
            if miss:
                problems.append('枚举 %s 缺值: %s' % (enum_type_id, ', '.join(miss)))

    if _has_table(conn, CASE_TYPE_TABLE):
        problems.extend(_verify_config(conn))

    if _has_table(conn, PERMISSION_TABLE):
        for code, _name, _source in PERMISSION_SEED:
            if not conn.execute('SELECT 1 FROM permissions WHERE code=?',
                                (code,)).fetchone():
                problems.append('缺权限: %s' % code)

    if _has_table(conn, PARAM_TABLE):
        for code, *_rest in PARAMS:
            if not conn.execute(
                    'SELECT 1 FROM control_parameter_defs WHERE tenant_id=? AND code=?',
                    (TENANT_ID, code)).fetchone():
                problems.append('缺参数: %s' % code)

    if _has_table(conn, SEQUENCE_TABLE):
        for code, *_rest in SEQUENCES:
            if not conn.execute('SELECT 1 FROM number_sequences WHERE code=?',
                                (code,)).fetchone():
                problems.append('缺编号序列: %s' % code)

    if problems:
        print('[v569 verify] FAIL:\n  - ' + '\n  - '.join(problems))
        return False
    print('[v569 verify] OK')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v569 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


# ─────────────────────────────────────────────────────────────────────────────
# 回滚
# ─────────────────────────────────────────────────────────────────────────────

def _restore_checks(db_path):
    from meta.core.schema_generator import rebuild_table_with_checks

    rebuild_table_with_checks(
        str(db_path), CASE_TYPE_TABLE, {'domain': list(DOMAIN_VALUES_LEGACY)})
    rebuild_table_with_checks(
        str(db_path), CASE_LINK_TABLE, {'relation': list(RELATION_VALUES_LEGACY)})
    print('  - 还原 case_types.domain / case_links.relation CHECK')


def rollback_conn(conn):
    """在已打开连接上撤销 v569（事务由调用方提交）；返回 False = 有引用拒绝。"""
    if _has_table(conn, CASE_TABLE):
        placeholders = ', '.join('?' for _ in CASE_TYPE_CODES)
        count = conn.execute(
            'SELECT COUNT(*) FROM cases WHERE case_type_code IN (%s)'
            % placeholders, CASE_TYPE_CODES).fetchone()[0]
        if count:
            print('[v569 rollback] REFUSED: cases 有 %d 行引用 HR 类型' % count)
            return False

    for table in reversed(TABLE_ORDER):
        if _has_table(conn, table):
            conn.execute('DROP TABLE "%s"' % table)
            print('  - DROP TABLE %s' % table)

    if _has_table(conn, CASE_TYPE_TABLE):
        for code in CASE_TYPE_CODES:
            conn.execute('DELETE FROM case_types WHERE tenant_id=? AND code=?',
                         (TENANT_ID, code))
        print('  - DELETE 案例类型 %d 个' % len(CASE_TYPE_CODES))

    if _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, _name, values in NEW_ENUMS:
            for code, _label, _en in values:
                conn.execute(
                    'DELETE FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code))
    if _has_table(conn, ENUM_TYPE_TABLE):
        for enum_type_id, _name, _values in NEW_ENUMS:
            conn.execute('DELETE FROM enum_types WHERE id=?', (enum_type_id,))
        print('  - DELETE 枚举类型 %d 个' % len(NEW_ENUMS))

    if _has_table(conn, PERMISSION_TABLE):
        codes = [code for code, _name, _source in PERMISSION_SEED]
        placeholders = ', '.join('?' for _ in codes)
        conn.execute('DELETE FROM permissions WHERE code IN (%s)' % placeholders,
                     codes)
        print('  - DELETE 权限镜像 %d 条' % len(codes))

    if _has_table(conn, PARAM_TABLE):
        codes = [code for code, *_rest in PARAMS]
        placeholders = ', '.join('?' for _ in codes)
        conn.execute(
            'DELETE FROM control_parameter_defs WHERE tenant_id=? AND code IN (%s)'
            % placeholders, [TENANT_ID] + codes)

    if _has_table(conn, SEQUENCE_TABLE):
        for code, *_rest in SEQUENCES:
            conn.execute('DELETE FROM number_sequences WHERE code=?', (code,))

    if _has_table(conn, CASE_TABLE):
        conn.execute('DROP INDEX IF EXISTS idx_cases_first_response')
        for column, _ddl in CASE_COLUMNS:
            if _column_exists(conn, CASE_TABLE, column):
                try:
                    conn.execute('ALTER TABLE cases DROP COLUMN "%s"' % column)
                except Exception as exc:  # pragma: no cover
                    print('  - [SKIP] cases.%s 无法 DROP: %s' % (column, exc))
    if _has_table(conn, CASE_TYPE_TABLE):
        extend_check_constraint(
            conn, CASE_TYPE_TABLE, 'domain', DOMAIN_VALUES_LEGACY)
    if _has_table(conn, CASE_LINK_TABLE):
        extend_check_constraint(
            conn, CASE_LINK_TABLE, 'relation', RELATION_VALUES_LEGACY)
    print('[v569 rollback] 完成')
    return True


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v569 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if not rollback_conn(conn):
            conn.rollback()
            return False
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)
    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    if '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    if not migrate(db):
        sys.exit(1)
    sys.exit(0 if verify(db) else 1)
