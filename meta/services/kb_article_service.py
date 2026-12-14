# -*- coding: utf-8 -*-
"""[B6-T1 2026-12-14] 知识文章服务骨架（动作声明可解析，业务实现归 T5）。

依据: docs/specs/spec-hcm-hr-helpdesk-b6-2026-12-14.md §3.8 / §9 T5

为什么 T1 就有这个文件:
  `kb_article.yaml` 的 3 个生命周期动作以 `service:` 声明，action_runtime
  加载期要求 `module:Class` 可解析、method 可调用；实现归 T5（生命周期/
  检索前置权限过滤/反馈事件/聚合/关联）。

T5 落地时必须遵守:
  · 可见性唯一出口 = `visible_articles_query(role)`：status='published'
    AND sensitivity IN ('PUBLIC','INTERNAL') AND 未过期，条件在检索 SQL 前置；
  · 发布写 published_at、version+1、reviewed_by/last_reviewed_at、content_hash；
  · 有用率只从 kb_article_feedback 读时聚合，不写回文章汇总列（D-B6-18）。
"""
from __future__ import annotations

from typing import Any, Optional

KB_ARTICLE_NOT_IMPLEMENTED = 'KB_ARTICLE_NOT_IMPLEMENTED'


class KbArticleServiceError(Exception):
    """知识文章服务错误（携带业务错误码）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__('{0}: {1}'.format(code, message))


class KbArticleService:
    """知识文章服务（T1 骨架；方法签名与 kb_article.yaml arg_map 对齐）。"""

    def __init__(self, data_source: Optional[Any] = None):
        self.data_source = data_source

    # ── T5 实现 ───────────────────────────────────────────────────────────

    def submit_review(self, article_id: Any, actor: str = '') -> Any:
        raise KbArticleServiceError(
            KB_ARTICLE_NOT_IMPLEMENTED, '提交评审（T5 实现）尚未落地')

    def publish(self, article_id: Any, actor: str = '') -> Any:
        raise KbArticleServiceError(
            KB_ARTICLE_NOT_IMPLEMENTED, '发布（T5 实现）尚未落地')

    def archive(self, article_id: Any, actor: str = '') -> Any:
        raise KbArticleServiceError(
            KB_ARTICLE_NOT_IMPLEMENTED, '归档（T5 实现）尚未落地')
