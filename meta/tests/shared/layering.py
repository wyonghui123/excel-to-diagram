# -*- coding: utf-8 -*-
"""分层 / 域轴匹配兼容导出。

单一实现已迁至 meta.tools.layering_common（供守卫测试与诊断脚本共用）；
本模块保留旧导入路径 `from meta.tests.shared import layering`。
"""
from meta.tools.layering_common import (  # noqa: F401
    SERVICES_DIR,
    external_layer,
    iter_all_service_modules,
    iter_top_level_services,
    match_domain,
    match_layer,
    module_rel,
    resolve_domain,
    scan_layer_domain_pairs,
    schema_domain_candidates,
    subpackage_key,
)
