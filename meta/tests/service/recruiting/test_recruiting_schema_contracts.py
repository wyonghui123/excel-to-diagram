# -*- coding: utf-8 -*-
"""[B2-T9] 招聘 ATS 7 个 BO YAML 契约（纯静态断言，不连库、不依赖生成产物）。

依据: docs/specs/spec-hcm-recruiting-b2-2026-12-13.md
  §2.2–§2.6.1 对象字段 / §2.7 契约表 / §2.8 枚举 / §5.1 权限 / §6.1 种子与索引 /
  §12.1 v1.3 十列增量 / §12.4 DDL 片段

覆盖:
  · 7 文件 ↔ 表名一一对应，顶层元数据键齐（display_name_field/semantics/
    tenancy/aspects/deletion_policy/audit/generic_api_mode/ui 三态）
  · candidate = full + category_config；其余 = read_only
  · org_scope：5 个主对象声明、2 个子表不声明（子表归属由 parent 派生）
  · 编号 4 个（RQ/CD/JA/OF）+ 3 个无编号
  · 12 条业务索引名称/列/唯一性与 §6.1 一致
  · 状态机：需求 7 / 面试 3 / Offer 8；job_application 无 transitions
  · 枚举 10 个落地型 + 7 个 CHECK-only + 1 个复用（employment_type）；
    所有 enum 字段带 value_help.source
  · 权限码 21 条精确集合（§5.1）；approval 只挂需求与 Offer
  · v1.3 十列增量逐列类型/必填/长度
  · offers 不落 approval_instance_id（审批实例在 offer_revisions）

注: 不校验颜色/文案，避免把文案改动变成测试失败。
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[4]

BO_TABLES = {
    'recruiting_requisition': 'recruiting_requisitions',
    'candidate': 'candidates',
    'job_application': 'job_applications',
    'interview': 'interviews',
    'interview_participants': 'interview_participants',
    'offer': 'offers',
    'offer_revisions': 'offer_revisions',
}

#: 子表 → 父对象（§2.7；子表不声明 org_scope，菜单不建）
CHILD_PARENTS = {
    'interview_participants': ('interview', 'interview_id'),
    'offer_revisions': ('offer', 'offer_id'),
}

TOP_BOS = tuple(bo for bo in BO_TABLES if bo not in CHILD_PARENTS)

NUMBERING = {
    'recruiting_requisition': ('requisition_no', 'created_at', 'RQ'),
    'candidate': ('candidate_no', 'created_at', 'CD'),
    'job_application': ('application_no', 'applied_at', 'JA'),
    'offer': ('offer_no', 'issued_at', 'OF'),
}

#: 12 条业务索引（§6.1 步 2）：name → (fields, unique)
BUSINESS_INDEXES = {
    'idx_recruiting_requisition_status': (['status'], False),
    'ux_candidate_phone': (['phone'], True),
    'idx_job_application_active': (
        ['candidate_id', 'requisition_id', 'stage'], False),
    'idx_job_application_stage': (['stage'], False),
    'ux_job_application_attempt': (
        ['candidate_id', 'requisition_id', 'attempt_no'], True),
    'idx_job_application_batch': (['batch_code'], False),
    'ux_interview_application_round': (['application_id', 'round_no'], True),
    'idx_interview_scheduled_start': (['scheduled_start'], False),
    'ux_interview_participant': (['interview_id', 'interviewer_id'], True),
    'ux_offer_application': (['application_id'], True),
    'ux_offer_hire_employee': (['hire_employee_id'], True),
    'ux_offer_revision': (['offer_id', 'revision_no'], True),
}

#: §2.8 落枚举表的 10 个类型
LANDED_ENUM_TYPES = {
    'recruiting_requisition_status',
    'recruiting_requisition_type',
    'job_application_stage',
    'application_reject_reason',
    'interview_status',
    'offer_status',
    'offer_decline_reason',
    'offer_withdraw_reason',
    'candidate_source_channel',
    'interview_mode',
}

#: 复用平台既有枚举（不新建枚举类型，直接引用 employment_type）
REUSED_ENUM_TYPES = {'employment_type'}

#: VARCHAR + CHECK（不进枚举表，避免枚举膨胀）
CHECK_ONLY_ENUM_TYPES = {
    'requisition_priority',
    'candidate_gender',
    'candidate_consent_scope',
    'interviewer_recommendation',
    'interview_cancel_reason',
    'interview_participant_role',
    'offer_responded_via',
}

#: §5.1 动作权限码（21 条，精确集合，不许增删）
EXPECTED_PERMISSIONS = {
    'recruiting_requisition': {
        'recruiting_requisition:submit', 'recruiting_requisition:hold',
        'recruiting_requisition:resume', 'recruiting_requisition:close',
        'recruiting_requisition:cancel', 'recruiting_requisition:approve',
        'recruiting_requisition:reject',
    },
    'candidate': {'candidate:purge'},
    'job_application': {'job_application:move_stage', 'job_application:reject'},
    'interview': {'interview:schedule', 'interview:submit_feedback',
                  'interview:close'},
    'interview_participants': {'interview:submit_feedback'},
    'offer': {
        'offer:issue', 'offer:submit', 'offer:revise', 'offer:accept',
        'offer:decline', 'offer:withdraw', 'offer:approve', 'offer:reject',
    },
    'offer_revisions': set(),
}

#: 状态机动作（§2.7）
EXPECTED_TRANSITIONS = {
    'recruiting_requisition': {'submit', 'approve', 'reject', 'hold',
                               'resume', 'close', 'cancel'},
    'interview': {'submit_feedback', 'cancel', 'no_show'},
    'offer': {'submit', 'approve', 'reject', 'revise', 'accept', 'decline',
              'withdraw', 'expire'},
    'job_application': set(),
    'candidate': set(),
    'interview_participants': set(),
    'offer_revisions': set(),
}

#: §12.1 v1.3 十列增量: bo → {field: (type, required, max_length)}
V13_NEW_COLUMNS = {
    'candidate': {
        'email_key_hash': ('string', False, 64),
        'id_card_hash': ('string', False, 64),
        'duplicate_of_candidate_id': ('integer', False, None),
        'anonymized_at': ('datetime', False, None),
    },
    'job_application': {
        'attempt_no': ('integer', True, None),
        'batch_code': ('string', False, 40),
    },
    'interview': {
        'location': ('string', False, 200),
        'cancel_reason_code': ('string', False, 30),
        'reschedule_count': ('integer', True, None),
    },
    'offer': {
        'template_code': ('string', False, 40),
    },
}


def load_bo(name):
    return yaml.safe_load(
        (ROOT / 'meta' / 'schemas' / ('%s.yaml' % name)).read_text(encoding='utf-8'))


def fields_by_id(data):
    return {field['id']: field for field in data.get('fields') or []}


def collect_permissions(data):
    """transitions / action_runtime / approval 三处声明的权限码统一成 `<bo>:<action>`。"""
    codes = set()

    def add(raw):
        if not raw:
            return
        text = str(raw).strip()
        if ':' in text:
            codes.add(text)
        elif '.' in text:
            bo, _, action = text.partition('.')
            codes.add('%s:%s' % (bo, action))
        # 纯动作名（无命名空间）不计入权限码集合

    for transition in data.get('transitions') or []:
        add(transition.get('permission'))
    for action in data.get('action_runtime') or []:
        add(action.get('permission'))
    approval = data.get('approval') or {}
    add(approval.get('approve_permission'))
    for raw in (approval.get('decision_actions') or {}).values():
        add(raw)
    return codes


def test_七个文件与表名一一对应():
    for bo, table in BO_TABLES.items():
        assert (ROOT / 'meta' / 'schemas' / ('%s.yaml' % bo)).exists(), bo
        assert load_bo(bo)['table_name'] == table


def test_顶层元数据键齐():
    required = {'id', 'name', 'table_name', 'description', 'display_name_field',
                'tenancy', 'aspects', 'semantics', 'deletion_policy', 'audit',
                'generic_api_mode', 'fields'}
    for bo in BO_TABLES:
        data = load_bo(bo)
        missing = required - set(data.keys())
        assert not missing, '%s 缺顶层键: %s' % (bo, missing)
        assert data['id'] == bo
        assert data['tenancy'] == 'tenant'
        assert data['aspects'] == ['audit_aspect']
        assert data['deletion_policy']['mode'] == 'restrict'
        assert data['audit']['enabled'] is True
        assert data['display_name_field'], bo
        assert data['semantics']['meaning'], bo
        assert data['semantics']['display_name_field'] == data['display_name_field']
        # ui 三态（list/form/detail）齐
        ui = data['ui_view_config']
        for part in ('list', 'form', 'detail'):
            assert part in ui, '%s ui_view_config 缺 %s' % (bo, part)


def test_通用API模式_candidate_full其余read_only():
    for bo in BO_TABLES:
        expected = 'full' if bo == 'candidate' else 'read_only'
        assert load_bo(bo)['generic_api_mode'] == expected, bo


def test_组织范围_主对象声明子表不声明():
    for bo in TOP_BOS:
        scope = load_bo(bo)['org_scope']
        assert scope['mode'] in ('direct', 'global'), bo
        if scope['mode'] == 'direct':
            assert scope.get('field'), bo
            assert scope.get('write_check') is True, bo
    for bo in CHILD_PARENTS:
        assert 'org_scope' not in load_bo(bo), '%s 子表不得声明 org_scope' % bo


def test_候选人为全局范围():
    scope = load_bo('candidate')['org_scope']
    assert scope == {'mode': 'global'}


def test_子表父子关系与挂载():
    for child, (parent, parent_field) in CHILD_PARENTS.items():
        data = load_bo(child)
        assert data['parent_object'] == parent
        assert data['hierarchy'] == {'enabled': True, 'parent_field': parent_field}
        assert data['ui_view_config']['skip_auto_menu'] is True

        parent_data = load_bo(parent)
        sections = parent_data['ui_view_config']['detail']['child_sections']
        matched = [s for s in sections if s['child_object'] == child]
        assert matched, '%s 未在 %s child_sections 挂载' % (child, parent)
        assert matched[0]['enableAutoCrud'] is False
        assert matched[0]['rowMutability'] == 'readonly'
        assert matched[0]['useMetaList'] is True


def test_主对象建菜单():
    for bo in TOP_BOS:
        assert load_bo(bo)['ui_view_config']['skip_auto_menu'] is False, bo


def test_编号四个对象与三处无编号():
    for bo, (no_field, date_field, code) in NUMBERING.items():
        numbering = load_bo(bo)['numbering']
        assert numbering['no_field'] == no_field, bo
        assert numbering['date_field'] == date_field, bo
        assert numbering['type_table'] == 'type_definitions', bo
        assert numbering['fallback_sequence_code'] == code, bo
    for bo in ('interview', 'interview_participants', 'offer_revisions'):
        assert not load_bo(bo).get('numbering'), '%s 不应声明 numbering' % bo


def test_十二条业务索引():
    found = {}
    for bo in BO_TABLES:
        for index in load_bo(bo).get('indexes') or []:
            assert index['name'] not in found, index['name']
            found[index['name']] = (bo, index['fields'], bool(index.get('unique')))

    assert len(found) == len(BUSINESS_INDEXES) == 12
    for name, (fields, unique) in BUSINESS_INDEXES.items():
        assert name in found, '缺索引 %s' % name
        _bo, actual_fields, actual_unique = found[name]
        assert actual_fields == fields, name
        assert actual_unique is unique, name


def test_候选人与申请唯一键():
    # 字段级 unique 只落在 application_no；phone / application_id /
    # hire_employee_id 的唯一性由 §6.1 业务唯一索引表达（字段本身不声明 unique）
    application = fields_by_id(load_bo('job_application'))
    assert application['application_no']['unique'] is True
    assert application['attempt_no']['required'] is True
    assert application['attempt_no']['default'] == 1
    offer = fields_by_id(load_bo('offer'))
    assert offer['application_id']['required'] is True
    assert offer['hire_employee_id'].get('nullable') is True

    unique_indexes = {}
    for bo in BO_TABLES:
        for index in load_bo(bo).get('indexes') or []:
            if index.get('unique'):
                unique_indexes[index['name']] = index['fields']
    assert unique_indexes['ux_candidate_phone'] == ['phone']
    assert unique_indexes['ux_job_application_attempt'] == [
        'candidate_id', 'requisition_id', 'attempt_no']
    assert unique_indexes['ux_offer_application'] == ['application_id']
    assert unique_indexes['ux_offer_hire_employee'] == ['hire_employee_id']


def test_状态机动作精确():
    for bo, expected in EXPECTED_TRANSITIONS.items():
        actions = {t['action'] for t in load_bo(bo).get('transitions') or []}
        assert actions == expected, '%s transitions=%s' % (bo, sorted(actions))
    # 需求 hold/resume 与关闭都在 from/to 上
    requisition = load_bo('recruiting_requisition')['transitions']
    hold = [t for t in requisition if t['action'] == 'hold'][0]
    assert hold['from'] == ['OPEN'] and hold['to'] == 'ON_HOLD'
    # 系统批处理 expire 无权限（由服务批跑）
    expire = [t for t in load_bo('offer')['transitions']
              if t['action'] == 'expire'][0]
    assert 'permission' not in expire


def test_求职申请不使用平台状态机():
    application = load_bo('job_application')
    assert not application.get('transitions')
    assert application['generic_api_mode'] == 'read_only'


def test_动作处理器接线():
    handlers = {
        'recruiting_requisition': {
            'submit', 'hold', 'resume', 'close', 'cancel'},
        'candidate': {'purge', 'purge_expired'},
        'job_application': {'move_stage', 'reject', 'scan_sla'},
        'interview': {'schedule', 'reschedule', 'submit_feedback', 'close'},
        'interview_participants': {'submit_feedback'},
        'offer': {'issue', 'submit', 'revise', 'accept', 'decline', 'withdraw',
                  'expire'},
    }
    for bo, expected in handlers.items():
        data = load_bo(bo)
        actions = [a for a in data.get('action_runtime') or []]
        names = {a['action_ref'].split('.', 1)[1] for a in actions}
        assert names == expected, '%s action_runtime=%s' % (bo, sorted(names))
        for action in actions:
            assert action.get('handler'), (bo, action['action_ref'])
            assert 'idempotent' in action, (bo, action['action_ref'])
    # 批量 CAS 推进（逐条结果）不是幂等动作，必须显式声明 False
    move_stage = [a for a in load_bo('job_application')['action_runtime']
                  if a['action_ref'] == 'job_application.move_stage'][0]
    assert move_stage['idempotent'] is False
    assert not load_bo('offer_revisions').get('action_runtime')


def test_权限码二十一条精确():
    union = set()
    for bo, expected in EXPECTED_PERMISSIONS.items():
        actual = collect_permissions(load_bo(bo))
        assert actual == expected, '%s 权限=%s' % (bo, sorted(actual))
        union |= actual
    assert len(union) == 21
    assert union == {
        'recruiting_requisition:submit', 'recruiting_requisition:hold',
        'recruiting_requisition:resume', 'recruiting_requisition:close',
        'recruiting_requisition:cancel', 'recruiting_requisition:approve',
        'recruiting_requisition:reject',
        'candidate:purge',
        'job_application:move_stage', 'job_application:reject',
        'interview:schedule', 'interview:submit_feedback', 'interview:close',
        'offer:issue', 'offer:submit', 'offer:revise', 'offer:accept',
        'offer:decline', 'offer:withdraw', 'offer:approve', 'offer:reject',
    }


def test_审批只挂需求与offer():
    requisition_approval = load_bo('recruiting_requisition')['approval']
    assert requisition_approval['table'] == 'recruiting_requisitions'
    assert requisition_approval['title_field'] == 'requisition_no'
    assert requisition_approval['approve_permission'] == \
        'recruiting_requisition:approve'
    assert requisition_approval['decision_actions'] == {
        'approve': 'recruiting_requisition.approve',
        'reject': 'recruiting_requisition.reject',
    }
    assert requisition_approval['context_object'] == {
        'object_type': 'recruiting_requisition'}

    offer_approval = load_bo('offer')['approval']
    assert offer_approval['table'] == 'offers'
    assert offer_approval['title_field'] == 'offer_no'
    assert offer_approval['approve_permission'] == 'offer:approve'
    assert offer_approval['decision_actions'] == {
        'approve': 'offer.approve',
        'reject': 'offer.reject',
    }

    for bo in BO_TABLES:
        if bo in ('recruiting_requisition', 'offer'):
            continue
        assert not load_bo(bo).get('approval'), bo


def test_候选人分类配置派生三项权限():
    config = load_bo('candidate')['category_config']
    assert config == {
        'create_permission': 'candidate:create',
        'update_permission': 'candidate:update',
        'delete_permission': 'candidate:purge',
        'owner_auto_permission': False,
    }


def test_枚举类型十个落地七个CHECKonly():
    landed, check_only, reused = set(), set(), set()
    for bo in BO_TABLES:
        for field in load_bo(bo).get('fields') or []:
            if not field.get('enum_values'):
                continue
            source = (field.get('value_help') or {}).get('source') or {}
            assert source.get('type') == 'enum', (bo, field['id'])
            enum_type_id = source.get('enum_type_id')
            assert enum_type_id, (bo, field['id'])
            if enum_type_id in LANDED_ENUM_TYPES:
                landed.add(enum_type_id)
                # 落地型枚举值不得含布尔/数字
                values = [v['value'] for v in field['enum_values']]
                assert values == [str(v) for v in values], (bo, field['id'])
            else:
                allowed = CHECK_ONLY_ENUM_TYPES | REUSED_ENUM_TYPES
                assert enum_type_id in allowed, \
                    '%s.%s 意外枚举 %s' % (bo, field['id'], enum_type_id)
                if enum_type_id in CHECK_ONLY_ENUM_TYPES:
                    check_only.add(enum_type_id)
                else:
                    reused.add(enum_type_id)
    assert landed == LANDED_ENUM_TYPES
    assert check_only == CHECK_ONLY_ENUM_TYPES
    assert reused == REUSED_ENUM_TYPES


def test_v13十列增量逐列口径():
    for bo, expected_fields in V13_NEW_COLUMNS.items():
        fields = fields_by_id(load_bo(bo))
        for field_id, (field_type, required, max_length) in expected_fields.items():
            assert field_id in fields, '%s 缺列 %s' % (bo, field_id)
            field = fields[field_id]
            assert field['type'] == field_type, (bo, field_id)
            assert bool(field.get('required')) is required, (bo, field_id)
            if max_length is not None:
                assert field.get('max_length') == max_length, (bo, field_id)


def test_敏感字段只落哈希():
    fields = fields_by_id(load_bo('candidate'))
    for field_id in ('email_key_hash', 'id_card_hash'):
        assert fields[field_id]['type'] == 'string'
        assert not fields[field_id].get('required')
    assert fields['phone']['required'] is True
    # 同意与再联系四件套
    for field_id in ('consent_obtained_at', 'consent_reference',
                     'consent_scope', 'recontact_allowed'):
        assert field_id in fields, field_id
    assert fields['consent_scope']['default'] == 'CURRENT_ONLY'
    assert fields['recontact_allowed']['default'] == 0
    assert fields['retention_until']['required'] is True
    assert fields['candidate_key_hash']['required'] is True


def test_offer不落审批实例与草稿字段():
    fields = fields_by_id(load_bo('offer'))
    assert 'approval_instance_id' not in fields
    for field_id in ('expires_on', 'proposed_start_date', 'base_salary',
                     'currency_id', 'probation_months', 'employment_type',
                     'current_revision_no'):
        assert field_id in fields, field_id
        assert fields[field_id].get('required') is True, field_id
    assert fields['expires_on']['type'] == 'date'
    assert fields['current_revision_no']['default'] == 1
    # 本期无门户：回应渠道可空，默认 OFFLINE
    assert not fields['responded_via'].get('required')
    assert fields['responded_via'].get('nullable') is True
    assert fields['responded_via']['default'] == 'OFFLINE'

    revisions = load_bo('offer_revisions')
    revision_fields = fields_by_id(revisions)
    assert 'approval_instance_id' in revision_fields
    assert revision_fields['snapshot_json']['type'] == 'text'
    assert revision_fields['snapshot_json']['required'] is True
    assert revision_fields['change_reason']['required'] is True
    assert not revisions.get('transitions')
    assert not revisions.get('action_runtime')


def test_面试唯一轮次与取消原因():
    interview = load_bo('interview')
    fields = fields_by_id(interview)
    assert fields['round_no']['required'] is True
    assert fields['scheduled_start']['required'] is True
    assert fields['scheduled_end']['required'] is True
    assert fields['interviewer_id']['required'] is True
    assert fields['org_unit_id']['required'] is True
    assert fields['reschedule_count']['default'] == 0
    cancel_values = [v['value'] for v in fields['cancel_reason_code']['enum_values']]
    assert cancel_values == ['CANDIDATE_REQUEST', 'INTERVIEWER_UNAVAILABLE',
                              'SCHEDULE_CONFLICT', 'POSITION_CHANGED', 'OTHER']
    assert 'version' not in fields


def test_需求头关键字段():
    fields = fields_by_id(load_bo('recruiting_requisition'))
    assert fields['requisition_no']['max_length'] == 40
    assert fields['headcount_planned']['required'] is True
    assert fields['requisition_type']['default'] == 'NEW'
    assert fields['status']['default'] == 'DRAFT'
    assert fields['version']['required'] is True
    assert 'headcount_filled' not in fields


def test_申请头关键字段():
    fields = fields_by_id(load_bo('job_application'))
    for field_id in ('candidate_id', 'requisition_id', 'stage_entered_at',
                     'applied_at', 'version'):
        assert fields[field_id].get('required') is True, field_id
    for field_id in ('closed_at', 'position_id', 'org_unit_id',
                     'reject_reason_code', 'reject_reason_note', 'batch_code'):
        assert not fields[field_id].get('required'), field_id