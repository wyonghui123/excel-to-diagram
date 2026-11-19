# -*- coding: utf-8 -*-
"""统一迁移能力（Schema / Config / Data）。

边界（spec §9.3.11）:
  · 本包只做「编排」：不建调度器、不建批次表、不建 staging 表、
    不自建 DDL 执行器；
  · 作业事实唯一落点仍是 `task_runs`（`job_run_store` 唯一写入者）。

本 `__init__` 保持零副作用：不导入任何适配器，避免与 `meta.core` 其它
模块形成循环依赖。默认适配器由 `registry.build_default_registry()` 惰性导入。
"""
