# -*- coding: utf-8 -*-
"""变更事件订阅派发器。

职责边界：
    ChangeNotificationService  ── 发布事实（写 change_events + 广播 + 聚合刷新）
    ChangeEventDispatcher      ── 按 change_subscriptions 派发 + 推进事件状态

通道（本期）：
    in_app  → WebSocket 定向推送到订阅用户（离线视为已投递，P1 再补收件箱表）
    webhook → WebhookService.deliver（复用既有 HMAC 签名与超时设置）
    webhook 且 URL 为飞书群机器人 → 转飞书消息体 {msg_type, content} 后直投
    webhook 且 URL 为 feishu://chat/<chat_id> → 走应用 IM（tenant_access_token）
    email / sms → 本期跳过（无模板与网关），仅 debug 日志

设计约束（见 spec-message-platform-change-event-2026-11-14.md）：
    - fail-open：任何异常不得影响业务写入
    - 幂等：一次发布内每个订阅最多投递一次
    - 事件词表统一走 change_event_types.normalize
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

from meta.core.change_event_types import EVENT_TYPE_LABELS, normalize
from meta.core.outbound_pipeline import (
    MAX_DELIVERY_ATTEMPTS,
    RETRY_MAX_AGE_HOURS,
    channel_of,
    is_retryable_http_status,
    recipient_key_for,
    retry_delay_seconds as _core_retry_delay_seconds,
    target_type_for,
)
from meta.core.outbound_validation import (
    EXEMPT_EVENT_TYPES,
    validate_outbound,
)

logger = logging.getLogger(__name__)

SUBSCRIPTIONS_TABLE = 'change_subscriptions'
EVENTS_TABLE = 'change_events'
DELIVERIES_TABLE = 'notification_deliveries'

STATUS_PENDING = 'pending'
STATUS_SENDING = 'sending'
STATUS_DELIVERED = 'delivered'
STATUS_FAILED = 'failed'
#: 终态：不可重试错误（4xx）/ 退避次数耗尽 / 超龄，不再自动重试（可人工重试）
STATUS_DEAD = 'dead'
STATUS_SKIPPED = 'skipped'

#: 事件级 status_reason（投递集合聚合推导，不新增 status 枚举）
STATUS_REASON_NO_SUBSCRIBER = 'no_subscriber'
STATUS_REASON_PARTIAL = 'partial'
STATUS_REASON_ALL_FAILED = 'all_failed'
STATUS_REASON_ALL_SKIPPED = 'all_skipped'
#: 出站校验不通过（MDM-P1 FR-5）
STATUS_REASON_OUTBOUND_VALIDATION = 'outbound_validation_failed'

# 重试策略（退避 / 上限 / 超龄 / HTTP 可重试判定）的唯一真源在
# meta.core.outbound_pipeline；本模块只单向引用，禁止在此复制常量。
#: last_error 截断长度（脱敏由调用方保证）
LAST_ERROR_LIMIT = 500

#: 集成连接（spec FR-2/FR-3）：订阅可改引用连接，投递落库带 connection_id
CONNECTIONS_TABLE = 'integration_connection'
#: 连接 retry_max 硬上限（与 integration_connection_service.RETRY_MAX_LIMIT 对齐）
RETRY_MAX_CAP = 10

#: P1-d 通道限速：外部通道同通道串行 + 每秒最多 N 条；in_app 不限速
RATE_LIMIT_CHANNELS = ('webhook', 'im')
RATE_LIMIT_MAX_PER_SECOND = 5
RATE_LIMIT_WINDOW_SECONDS = 1.0


def aggregate_event_status(
    statuses: Iterable[Optional[str]],
) -> tuple:
    """按投递集合聚合事件状态（spec §8），返回 (status, reason)。

    纯函数：派发器刷新与影子对账共用同一规则，避免规则漂移。
    - 无投递 → delivered(no_subscriber)
    - 任一 pending/sending → pending
    - 全 delivered → delivered
    - 全 skipped → delivered(all_skipped)
    - 全 failed/dead → failed(all_failed)
    - 任一 delivered → delivered(partial)
    - 其他 → failed(all_failed)
    """
    items = list(statuses)
    if not items:
        return STATUS_DELIVERED, STATUS_REASON_NO_SUBSCRIBER
    if any(s in (STATUS_PENDING, STATUS_SENDING) for s in items):
        return STATUS_PENDING, None
    if all(s == STATUS_DELIVERED for s in items):
        return STATUS_DELIVERED, None
    if all(s == STATUS_SKIPPED for s in items):
        return STATUS_DELIVERED, STATUS_REASON_ALL_SKIPPED
    if all(s in (STATUS_FAILED, STATUS_DEAD) for s in items):
        return STATUS_FAILED, STATUS_REASON_ALL_FAILED
    if any(s == STATUS_DELIVERED for s in items):
        return STATUS_DELIVERED, STATUS_REASON_PARTIAL
    # failed + skipped 混合且无成功：按失败处理，等待重试
    return STATUS_FAILED, STATUS_REASON_ALL_FAILED


def _message_action_required(occurrence: Dict[str, Any]) -> bool:
    """P1-g：消息是否需要接收人处理。

    优先级：occurrence 显式标记 > 目录定义（`message_catalog.yaml` 的
    `action_required`）。目录不可用时按「不需要处理」降级。
    """
    if not occurrence:
        return False
    if occurrence.get('action_required') in (1, True, '1', 'true', 'True'):
        return True
    code = occurrence.get('message_code')
    if not code:
        return False
    try:
        from meta.core.message_catalog import get_catalog
        definition = get_catalog().get(code)
        return bool(definition and definition.action_required)
    except Exception:  # noqa: BLE001 - 目录加载失败不影响消息投递
        return False


class ChannelRateLimiter:
    """外部通道限速器（同通道串行 + 滑动窗口 1s 内最多 N 条）。

    说明：
        - 仅对 webhook / im 生效；in_app 走本地收件箱与 WebSocket，不限速。
        - 同一通道的等待在通道锁内完成，因此天然串行，避免 webhook 风暴。
        - clock / sleep 可注入，便于测试不真正 sleep。
    """

    def __init__(
        self,
        max_per_second: int = RATE_LIMIT_MAX_PER_SECOND,
        channels: Iterable[str] = RATE_LIMIT_CHANNELS,
        clock=time.monotonic,
        sleep=time.sleep,
    ):
        self._max = max(int(max_per_second), 1)
        self._clock = clock
        self._sleep = sleep
        self._states: Dict[str, Any] = {
            channel: (threading.Lock(), deque()) for channel in channels
        }

    def acquire(self, channel: str) -> float:
        """阻塞直到该通道获得一个发送配额；返回累计等待秒数。"""
        state = self._states.get(channel)
        if state is None:
            return 0.0
        lock, stamps = state
        waited = 0.0
        with lock:
            while True:
                now = self._clock()
                while stamps and now - stamps[0] >= RATE_LIMIT_WINDOW_SECONDS:
                    stamps.popleft()
                if len(stamps) < self._max:
                    stamps.append(now)
                    return waited
                delay = RATE_LIMIT_WINDOW_SECONDS - (now - stamps[0])
                if delay <= 0:
                    delay = RATE_LIMIT_WINDOW_SECONDS
                self._sleep(delay)
                waited += delay


_DEFAULT_RATE_LIMITER = ChannelRateLimiter()


def get_default_rate_limiter() -> ChannelRateLimiter:
    """进程级默认限速器（worker / API 手动重试共享同一配额）。"""
    return _DEFAULT_RATE_LIMITER

# 飞书（Lark）自定义群机器人 Webhook 前缀；命中后按飞书消息体投递
FEISHU_BOT_MARKERS = (
    'open.feishu.cn/open-apis/bot/v2/hook/',
    'open.larksuite.com/open-apis/bot/v2/hook/',
)
FEISHU_BOT_TIMEOUT = 10


def is_feishu_bot_url(url: str) -> bool:
    """判断是否为飞书自定义群机器人 Webhook。"""
    text = (url or '').strip().lower()
    return any(marker in text for marker in FEISHU_BOT_MARKERS)


def feishu_bot_sign(timestamp: str, secret: str) -> str:
    """飞书群机器人签名：base64(HmacSHA256(key=timestamp\\nsecret, msg=''))。"""
    string_to_sign = f'{timestamp}\n{secret}'
    digest = hmac.new(
        string_to_sign.encode('utf-8'), b'', digestmod=hashlib.sha256
    ).digest()
    return base64.b64encode(digest).decode('utf-8')


def parse_feishu_im_target(url: str) -> Optional[str]:
    """解析应用 IM 目标：feishu://chat/<chat_id> 或 feishu://default。

    Returns:
        chat_id 字符串（'' 表示用环境变量里的默认群）；None 表示不是 IM scheme。
    """
    text = (url or '').strip()
    lowered = text.lower()
    for prefix in ('feishu://chat/', 'lark://chat/'):
        if lowered.startswith(prefix):
            return text[len(prefix):].strip()
    if lowered in ('feishu://default', 'lark://default'):
        return ''
    return None


class ChangeEventDispatcher:
    """把已落库的变更事件派发给匹配订阅。"""

    def __init__(
        self,
        data_source,
        rate_limiter: Optional[ChannelRateLimiter] = None,
    ):
        self.ds = data_source
        self.rate_limiter = rate_limiter or get_default_rate_limiter()
        self._last_error = ''
        #: 本次尝试是否命中永久错误（4xx）；由 _run_attempt 重置
        self._permanent = False

    # ---------------------------------------------------------------- public
    def dispatch(self, event_id: int, event: Dict[str, Any]) -> Dict[str, int]:
        """派发单个事件，并按投递集合聚合推进 change_events.status。

        Returns:
            {'matched': n, 'delivered': n, 'failed': n, 'skipped': n}
        """
        stats = {'matched': 0, 'delivered': 0, 'failed': 0, 'skipped': 0}
        # [MDM-P1 FR-5] 校验先于分发：不通过 → 零投递行 + disputed 证据
        if not self._outbound_gate(event_id, event):
            return stats
        try:
            targets = self.plan_targets(event)
        except Exception as e:
            logger.warning("[change_event] match subscriptions failed: %s", e)
            return stats

        stats['matched'] = len(targets)

        for sub in targets:
            channel = self._channel(sub)
            existing = self._find_delivery(event_id, sub, channel)
            if existing is not None and existing.get('status') != STATUS_PENDING:
                # 已终态（含重复派发）：按原状态计入，不再新增尝试
                status = existing.get('status')
                if status == STATUS_DELIVERED:
                    stats['delivered'] += 1
                elif status == STATUS_FAILED:
                    stats['failed'] += 1
                else:
                    stats['skipped'] += 1
                continue

            if existing is None:
                delivery_id = self._create_delivery(sub, event, channel)
                attempts = 0
            else:
                delivery_id = existing.get('id')
                attempts = int(existing.get('attempts') or 0)

            outcome = self._run_attempt(delivery_id, attempts, sub, event)
            stats['delivered' if outcome == 'delivered'
                  else 'failed' if outcome == 'failed' else 'skipped'] += 1

        self._refresh_event_status(event_id)

        logger.info(
            "[change_event] dispatched: event_id=%s object_type=%s event_type=%s stats=%s",
            event_id, event.get('object_type'), event.get('event_type'), stats,
        )
        return stats

    def plan_targets(self, event: Dict[str, Any]) -> List[Dict[str, Any]]:
        """只读求值派发目标（dispatch 与影子对账共用同一规则，禁止各自复制）。

        顺序与 dispatch 完全一致：订阅 → 规则合成目标 → 集成路由合成目标。
        ``_match`` 读库异常向上抛出，由调用方决定降级；规则/路由异常各自降级。
        """
        subscriptions = self._match(event)

        # [notification M8-3 2026-11-16] 规则优先、订阅补充（spec §13.6）：
        # 无 notification 规则时 rule_matched=False，订阅列表保持原样。
        rule_targets: List[Dict[str, Any]] = []
        try:
            from meta.services.notification_rule_service import (
                NotificationRuleService,
            )
            plan = NotificationRuleService(self.ds).plan(event, subscriptions)
            if plan.rule_matched:
                subscriptions = plan.subscriptions
                # [B 2026-11-17] 规则收件人没有订阅行：按 收件人×通道 合成投递目标，
                # 以 recipient_key 落 notification_deliveries 后走同一条投递链。
                if plan.send:
                    rule_targets = self._rule_targets(plan)
                else:
                    self._count_suppressed(plan.suppress_reason)
        except Exception as exc:  # noqa: BLE001 - 通知规则失败不影响存量派发
            logger.warning(
                "[change_event] notification rule plan failed: %s", exc)

        # [rule model P1-5] integration_route：系统级出站路由（§6.8 A 方案）。
        # 规则命中 → 合成投递目标；同一连接被规则接管时订阅记 duplicate_suppressed。
        route_targets: List[Dict[str, Any]] = []
        try:
            route_plan = self._plan_integration_routes(event)
            if route_plan.targets:
                route_targets = route_plan.targets
                subscriptions = self._suppress_route_duplicates(
                    subscriptions, route_targets)
            elif route_plan.skip_reason:
                self._count_route_skipped(route_plan.skip_reason)
        except Exception as exc:  # noqa: BLE001 - 集成路由失败不影响存量派发
            logger.warning(
                "[change_event] integration route plan failed: %s", exc)

        return subscriptions + rule_targets + route_targets

    # -------------------------------------------------- outbound validation
    def _validate_event(self, event: Dict[str, Any]):
        """出站校验：返回不通过结果；None 表示放行（豁免 / 校验器异常 / 无数据源）。"""
        if self.ds is None:
            return None
        if str((event or {}).get('event_type') or '') in EXEMPT_EVENT_TYPES:
            return None
        try:
            result = validate_outbound(self.ds, event)
        except Exception as exc:  # noqa: BLE001 - 校验器异常不得阻断存量派发
            logger.warning('[change_event] 出站校验异常，放行: err=%s', exc)
            return None
        return None if result.ok else result

    def outbound_validation_ok(self, event: Dict[str, Any]) -> bool:
        """只读出站校验判定（不写争议证据）；dispatch 与影子对账共用。"""
        return self._validate_event(event) is None
    def _outbound_gate(self, event_id: int, event: Dict[str, Any]) -> bool:
        """校验先于分发（MDM-P1 FR-5 / AC-MDM-15）。

        基础设施异常 fail-open；校验结论 fail-closed（无绕过入口）。
        """
        result = self._validate_event(event)
        if result is None:
            return True

        try:
            self._record_outbound_dispute(event_id, event, result)
        except Exception as exc:  # noqa: BLE001 - 证据写失败不改变阻断结论
            logger.warning(
                '[change_event] 出站争议证据写入失败: event_id=%s err=%s', event_id, exc)
        self._mark(event_id, STATUS_FAILED, STATUS_REASON_OUTBOUND_VALIDATION)
        logger.warning(
            '[change_event] 出站校验不通过，已阻断: event_id=%s object=%s/%s violations=%s',
            event_id, event.get('object_type'), event.get('object_id'),
            len(result.violations),
        )
        return False

    def _record_outbound_dispute(self, event_id: int, event: Dict[str, Any],
                                 result) -> None:
        """写 ``mdm.outbound_validation_failed`` 证据事件（payload 带 disputed）。"""
        from meta.core.event_names import MDM_OUTBOUND_VALIDATION_FAILED
        from meta.services.change_notification_service import (
            ChangeEventRequest,
            ChangeNotificationService,
        )

        object_type = event.get('object_type')
        object_id = event.get('object_id')
        if self._dispute_exists(object_type, object_id, event_id):
            return
        payload = {
            'business_state': 'disputed',
            'source_event_id': int(event_id or 0),
            'source_event_type': event.get('event_type'),
            'violations': result.as_dict().get('violations') or [],
            'checked_at': datetime.now().isoformat(),
        }
        ChangeNotificationService(self.ds).publish_event(ChangeEventRequest(
            object_type=object_type,
            object_id=object_id,
            event_type=MDM_OUTBOUND_VALIDATION_FAILED,
            payload=payload,
            channels=['in_app'],
            force=True,
        ))

    def _dispute_exists(self, object_type, object_id, event_id) -> bool:
        """同一源事件是否已留下争议证据（重复派发不重复写）。"""
        from meta.core.event_names import MDM_OUTBOUND_VALIDATION_FAILED

        try:
            rows = self.ds.find(EVENTS_TABLE, filters={
                'object_type': object_type,
                'object_id': object_id,
                'event_type': MDM_OUTBOUND_VALIDATION_FAILED,
            }) or []
        except Exception:  # noqa: BLE001 - 旧库缺列时按未留证处理
            return False
        for row in rows:
            payload = row.get('payload')
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except Exception:  # noqa: BLE001
                    continue
            if (isinstance(payload, dict)
                    and int(payload.get('source_event_id') or 0) == int(event_id or 0)):
                return True
        return False

    # ------------------------------------------------------------ retry entry
    def prepare_retry(self, event_id: int, now: Optional[datetime] = None) -> int:
        """手动重试：把 failed/skipped/dead 投递重置为 pending（delivered 不动）。

        Returns:
            被重置的投递条数（0 表示无需重试）。
        """
        if not event_id or self.ds is None:
            return 0
        current = (now or datetime.now()).isoformat()
        try:
            rows = self.ds.find(DELIVERIES_TABLE, filters={'event_id': event_id}) or []
        except Exception as e:
            logger.warning("[change_event] prepare_retry 查询失败: event=%s err=%s", event_id, e)
            return 0

        count = 0
        for row in rows:
            if row.get('status') not in (STATUS_FAILED, STATUS_SKIPPED, STATUS_DEAD):
                continue
            if self._update_delivery(row.get('id'), {
                'status': STATUS_PENDING,
                'next_retry_at': current,
            }):
                count += 1
        if count:
            self._refresh_event_status(event_id)
        return count

    def redeliver_pending(
        self, event_id: int, event: Dict[str, Any], force: bool = True
    ) -> Dict[str, int]:
        """重投该事件下 status=pending 的投递。

        Args:
            force: True（手动重试）允许超过自动重试上限；False（自动重试）遵守 attempts<5。
        """
        stats = {'attempted': 0, 'delivered': 0, 'failed': 0, 'skipped': 0}
        if not event_id or self.ds is None:
            return stats
        try:
            rows = self.ds.find(DELIVERIES_TABLE, filters={
                'event_id': event_id,
                'status': STATUS_PENDING,
            }) or []
        except Exception as e:
            logger.warning("[change_event] redeliver 查询失败: event=%s err=%s", event_id, e)
            return stats

        normalized = self.normalize_event(event)
        for row in rows:
            attempts = int(row.get('attempts') or 0)
            if not force and attempts >= self._max_attempts(row):
                continue
            sub = None
            if row.get('subscription_id') is not None:
                try:
                    sub = self.ds.find_by_id(SUBSCRIPTIONS_TABLE, int(row['subscription_id']))
                except Exception as e:
                    logger.warning(
                        "[change_event] 读取订阅失败: subscription=%s err=%s",
                        row.get('subscription_id'), e,
                    )
            if not sub and row.get('recipient_key'):
                # 规则收件人投递没有订阅行：用投递行还原最小投递目标
                sub = {
                    'id': None,
                    'rule_id': row.get('rule_id'),
                    'recipient_key': row.get('recipient_key'),
                    'channel': row.get('channel'),
                    'user_id': row.get('user_id'),
                }
            if not sub:
                self._update_delivery(row.get('id'), {
                    'status': STATUS_SKIPPED,
                    'last_error': '订阅已删除',
                    'next_retry_at': None,
                })
                stats['skipped'] += 1
                continue

            outcome = self._run_attempt(row.get('id'), attempts, sub, normalized)
            stats['attempted'] += 1
            stats['delivered' if outcome == 'delivered'
                  else 'failed' if outcome == 'failed' else 'skipped'] += 1

        self._refresh_event_status(event_id)
        return stats

    def retry_due_deliveries(
        self, limit: int = 50, now: Optional[datetime] = None
    ) -> Dict[str, int]:
        """自动重试到期投递（供 P1-d worker 周期调用）。

        仅处理 failed 且 attempts<5、next_retry_at 已到期的投递；退避 1m/5m/15m/1h。
        创建超过 RETRY_MAX_AGE_HOURS 的行直接终止为 dead（spec P1-7）。
        """
        stats = {'events': 0, 'attempted': 0, 'delivered': 0, 'failed': 0, 'skipped': 0}
        if self.ds is None:
            return stats
        current_dt = now or datetime.now()
        current = current_dt.isoformat()
        try:
            rows = self.ds.find(
                DELIVERIES_TABLE,
                filters={'status': STATUS_FAILED},
                order_by='next_retry_at ASC',
                limit=max(limit * 4, limit),
            ) or []
        except Exception as e:
            logger.warning("[change_event] retry_due 查询失败: %s", e)
            return stats

        selected: List[Dict[str, Any]] = []
        for row in rows:
            if self._retry_expired(row, current_dt):
                self._expire_delivery(row)
                continue
            if int(row.get('attempts') or 0) >= self._max_attempts(row):
                continue
            due = self._parse_time(row.get('next_retry_at'))
            if due is None or due > current_dt:
                continue
            selected.append(row)
            if len(selected) >= limit:
                break

        by_event: Dict[int, List[Dict[str, Any]]] = {}
        for row in selected:
            event_id = int(row.get('event_id') or 0)
            if not event_id:
                continue
            if not self._update_delivery(row.get('id'), {
                'status': STATUS_PENDING,
                'next_retry_at': current,
            }):
                continue
            by_event.setdefault(event_id, []).append(row)

        for event_id in by_event:
            event = None
            try:
                event = self.ds.find_by_id(EVENTS_TABLE, event_id)
            except Exception as e:
                logger.warning("[change_event] retry_due 读取事件失败: %s err=%s", event_id, e)
            if not event:
                continue
            result = self.redeliver_pending(event_id, event, force=False)
            stats['events'] += 1
            for key in ('attempted', 'delivered', 'failed', 'skipped'):
                stats[key] += result.get(key, 0)

        return stats

    # ------------------------------------------------------------ test entry
    def deliver_test(self, sub: Dict[str, Any]) -> Dict[str, Any]:
        """订阅测试发送：复用真实投递链，但不写投递记录/收件箱。

        仅用于 `POST /subscriptions/<id>/test` 的外部通道（webhook/im）；
        in_app 由 API 层直接推送在线连接，不经过本方法。
        """
        event = {
            'id': 0,
            'object_type': sub.get('object_type') or '',
            'object_id': 0,
            'event_type': 'created',
            'changed_fields': [],
            'old_values': {},
            'new_values': {},
            'payload': {
                'title': '订阅测试',
                'summary': '来自消息中心的测试消息',
            },
            'created_at': datetime.now().isoformat(),
        }
        status = self._deliver(sub, event, None)
        return {
            'status': status,
            'channel': self._channel(sub),
            'error': '' if status == 'delivered' else (self._last_error or ''),
        }

    # --------------------------------------------------------------- matching
    def _match(self, event: Dict[str, Any]) -> List[Dict[str, Any]]:
        object_type = event.get('object_type')
        event_type = normalize(event.get('event_type'))
        if not object_type or not event_type:
            return []

        rows = self.ds.find(SUBSCRIPTIONS_TABLE, filters={'object_type': object_type}) or []
        matched: List[Dict[str, Any]] = []
        for row in rows:
            if not self._truthy(row.get('enabled')):
                continue
            if event_type not in self._event_types(row.get('event_types')):
                continue
            if not self._filter_ok(row.get('filter_condition'), event):
                continue
            matched.append(row)
        return matched

    @staticmethod
    def _truthy(value: Any) -> bool:
        if isinstance(value, str):
            return value.strip().lower() in ('1', 'true', 'yes', 'on')
        return bool(value)

    @staticmethod
    def _event_types(raw: Any) -> List[str]:
        # [PLAT-01 2026-11-22] 解析规则统一到 change_event_types，避免两套实现
        from meta.core.change_event_types import parse_subscription_types
        return list(parse_subscription_types(raw))

    @staticmethod
    def _filter_ok(raw: Any, event: Dict[str, Any]) -> bool:
        """过滤条件（本期仅等值匹配）。

        条件形如 {"stage": "won"}；与事件合并后的行数据比较，缺失字段不判失败。
        """
        if not raw:
            return True
        cond = raw
        if isinstance(raw, str):
            text = raw.strip()
            if not text:
                return True
            try:
                cond = json.loads(text)
            except Exception:
                logger.debug("[change_event] filter_condition 非 JSON，按无过滤处理: %r", raw)
                return True
        if not isinstance(cond, dict):
            return True

        row: Dict[str, Any] = {}
        for key in ('old_values', 'new_values'):
            value = event.get(key)
            if isinstance(value, dict):
                row.update(value)
        payload = event.get('payload')
        if isinstance(payload, dict):
            for k, v in payload.items():
                row.setdefault(k, v)

        for field, expected in cond.items():
            if field in row and row[field] != expected:
                return False
        return True

    # --------------------------------------------------------------- delivery
    @staticmethod
    def _rule_targets(plan) -> List[Dict[str, Any]]:
        """规则决策 → 投递目标（每条 收件人×通道 一条，无订阅行）。"""
        decision = getattr(plan, 'decision', None)
        if decision is None:
            return []
        targets: List[Dict[str, Any]] = []
        for channel in decision.channels or []:
            for entry in decision.recipients or []:
                for user_id in entry.get('user_ids') or []:
                    uid = int(user_id)
                    targets.append({
                        'id': None,
                        'rule_id': decision.rule_key,
                        'channel': channel,
                        'user_id': uid,
                        'recipient_key': 'user:%s' % uid,
                    })
        return targets

    @staticmethod
    def _count_suppressed(reason: Optional[str]) -> None:
        """规则抑制计数（spec M8-4）；指标失败不影响派发。"""
        try:
            from meta.core.observability import metrics_labeled_inc
            metrics_labeled_inc(
                'notification_suppressed_total',
                'Notification suppressed count by reason',
                ('reason',), (str(reason or 'unknown'),),
            )
        except Exception:  # silent-ok: 指标失败不影响主流程
            pass

    # --------------------------------------------------- integration_route (P1-5)
    def _plan_integration_routes(self, event: Dict[str, Any]):
        """求值 integration_route 规则（纯读）；载体不可用时返回空计划。"""
        from meta.core.integration_route_evaluator import evaluate
        return evaluate(event, data_source=self.ds)

    @staticmethod
    def _suppress_route_duplicates(
        subscriptions: List[Dict[str, Any]],
        route_targets: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """§6.8：同一连接同时被规则与订阅命中 ⇒ 以规则为准，订阅不投第二次。"""
        rule_connections = set()
        for target in route_targets:
            connection_id = target.get('connection_id')
            if connection_id is not None:
                rule_connections.add(int(connection_id))
        if not rule_connections:
            return subscriptions
        kept: List[Dict[str, Any]] = []
        for sub in subscriptions:
            connection_id = sub.get('connection_id')
            try:
                matched = (connection_id is not None
                           and int(connection_id) in rule_connections)
            except (TypeError, ValueError):
                matched = False
            if not matched:
                kept.append(sub)
                continue
            logger.info(
                "[change_event] 订阅被集成规则接管（duplicate_suppressed）: "
                "subscription=%s connection=%s", sub.get('id'), connection_id)
            ChangeEventDispatcher._count_route_skipped('duplicate_suppressed')
        return kept

    @staticmethod
    def _count_route_skipped(reason: Optional[str]) -> None:
        """集成路由未投递计数；指标失败不影响派发。"""
        try:
            from meta.core.observability import metrics_labeled_inc
            metrics_labeled_inc(
                'integration_route_skipped_total',
                'Integration route skipped count by reason',
                ('reason',), (str(reason or 'unknown'),),
            )
        except Exception:  # silent-ok: 指标失败不影响主流程
            pass

    @staticmethod
    def _recipient_key(sub: Dict[str, Any], channel: str) -> Optional[str]:
        """投递幂等键：规则收件人 user:<id> / 集成目标 rule:<key>，订阅行 sub:<id>。

        派生规则唯一真源：``meta.core.outbound_pipeline.recipient_key_for``。
        """
        return recipient_key_for(sub, channel)

    @staticmethod
    def _channel(sub: Dict[str, Any]) -> str:
        """订阅 channel 归一为 notification_deliveries 允许值。"""
        return channel_of(sub)

    def _find_delivery(
        self, event_id: int, sub: Dict[str, Any], channel: str
    ) -> Optional[Dict[str, Any]]:
        """按 UNIQUE(source_type, source_id, recipient_key, channel) 取已有投递记录。

        v287 之后以来源键查询；未迁移的旧库退回 (event_id, recipient_key, channel)。
        """
        if self.ds is None or not event_id:
            return None
        recipient_key = self._recipient_key(sub, channel)
        if recipient_key is None:
            return None
        filters: Dict[str, Any] = {'channel': channel}
        if (self._delivery_column_ok('source_type')
                and self._delivery_column_ok('source_id')):
            filters['source_type'] = 'event'
            filters['source_id'] = event_id
        else:
            filters['event_id'] = event_id
        if self._delivery_column_ok('recipient_key'):
            filters['recipient_key'] = recipient_key
        else:
            # 未执行 v283 的旧库：规则投递无订阅行，无法落库（fail-open）
            subscription_id = sub.get('id')
            if subscription_id is None:
                return None
            filters['subscription_id'] = subscription_id
        try:
            rows = self.ds.find(DELIVERIES_TABLE, filters=filters, limit=1)
        except Exception as e:
            logger.warning(
                "[change_event] 投递记录查询失败: event_id=%s recipient=%s err=%s",
                event_id, recipient_key, e,
            )
            return None
        return rows[0] if rows else None

    def _resolve_connection(
        self, source: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """按订阅行的 connection_id 读取连接；缺失或异常返回 None（fail-open）。

        只读不写：连接不存在时投递仍按订阅内的 webhook_url 走旧路径。
        """
        if not isinstance(source, dict) or self.ds is None:
            return None
        connection_id = source.get('connection_id')
        if not connection_id:
            return None
        try:
            return self.ds.find_by_id(CONNECTIONS_TABLE, int(connection_id))
        except Exception as e:
            logger.warning(
                "[change_event] 读取连接失败: connection=%s err=%s",
                connection_id, e,
            )
            return None

    def _delivery_target(self, sub: Dict[str, Any]) -> Dict[str, Any]:
        """解析投递目标（spec FR-2）：优先连接 endpoint/secret_ref/timeout_ms，回落订阅内联字段。

        订阅只给 connection_id 时以连接为准；连接缺失或不含 endpoint 时仍走旧路径。
        secret_ref 仅在运行时解析使用，不写回、不回显。
        """
        connection = self._resolve_connection(sub) or {}
        url = self._join_target_url(
            connection.get('endpoint') or '', sub.get('endpoint_path') or '')
        if not url:
            url = (sub.get('webhook_url') or '').strip()
        secret = ''
        if connection.get('secret_ref'):
            try:
                from meta.services.integration_connection_service import resolve_secret
                secret = (resolve_secret(connection.get('secret_ref')) or '').strip()
            except Exception as e:
                logger.warning(
                    "[change_event] 解析 secret_ref 失败: connection=%s err=%s",
                    connection.get('code'), e,
                )
        if not secret:
            secret = (sub.get('webhook_secret') or '').strip()
        try:
            timeout = max(1, int(connection.get('timeout_ms')) // 1000)
        except (TypeError, ValueError):
            timeout = 30
        return {'url': url, 'secret': secret, 'timeout': timeout}

    @staticmethod
    def _join_target_url(base: str, path: str) -> str:
        """连接基址 + 规则端点的相对路径拼接（集成路由 target.endpoint）。"""
        base = (base or '').strip()
        path = (path or '').strip()
        if not path:
            return base
        if path.lower().startswith(('http://', 'https://')):
            return path
        if not base:
            return path
        return base.rstrip('/') + '/' + path.lstrip('/')

    def _max_attempts(self, delivery: Dict[str, Any]) -> int:
        """按连接的 retry_max 计算重试上限；缺省 5，硬上限 10（spec FR-3）。"""
        connection = self._resolve_connection(
            {'connection_id': delivery.get('connection_id')})
        if not connection:
            return MAX_DELIVERY_ATTEMPTS
        try:
            value = int(connection.get('retry_max') or MAX_DELIVERY_ATTEMPTS)
        except (TypeError, ValueError):
            return MAX_DELIVERY_ATTEMPTS
        return max(1, min(value, RETRY_MAX_CAP))

    def _delivery_column_ok(self, column: str) -> bool:
        """投递表是否具备某扩展列（旧库回落，避免投递整体失败）。"""
        cache = getattr(self, '_delivery_col_cache', None)
        if cache is None:
            cache = {}
            try:
                cursor = self.ds.execute('PRAGMA table_info(%s)' % DELIVERIES_TABLE)
                cache = {row[1]: True for row in cursor.fetchall()}
            except Exception:
                cache = {}
            self._delivery_col_cache = cache
        return bool(cache.get(column))

    def _delivery_columns_ok(self) -> bool:
        """投递表是否已具备 v279 扩展列（未迁移环境回落旧列，避免投递整体失败）。"""
        return self._delivery_column_ok('connection_id')

    def _template_for(self, event: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """[M2-02] 事件显式声明通知事件名时返回模板；否则 None（沿用旧逻辑）。"""
        try:
            from meta.services.notification_template_service import (
                get_template, notification_event_name,
            )
            name = notification_event_name(event)
            if not name:
                return None
            return get_template(self.ds, name)
        except Exception as exc:  # noqa: BLE001 - 模板查询不得阻断投递
            logger.warning("[change_event] 模板查询失败: %s", exc)
            return None

    def _create_delivery(
        self, sub: Dict[str, Any], event: Dict[str, Any], channel: str
    ) -> Optional[int]:
        """新建 pending 投递记录，失败返回 None（fail-open）。"""
        if self.ds is None:
            return None
        event_id = int(event.get('id') or 0)
        subscription_id = sub.get('id')
        recipient_key = self._recipient_key(sub, channel)
        if not event_id or recipient_key is None:
            return None
        has_recipient_key = self._delivery_column_ok('recipient_key')
        if not has_recipient_key and subscription_id is None:
            logger.warning(
                "[change_event] 规则投递需先执行 v283 迁移，已跳过: event_id=%s",
                event_id,
            )
            return None
        # spec FR-3：落投递时写 connection_id / target_type / direction
        connection = self._resolve_connection(sub)
        direction = (connection or {}).get('direction') or 'outbound'
        if direction == 'both':
            direction = 'outbound'
        payload: Dict[str, Any] = {
            'event_id': event_id,
            'subscription_id': (int(subscription_id)
                                if subscription_id is not None else None),
            'user_id': sub.get('user_id'),
            'channel': channel,
            'target': (self._join_target_url(
                (connection or {}).get('endpoint') or '',
                sub.get('endpoint_path') or '')
                or sub.get('webhook_url') or None),
            'status': STATUS_PENDING,
            'attempts': 0,
            'last_error': None,
            'next_retry_at': None,
            'delivered_at': None,
            'created_at': datetime.now().isoformat(),
        }
        # v287 来源键：消息来源与事件来源共用同一张投递表
        if (self._delivery_column_ok('source_type')
                and self._delivery_column_ok('source_id')):
            payload.update({
                'source_type': 'event',
                'source_id': event_id,
                'message_occurrence_id': None,
            })
        if has_recipient_key:
            payload['recipient_key'] = recipient_key
            if sub.get('rule_id'):
                payload['rule_id'] = sub.get('rule_id')
        if self._delivery_columns_ok():
            payload.update({
                'connection_id': (connection or {}).get('id'),
                'target_type': target_type_for(channel),
                'direction': direction,
            })
        # [M2-02] 模板回链（可空；旧库无 template_id 列时跳过）
        template = self._template_for(event)
        if template is not None and self._delivery_column_ok('template_id'):
            payload['template_id'] = template['id']
        try:
            return self.ds.insert(DELIVERIES_TABLE, payload)
        except Exception as e:
            logger.warning(
                "[change_event] 投递记录写入失败: event_id=%s subscription=%s err=%s",
                event_id, subscription_id, e,
            )
            return None

    def _run_attempt(
        self,
        delivery_id: Optional[int],
        attempts: int,
        sub: Dict[str, Any],
        event: Dict[str, Any],
    ) -> str:
        """执行一次投递尝试：attempts+1 → sending → deliver → close。"""
        attempt_no = int(attempts or 0) + 1
        if delivery_id is not None:
            self._update_delivery(delivery_id, {
                'status': STATUS_SENDING,
                'attempts': attempt_no,
            })
        self._last_error = ''
        self._permanent = False
        outcome = self._deliver(sub, event, delivery_id)
        self._close_delivery(delivery_id, outcome, attempt_no)
        return outcome

    def _close_delivery(
        self, delivery_id: Optional[int], outcome: str, attempts: int = 1
    ) -> None:
        """回填投递状态；failed 按 attempts 计算下次重试时间。

        failed 走三条终态判定（spec P1-7）：永久错误（4xx）/ 退避耗尽 / 超龄
        直接落 dead，其余按退避表排下一次自动重试。fail-open。
        """
        if delivery_id is None or self.ds is None:
            return
        status = {
            'delivered': STATUS_DELIVERED,
            'failed': STATUS_FAILED,
        }.get(outcome, STATUS_SKIPPED)
        now = datetime.now()
        data: Dict[str, Any] = {'status': status}
        if status == STATUS_DELIVERED:
            data['delivered_at'] = now.isoformat()
            data['next_retry_at'] = None
            data['last_error'] = None
        elif status == STATUS_FAILED:
            delay = self.retry_delay_seconds(attempts)
            if self._permanent or delay is None or self._retry_expired(delivery_id, now):
                data['status'] = STATUS_DEAD
                data['next_retry_at'] = None
            else:
                data['next_retry_at'] = (now + timedelta(seconds=delay)).isoformat()
            data['last_error'] = (self._last_error or '投递失败')[:LAST_ERROR_LIMIT]
        else:
            data['next_retry_at'] = None
            data['last_error'] = (self._last_error or '通道未启用或缺少投递目标')[:LAST_ERROR_LIMIT]
        self._update_delivery(delivery_id, data)

    @staticmethod
    def is_retryable_status(status_code: Optional[int]) -> bool:
        """HTTP 状态是否值得自动重试：408 / 429 / 5xx；无状态码按可重试处理。

        判定唯一真源：``meta.core.outbound_pipeline.is_retryable_http_status``。
        """
        return is_retryable_http_status(status_code)

    def _retry_expired(self, delivery, now: Optional[datetime] = None) -> bool:
        """投递自创建起是否已超过 RETRY_MAX_AGE_HOURS（超龄不再自动重试）。"""
        if isinstance(delivery, dict):
            created = self._parse_time(delivery.get('created_at'))
        else:
            try:
                row = self.ds.find_by_id(DELIVERIES_TABLE, delivery)
            except Exception:
                return False
            created = self._parse_time((row or {}).get('created_at'))
        if created is None:
            return False
        return (now or datetime.now()) - created >= timedelta(hours=RETRY_MAX_AGE_HOURS)

    def _expire_delivery(self, delivery: Dict[str, Any]) -> None:
        """超龄投递终止为 dead（保留原错误信息并注明超龄原因）。"""
        note = '超过 %dh 自动重试时限' % RETRY_MAX_AGE_HOURS
        previous = (delivery.get('last_error') or '').strip()
        message = ('%s（%s）' % (previous, note)) if previous else note
        self._update_delivery(delivery.get('id'), {
            'status': STATUS_DEAD,
            'next_retry_at': None,
            'last_error': message[:LAST_ERROR_LIMIT],
        })

    def _update_delivery(self, delivery_id: Optional[int], data: Dict[str, Any]) -> bool:
        if delivery_id is None or self.ds is None:
            return False
        try:
            self.ds.update(DELIVERIES_TABLE, delivery_id, data)
            return True
        except Exception as e:
            logger.warning(
                "[change_event] 投递状态回填失败: delivery=%s err=%s", delivery_id, e
            )
            return False

    @staticmethod
    def retry_delay_seconds(attempts: int) -> Optional[int]:
        """第 attempts 次失败后的退避秒数；None 表示不自动重试。

        退避表与上限的唯一真源：``meta.core.outbound_pipeline.retry_delay_seconds``。
        """
        return _core_retry_delay_seconds(attempts)

    @staticmethod
    def _parse_time(value: Any) -> Optional[datetime]:
        if not value:
            return None
        if isinstance(value, datetime):
            return value
        try:
            return datetime.fromisoformat(str(value).replace('Z', '+00:00')).replace(tzinfo=None)
        except Exception:
            return None

    # --------------------------------------------------- 消息来源（v2.2 §9-B）
    def dispatch_message(self, occurrence: Dict[str, Any]) -> Dict[str, Any]:
        """把一条 `message_occurrences` 投递到 in_app 收件箱。

        消息来源不写 `change_events`，也不参与事件状态聚合；幂等键为
        `(source_type='message', source_id=occurrence.id, recipient_key, channel)`。
        返回 `{'status': delivered|skipped|failed, 'delivery_id': ...}`。
        """
        if self.ds is None:
            return {'status': 'skipped', 'delivery_id': None}
        occurrence = occurrence or {}
        occurrence_id = occurrence.get('id')
        user_id = occurrence.get('user_id')
        message_type = occurrence.get('message_type')
        if not occurrence_id or not user_id or message_type not in ('E', 'W'):
            return {'status': 'skipped', 'delivery_id': None}
        if not self._delivery_column_ok('source_type'):
            logger.warning('[change_event] 投递表未迁移（缺 source_type），跳过消息派发')
            return {'status': 'skipped', 'delivery_id': None}

        recipient_key = 'user:%s' % user_id
        channel = 'in_app'
        existing = self.ds.find(
            DELIVERIES_TABLE,
            filters={
                'source_type': 'message',
                'source_id': occurrence_id,
                'recipient_key': recipient_key,
                'channel': channel,
            },
            limit=1,
        )
        if existing and existing[0].get('status') in ('delivered', 'skipped'):
            return {'status': existing[0].get('status'),
                    'delivery_id': existing[0].get('id')}

        delivery_id = (existing[0].get('id') if existing else None)
        if delivery_id is None:
            delivery_id = self.ds.insert(DELIVERIES_TABLE, {
                'source_type': 'message',
                'source_id': occurrence_id,
                'event_id': occurrence.get('event_id'),
                'message_occurrence_id': occurrence_id,
                'recipient_key': recipient_key,
                'user_id': user_id,
                'channel': channel,
                'status': STATUS_PENDING,
                'attempts': 0,
                'created_at': datetime.now().isoformat(),
            })

        status = 'failed'
        try:
            from meta.services.notification_inbox_service import NotificationInboxService
            inbox_id = NotificationInboxService(self.ds).create_for_message(
                user_id, delivery_id, occurrence)
            status = 'delivered' if inbox_id else 'skipped'
            # P1-g：消息声明「需处理」（occurrence 覆盖 / 目录定义）→ 派生待办任务
            if inbox_id and _message_action_required(occurrence):
                try:
                    from meta.services.notification_task_bridge import (
                        NotificationTaskBridge,
                    )
                    NotificationTaskBridge(self.ds).create_task_for_inbox(
                        inbox_id, task_type='approval'
                    )
                except Exception as bridge_error:  # noqa: BLE001 - 派生失败不阻塞消息
                    logger.warning(
                        '[change_event] 消息派生任务失败: occurrence=%s err=%s',
                        occurrence_id, bridge_error)
        except Exception as e:  # noqa: BLE001 - 单条消息失败不影响其它消息
            logger.warning('[change_event] 消息投递失败: occurrence=%s err=%s',
                           occurrence_id, e)
            self.ds.update(DELIVERIES_TABLE, delivery_id, {
                'status': 'failed', 'attempts': int(
                    (existing[0].get('attempts') if existing else 0) or 0) + 1,
                'last_error': str(e)[:500],
            })
            return {'status': 'failed', 'delivery_id': delivery_id}

        self.ds.update(DELIVERIES_TABLE, delivery_id, {
            'status': status,
            'attempts': int((existing[0].get('attempts') if existing else 0) or 0) + 1,
            'delivered_at': datetime.now().isoformat() if status == 'delivered' else None,
            'last_error': None,
        })
        return {'status': status, 'delivery_id': delivery_id}

    @staticmethod
    def normalize_event(event: Dict[str, Any]) -> Dict[str, Any]:
        """把 DB 行里的 JSON 字符串字段还原为对象，供重投使用。"""
        if not event:
            return event
        normalized = dict(event)
        for key in ('changed_fields', 'old_values', 'new_values', 'payload', 'channels'):
            value = normalized.get(key)
            if isinstance(value, str):
                try:
                    normalized[key] = json.loads(value)
                except Exception:
                    pass
        return normalized

    def _deliver(
        self,
        sub: Dict[str, Any],
        event: Dict[str, Any],
        delivery_id: Optional[int] = None,
    ) -> str:
        channel = self._channel(sub)
        # [M2-02] 模板声明支持的渠道不含当前渠道 → 记 skipped（不进入无意义重试）
        template = self._template_for(event)
        if template is not None:
            from meta.services.notification_template_service import channel_supported
            if not channel_supported(template, channel):
                self._last_error = (
                    "模板 %s 不支持渠道 %s" % (template.get('event_name'), channel))
                return 'skipped'
        try:
            if channel in ('webhook', 'im'):
                outcome = self._route_webhook(sub, event, delivery_id)
            elif channel in ('email', 'sms'):
                logger.debug(
                    "[change_event] channel=%s 本期未启用，跳过订阅 %s", channel, sub.get('id')
                )
                outcome = 'skipped'
            else:
                outcome = self._deliver_in_app(sub, event, delivery_id)
        except Exception as e:
            logger.warning(
                "[change_event] deliver failed: subscription=%s channel=%s err=%s",
                sub.get('id'), channel, e,
            )
            self._last_error = str(e)
            return 'failed'

        if outcome == 'failed' and not self._last_error:
            self._last_error = f'channel={channel} 投递失败'
        if outcome == 'skipped' and not self._last_error:
            self._last_error = f'channel={channel} 未启用或缺少投递目标'
        return outcome

    def _deliver_in_app(
        self,
        sub: Dict[str, Any],
        event: Dict[str, Any],
        delivery_id: Optional[int] = None,
    ) -> str:
        user_id = sub.get('user_id')
        if user_id is None:
            return 'skipped'

        # P1-b：先落收件箱（离线补偿），再推送在线连接
        inbox_id = None
        unread_count = 0
        if self.ds is not None and delivery_id is not None:
            try:
                from meta.services.notification_inbox_service import (
                    NotificationInboxService,
                )
                inbox = NotificationInboxService(self.ds)
                inbox_id = inbox.create_for_event(user_id, delivery_id, event)
                unread_count = inbox.unread_count(user_id)
            except Exception as e:
                logger.warning(
                    "[change_event] inbox 落库失败: event_id=%s user=%s err=%s",
                    event.get('id'), user_id, e,
                )

        # P1-g：订阅声明「需处理」时派生待办任务（失败降级，不阻塞消息）
        task_id = None
        if inbox_id and sub.get('action_required') in (1, True, '1', 'true', 'True'):
            try:
                from meta.services.notification_task_bridge import (
                    NotificationTaskBridge,
                )
                task_id = NotificationTaskBridge(self.ds).create_task_for_inbox(
                    inbox_id, task_type='approval'
                )
            except Exception as e:
                logger.warning(
                    "[change_event] 派生任务失败: inbox_id=%s err=%s", inbox_id, e
                )

        from meta.services.websocket_manager import websocket_manager
        sent = websocket_manager.emit_to_user(user_id, 'change_event', {
            'inbox_id': inbox_id,
            'task_id': task_id,
            'unread_count': unread_count,
            'object_type': event.get('object_type'),
            'object_id': event.get('object_id'),
            'event_type': event.get('event_type'),
            'changed_fields': event.get('changed_fields') or [],
            'old_values': event.get('old_values') or {},
            'new_values': event.get('new_values') or {},
            'payload': event.get('payload') or {},
            'subscription_id': sub.get('id'),
            'timestamp': event.get('created_at') or datetime.now().isoformat(),
        })
        logger.debug("[change_event] in_app user=%s sent_sids=%s", user_id, sent)
        return 'delivered'

    def _deliver_webhook(self, sub: Dict[str, Any], event: Dict[str, Any]) -> str:
        target = self._delivery_target(sub)
        url = target['url']
        if not url:
            logger.debug("[change_event] subscription=%s 缺投递地址，跳过", sub.get('id'))
            return 'skipped'
        # P1-d 限速：外部通道（含飞书群机器人 / 应用 IM）同通道串行 + 每秒上限
        channel = self._channel(sub)
        self.rate_limiter.acquire(channel if channel in RATE_LIMIT_CHANNELS else 'webhook')
        im_chat_id = parse_feishu_im_target(url)
        if im_chat_id is not None:
            return self._deliver_feishu_im(sub, event, im_chat_id)
        if is_feishu_bot_url(url):
            return self._deliver_feishu_bot(sub, event, url, target['secret'])
        from meta.services.webhook_service import (
            WebhookConfig, WebhookPayload, WebhookService,
        )
        payload = WebhookPayload(
            event_id=int(event.get('id') or 0),
            object_type=event.get('object_type') or '',
            object_id=event.get('object_id'),
            event_type=event.get('event_type') or '',
            changed_fields=event.get('changed_fields') or [],
            old_values=event.get('old_values') or {},
            new_values=event.get('new_values') or {},
            timestamp=event.get('created_at') or '',
        )
        config = WebhookConfig(
            url=url, secret=target['secret'], timeout=target['timeout'])
        # 单次投递，不在此处叠加指数退避重试（重试由 POST /events/<id>/retry 触发）
        result = WebhookService(self.ds).deliver(config, payload)
        if result.success:
            return 'delivered'
        if result.error:
            self._last_error = result.error
        elif result.status_code:
            self._last_error = 'HTTP %s' % result.status_code
        else:
            self._last_error = 'webhook 投递失败'
        # spec P1-7：4xx（408/429 除外）为永久错误，不再自动重试
        self._permanent = not self.is_retryable_status(result.status_code)
        return 'failed'

    def _route_webhook(self, sub: Dict[str, Any], event: Dict[str, Any],
                       delivery_id: Optional[int]) -> str:
        """webhook/im 通道分流：跨实例连接走 B2B，其余保持事件 webhook。"""
        connection = self._resolve_connection(sub)
        if connection and connection.get('peer_instance_code'):
            peer = connection.get('peer_instance_code')
            origin = event.get('origin_instance_code') or ''
            # S5 防回环：事件由该对端入站产生时，不再回发给它
            if origin and origin == peer:
                self._last_error = 'echo_suppressed'
                return 'skipped'
            # S6 单跳转发：入站派生的任何事件都不再向其他对端二次转发
            if origin:
                self._last_error = 'derived_event_suppressed'
                return 'skipped'
            return self._deliver_b2b(connection, delivery_id)
        return self._deliver_webhook(sub, event)

    def _deliver_b2b(self, connection: Dict[str, Any],
                     delivery_id: Optional[int]) -> str:
        """跨实例 HTTP + HMAC 投递（端点 / 密钥全部来自连接行）。"""
        if delivery_id is None:
            self._last_error = '跨实例连接不支持测试发送（需真实投递记录）'
            return 'skipped'
        from meta.core.collaboration_port import build_b2b_transport

        try:
            outcome = build_b2b_transport(self.ds).deliver(int(delivery_id))
        except Exception as exc:  # noqa: BLE001 - 失败由调度器记录并重试
            self._last_error = str(exc)
            return 'failed'
        if outcome.detail:
            self._last_error = outcome.detail
        if outcome.status == 'delivered':
            return 'delivered'
        if outcome.status == 'dead':
            self._permanent = True
        return 'failed'

    def _deliver_feishu_im(
        self, sub: Dict[str, Any], event: Dict[str, Any], chat_id: str
    ) -> str:
        """走飞书应用 IM 发送到群（需 FEISHU_* / LARK_* 应用凭证）。"""
        from meta.services.integration_credential_service import (
            IntegrationConfigError,
            IntegrationUpstreamError,
            integration_credential_service,
        )

        target = chat_id or integration_credential_service.default_feishu_chat_id()
        if not target:
            logger.warning(
                "[change_event] feishu IM 缺 chat_id（订阅未指定且环境变量未配置）: "
                "subscription=%s", sub.get('id')
            )
            return 'skipped'

        body = {
            'receive_id': target,
            'msg_type': 'text',
            'content': json.dumps(
                {'text': self._feishu_text(event)}, ensure_ascii=False
            ),
        }
        try:
            payload = integration_credential_service.feishu_request(
                'POST',
                '/im/v1/messages',
                query={'receive_id_type': 'chat_id'},
                body=body,
            )
        except IntegrationConfigError as e:
            logger.warning("[change_event] feishu IM 未配置凭证: %s", e)
            return 'failed'
        except IntegrationUpstreamError as e:
            logger.warning("[change_event] feishu IM 上游失败: %s", e)
            return 'failed'

        if payload.get('code') != 0:
            logger.warning(
                "[change_event] feishu IM 拒绝投递: subscription=%s code=%s msg=%s",
                sub.get('id'), payload.get('code'), payload.get('msg'),
            )
            return 'failed'
        return 'delivered'

    def _deliver_feishu_bot(
        self,
        sub: Dict[str, Any],
        event: Dict[str, Any],
        url: str,
        secret: Optional[str] = None,
    ) -> str:
        """投递到飞书自定义群机器人（无需应用凭证，仅需 webhook 地址 + 可选签名密钥）。"""
        body: Dict[str, Any] = {
            'msg_type': 'text',
            'content': {'text': self._feishu_text(event)},
        }
        secret = (secret or sub.get('webhook_secret') or '').strip()
        if secret:
            timestamp = str(int(time.time()))
            body['timestamp'] = timestamp
            body['sign'] = feishu_bot_sign(timestamp, secret)

        request = urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        try:
            with urllib.request.urlopen(request, timeout=FEISHU_BOT_TIMEOUT) as response:
                raw = response.read().decode('utf-8') or '{}'
        except urllib.error.HTTPError as e:
            logger.warning(
                "[change_event] feishu bot HTTP %s: subscription=%s err=%s",
                e.code, sub.get('id'), e.reason,
            )
            self._last_error = 'HTTP %s %s' % (e.code, e.reason)
            self._permanent = not self.is_retryable_status(e.code)
            return 'failed'
        except Exception as e:
            logger.warning(
                "[change_event] feishu bot deliver failed: subscription=%s err=%s",
                sub.get('id'), e,
            )
            self._last_error = str(e)
            return 'failed'

        try:
            payload = json.loads(raw)
        except ValueError:
            logger.warning("[change_event] feishu bot 返回非 JSON: %r", raw[:200])
            return 'failed'

        # 新格式 {"code":0,"msg":"success"}；旧格式 {"StatusCode":0}
        code = payload.get('code', payload.get('StatusCode'))
        if code not in (0, None):
            logger.warning(
                "[change_event] feishu bot 拒绝投递: subscription=%s code=%s msg=%s",
                sub.get('id'), code, payload.get('msg') or payload.get('StatusMessage'),
            )
            return 'failed'
        return 'delivered'

    @staticmethod
    def _feishu_text(event: Dict[str, Any]) -> str:
        event_type = normalize(event.get('event_type'))
        label = EVENT_TYPE_LABELS.get(event_type, event_type or '变更')
        object_type = event.get('object_type') or '-'
        object_id = event.get('object_id')
        lines = [f'[变更事件] {object_type} {object_id} 已{label}']
        changed = event.get('changed_fields') or []
        if isinstance(changed, str):
            changed = [changed]
        if changed:
            lines.append('变更字段: ' + ', '.join(str(f) for f in changed))
        timestamp = event.get('created_at') or datetime.now().isoformat()
        lines.append(f'时间: {timestamp}')
        return '\n'.join(lines)

    # ----------------------------------------------------------------- status
    def _refresh_event_status(self, event_id: int) -> None:
        """按投递集合聚合事件状态（spec §8）：
        pending → delivered(全部成功) / delivered+partial / failed+all_failed /
        delivered+all_skipped / pending。
        """
        if not event_id or self.ds is None:
            return
        try:
            rows = self.ds.find(DELIVERIES_TABLE, filters={'event_id': event_id}) or []
        except Exception as e:
            logger.warning(
                "[change_event] 状态聚合查询失败: event_id=%s err=%s", event_id, e
            )
            # 兼容未建投递表的旧库：无投递记录可聚合，按无接收方完成
            msg = str(e).lower()
            if 'no such table' in msg or getattr(e, 'pgcode', '') == '42P01':
                self._mark(event_id, STATUS_DELIVERED, STATUS_REASON_NO_SUBSCRIBER)
            return

        statuses = [row.get('status') for row in rows]
        status, reason = aggregate_event_status(statuses)
        self._mark(event_id, status, reason)

    def _mark(self, event_id: int, status: str, reason: Optional[str] = None) -> None:
        """事件状态是投递集合的投影（FR-15）：不递增 retry_count，
        delivered_at 取投递行的 MAX(delivered_at)。"""
        if not event_id or self.ds is None:
            return
        update: Dict[str, Any] = {'status': status, 'status_reason': reason}
        if status == STATUS_DELIVERED:
            update['delivered_at'] = self._max_delivered_at(event_id)
        try:
            self.ds.update(EVENTS_TABLE, event_id, update)
        except Exception as e:
            # 兼容未执行 add_change_event_retry_columns.sql 的旧表：缺少 status_reason 时
            # 退化为只更新 status（delivered_at 仍保留）。
            if 'status_reason' in str(e).lower():
                update.pop('status_reason', None)
                try:
                    self.ds.update(EVENTS_TABLE, event_id, update)
                    return
                except Exception as retry_err:
                    e = retry_err
            logger.warning("[change_event] mark status failed: event_id=%s err=%s", event_id, e)

    def _max_delivered_at(self, event_id: int) -> Optional[str]:
        """投递完成时间的唯一真源：MAX(notification_deliveries.delivered_at)。"""
        from meta.core.tenant_sql_guard import apply_tenant_scope

        try:
            sql, params = apply_tenant_scope(
                'SELECT MAX(delivered_at) FROM %s WHERE event_id = ?'
                % DELIVERIES_TABLE, [event_id], DELIVERIES_TABLE,
                data_source=self.ds)
            row = self.ds.execute(sql, params).fetchone()
        except Exception:
            return datetime.now().isoformat()
        value = row[0] if row else None
        return value or datetime.now().isoformat()