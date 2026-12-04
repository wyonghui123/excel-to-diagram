# 电子签 P1 收口：发起入口 / 到期作业 / 失败补偿 —— Spec + RFC

| 项目 | 内容 |
| --- | --- |
| 文档状态 | 待确认（Spec 完成，等待授权开发） |
| 日期 | 2026-12-04 |
| 上游规范 | [spec-platform-e-signature-2026-12-03.md](./spec-platform-e-signature-2026-12-03.md) |
| 已有实现基线 | commit `ce0bcdc5`（`request.failed` 事件、`fail_request`、签署页、动作元数据） |
| 影响范围 | `meta/services/signature/*`、`meta/api/signature_api.py`、`meta/schemas/signature_request.yaml`、`meta/jobs/*`、`meta/handlers/*`、`src/views/signature/*`、`src/views/ObjectDetailPage.vue`、`src/router/modules/signature.js` |
| 是否含数据迁移 | 否（无表结构变更） |

---

## 0. 已确认决策（本次实现口径）

以下口径已由用户逐项确认，本文档不再提供备选：

| # | 决策项 | 结论 |
| --- | --- | --- |
| D1 | 发起主入口 | 采购合同详情页（通用 BO 详情页，profile 驱动挂载）为主入口；签署请求列表页提供「新建签署」兜底 |
| D2 | 到期收敛机制 | 定时作业遍历**全部租户**作为权威路径；读路径懒收敛保留为兜底（同一函数、幂等） |
| D3 | 失败补偿权限 | 使用权限码 `signature_request:fail`（由 YAML action 推导，不手写） |
| D4 | 失败可操作状态 | 仅 `pending` / `in_progress` 可置失败（与 `REQUEST_TRANSITIONS` 一致） |
| D5 | 失败原因 | 必填（`reason.strip()` 非空），服务层校验 |
| D6 | 失败入口形态 | 详情页动作条 + 二次确认 + 原因输入 |
| D7 | 签署文件来源 | 只允许从该业务对象已上传的 `attachments` 中选择；后端校验挂接关系 |
| D8 | 草稿 | 支持「保存草稿」「保存并提交」，草稿可再次编辑 |
| D9 | 已签文件下载 | 不存在 `download_signed` 能力码；以文档行 `signed_attachment_id` 是否回流为唯一事实；无文件则**隐藏**动作（不置灰） |
| D10 | `failed` 语义 | 终态；重新签署必须新建请求，不支持失败后复用 |

---

## 1. 背景与目标

### 1.1 现状事实（2026-12-04 代码核对）

| 能力 | 现状 | 结论 |
| --- | --- | --- |
| `request.failed` 事件 | `constants.py` 已有状态映射、转移与终态集合；`signature_event.yaml` 已登记；`record_event` 已级联 `_skip_remaining_tasks` 并触发 `on_failed` | ✅ 已完成 |
| `fail_request` 服务函数 | `service.py#fail_request` 已实现：仅 `ACTIVE_REQUEST_STATUSES` 可置失败，否则 409 `Conflict` | ⚠️ 缺原因必填校验 |
| 失败动作元数据 | `ui.py#ACTION_META` 无 `fail`；`allowed_actions` 不下发 | ❌ 缺失 |
| 失败 API | `signature_api.py` 无 `/fail` 路由 | ❌ 缺失 |
| 失败权限码 | `signature_request.yaml` actions 无 `signature_request_fail`，权限不会播种 | ❌ 缺失 |
| 到期定时作业 | `DEFAULT_JOBS` 已有 `signature_status_poll`（`*/10`），handler 先 `expire_due_requests` 再 `poll_pending`，但仅覆盖 handler 当前租户 | ⚠️ 非默认租户不会到期 |
| 跨租户作业先例 | `meta/jobs/strategic_contract_jobs.py::run_expiry` 使用 raw `ds.query` 全租户扫描；`meta/handlers/strategic_contract_handlers.py` 提供 `TaskHandler` 适配 | ✅ 可复用模式 |
| 发起入口 | 全仓无前端调用创建接口；无创建页、无路由、无合同详情挂载 | ❌ 缺失 |
| 场景元数据 | `GET /signature/scenes` 只返回 `scene/name/description/default_auth_level/expiry_days/...`，不含 `business_object`、`require_approved`、`participants`、`documents` | ⚠️ 不足以驱动创建页与挂载 |
| 列表过滤 | 支持 `business_object_type`，不支持 `business_object_id` | ⚠️ 详情页面板无法按单据过滤 |
| 已签文件 | `GET /signature_documents/<id>/content` 已优先返回 `signed_attachment_id` 对应文件；详情返回原始 `documents` 行 | ⚠️ 前端无法区分「已签可用」，且无 `variant` 语义 |
| 附件选择 | `GET /attachments/by-target?target_type=&target_id=&link_role=` 已存在 | ✅ 可复用 |

### 1.2 问题

1. **发不起来**：平台只有「签署请求列表/详情/签署页」，没有任何创建入口，业务方无法从合同发起签署。
2. **到期不收敛**：多租户部署下，非当前租户的到期请求只能靠人工打开列表触发（或永不收敛）。
3. **失败无法补偿**：厂商不可恢复错误 / 人工判定失败时，请求会永久停在 `in_progress`，占用签署入口且无法新建。
4. **已签文件不可辨识**：文件是否已回流只能靠后端字段猜测，前端无稳定契约。

### 1.3 目标（可度量）

| 目标 | 度量 |
| --- | --- |
| 合同详情可发起签署 | 从采购合同详情页 2 次点击内进入创建页，且自动带出 `business_object_type/id/scene` |
| 创建闭环 | 支持草稿保存、草稿编辑、保存并提交；提交后进入签署详情 |
| 到期全租户收敛 | 作业单轮覆盖 `signature_requests` 中所有 `pending/in_progress` 租户；重复执行不产生重复事件 |
| 失败补偿可运营 | 有权限的运营在详情页 2 步内将 `pending/in_progress` 置失败，原因必填并进入事件链 |
| 已签文件可下载 | 有已签文件的文档行展示「下载已签文件」；无文件的行不展示 |

### 1.4 非目标

- 不新增 provider 适配器，不实现新的厂商协议（真实厂商接入另行立项）。
- 不改造签署页（`/sign/:token`）交互。
- 不实现失败后的「重新发起」快捷复用；按 D10 新建请求。
- 不重构通用附件中心、不改变附件上传/挂接权限模型。
- 不为 `signature_request` 生成通用 CRUD API（保持 `skip_generic_api: true`）。

---

## 2. 需求类型总览

| 类型 | 编号 | 内容 | 主要承载 |
| --- | --- | --- | --- |
| 业务需求 | BR-1 | 合同审批通过后可在线发起电子签署 | FR-A |
| 业务需求 | BR-2 | 到期请求必须自动收敛，不依赖人工 | FR-B |
| 业务需求 | BR-3 | 厂商异常时可人工判定失败并留痕 | FR-C |
| 用户需求 | UR-1 | 业务员从合同详情直接发起，不重复录入单据信息 | FR-A2/A3 |
| 用户需求 | UR-2 | 运营能在详情页看到并执行失败补偿 | FR-C6 |
| 方案需求 | SR-1 | 入口、动作、权限、调度均由元数据/单一函数派生 | §6.1 |
| 功能需求 | FR-A1 ~ FR-D3 | 见 §3 | — |
| 非功能需求 | NFR-1 ~ NFR-6 | 见 §4 | — |
| 外部接口需求 | IF-1 ~ IF-5 | 见 §5 | — |
| 过渡需求 | TR-1 ~ TR-3 | 见 §6.3 | — |

---

## 3. 功能需求

### 3.1 A 组：发起入口

#### FR-A1 场景元数据扩展（后端）

`GET /api/v1/signature/scenes` 的每一项在现有字段基础上**新增**（全部为 additive，不删不改）：

| 字段 | 类型 | 来源 | 用途 |
| --- | --- | --- | --- |
| `business_object` | string | profile `business_object` | 前端判断「当前 BO 是否可签署」；创建页自动带出 |
| `require_approved` | bool | profile `require_approved` | 详情面板提示；提交时由 target `can_start` 强制 |
| `participants` | array | profile `participants` | 创建页参与方模板预填（role/party_type/order_no/auth_level） |
| `documents` | array | profile `documents` | 创建页附件筛选提示（source/attachment_role） |

验收标准：
- AC-A1.1 响应新增字段值与 profile YAML 完全一致（以 `purchase_contract` 为例：`business_object=purchase_contract`、`require_approved=true`、2 条 participants、1 条 documents）。
- AC-A1.2 现有字段与已有前端消费不受影响。

#### FR-A2 创建/编辑页（前端）

新增 `src/views/signature/SignatureRequestCreatePage.vue`：

| 区块 | 字段 | 规则 |
| --- | --- | --- |
| 基本信息 | 场景 `scene` | 下拉来自 `listSignatureScenes()`；选中后带出 `business_object_type`、`auth_level_required`、`expires_at` 默认值 |
| 基本信息 | 业务对象 `business_object_type` + `business_object_id` | 由入口预填并锁定展示；无预填时可选场景后手工填写 ID |
| 基本信息 | 主题 `subject` | 必填；入口可带 `subject` query 预填 |
| 基本信息 | 服务商 `provider_id` | 可选（草稿保存不强制），下拉来自 `listSignatureProviders()` |
| 基本信息 | 最低认证等级 `auth_level_required` | 默认 = 场景 `auth_level`，只允许 ≥ 场景值 |
| 基本信息 | 到期时间 `expires_at` | 默认 = 当前时间 + 场景 `expires_days` 天 |
| 参与方 | 行编辑 | 默认按场景 `participants` 生成；可增删；`role`/`party_type`/`auth_level` 选项来自 `signature_participant` ui-meta；`order_no` 正整数；`auth_level` ≥ 场景值 |
| 签署文件 | 附件多选 | 数据源 `GET /attachments/by-target?target_type=<business_object_type>&target_id=<business_object_id>`；行内展示文件名/大小/哈希；默认勾选 `link_role=contract`（若存在）；至少选择 1 个 |

行为：
- 路由 `/signature-requests/create`，name `signature-request-create`，`hiddenFromMenu: true`；支持 `?object_type=&object_id=&scene=&subject=&request_id=`。
- 「保存草稿」→ `POST /signature_requests`（`request.status` 缺省 `draft`）。
- 「保存并提交」→ 创建成功后按返回的 `request.id` 调 `POST /signature_requests/<id>/submit`；`provider_id` 取表单值。
- 编辑模式（`request_id` 存在）→ `GET /signature_requests/<id>` 回填，仅 `draft` 可保存；保存走 `PATCH /signature_requests/<id>`。
- 提交失败（如 `can_start` 未通过、provider 不支持）展示后端 `message`，保留表单内容。

验收标准：
- AC-A2.1 从合同详情进入时，`object_type/object_id/scene/subject` 已预填且不可被误改为其他单据。
- AC-A2.2 未选文件或参与方为空时，前端阻止提交并提示；后端同样拒绝（双层校验）。
- AC-A2.3 保存草稿后可在列表/详情看到 `draft`；再次进入创建页可回填并保存。
- AC-A2.4 保存并提交成功后跳转 `signature-request-detail`。

#### FR-A3 合同详情挂载面板（主入口）

新增 `src/views/signature/components/SignatureRequestPanel.vue`，并在 `ObjectDetailPage.vue` 中按**场景元数据动态挂载**：

- 应用启动后首次打开任意详情页时，拉取一次 `listSignatureScenes()`（模块级 Promise 缓存，失败不影响详情页）。
- 若当前 `objectType` 命中某个 scene 的 `business_object`，在 `DetailPage` 下方渲染面板。
- 面板内容：
  - 该单据的签署请求列表（`GET /signature_requests?business_object_type=&business_object_id=&limit=20`），列：编号、主题、状态、创建时间；状态标签/颜色复用 `useSignatureMeta(['signature_request'])`。
  - 右上角「发起签署」按钮 → 创建页并传入 `object_type/object_id/scene/subject`。
  - `require_approved=true` 时不额外请求审批状态；提交阶段的 `can_start` 为唯一拦截点，错误 toast 展示。
- 面板不复制任何状态判断/动作文案；列表项点击跳转签署详情。

验收标准：
- AC-A3.1 新增可签署 BO 只需新增 profile，无需改前端（挂载由 `business_object` 驱动）。
- AC-A3.2 非签署 BO（如 `supplier`）详情页不出现面板，且无额外报错。
- AC-A3.3 `signature_request` 自身详情页不出现面板（其 `business_object` 不等于任何 profile 值）。

#### FR-A4 列表页兜底入口（前端）

`SignatureRequestListPage.vue` 增加「新建签署」按钮（筛选区右侧），跳转创建页（无预填）。

验收标准：AC-A4.1 无 query 时创建页可手工选择场景并填写单据 ID；其余字段同 FR-A2。

#### FR-A5 列表按业务对象过滤（后端）

`GET /api/v1/signature_requests` 新增可选参数 `business_object_id`（正整数），与现有 `business_object_type` 组合过滤；`service.list_requests` 增加同名参数并下推到查询条件。

验收标准：
- AC-A5.1 同时传 `business_object_type` + `business_object_id` 只返回该单据请求。
- AC-A5.2 不传时行为与现状一致；非法值返回 400 `SIGNATURE_INVALID` 或忽略（二选一，实施时统一为忽略非正整数并记录）。

#### FR-A6 签署文件来源校验（后端）

在 `create_draft` / `update_draft` / `submit_request` 三处，对 `documents[].source_attachment_id` 执行同一校验函数：

- 附件必须存在且属于当前租户；
- 附件必须已通过 `attachment_links` 挂接到 `(business_object_type, business_object_id)`（`is_active` 语义按附件服务现状）；
- 不满足 → 400 `SIGNATURE_INVALID`，消息包含文件名。

实现约束：
- 校验函数放在签名服务层（如 `_assert_documents_linked`），三处调用，禁止前端单独承担；
- 表名/列名复用现有常量与 `MetadataResolver`，不新增硬编码表名。

验收标准：
- AC-A6.1 选择未挂接附件时创建/提交被拒绝。
- AC-A6.2 正常挂接附件通过，`submit` 仍执行既有哈希冻结。

---

### 3.2 B 组：到期定时作业（全租户）

#### FR-B1 全租户到期作业（后端）

新增 `meta/jobs/signature_jobs.py::run_expire(ds=None) -> Dict`：

```
1. ds = ds or get_data_source()
2. tenant_ids = raw query:
   SELECT DISTINCT tenant_id FROM signature_requests
   WHERE status IN ('pending', 'in_progress')
3. for tenant_id in tenant_ids:
       try: stats = service.expire_due_requests(ds, tenant_id=tenant_id)
       except: 收集失败租户，继续下一个
4. 返回 {'tenants': n, 'scanned': n, 'expired': n, 'failed_tenants': [...]}
```

约束：
- 到期规则只有一个实现：`service.expire_due_requests`（不复制 `_is_due` 判断）。
- 显式传 `tenant_id`，不依赖 `current_tenant_id`。
- 单租户异常隔离，不中断其他租户。
- 重复执行幂等：已是 `expired` 的请求不重复记录事件。

验收标准：
- AC-B1.1 两个租户各有到期请求，单次 `run_expire` 后两条均 `expired`，事件链完整。
- AC-B1.2 连续执行两次，第二次 `expired=0`，事件数不变。
- AC-B1.3 某租户抛异常时其他租户仍完成，结果含 `failed_tenants`。

#### FR-B2 作业处理器（后端）

`meta/handlers/signature_handlers.py` 新增 `SignatureExpiryHandler(TaskHandler)`：

- `execute(params, context)` → 调用 `run_expire()`；
- 返回 `TaskResult(success, data=stats)`；存在 `failed_tenants` 时 `success=False`，`error` 汇总租户 ID（截断）。

验收标准：AC-B2.1 处理器返回值可被调度器记录；失败时任务状态为失败且可见错误摘要。

#### FR-B3 作业注册

- `meta/core/maintenance_scheduler.py#DEFAULT_JOBS` 新增：

```python
{'code': 'signature_expiry', 'name': '签署请求到期收敛',
 'schedule': '*/10 * * * *', 'handler': 'signature_expiry',
 'enabled': True}
```

- `meta/server.py` 注册 `signature_expiry -> SignatureExpiryHandler()`（与现有 handler 注册方式一致）。

约束：`maintenance_scheduler.py` 与 `server.py` 为并行会话在途文件，实施前必须重新读取并以最小 diff 追加，禁止格式化整文件。

验收标准：AC-B3.1 调度器列表可见 `signature_expiry`，`run-now` 可手工触发。

#### FR-B4 职责收敛

- `SignatureStatusPollHandler` 移除 `expire_due_requests` 调用，只保留 `poll_pending`（到期统一由 `signature_expiry` 负责）。
- 读路径懒收敛（`list_requests` / `get_request_detail`）**保留**：同一函数、幂等，作为即时性兜底，不作为多租户覆盖机制。

验收标准：AC-B4.1 grep 到 `expire_due_requests` 的调用点仅剩：`signature_jobs.run_expire`、读路径兜底、直接测试；poll handler 中不存在。

---

### 3.3 C 组：运营失败补偿

#### FR-C1 YAML 动作（权限与元数据播种）

`meta/schemas/signature_request.yaml#actions` 新增：

```yaml
- id: signature_request_fail
  name: 置为失败
  type: custom
  method: POST
  path: /api/v1/signature_requests/{id}/fail
```

权限码由 `MetaAction.get_permission_code` 推导为 `signature_request:fail`，经 `derive_object_permissions` 自动播种，禁止手写权限脚本。

验收标准：
- AC-C1.1 `permissions` 表存在 `signature_request:fail`。
- AC-C1.2 `validate_consistency()` 无 missing。

#### FR-C2 动作元数据与派生（后端）

`meta/services/signature/ui.py`：

- `ACTION_META['fail'] = {'label': '置为失败', 'confirm': True, 'style': 'danger',
  'prompt': {'field': 'reason', 'label': '失败原因', 'required': True, 'placeholder': '说明失败原因（必填，将写入事件链）'}}`
- `allowed_actions(ds, request, *, tenant_id, is_admin=False, can_fail=False)`：
  - 在既有守卫（`origin != 'external'`）内，当 `'failed' in transitions` 且 `can_fail` 时追加 `fail`；
  - `draft` 的转移集合不含 `failed`，天然不出现；
  - 不新增对 `provider_capabilities` 的依赖（人工判定，与厂商能力无关）。
- `inject_actions(...)` 透传 `can_fail`。

验收标准：
- AC-C2.1 `pending/in_progress` + `can_fail=True` → 含 `fail`；`can_fail=False` → 不含。
- AC-C2.2 `draft/completed/declined/expired/cancelled/failed` → 永不含 `fail`。
- AC-C2.3 `origin=external` → 永不含 `fail`。

#### FR-C3 API 与权限执行（后端）

`meta/api/signature_api.py` 新增：

```python
@signature_bp.route('/signature_requests/<int:request_id>/fail', methods=['POST'])
@login_required
@require_permission('signature_request:fail')
def fail_signature_request(request_id):
    body = _body()
    try:
        result = service.fail_request(_ds(), request_id, tenant_id=_tid(),
                                      reason=body.get('reason'))
    except (SignatureError, ProviderError) as exc:
        return _provider_fail(exc)
    return ok(result)
```

同时：
- 详情/列表在调用 `allowed_actions` / `inject_actions` 时传入 `can_fail=evaluate_code(_user(), 'signature_request:fail')`；
- 文件头注释的接口清单同步追加 `/fail`。

错误契约：无权限 403；非活动状态 409；请求不存在/跨租户 404；原因缺失 400。

验收标准：AC-C3.1 无权限账号调用返回 403；有权限账号成功；跨租户 404。

#### FR-C4 原因必填（服务层唯一校验）

`service.fail_request` 开头：

```python
reason = (reason or '').strip()
if not reason:
    raise SignatureError('SIGNATURE_INVALID', '必须填写失败原因', 400)
```

事件 payload 固定为 `{'reason': reason}`（不再有 `None` 分支）。
同步修改既有测试中对 `fail_request` 的无原因调用。

验收标准：AC-C4.1 空白/缺失原因 → 400，且不写任何事件；AC-C4.2 合法原因 → `request.failed` payload 含原文。

#### FR-C5 前端动作条（确认 + 原因）

- `SignatureActionBar.vue`：当 action 带 `prompt` 时，使用 `ElMessageBox.prompt`（`inputValidator` 校验必填），确认后 `emit('action', {...action, values: {reason}})`；无 `prompt` 保持现有 `confirm` 行为。
- 详情页/列表页 `handleAction`：将 `action.values || {}` 作为 `runSignatureAction` 的 body；成功后刷新详情/列表。
- 失败动作展示位置由 `allowed_actions` 决定，前端不判断状态。

验收标准：AC-C5.1 取消输入不发起请求；AC-C5.2 提交后详情状态变为 `failed`，任务区显示 skipped；AC-C5.3 事件时间线出现 `request.failed` 与原因。

---

### 3.4 D 组：已签文件下载（详情闭合）

#### FR-D1 文档派生字段（后端）

`service.get_request_detail` 返回的每个 `documents[]` 行新增：

| 字段 | 规则 |
| --- | --- |
| `signed_available` | `bool(signed_attachment_id)` |
| `signed_file_name` | 已签附件文件名（查不到时回退文档 `file_name`） |

说明：provider 不存在 `download_signed` 能力码；已签文件是否可获得，以文件是否回流（`signed_attachment_id` 非空）为唯一事实，符合 D9「隐藏不置灰」。

验收标准：AC-D1.1 未回流文件 `signed_available=false`；已回流为 `true` 且文件名正确。

#### FR-D2 文件下载语义（后端）

`GET /api/v1/signature_documents/<id>/content` 新增可选 `variant`：

| variant | 行为 |
| --- | --- |
| 缺省 / `auto` | 维持现状：优先已签附件，否则源附件 |
| `signed` | 仅返回已签附件；不存在 → 404 `SIGNATURE_FILE_MISSING` |
| `source` | 仅返回源附件 |

下载文件名：`variant=signed` 时优先已签附件文件名。

验收标准：AC-D2.1 `variant=signed` 在无已签文件时 404，不回退源文件；AC-D2.2 有已签文件时返回内容与文件名正确。

#### FR-D3 文档行下载按钮（前端）

- `downloadSignatureDocument(documentId, variant)` 增加第二参数。
- 详情页文档子表：`signed_available` 为真时展示「下载已签文件」按钮（位于「预览」旁），调用 `variant=signed`；为假时不渲染。

验收标准：AC-D3.1 无已签文件的文档行不出现该按钮（不是置灰）；AC-D3.2 点击下载得到已签文件。

---

## 4. 非功能需求

| 编号 | 类别 | 要求 |
| --- | --- | --- |
| NFR-1 | 权限 | 失败动作 API 必须由 `require_permission('signature_request:fail')` 强制；可见性由同一权限码计算，前后端一致 |
| NFR-2 | 幂等 | 到期作业与失败动作重复执行不产生重复事件；`fail_request` 对已终态返回 409 |
| NFR-3 | 可观测 | 作业返回 `tenants/scanned/expired/failed_tenants`；失败动作写事件 `source=manual` + reason |
| NFR-4 | 性能 | 单租户到期扫描为既有实现；作业按租户串行，异常隔离；不引入 N+1 查询（附件校验按批次一次查询） |
| NFR-5 | 兼容 | 场景接口只做字段新增；列表参数只做新增；`documents` 只做字段新增；旧前端行为不变 |
| NFR-6 | 一致性 | 前端不判断状态/动作/文案；所有动作来自 `allowed_actions`，标签颜色来自 ui-meta |

---

## 5. 外部接口需求（契约）

### IF-1 `GET /api/v1/signature/scenes`（扩展）

```json
{
  "success": true,
  "data": {
    "items": [
      {
        "code": "purchase_contract",
        "name": "采购合同签署",
        "description": "...",
        "business_object": "purchase_contract",
        "require_approved": true,
        "default_auth_level": "face",
        "expires_days": 15,
        "participant_roles": ["signer"],
        "participants": [
          {"role": "signer", "party_type": "internal_user", "order_no": 1, "auth_level": "face"},
          {"role": "signer", "party_type": "supplier_contact", "order_no": 2, "auth_level": "ca_cert"}
        ],
        "documents": [{"source": "bo_attachment", "attachment_role": "contract"}]
      }
    ]
  }
}
```

### IF-2 `GET /api/v1/signature_requests`（新增参数）

- 新增 query：`business_object_id`（正整数）。
- 与 `business_object_type` 可组合。
- 响应结构不变（`ok_list`）。

### IF-3 `POST /api/v1/signature_requests/<id>/fail`

请求：

```json
{ "reason": "厂商返回不可恢复错误：实名认证接口 500" }
```

响应：`200 {"success": true, "data": { ...detail... }}`

错误：

| HTTP | code | 场景 |
| --- | --- | --- |
| 400 | `SIGNATURE_INVALID` | reason 缺失/空白 |
| 403 | `FORBIDDEN` | 无 `signature_request:fail` 权限 |
| 404 | `SIGNATURE_NOT_FOUND` | 请求不存在或跨租户 |
| 409 | `SIGNATURE_CONFLICT` | 状态不是 `pending/in_progress` |
| 409 | `SIGNATURE_CONFLICT` | `origin=external`（外部托管不可人工置失败） |

### IF-4 `GET /api/v1/signature_documents/<id>/content?variant=signed`

- 200：文件流（`Content-Disposition` 使用已签文件名）。
- 404：`SIGNATURE_FILE_MISSING`（无已签附件）。

### IF-5 创建/编辑请求体（前端 → 后端，沿用现有契约）

```json
{
  "request": {
    "scene": "purchase_contract",
    "business_object_type": "purchase_contract",
    "business_object_id": 123,
    "subject": "HT-2026-001 采购合同签署",
    "provider_id": 1,
    "auth_level_required": "face",
    "expires_at": "2026-12-19T18:00:00",
    "status": "draft"
  },
  "participants": [
    {"role": "signer", "party_type": "internal_user", "order_no": 1,
     "name": "张三", "auth_level": "face", "contact": {"mobile": "138..."}}
  ],
  "documents": [
    {"source_attachment_id": 9001, "file_name": "采购合同.pdf", "mime_type": "application/pdf"}
  ]
}
```

---

## 6. 技术需求与单一事实审视

### 6.1 单一事实映射（本次新增/变更必须遵守）

| 事实 | 唯一真源 | 本次做法 | 禁止 |
| --- | --- | --- | --- |
| 状态与合法转移 | `meta/services/signature/constants.py`（`REQUEST_STATUSES` / `REQUEST_TRANSITIONS` / `ACTIVE_REQUEST_STATUSES` / `REQUEST_TERMINAL`） | 失败可见性用 `'failed' in transitions` 派生 | 在 ui.py / 前端复制状态列表 |
| 动作文案、确认、样式、显隐 | `ui.py#ACTION_META` + `allowed_actions` | 新增 `fail` 条目；新增 `can_fail` 入参 | 前端写 `if status===...` 或硬编码按钮 |
| 权限码 | `signature_request.yaml#actions` → `MetaAction.get_permission_code` → `derive_object_permissions` | 新增 YAML action，自动播种 | 手写 `signature_request:fail` 插入脚本 |
| 场景与业务对象绑定 | `meta/config/signature_profiles/*.yaml` | scenes 接口透出 `business_object` 等字段；前端动态挂载 | 前端硬编码 `purchase_contract` 白名单 |
| 到期规则 | `service.expire_due_requests` + `_is_due` | 作业只负责枚举租户并调用 | 作业内重写到期判断 |
| 调度计划 | `DEFAULT_JOBS` | 新增 `signature_expiry` | 在别处起线程/定时器 |
| 签署文件来源 | `attachments` + `attachment_links` | 复用 `by-target`；服务层校验挂接 | 新增上传接口或允许任意 URL |
| 已签文件可得性 | `signature_documents.signed_attachment_id` | 派生 `signed_available` | 新增 provider 能力码或前端猜字段 |
| 文件下载 | `/signature_documents/<id>/content` | 增加 `variant` | 新增第二个下载接口 |
| 失败事件与级联 | `record_event('request.failed')`（已实现） | 仅在服务层补 reason 校验 | 在 API/前端写状态或跳过任务 |

### 6.2 文件级改动清单

| 文件 | 改动 |
| --- | --- |
| `meta/schemas/signature_request.yaml` | 新增 `signature_request_fail` action |
| `meta/services/signature/service.py` | `fail_request` 原因必填；`list_requests` 增 `business_object_id`；`get_request_detail` 派生 `signed_available/signed_file_name`；新增 `_assert_documents_linked` 并在 create/update/submit 调用 |
| `meta/services/signature/ui.py` | `ACTION_META['fail']`；`allowed_actions`/`inject_actions` 增 `can_fail` |
| `meta/api/signature_api.py` | 新增 `/fail` 路由（`require_permission`）；列表增参；详情/列表传 `can_fail`；documents content 增 `variant`；头注释更新 |
| `meta/jobs/signature_jobs.py` | 新增 `run_expire`（全租户） |
| `meta/handlers/signature_handlers.py` | 新增 `SignatureExpiryHandler`；poll handler 移除 expire 调用 |
| `meta/core/maintenance_scheduler.py` | `DEFAULT_JOBS` 追加 `signature_expiry`（最小 diff） |
| `meta/server.py` | 注册 `signature_expiry` handler（最小 diff，注意并行会话在途） |
| `src/router/modules/signature.js` | 新增创建页路由（放在 `:id` 之前） |
| `src/views/signature/SignatureRequestCreatePage.vue` | 新建创建/编辑页 |
| `src/views/signature/components/SignatureRequestPanel.vue` | 新建详情挂载面板 |
| `src/views/signature/components/SignatureActionBar.vue` | 支持 `prompt` 原因输入 |
| `src/views/signature/SignatureRequestDetailPage.vue` | fail 传 body；文档行下载已签文件 |
| `src/views/signature/SignatureRequestListPage.vue` | 「新建签署」；fail 传 body |
| `src/views/ObjectDetailPage.vue` | 按场景动态渲染签署面板 |
| `src/services/signatureService.js` | `downloadSignatureDocument(id, variant)`；文档注释更新 |

### 6.3 过渡与禁止事项

| 编号 | 事项 |
| --- | --- |
| TR-1 | `maintenance_scheduler.py` / `server.py` 可能被并行会话修改：实施前 `git status` + 重读目标区域，只追加不重排 |
| TR-2 | 不删除读路径懒收敛，避免最长 10 分钟的展示回退（作业仍是权威路径） |
| TR-3 | 测试只走 `python d:\filework\test.py --file ...`；禁止 pytest 直跑、禁止新增独立验证脚本 |

禁止清单：
- 禁止前端复制状态列表、动作文案、权限判断。
- 禁止新增 `download_signed` provider 能力码（不存在该事实）。
- 禁止新增第二个文件下载路由。
- 禁止在 API/前端补业务校验替代服务层（reason、附件挂接）。
- 禁止对 `signature_request` 打开通用 CRUD（`skip_generic_api` 保持不变）。

---

## 7. 约束与假设

| 编号 | 内容 |
| --- | --- |
| AS-1 | `attachments/by-target` 返回的附件即「已上传」集合；附件中心负责上传与权限 |
| AS-2 | `attachment_links` 在目标库中存在且可查询（v269 已确认）；若缺失则校验降级为「附件存在 + 同租户」并记录告警 |
| AS-3 | `signature_documents.signed_attachment_id` 由 provider 回调/同步写入，平台不主动拉取 |
| AS-4 | 失败原因写入事件 payload，不写回请求主表（避免引入新字段/迁移） |
| AS-5 | 运营角色通过权限中心绑定 `signature_request:fail`，不在本次实现角色管理 |
| AS-6 | 采购合同附件当前可能以 `supporting` 挂接；因此前端默认勾选 `contract` 但不强制角色 |
| C-1 | 无数据库结构变更，无数据回填 |
| C-2 | 不改变签署页 token 语义；token 到期已阻止过期后签署 |

---

## 8. 优先级与里程碑

| 里程碑 | 内容 | 验收门 |
| --- | --- | --- |
| M1（P0）后端失败补偿 | YAML action、ACTION_META、allowed_actions、API 路由、reason 必填、权限同步 | 服务/API 测试通过；`signature_request:fail` 已播种 |
| M2（P0）到期作业 | `run_expire`、`SignatureExpiryHandler`、DEFAULT_JOBS/server 注册、poll 收敛 | 多租户作业测试通过；`run-now` 可触发 |
| M3（P1）发起入口 | scenes 扩展、列表过滤、创建/编辑页、合同详情面板、列表兜底 | 手动 E2E：合同详情 → 创建 → 草稿 → 提交 |
| M4（P1）下载闭环 | 文档派生字段、`variant`、前端按钮 | 有/无已签文件两条路径验证 |
| M5（P0）收尾 | 全量回归、单一事实 grep、提交 | `test.py --file` 全绿；lint/build 通过 |

提交要求：显式 pathspec，message 标 `[pm-authorized]`，`SKIP='schema-drift,tenant-tables-drift,declaration-gate'`（与近期提交一致）。

---

## 9. RFC（技术方案与取舍）

### 9.1 方案对比与决策

#### 9.1.1 发起入口形态

| 方案 | 描述 | 优点 | 缺点 | 结论 |
| --- | --- | --- | --- | --- |
| 1A | 仅签署列表页「新建」 | 实现最少 | 业务员需重复录入单据信息，易错 | 否 |
| 1B | 合同详情页内嵌完整创建表单 | 路径最短 | 详情页耦合签署表单，复用差 | 否 |
| 1C | 详情页面板 + 独立创建页（预填） | 路径短、复用强、可扩展其他 BO | 需场景元数据支撑挂载 | **采用** |

挂载方式对比：
- 方案 1C-1：在 `purchase_contract.yaml` 增加 `detail.tabs` 自定义页签。问题：该 BO 当前无 `detail` 配置，一旦声明 tabs 会替代默认字段区，需复制全部字段定义，维护成本高且易回归。**否**。
- 方案 1C-2：`ObjectDetailPage` 依据 `scenes[].business_object` 动态渲染面板。新增可签署 BO 只改 profile；无默认字段区回归风险。**采用**。

#### 9.1.2 到期机制

| 方案 | 描述 | 结论 |
| --- | --- | --- |
| 2A | 仅懒触发（打开列表/详情才收敛） | 多租户下不打开就不收敛，不可接受 | 否 |
| 2B | 扩展现有 `signature_status_poll` 遍历全租户（expire+poll） | 少一个 job，但到期与轮询职责耦合，无法单独 run-now | 否 |
| 2C | 新独立 job `signature_expiry`（全租户）+ poll 只轮询 | 职责单一、可观测、可单独触发；规则仍单一函数 | **采用** |

读路径懒收敛保留：同一 `expire_due_requests`，幂等，解决「刚到期就打开页面」的即时性；不作为租户覆盖机制。

#### 9.1.3 失败动作

| 方案 | 描述 | 结论 |
| --- | --- | --- |
| 3A | 复用 `cancel` 加参数 | 语义混淆（撤回 vs 失败），事件类型错误 | 否 |
| 3B | 独立 `fail` action + `require_permission` | 事件/权限/文案均可独立演进 | **采用** |

`can_fail` 由 API 用 `evaluate_code` 计算后传入 `allowed_actions`，避免 `ui.py` 依赖 Flask 上下文，也避免前端复制权限判断。

#### 9.1.4 已签文件

| 方案 | 描述 | 结论 |
| --- | --- | --- |
| 4A | 新增 provider 能力码 `download_signed` 控制显隐 | 该能力码不存在，且文件已回流时无需厂商能力 | 否 |
| 4B | 以 `signed_attachment_id` 是否为空派生 `signed_available`，复用文档 content 接口 | 唯一事实、无新接口 | **采用** |

### 9.2 关键数据流

失败补偿：

```
详情页 allowed_actions 含 fail
  → SignatureActionBar prompt 收集 reason
  → POST /signature_requests/<id>/fail（require_permission）
  → service.fail_request（status ∈ ACTIVE，reason 必填）
  → record_event('request.failed', source=manual, payload={reason})
  → 物化 status=failed + _skip_remaining_tasks + target.on_failed
  → rebuild 可从事件流恢复
```

到期作业：

```
maintenance_scheduler（每 10 分钟）
  → SignatureExpiryHandler
  → run_expire：SELECT DISTINCT tenant_id（活动请求）
  → 逐租户 service.expire_due_requests（唯一到期规则）
  → TaskResult(tenants/scanned/expired/failed_tenants)
```

发起：

```
合同详情（scenes 含 business_object）
  → SignatureRequestPanel（按 BO 过滤列表）
  → 创建页（场景预填 + 附件 by-target 选择）
  → create_draft →（可选）submit_request（can_start + 哈希冻结）
  → 签署详情
```

### 9.3 影响分析

| 区域 | 影响 |
| --- | --- |
| 权限 | 新增 1 个权限码；管理员/运营角色需绑定才可见可执行 |
| 调度 | 新增 1 个 job，`*/10`；poll 少一次 expire 调用（行为等价，仅职责变化） |
| API | 列表新增可选参数；场景接口新增可选字段；新增 1 个路由；文档接口新增可选参数——均向后兼容 |
| 前端 | 详情页新增面板（仅可签署 BO）；创建页与路由；动作条 prompt；文档下载按钮 |
| 数据 | 无表结构变更；失败原因仅存事件 payload |
| 测试 | 新增服务/API/作业测试；既有 `fail_request` 无原因用例需同步 |

### 9.4 测试计划

后端（`python d:\filework\test.py --file <逗号分隔>`）：

| 用例文件 | 覆盖 |
| --- | --- |
| `meta/tests/service/test_signature_fail_action.py`（新增） | reason 必填、状态 409、跨租户 404、外部托管拒绝、事件 payload、任务 skipped、allowed_actions 组合、权限 403 |
| `meta/tests/service/test_signature_expiry_job.py`（新增） | 双租户全量收敛、二次执行幂等、单租户异常隔离、TaskResult 字段 |
| `meta/tests/service/test_signature_create_entry.py`（新增） | scenes 新字段、列表 `business_object_id`、附件挂接校验（create/update/submit）、`signed_available` 与 `variant=signed` |
| 既有 `test_signature_*` | 回归；修正 `test_fail_notifies_target_hook` 传 reason |

前端验证：
- `npm run lint`
- `npm run build`
- 手工/浏览器：合同详情 → 发起 → 存草稿 → 编辑 → 提交；运营失败补偿；已签文件下载（有/无）。

### 9.5 发布与回滚

- 发布顺序：后端（M1/M2）→ 前端（M3/M4）。前端先发布亦可（新入口调用既有/新增接口，失败仅按钮报错）。
- 回滚：
  - 失败动作：移除 YAML action + 路由/前端按钮；已产生的 `failed` 事件与状态保留（可由 `rebuild_status` 恢复显示）。
  - 到期作业：从 `DEFAULT_JOBS` 移除 `signature_expiry`，重启调度；已置 `expired` 数据不回滚（符合业务）。
  - 入口：前端回滚即可，后端新增参数/字段无副作用。

### 9.6 风险

| 风险 | 等级 | 缓解 |
| --- | --- | --- |
| `server.py`/`maintenance_scheduler.py` 与并行会话冲突 | 中 | 实施前重读 + 最小 diff + 显式 pathspec 提交 |
| 合同附件以 `supporting` 挂接，picker 默认勾选为空 | 中 | 默认勾选 `contract`，否则展示全部挂接附件并提示 |
| 附件挂接校验过严导致历史草稿提交失败 | 中 | 校验仅新增于创建/编辑/提交路径；错误消息含文件名；提供明确提示 |
| 作业每 10 分钟全租户扫描 | 低 | 数据量小；按租户串行；后续可按需加索引/限流 |
| 权限未绑定导致运营看不到按钮 | 中 | 发布说明列出绑定步骤；管理员旁路不可用（权限码为准） |
| `variant=signed` 语义被误用为预览 | 低 | 前端预览仍用缺省 auto；仅「下载已签文件」传 signed |

---

## 10. TBD List

| 编号 | 事项 | 处理 |
| --- | --- | --- |
| TBD-1 | 失败原因是否需要更长上限/敏感词过滤 | 本次不限长（沿用文本），后续按审计要求补充 |
| TBD-2 | 附件角色（`contract`）是否要在后端强制 | 本次只校验挂接存在；角色过滤在前端按 profile 默认，观察一期后再收紧 |
| TBD-3 | 运营角色与权限码的默认绑定 | 由权限中心配置，本 Spec 不含角色初始化 |
| TBD-4 | 到期作业周期是否按租户量调整 | 默认 `*/10`，可运维调整 `DEFAULT_JOBS` |
| TBD-5 | 创建页是否支持「复制上一份请求」 | 非本次范围，记入后续体验优化 |

> 本文档无阻塞性未决项；TBD 均为观察项或后续优化。

---

## 完整性声明

本 Spec 共 **10 节**，最后一节为 **TBD List**；覆盖业务/用户/方案/功能/非功能/外部接口/过渡需求，并包含单一事实审视表、方案对比、测试计划、发布回滚与风险。等待用户确认后进入开发。