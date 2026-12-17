# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 结构/元数据迁移按平台既有口径直写 DDL + enum_types/enum_values +
# number_sequences + permissions + menus/menu_permissions + rating 参考种子。
"""[B3-T3] HCM 绩效与目标（Performance & Goals）结构与元数据迁移。

依据:
  - docs/specs/spec-hcm-performance-b3-2026-12-15.md §17.4（落库清单与 verify）
  - docs/specs/decision-hcm-performance-model-2026-12-15.md（D1–D16 / M1–M10）
职责:
  1. 13 张表 DDL（与 meta/schemas/generated_schema.sql 逐字一致）+ 索引；
  2. 23 组 perf_* 枚举（决策稿 §3.1；rating_scales.status 复用 active_status）；
  3. 自定义权限镜像（唯一声明位置 = BO YAML seeds.permissions）+ 路由权限
     performance_result:read；
  4. 3 条 number_sequences（GOAL / PR / CAL）；
  5. 参考量表 SCALE_1_5（1–5 档，LOW=1–2 / MID=3 / HIGH=4–5）；
  6. 5 个管理端菜单（D14）+ menu_permissions 绑定（不写 tenant_menu）；
  7. 审批元数据：唯一真源 = performance_review.yaml 顶层 approval 声明
     （approval_meta_loader 读取；verify 断言可查到）。
幂等: 表/索引 IF NOT EXISTS；枚举/权限/序列/菜单/种子按业务键判重。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    index_names as _ms_index_names,
    index_sqls as _ms_index_sqls,
    object_names as _ms_object_names,
    sqlite_table_sql_file as _ms_table_sql_file,
    table_columns as _ms_table_columns,
    table_sql as _ms_table_sql,
    sqlite_ddl_with_autoincrement as _ms_ddl,
    trigger_exists as _ms_trigger_exists,
)
from typing import Any, Dict, List, Tuple

TENANT_ID = 1
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
SEQUENCE_TABLE = 'number_sequences'
PERMISSION_TABLE = 'permissions'
MENU_TABLE = 'menus'
MENU_PERMISSION_TABLE = 'menu_permissions'
GROUP_CODE = 'hr-core'

# ─────────────────────────────────────────────────────────────────────────────
# 1. 13 张表 DDL（逐字复制自 generated_schema.sql）
# ─────────────────────────────────────────────────────────────────────────────
TABLE_DDL: Dict[str, str] = {
    'rating_scales': """
CREATE TABLE IF NOT EXISTS rating_scales (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    description TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)""",
    'rating_scale_levels': """
CREATE TABLE IF NOT EXISTS rating_scale_levels (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    scale_id INTEGER NOT NULL,
    score REAL NOT NULL,
    label VARCHAR(64) NOT NULL,
    description TEXT,
    band_code VARCHAR(10) CHECK (band_code IN ('LOW', 'MID', 'HIGH')),
    sort_order INTEGER DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (scale_id) REFERENCES rating_scales(id)
)""",
    'goals': """
CREATE TABLE IF NOT EXISTS goals (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    goal_no VARCHAR(32) NOT NULL,
    title VARCHAR(200) NOT NULL,
    description TEXT,
    goal_type VARCHAR(20) NOT NULL CHECK (goal_type IN ('STRATEGIC', 'OPERATIONAL', 'PERFORMANCE', 'DEVELOPMENT')),
    owner_type VARCHAR(20) NOT NULL CHECK (owner_type IN ('ORG', 'POSITION', 'EMPLOYEE')),
    owner_id INTEGER NOT NULL,
    org_id INTEGER,
    parent_goal_id INTEGER,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    metric_name VARCHAR(120),
    target_value REAL,
    current_value REAL,
    unit VARCHAR(32),
    progress_direction VARCHAR(10) NOT NULL DEFAULT 'INCREASE' CHECK (progress_direction IN ('INCREASE', 'DECREASE')),
    progress_pct REAL NOT NULL DEFAULT 0,
    weight REAL,
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'AT_RISK', 'ACHIEVED', 'CANCELLED')),
    visibility VARCHAR(20) NOT NULL DEFAULT 'PRIVATE' CHECK (visibility IN ('PRIVATE', 'ORG_TREE', 'COMPANY')),
    source_type VARCHAR(20) NOT NULL DEFAULT 'SELF' CHECK (source_type IN ('SELF', 'MANAGER', 'ORG', 'CASCADE')),
    source_goal_id INTEGER,
    is_locked INTEGER DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (parent_goal_id) REFERENCES goals(id)
)""",
    'performance_templates': """
CREATE TABLE IF NOT EXISTS performance_templates (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    description TEXT,
    template_type VARCHAR(20) NOT NULL CHECK (template_type IN ('ANNUAL', 'SEMI_ANNUAL', 'QUARTERLY', 'PROBATION', 'PROJECT', 'CUSTOM')),
    scale_id INTEGER NOT NULL,
    calc_method VARCHAR(20) NOT NULL DEFAULT 'WEIGHTED_AVERAGE' CHECK (calc_method IN ('WEIGHTED_AVERAGE', 'MANUAL')),
    is_self_eval_enabled INTEGER NOT NULL DEFAULT 1,
    is_participant_enabled INTEGER NOT NULL DEFAULT 0,
    is_approval_required INTEGER NOT NULL DEFAULT 0,
    is_employee_ack_required INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'ARCHIVED')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (scale_id) REFERENCES rating_scales(id)
)""",
    'performance_template_sections': """
CREATE TABLE IF NOT EXISTS performance_template_sections (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    template_id INTEGER NOT NULL,
    section_type VARCHAR(20) NOT NULL CHECK (section_type IN ('GOAL', 'COMPETENCY', 'SUMMARY')),
    name VARCHAR(120) NOT NULL,
    weight REAL,
    sort_order INTEGER DEFAULT 10,
    is_required INTEGER NOT NULL DEFAULT 1,
    is_visible_to_employee INTEGER NOT NULL DEFAULT 1,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (template_id) REFERENCES performance_templates(id)
)""",
    'performance_cycles': """
CREATE TABLE IF NOT EXISTS performance_cycles (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    cycle_type VARCHAR(20) NOT NULL CHECK (cycle_type IN ('ANNUAL', 'SEMI_ANNUAL', 'QUARTERLY', 'PROBATION', 'PROJECT', 'CUSTOM')),
    template_id INTEGER NOT NULL,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'CLOSED', 'CANCELLED')),
    description TEXT,
    started_at DATETIME,
    closed_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (template_id) REFERENCES performance_templates(id)
)""",
    'performance_reviews': """
CREATE TABLE IF NOT EXISTS performance_reviews (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    review_no VARCHAR(32) NOT NULL,
    cycle_id INTEGER NOT NULL,
    template_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    assignment_id INTEGER,
    org_id INTEGER,
    position_id INTEGER,
    manager_employee_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'SELF_EVAL', 'MANAGER_EVAL', 'PARTICIPANT_FEEDBACK', 'PENDING_APPROVAL', 'SHARED', 'COMPLETED', 'CANCELLED')),
    calculated_score REAL,
    overall_score REAL,
    rating_level_id INTEGER,
    override_reason TEXT,
    calibrated_level_id INTEGER,
    self_submitted_at DATETIME,
    manager_submitted_at DATETIME,
    shared_at DATETIME,
    acknowledged_at DATETIME,
    completed_at DATETIME,
    cancelled_at DATETIME,
    cancel_reason TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (cycle_id) REFERENCES performance_cycles(id),
    FOREIGN KEY (template_id) REFERENCES performance_templates(id),
    FOREIGN KEY (employee_id) REFERENCES employees(id)
)""",
    'performance_review_participants': """
CREATE TABLE IF NOT EXISTS performance_review_participants (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    review_id INTEGER NOT NULL,
    participant_employee_id INTEGER NOT NULL,
    role_code VARCHAR(20) NOT NULL CHECK (role_code IN ('PEER', 'MENTOR', 'CUSTOMER', 'MATRIX_MANAGER')),
    status VARCHAR(20) NOT NULL DEFAULT 'REQUESTED' CHECK (status IN ('REQUESTED', 'IN_PROGRESS', 'SUBMITTED', 'DECLINED', 'CANCELLED')),
    requested_at DATETIME,
    due_at DATETIME,
    submitted_at DATETIME,
    decline_reason VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (review_id) REFERENCES performance_reviews(id)
)""",
    'performance_review_items': """
CREATE TABLE IF NOT EXISTS performance_review_items (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    review_id INTEGER NOT NULL,
    section_id INTEGER NOT NULL,
    item_type VARCHAR(20) NOT NULL CHECK (item_type IN ('GOAL', 'COMPETENCY')),
    ref_id INTEGER NOT NULL,
    title_snapshot VARCHAR(200) NOT NULL,
    description_snapshot TEXT,
    target_snapshot REAL,
    actual_snapshot REAL,
    unit_snapshot VARCHAR(32),
    weight REAL NOT NULL DEFAULT 1.0,
    sort_order INTEGER DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (review_id) REFERENCES performance_reviews(id),
    FOREIGN KEY (section_id) REFERENCES performance_template_sections(id)
)""",
    'performance_review_ratings': """
CREATE TABLE IF NOT EXISTS performance_review_ratings (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    review_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    rater_role VARCHAR(20) NOT NULL CHECK (rater_role IN ('SELF', 'MANAGER', 'PARTICIPANT')),
    rater_employee_id INTEGER NOT NULL,
    participant_id INTEGER,
    rating_level_id INTEGER,
    comment TEXT,
    rated_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (review_id) REFERENCES performance_reviews(id),
    FOREIGN KEY (item_id) REFERENCES performance_review_items(id)
)""",
    'performance_feedbacks': """
CREATE TABLE IF NOT EXISTS performance_feedbacks (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    subject_employee_id INTEGER NOT NULL,
    provider_employee_id INTEGER NOT NULL,
    review_id INTEGER,
    feedback_type VARCHAR(20) NOT NULL CHECK (feedback_type IN ('ANYTIME', 'REQUESTED', 'REVIEW')),
    status VARCHAR(20) NOT NULL DEFAULT 'REQUESTED' CHECK (status IN ('REQUESTED', 'SUBMITTED', 'DECLINED')),
    visibility VARCHAR(20) NOT NULL DEFAULT 'PUBLIC' CHECK (visibility IN ('PUBLIC', 'MANAGER_ONLY', 'CONFIDENTIAL')),
    body TEXT,
    requested_by_user_id INTEGER,
    requested_at DATETIME,
    due_date DATETIME,
    submitted_at DATETIME,
    decline_reason VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (review_id) REFERENCES performance_reviews(id)
)""",
    'calibration_sessions': """
CREATE TABLE IF NOT EXISTS calibration_sessions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    session_no VARCHAR(32) NOT NULL,
    cycle_id INTEGER NOT NULL,
    name VARCHAR(120) NOT NULL,
    scope_org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'OPEN', 'SUBMITTED', 'CANCELLED')),
    axis_mode VARCHAR(20) NOT NULL DEFAULT 'PERFORMANCE' CHECK (axis_mode IN ('PERFORMANCE', 'PERFORMANCE_POTENTIAL')),
    facilitator_user_id INTEGER,
    note TEXT,
    opened_at DATETIME,
    submitted_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (cycle_id) REFERENCES performance_cycles(id)
)""",
    'calibration_placements': """
CREATE TABLE IF NOT EXISTS calibration_placements (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL,
    review_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    original_level_id INTEGER NOT NULL,
    calibrated_level_id INTEGER,
    reason TEXT,
    adjusted_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (session_id) REFERENCES calibration_sessions(id),
    FOREIGN KEY (review_id) REFERENCES performance_reviews(id)
)""",
}

#: 索引 DDL（与 generated_schema.sql 同源：业务索引 + 平台自动索引）
INDEX_SQLS: Tuple[str, ...] = (
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_rating_scale_code ON rating_scales(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_rating_scale_status ON rating_scales(status)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_rating_scale_level_score ON rating_scale_levels(tenant_id, scale_id, score)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_rating_scale_level_sort ON rating_scale_levels(tenant_id, scale_id, sort_order)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_goal_no ON goals(tenant_id, goal_no)',
    'CREATE INDEX IF NOT EXISTS idx_goal_owner_period ON goals(owner_type, owner_id, period_start, period_end)',
    'CREATE INDEX IF NOT EXISTS idx_goal_parent ON goals(parent_goal_id)',
    'CREATE INDEX IF NOT EXISTS idx_goal_org_status ON goals(org_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_goal_source ON goals(source_goal_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_template_code ON performance_templates(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_performance_template_status ON performance_templates(status)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_template_section_type ON performance_template_sections(tenant_id, template_id, section_type)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_review_no ON performance_reviews(tenant_id, review_no)',
    'CREATE INDEX IF NOT EXISTS idx_performance_review_cycle_emp_status ON performance_reviews(cycle_id, employee_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_performance_review_manager_status ON performance_reviews(manager_employee_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_performance_review_org_status ON performance_reviews(org_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_performance_review_emp_cycle ON performance_reviews(employee_id, cycle_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_review_participant_role ON performance_review_participants(tenant_id, review_id, participant_employee_id, role_code)',
    'CREATE INDEX IF NOT EXISTS idx_performance_review_participant_review ON performance_review_participants(review_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_review_item_ref ON performance_review_items(tenant_id, review_id, section_id, item_type, ref_id)',
    'CREATE INDEX IF NOT EXISTS idx_performance_review_item_review ON performance_review_items(review_id)',
    'CREATE INDEX IF NOT EXISTS idx_performance_review_item_section ON performance_review_items(section_id)',
    'CREATE INDEX IF NOT EXISTS idx_performance_review_rating_item_role ON performance_review_ratings(item_id, rater_role, participant_id)',
    'CREATE INDEX IF NOT EXISTS idx_performance_review_rating_review ON performance_review_ratings(review_id)',
    'CREATE INDEX IF NOT EXISTS idx_performance_feedback_subject_status ON performance_feedbacks(subject_employee_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_performance_feedback_provider_status ON performance_feedbacks(provider_employee_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_performance_feedback_review ON performance_feedbacks(review_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_calibration_session_no ON calibration_sessions(tenant_id, session_no)',
    'CREATE INDEX IF NOT EXISTS idx_calibration_session_cycle_status ON calibration_sessions(cycle_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_calibration_session_org ON calibration_sessions(scope_org_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_calibration_placement_session_review ON calibration_placements(tenant_id, session_id, review_id)',
    'CREATE INDEX IF NOT EXISTS idx_calibration_placement_session_emp ON calibration_placements(session_id, employee_id)',
    # 部分唯一索引（I1 / 评分幂等；SQLite 表达式/部分索引，YAML 索引语法不覆盖）
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_review_cycle_employee_active "
    "ON performance_reviews(tenant_id, cycle_id, employee_id) WHERE status != 'CANCELLED'",
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_review_rating_unique '
    'ON performance_review_ratings(item_id, rater_role, COALESCE(participant_id, 0))',
)

# ─────────────────────────────────────────────────────────────────────────────
# 2. 枚举组（23 组 perf_*；决策稿 §3.1）
# ─────────────────────────────────────────────────────────────────────────────
NEW_ENUMS: Tuple[Tuple[str, str, Tuple[Tuple[str, str, str], ...]], ...] = (
    ('perf_goal_type', '目标类型', (
        ('STRATEGIC', '战略目标', 'STRATEGIC'),
        ('OPERATIONAL', '运营目标', 'OPERATIONAL'),
        ('PERFORMANCE', '绩效目标', 'PERFORMANCE'),
        ('DEVELOPMENT', '发展目标', 'DEVELOPMENT'),
    )),
    ('perf_goal_owner_type', '目标归属类型', (
        ('ORG', '组织', 'ORG'),
        ('POSITION', '岗位', 'POSITION'),
        ('EMPLOYEE', '员工', 'EMPLOYEE'),
    )),
    ('perf_goal_status', '目标状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('ACTIVE', '进行中', 'ACTIVE'),
        ('AT_RISK', '有风险', 'AT_RISK'),
        ('ACHIEVED', '已达成', 'ACHIEVED'),
        ('CANCELLED', '已取消', 'CANCELLED'),
    )),
    ('perf_goal_visibility', '目标可见性', (
        ('PRIVATE', '仅本人', 'PRIVATE'),
        ('ORG_TREE', '组织树可见', 'ORG_TREE'),
        ('COMPANY', '全员可见', 'COMPANY'),
    )),
    ('perf_goal_source_type', '目标来源类型', (
        ('SELF', '本人创建', 'SELF'),
        ('MANAGER', '经理分配', 'MANAGER'),
        ('ORG', '组织下达', 'ORG'),
        ('CASCADE', '级联复制', 'CASCADE'),
    )),
    ('perf_progress_direction', '进度方向', (
        ('INCREASE', '越高越好', 'INCREASE'),
        ('DECREASE', '越低越好', 'DECREASE'),
    )),
    ('perf_scale_band_code', '量表校准分组', (
        ('LOW', '低档', 'LOW'),
        ('MID', '中档', 'MID'),
        ('HIGH', '高档', 'HIGH'),
    )),
    ('perf_template_status', '模板状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('ACTIVE', '启用', 'ACTIVE'),
        ('ARCHIVED', '已归档', 'ARCHIVED'),
    )),
    ('perf_template_type', '模板类型', (
        ('ANNUAL', '年度', 'ANNUAL'),
        ('SEMI_ANNUAL', '半年度', 'SEMI_ANNUAL'),
        ('QUARTERLY', '季度', 'QUARTERLY'),
        ('PROBATION', '试用期', 'PROBATION'),
        ('PROJECT', '项目', 'PROJECT'),
        ('CUSTOM', '自定义', 'CUSTOM'),
    )),
    ('perf_section_type', '模板分区类型', (
        ('GOAL', '目标', 'GOAL'),
        ('COMPETENCY', '能力', 'COMPETENCY'),
        ('SUMMARY', '总体评语', 'SUMMARY'),
    )),
    ('perf_calc_method', '计分方式', (
        ('WEIGHTED_AVERAGE', '加权平均', 'WEIGHTED_AVERAGE'),
        ('MANUAL', '手动给分', 'MANUAL'),
    )),
    ('perf_cycle_status', '周期状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('ACTIVE', '进行中', 'ACTIVE'),
        ('CLOSED', '已关闭', 'CLOSED'),
        ('CANCELLED', '已取消', 'CANCELLED'),
    )),
    ('perf_review_status', '评审状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('SELF_EVAL', '自评中', 'SELF_EVAL'),
        ('MANAGER_EVAL', '经理评估', 'MANAGER_EVAL'),
        ('PARTICIPANT_FEEDBACK', '360 反馈', 'PARTICIPANT_FEEDBACK'),
        ('PENDING_APPROVAL', '待审批', 'PENDING_APPROVAL'),
        ('SHARED', '已共享', 'SHARED'),
        ('COMPLETED', '已完成', 'COMPLETED'),
        ('CANCELLED', '已取消', 'CANCELLED'),
    )),
    ('perf_participant_status', '参与者状态', (
        ('REQUESTED', '已请求', 'REQUESTED'),
        ('IN_PROGRESS', '进行中', 'IN_PROGRESS'),
        ('SUBMITTED', '已提交', 'SUBMITTED'),
        ('DECLINED', '已拒绝', 'DECLINED'),
        ('CANCELLED', '已取消', 'CANCELLED'),
    )),
    ('perf_participant_role', '参与者角色', (
        ('PEER', '同事', 'PEER'),
        ('MENTOR', '导师', 'MENTOR'),
        ('CUSTOMER', '客户', 'CUSTOMER'),
        ('MATRIX_MANAGER', '矩阵经理', 'MATRIX_MANAGER'),
    )),
    ('perf_item_type', '评审项类型', (
        ('GOAL', '目标', 'GOAL'),
        ('COMPETENCY', '能力', 'COMPETENCY'),
    )),
    ('perf_rater_role', '评分角色', (
        ('SELF', '自评', 'SELF'),
        ('MANAGER', '经理评估', 'MANAGER'),
        ('PARTICIPANT', '参与者', 'PARTICIPANT'),
    )),
    ('perf_feedback_type', '反馈类型', (
        ('ANYTIME', '随时反馈', 'ANYTIME'),
        ('REQUESTED', '请求反馈', 'REQUESTED'),
        ('REVIEW', '评审反馈', 'REVIEW'),
    )),
    ('perf_feedback_status', '反馈状态', (
        ('REQUESTED', '已请求', 'REQUESTED'),
        ('SUBMITTED', '已提交', 'SUBMITTED'),
        ('DECLINED', '已拒绝', 'DECLINED'),
    )),
    ('perf_feedback_visibility', '反馈可见性', (
        ('PUBLIC', '公开', 'PUBLIC'),
        ('MANAGER_ONLY', '仅经理', 'MANAGER_ONLY'),
        ('CONFIDENTIAL', '机密', 'CONFIDENTIAL'),
    )),
    ('perf_calibration_status', '校准场次状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('OPEN', '进行中', 'OPEN'),
        ('SUBMITTED', '已提交', 'SUBMITTED'),
        ('CANCELLED', '已取消', 'CANCELLED'),
    )),
    ('perf_calibration_axis_mode', '校准轴模式', (
        ('PERFORMANCE', '绩效', 'PERFORMANCE'),
        ('PERFORMANCE_POTENTIAL', '绩效-潜力', 'PERFORMANCE_POTENTIAL'),
    )),
    ('perf_overall_rating_source', '最终评级来源', (
        ('CALCULATED', '系统计算', 'CALCULATED'),
        ('MANUAL', '手动给分', 'MANUAL'),
        ('OVERRIDE', '手动覆盖', 'OVERRIDE'),
    )),
)

# ─────────────────────────────────────────────────────────────────────────────
# 3. 权限镜像（声明位置 = BO YAML seeds.permissions；此处只落库镜像）
# ─────────────────────────────────────────────────────────────────────────────
PERMISSION_SEED: Tuple[Tuple[str, str, str], ...] = (
    ('goal:cascade', '级联复制目标', 'goal.yaml'),
    ('goal:manage_org', '维护组织/岗位目标', 'goal.yaml'),
    ('performance_cycle:start', '启动评估周期', 'performance_cycle.yaml'),
    ('performance_cycle:close', '关闭评估周期', 'performance_cycle.yaml'),
    ('performance_review:start', '启动绩效评审', 'performance_review.yaml'),
    ('performance_review:submit_self', '提交自评', 'performance_review.yaml'),
    ('performance_review:submit_manager', '提交经理评估', 'performance_review.yaml'),
    ('performance_review:acknowledge', '确认共享评审', 'performance_review.yaml'),
    ('performance_review:request_participant', '请求 360 参与者反馈', 'performance_review.yaml'),
    ('performance_review:approve', '审批绩效评审', 'performance_review.yaml'),
    ('performance_review:cancel', '取消绩效评审', 'performance_review.yaml'),
    ('performance_review:reopen', '重开绩效评审', 'performance_review.yaml'),
    ('performance_review:transfer_manager', '转移评审经理', 'performance_review.yaml'),
    ('performance_review:override_score', '覆盖评审分数', 'performance_review.yaml'),
    ('performance_feedback:read_confidential', '查看机密反馈', 'performance_feedback.yaml'),
    ('calibration_session:manage', '管理校准场次', 'calibration_session.yaml'),
    ('performance_result:read', '读取绩效结果契约', '__route__'),
)

# ─────────────────────────────────────────────────────────────────────────────
# 4. 编号序列（3 条）
# ─────────────────────────────────────────────────────────────────────────────
SEQUENCES: Tuple[Tuple[str, str, str, str, int, str, str], ...] = (
    ('GOAL', '目标编号', 'GOAL-{SEQ:5}', 'created_at', 1, 'error',
     '目标编号：GOAL-5 位流水'),
    ('PR', '绩效评审编号', 'PR-{SEQ:5}', 'created_at', 1, 'error',
     '绩效评审编号：PR-5 位流水'),
    ('CAL', '校准场次编号', 'CAL-{SEQ:5}', 'created_at', 1, 'error',
     '校准场次编号：CAL-5 位流水'),
)

# ─────────────────────────────────────────────────────────────────────────────
# 5. 参考量表种子 SCALE_1_5
# ─────────────────────────────────────────────────────────────────────────────
SCALE_SEED = {
    'code': 'SCALE_1_5',
    'name': '五级评分量表',
    'description': '1–5 级绩效评分量表（LOW=1–2 / MID=3 / HIGH=4–5）',
    'levels': (
        (1.0, '需改进', 'LOW', 1),
        (2.0, '部分符合', 'LOW', 2),
        (3.0, '符合预期', 'MID', 3),
        (4.0, '超出预期', 'HIGH', 4),
        (5.0, '卓越', 'HIGH', 5),
    ),
}

# ─────────────────────────────────────────────────────────────────────────────
# 6. 菜单（D14：5 个管理端入口；我的绩效走自助路由）
# ─────────────────────────────────────────────────────────────────────────────
MENUS: Tuple[Dict[str, Any], ...] = (
    {
        'menu_code': 'performance-goals',
        'menu_name': '目标管理',
        'menu_path': '/object/goal',
        'page_type': 'object_list',
        'object_types': json.dumps(['goal'], ensure_ascii=False),
        'primary_object_type': 'goal',
        'required_permissions': json.dumps(['goal:read']),
        'icon': 'Aim',
        'description': '组织/岗位/员工统一目标管理',
        'sort_order': 660,
    },
    {
        'menu_code': 'performance-my-goals',
        'menu_name': '我的目标',
        'menu_path': '/self-service/goals',
        'page_type': 'custom_page',
        'object_types': json.dumps(['goal'], ensure_ascii=False),
        'primary_object_type': 'goal',
        'required_permissions': json.dumps(['goal:read']),
        'icon': 'Star',
        'description': '员工自助：我的目标与进度',
        'sort_order': 661,
    },
    {
        'menu_code': 'performance-setup',
        'menu_name': '绩效管理·周期与模板',
        'menu_path': '/hr-core/performance/setup',
        'page_type': 'custom_page',
        'object_types': json.dumps(
            ['performance_cycle', 'performance_template',
             'performance_template_section'], ensure_ascii=False),
        'primary_object_type': 'performance_cycle',
        'required_permissions': json.dumps(['performance_cycle:read']),
        'icon': 'Setting',
        'description': '评估周期、模板与分区配置',
        'sort_order': 662,
    },
    {
        'menu_code': 'performance-reviews',
        'menu_name': '绩效管理·评审',
        'menu_path': '/object/performance_review',
        'page_type': 'object_list',
        'object_types': json.dumps(
            ['performance_review', 'performance_feedback'], ensure_ascii=False),
        'primary_object_type': 'performance_review',
        'required_permissions': json.dumps(['performance_review:read']),
        'icon': 'EditPen',
        'description': '员工绩效评审与反馈',
        'sort_order': 663,
    },
    {
        'menu_code': 'performance-calibration',
        'menu_name': '绩效管理·校准',
        'menu_path': '/object/calibration_session',
        'page_type': 'object_list',
        'object_types': json.dumps(
            ['calibration_session', 'calibration_placement'], ensure_ascii=False),
        'primary_object_type': 'calibration_session',
        'required_permissions': json.dumps(['calibration_session:manage']),
        'icon': 'TrendCharts',
        'description': '绩效评级校准场次与明细',
        'sort_order': 664,
    },
)

#: tasks.task_kind CHECK 扩展（既有 14 作业值 + 5 个评审投影值）
TASK_KIND_SEED_VALUES: Tuple[Tuple[str, str], ...] = (
    ('SELF_EVAL', '自评'),
    ('MANAGER_EVAL', '经理评估'),
    ('PARTICIPANT_FEEDBACK', '参与者反馈'),
    ('EMPLOYEE_ACK', '员工确认'),
    ('APPROVAL', '评审审批'),
)
TASK_KIND_ALLOWED: Tuple[str, ...] = (
    'wms_pick', 'wms_putaway', 'wms_replenish', 'wms_move', 'wms_stage', 'wms_pack',
    'production_operation', 'vas_operation', 'wms_inspection', 'wms_count',
    'acceptance', 'data_collection', 'service_visit', 'asset_operation',
    'SELF_EVAL', 'MANAGER_EVAL', 'PARTICIPANT_FEEDBACK', 'EMPLOYEE_ACK', 'APPROVAL',
)

TABLE_NAMES: Tuple[str, ...] = (
    'rating_scales', 'rating_scale_levels', 'goals',
    'performance_templates', 'performance_template_sections',
    'performance_cycles', 'performance_reviews',
    'performance_review_participants', 'performance_review_items',
    'performance_review_ratings', 'performance_feedbacks',
    'calibration_sessions', 'calibration_placements',
)


# ─────────────────────────────────────────────────────────────────────────────
# 迁移动作
# ─────────────────────────────────────────────────────────────────────────────
def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return _ms_has_table(conn, name)


def _create_tables(conn: sqlite3.Connection) -> None:
    for table in TABLE_NAMES:
        conn.execute(TABLE_DDL[table])
    for statement in INDEX_SQLS:
        conn.execute(statement)
    print('  + CREATE TABLE %d 张 / INDEX %d 条'
          % (len(TABLE_NAMES), len(INDEX_SQLS)))


def _do_enums(conn: sqlite3.Connection) -> None:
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
                "CURRENT_TIMESTAMP)" % ENUM_TYPE_TABLE,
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
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
                "CURRENT_TIMESTAMP)" % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order))


def _do_task_kind_enum(conn: sqlite3.Connection) -> None:
    """向既有枚举组 task_kind 追加 5 个评审投影值（幂等）。"""
    if not (_has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE)):
        return
    if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        ('task_kind',)).fetchone():
        return
    row = conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id='task_kind'"
        % ENUM_VALUE_TABLE).fetchone()
    sort_order = int(row[0] or 0)
    for code, name in TASK_KIND_SEED_VALUES:
        if conn.execute(
                'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                ('task_kind', code)).fetchone():
            continue
        sort_order += 1
        conn.execute(
            'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
            "is_active, is_system, created_at) VALUES ('task_kind', ?, ?, ?, ?, 1, 0, "
            "CURRENT_TIMESTAMP)" % ENUM_VALUE_TABLE,
            (code, name, code, sort_order))


def _do_permissions(conn: sqlite3.Connection) -> None:
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] permissions 不存在')
        return
    for code, name, _source in PERMISSION_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                        (code,)).fetchone():
            continue
        conn.execute('INSERT INTO %s (code, name) VALUES (?, ?)' % PERMISSION_TABLE,
                     (code, name))


def _do_sequences(conn: sqlite3.Connection) -> None:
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
            continue
        conn.execute(
            'INSERT INTO %s (code, name, pattern, scope_fields, date_field, '
            ' start_value, on_exhaust, preview, status, description, created_at) '
            "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, CURRENT_TIMESTAMP)"
            % SEQUENCE_TABLE,
            (code, name, pattern, date_field, start_value, on_exhaust, desc))


def _do_scale_seed(conn: sqlite3.Connection) -> None:
    row = conn.execute(
        'SELECT id FROM rating_scales WHERE tenant_id=? AND code=?',
        (TENANT_ID, SCALE_SEED['code'])).fetchone()
    if row:
        scale_id = int(row[0])
    else:
        cur = conn.execute(
            'INSERT INTO rating_scales (code, name, description, status, '
            "created_at, updated_at, tenant_id) VALUES (?, ?, ?, 'active', "
            "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, ?)",
            (SCALE_SEED['code'], SCALE_SEED['name'], SCALE_SEED['description'],
             TENANT_ID))
        scale_id = int(cur.lastrowid)
    for score, label, band_code, sort_order in SCALE_SEED['levels']:
        if conn.execute(
                'SELECT 1 FROM rating_scale_levels WHERE tenant_id=? AND scale_id=? '
                'AND score=?', (TENANT_ID, scale_id, score)).fetchone():
            continue
        conn.execute(
            'INSERT INTO rating_scale_levels (scale_id, score, label, band_code, '
            "sort_order, created_at, updated_at, tenant_id) VALUES (?, ?, ?, ?, ?, "
            "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, ?)",
            (scale_id, score, label, band_code, sort_order, TENANT_ID))


def _upsert_menu(conn: sqlite3.Connection, row: Dict[str, Any]) -> None:
    exists = conn.execute('SELECT 1 FROM %s WHERE menu_code=?' % MENU_TABLE,
                          (row['menu_code'],)).fetchone()
    if exists:
        conn.execute(
            'UPDATE menus SET menu_name=?, menu_path=?, page_type=?, object_types=?, '
            'primary_object_type=?, required_permissions=?, icon=?, description=?, '
            'sort_order=?, is_active=1, parent_menu=? WHERE menu_code=?',
            (row['menu_name'], row['menu_path'], row['page_type'], row['object_types'],
             row['primary_object_type'], row['required_permissions'], row['icon'],
             row['description'], row['sort_order'], GROUP_CODE, row['menu_code']))
        return
    conn.execute(
        'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, object_types, '
        'primary_object_type, required_permissions, parent_menu, icon, description, '
        'sort_order, is_active, show_in_sidebar, auto_generated) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, 0)",
        (row['menu_code'], row['menu_name'], row['menu_path'], row['page_type'],
         row['object_types'], row['primary_object_type'], row['required_permissions'],
         GROUP_CODE, row['icon'], row['description'], row['sort_order']))


def _upsert_menu_permission(conn: sqlite3.Connection, row: Dict[str, Any]) -> None:
    exists = conn.execute(
        'SELECT 1 FROM %s WHERE menu_code=?' % MENU_PERMISSION_TABLE,
        (row['menu_code'],)).fetchone()
    if exists:
        conn.execute(
            'UPDATE menu_permissions SET menu_name=?, menu_path=?, '
            'required_permissions=?, parent_menu=?, icon=?, sort_order=?, is_active=1 '
            'WHERE menu_code=?',
            (row['menu_name'], row['menu_path'], row['required_permissions'],
             GROUP_CODE, row['icon'], row['sort_order'], row['menu_code']))
        return
    conn.execute(
        'INSERT INTO menu_permissions (menu_code, menu_name, menu_path, '
        'required_permissions, parent_menu, icon, sort_order, is_active) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 1)',
        (row['menu_code'], row['menu_name'], row['menu_path'],
         row['required_permissions'], GROUP_CODE, row['icon'], row['sort_order']))


def _do_menus(conn: sqlite3.Connection) -> None:
    for table in (MENU_TABLE, MENU_PERMISSION_TABLE):
        if not _has_table(conn, table):
            print('  - [SKIP] %s 不存在' % table)
            return
    for row in MENUS:
        _upsert_menu(conn, row)
        _upsert_menu_permission(conn, row)


def migrate_conn(conn: sqlite3.Connection) -> bool:
    """在已打开连接上建表/播种（内存库 / 测试用；事务由调用方控制）。"""
    _create_tables(conn)
    _do_enums(conn)
    _do_task_kind_enum(conn)
    _do_permissions(conn)
    _do_sequences(conn)
    _do_scale_seed(conn)
    _do_menus(conn)
    return True


def _extend_task_kind_check(db_path) -> None:
    """放宽 tasks.task_kind CHECK 以容纳 5 个评审投影值（幂等）。"""
    task_sql = _ms_table_sql_file(str(db_path), 'tasks')
    if not task_sql or 'SELF_EVAL' in task_sql:
        return
    from meta.core.schema_generator import rebuild_table_with_checks
    rebuild_table_with_checks(str(db_path), 'tasks',
                              {'task_kind': list(TASK_KIND_ALLOWED)})


def migrate(db_path, skip_backup=False) -> bool:
    # skip_backup: MigrationRunner 已统一备份
    path = Path(db_path)
    if not path.exists():
        print('[v596] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v596] 开始: HCM 绩效与目标 13 表 + 枚举/权限/序列/量表/菜单')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v596] 迁移提交完成')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _extend_task_kind_check(str(path))
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems: List[str] = []
        for table in TABLE_NAMES:
            if not _has_table(conn, table):
                problems.append('缺表: %s' % table)
        if problems:
            print('[v596 verify] 失败:')
            for item in problems:
                print('  ! %s' % item)
            return False

        # 枚举组计数与值域
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _name, values in NEW_ENUMS:
                if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                                    (enum_type_id,)).fetchone():
                    problems.append('缺枚举组: %s' % enum_type_id)
                    continue
                codes = {row[0] for row in conn.execute(
                    'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                    (enum_type_id,))}
                expected = {code for code, _n, _e in values}
                if not expected <= codes:
                    problems.append('枚举值缺失: %s %s'
                                    % (enum_type_id, sorted(expected - codes)))

        # 3 序列
        if _has_table(conn, SEQUENCE_TABLE):
            for code, *_rest in SEQUENCES:
                if not conn.execute('SELECT 1 FROM %s WHERE code=?' % SEQUENCE_TABLE,
                                    (code,)).fetchone():
                    problems.append('缺编号序列: %s' % code)

        # SCALE_1_5 五档
        scale = conn.execute(
            'SELECT id FROM rating_scales WHERE tenant_id=? AND code=?',
            (TENANT_ID, SCALE_SEED['code'])).fetchone()
        if not scale:
            problems.append('缺参考量表: %s' % SCALE_SEED['code'])
        else:
            count = conn.execute(
                'SELECT COUNT(*) FROM rating_scale_levels WHERE scale_id=?',
                (scale[0],)).fetchone()[0]
            if int(count) != len(SCALE_SEED['levels']):
                problems.append('参考量表档位数应为 %d，实为 %d'
                                % (len(SCALE_SEED['levels']), count))

        # 自定义权限码
        if _has_table(conn, PERMISSION_TABLE):
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM %s' % PERMISSION_TABLE)}
            missing = [code for code, _n, _s in PERMISSION_SEED if code not in codes]
            if missing:
                problems.append('缺权限码: %s' % ', '.join(missing))

        # 菜单 + 无孤儿 menu_permissions
        if _has_table(conn, MENU_TABLE):
            for row in MENUS:
                menu = conn.execute(
                    'SELECT parent_menu, is_active FROM menus WHERE menu_code=?',
                    (row['menu_code'],)).fetchone()
                if not menu:
                    problems.append('缺菜单: %s' % row['menu_code'])
                elif menu[0] != GROUP_CODE:
                    problems.append('%s 父菜单应为 %s，实为 %s'
                                    % (row['menu_code'], GROUP_CODE, menu[0]))
            if _has_table(conn, MENU_PERMISSION_TABLE):
                orphans = [r[0] for r in conn.execute(
                    'SELECT menu_code FROM %s WHERE menu_code NOT IN '
                    '(SELECT menu_code FROM menus)' % MENU_PERMISSION_TABLE)]
                if orphans:
                    problems.append('孤儿菜单权限: %s' % ', '.join(orphans))

        # tasks.task_kind CHECK 已放宽（含 5 个评审投影值）
        task_sql = _ms_table_sql(conn, 'tasks')
        if 'SELF_EVAL' not in task_sql:
            problems.append('tasks.task_kind CHECK 未包含 SELF_EVAL 等评审投影值')

        # 审批元数据（唯一真源：performance_review.yaml approval 声明）
        try:
            from meta.core.approval_meta_loader import get_approval_meta
            meta = get_approval_meta('performance_review')
            if meta.get('table') != 'performance_reviews':
                problems.append('审批元数据未注册: performance_review')
        except Exception as exc:  # noqa: BLE001
            problems.append('审批元数据读取失败: %s' % exc)

        if problems:
            print('[v596 verify] 失败:')
            for item in problems:
                print('  ! %s' % item)
            return False
        print('[v596 verify] 通过')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v596 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        existing = [t for t in TABLE_NAMES if _has_table(conn, t)]
        non_empty = []
        seed_scale_id = None
        if _has_table(conn, 'rating_scales'):
            row = conn.execute(
                'SELECT id FROM rating_scales WHERE tenant_id=? AND code=?',
                (TENANT_ID, SCALE_SEED['code'])).fetchone()
            seed_scale_id = int(row[0]) if row else None
        for table in existing:
            count = conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
            if int(count) > 0:
                if table == 'rating_scales':
                    extra = conn.execute(
                        'SELECT COUNT(*) FROM rating_scales WHERE NOT (tenant_id=? '
                        "AND code=?)", (TENANT_ID, SCALE_SEED['code'])).fetchone()[0]
                    if int(extra) == 0:
                        continue
                if table == 'rating_scale_levels' and seed_scale_id is not None:
                    extra = conn.execute(
                        'SELECT COUNT(*) FROM rating_scale_levels WHERE scale_id != ?',
                        (seed_scale_id,)).fetchone()[0]
                    if int(extra) == 0:
                        continue
                non_empty.append('%s(%d)' % (table, int(count)))
        if non_empty:
            print('[v596 rollback] 拒绝: 表非空: %s' % ', '.join(non_empty))
            return False
        conn.execute('BEGIN IMMEDIATE')
        if seed_scale_id is not None:
            conn.execute('DELETE FROM rating_scale_levels WHERE scale_id=?',
                         (seed_scale_id,))
            conn.execute('DELETE FROM rating_scales WHERE id=?', (seed_scale_id,))
        for statement in reversed(INDEX_SQLS):
            conn.execute(statement.replace('CREATE UNIQUE INDEX IF NOT EXISTS',
                                           'DROP INDEX IF EXISTS')
                         .replace('CREATE INDEX IF NOT EXISTS', 'DROP INDEX IF EXISTS')
                         .split(' ON ', 1)[0])
        for table in reversed(existing):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _name, _values in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                             (enum_type_id,))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _name, _values in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                             (enum_type_id,))
        if _has_table(conn, SEQUENCE_TABLE):
            for code, *_rest in SEQUENCES:
                conn.execute('DELETE FROM %s WHERE code=?' % SEQUENCE_TABLE, (code,))
        if _has_table(conn, PERMISSION_TABLE):
            for code, _name, _source in PERMISSION_SEED:
                conn.execute('DELETE FROM %s WHERE code=?' % PERMISSION_TABLE,
                             (code,))
        if _has_table(conn, MENU_PERMISSION_TABLE):
            codes = [row['menu_code'] for row in MENUS]
            placeholders = ', '.join('?' for _ in codes)
            conn.execute('DELETE FROM %s WHERE menu_code IN (%s)'
                         % (MENU_PERMISSION_TABLE, placeholders), codes)
        if _has_table(conn, MENU_TABLE):
            codes = [row['menu_code'] for row in MENUS]
            placeholders = ', '.join('?' for _ in codes)
            conn.execute('DELETE FROM menus WHERE menu_code IN (%s)' % placeholders,
                         codes)
        conn.commit()
        print('[v596 rollback] 已回滚')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


TABLE_DDL = _ms_ddl(TABLE_DDL)


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
