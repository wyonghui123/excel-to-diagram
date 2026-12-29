# -*- coding: utf-8 -*-
"""方言策略 provider 包（Phase 1.6 WP9.1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.2 N4 / WP9.1

职责:
- 承载 ``DialectStrategy`` 契约的后端实现（``sqlite.py`` / ``pg.py``）；
- 本包仅保持惰性加载入口，不静态 import 后端专有子模块，避免通用核心
  与 profile 注册期形成反向依赖；各策略由 ``resolve_provider(backend,
  'dialect_strategy')`` 按需解析。
"""

from __future__ import annotations

__all__ = []
