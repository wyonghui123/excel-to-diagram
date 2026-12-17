"""领域执行器包：导入即向注册表登记（不得在此文件写业务逻辑）。

FR-003 越层归位后，只在 L1 保留 `case_service_grc` / `delivery_discrepancy`；
维保（L3）与作业异常（L4）执行器迁出本包，由 `CaseService` 通过 L0 hook
`case_executor.maintenance` / `case_executor.task_exception` 延迟解析。
"""
from meta.services.case_executors import case_service_grc  # noqa: F401
from meta.services.case_executors import delivery_discrepancy  # noqa: F401
from meta.services.case_executors import omni_after_sale  # noqa: F401

__all__ = ['case_service_grc', 'delivery_discrepancy', 'omni_after_sale']
