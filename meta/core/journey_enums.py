# -*- coding: utf-8 -*-
"""人员旅程枚举（UD 真源镜像，供 schema LINT-11 与模板覆盖门禁校验）。

唯一真源仍是 meta/schemas/journey.yaml（journey_type）与
meta/schemas/journey_task.yaml（task_code）；本模块值集合必须与之一致
（meta/tests/architecture/test_journey_metadata_guard.py 守卫）。
"""

JOURNEY_TYPE_ENUMS = (
    ('journey_journey_type', '旅程类型',
     ('onboarding', 'offboarding', 'transfer', 'mobility')),
)

JOURNEY_TASK_CODE_ENUMS = (
    ('journey_task_code', '旅程任务编码', (
        'account_provision', 'asset_issue', 'asset_return', 'access_revoke',
        'training', 'knowledge_transfer', 'settlement',
        'qualification_archive', 'other',
    )),
)

ENUMS = JOURNEY_TYPE_ENUMS + JOURNEY_TASK_CODE_ENUMS
