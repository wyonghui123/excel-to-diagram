# 电子签署 UI 实现方案（元数据驱动）

> 需求依据：[spec-signature-ui-2026-12-03.md](./spec-signature-ui-2026-12-03.md)
> 后端依据：[spec-platform-e-signature-2026-12-03.md](./spec-platform-e-signature-2026-12-03.md)、[plan-e-signature-impl-2026-12-03.md](./plan-e-signature-impl-2026-12-03.md)
> 核心约束：**单一事实来源**。UI 不复制状态中文名、色值、动作条件、场景清单、能力判断。
> 状态：实现方案稿，待评审。

---

## 0. 现状盘点（已具备的元数据资产）

| 资产 | 位置 | 现状 |
|---|---|---|
| 7 个对象 YAML | `meta/schemas/signature_*.yaml` | 已注册 registry，含字段枚举 `ui.options` |
| 列表列配置 | `signature_request.yaml:228` `ui_view_config.list` | 已有 5 列 + pageSize，含 `skip_auto_menu: true` |
| ui-meta 聚合端点 | `meta/api/meta_api.py:746` `GET /api/v1/meta/<object>/ui-meta` | 对 `skip_generic_api` 对象**仍可用**（鉴权沿用蓝图口径） |
| 列标签/徽标色 | `meta_api.py:495 _list_column_dict` | 由 YAML 字段 `ui.options[].label/color` 派生为 `enum_values/badge_colors` |
| 枚举批量接口 | `GET /api/v2/meta/enums/batch?names=` | 返回 `{value,label,color}` |
| 品牌名 | `GET /api/v2/meta/instance` → `useInstanceInfo.js` | 可直接复用 |
| 菜单 | DB `menus` / `menu_permissions`，声明在 `meta/scripts/init_menu_permissions.py` | 签名菜单尚未声明 |
| custom_page 先例 | 作业任务看板 `init_menu_permissions.py:949` | `page_type=custom_page` + `required_permissions` |

**结论**：列表/详情的字段与枚举**不需要新造元数据机制**，直接复用 ui-meta；真正要补的是「动作派生」「场景注册」「事件/文件路由」「菜单声明」四类。

> 反例警示：`AttachmentExtractionDrawer.vue:238-266` 的 `FIELD_LABELS`/`STATUS_META` 是硬编码的第二真源，本次不得复刻。

---

## 1. 单一事实来源矩阵

| 事实 | 唯一真源 | 下发方式 | 前端禁止 |
|---|---|---|---|
| 请求/任务状态中文名与颜色 | 对应 YAML 字段 `ui.options[].label/color` | ui-meta `enum_values` / `badge_colors` | 禁 switch 中文、禁色值常量 |
| 列表列、宽度、筛选 | `signature_request.yaml ui_view_config.list` | ui-meta `list` 块 | 禁列数组、禁列宽 |
| 详情字段分组 | `ui_view_config.detail.tabs` | ui-meta `detail` 块 | 禁字段清单 |
| 子表列（参与方/任务/文件/事件） | 各自 YAML `ui_view_config.list` | 各自 ui-meta | 禁子表列头硬编码 |
| 可用动作与按钮文案 | `constants.py REQUEST_TRANSITIONS` + `origin` + `adapter.capabilities()` | API `allowed_actions` | 禁 `if (status===...)` 判动作 |
| 场景清单 | `meta/config/signature_profiles/*.yaml` | `GET /api/v1/signature/scenes` | 禁前端场景常量 |
| 托管/内嵌形态 | `adapter.capabilities()`（含新增 `hosted_sign`） | 签署上下文 `mode`/`sign_url` | 禁厂商白名单 |
| 签署页可见字段 | `service.py` 裁剪白名单 | 签署上下文 JSON | 禁前端二次隐藏 |
| 品牌名 | `/api/v2/meta/instance` | `useInstanceInfo` | 禁写死平台名 |
| 水印文案 | 后端下发（`sign` 上下文 `watermark_text`） | 同左 | 禁组件内字符串 |
| 菜单与权限 | `menus` 表 + registry 权限码 | `GET /api/v1/menu-permission/visible` | 禁前端路由写死权限 |

---

## 2. 后端改造（S1）

### 2.1 YAML 元数据补齐

| 文件 | 变更 |
|---|---|
| `signature_request.yaml` | `ui_view_config.list.columns` 补 `scene/origin/business_object_id/requested_by/completed_at`；补 `filters`；补 `detail.tabs`（basic / links / timing）；字段 `status/scene/origin` 的 `ui.options` 补 `color` |
| `signature_task.yaml` | 补 `ui_view_config.list`（顺序/展示名/角色/认证/状态/签署时间/IP/拒签理由） |
| `signature_participant.yaml` | 补 `ui_view_config.list`（顺序/展示名/角色/类型/认证方式） |
| `signature_document.yaml` | 补 `ui_view_config.list`（文件名/版本/sha256/签署件状态） |
| `signature_event.yaml` | 补 `ui_view_config.list`（类型/来源/时间/操作人/摘要） |
| `signature_provider.yaml` | `capabilities` 的 `ui.options` 增 `hosted_sign`（与 `constants.PROVIDER_CAPABILITIES` 同步） |

约束：`python -m meta.tools.sync_schema --check --against snapshot` 差异必须为 0（ui 配置不产生 DDL）。

### 2.2 动作派生（核心单一事实）

新增 `meta/services/signature/ui.py`：

```python
ACTION_META = {
    'submit':           {'label': '提交',   'confirm': False, 'style': 'primary'},
    'cancel':           {'label': '撤回',   'confirm': True,  'style': 'danger'},
    'remind':           {'label': '催办',   'confirm': False, 'style': 'default'},
    'evidence':         {'label': '生成证据包', 'confirm': False, 'style': 'default'},
    'download_evidence':{'label': '下载证据包', 'confirm': False, 'style': 'default'},
    'rebuild':          {'label': '重建状态', 'confirm': True,  'style': 'danger',
                         'admin_only': True},
}

def allowed_actions(ds, request, *, tenant_id, is_admin=False) -> list[dict]:
    """按 REQUEST_TRANSITIONS + origin + provider 能力 + bundle 存在性派生。"""
```

规则：
- `origin='external'` → 仅 `download_evidence`（有 ready bundle 时）
- `remind` 还需 provider 存在且能力含 `remind`
- `evidence` 仅终态；`download_evidence` 需最新 bundle `status='ready'`
- `rebuild` 仅 `is_admin`
- 列表与详情响应统一注入 `allowed_actions`，前端只渲染

单测：`test_signature_ui_actions.py` 覆盖 7 状态 × {platform, external} × {admin, 普通} 矩阵。

### 2.3 场景注册 API

`GET /api/v1/signature/scenes` → `[{code, name, description, default_auth_level, expires_days, participant_roles}]`
来源：`profile.py` 新增 `load_all()`（读 `meta/config/signature_profiles/*.yaml`，进程内缓存，与 document_extraction 同策略）。
前端新建/筛选场景下拉只用此接口。

### 2.4 列表 API 扩展

`GET /api/v1/signature_requests` 新增参数：`offset`、`q`（编号/主题）、`scene`、`origin`、`status` 支持逗号多值；响应增加 `total`，保留原 `items` 键不破坏既有调用。
实现：`service.list_requests` 增加过滤与 `count`；不新表、不裸 SQL（沿用 `ds.find`）。

### 2.5 事件时间线

`GET /api/v1/signature_requests/<id>/events` → `{events: [...]}`，按 `id ASC`；字段：`event_type/source/occurred_at/operator/payload/prev_hash/event_hash`。
鉴权与 detail 一致（登录 + tenant）；哈希只在展开时由前端截断展示。

### 2.6 文件预览/下载

| 路由 | 场景 | 实现 |
|---|---|---|
| `GET /api/v1/signature_documents/<id>/content` | 管理端详情 | `attachment_service.open_content(source_attachment_id, target_type, target_id, user)`，有签署件时优先 `signed_attachment_id`；`Content-Disposition: inline` |
| `GET /api/v1/signature/sign/<token>/documents/<id>` | 签署页 | 免登录；先校验 token（哈希/过期/终态）再校验 document 属于该 task 的 request |

### 2.7 签署页上下文

`get_sign_task` 返回增加：
- `mode`: `'hosted' | 'embedded'`（由能力派生）
- `sign_url`: 仅 hosted 且 adapter 提供时下发
- `brand`: `{name, logo_url}`
- `watermark_text`: 后端生成（展示名 + 日期 + 固定前缀）
- `document_preview_url`: 指向 2.6 的免登录路由

`constants.PROVIDER_CAPABILITIES` 增 `hosted_sign`；`esign_cn` 桩声明 `embedded`（不伪造 URL）。

### 2.8 菜单与权限

`meta/scripts/init_menu_permissions.py` 增条目（仿 `task-board`，`:949`）：

```python
{'menu_code': 'signature-requests', 'menu_name': '电子签署',
 'menu_path': '/signature-requests', 'icon': 'DocumentChecked',
 'page_type': 'custom_page', 'primary_object_type': '',
 'required_permissions': json.dumps(['signature_request:read']),
 'show_in_sidebar': 1, ...}
```

实施前置校验：`PermissionSyncService` 实际播种的码是否含 `signature_request:read`（`skip_generic_api` 对象可能不推导 CRUD 码）。若不含，则在 `init_auth_system` 的私有权限清单补声明，**不得**用空 `required_permissions` 绕过。

---

## 3. 前端改造（S2/S3）

### 3.1 新增文件

```
src/services/signatureService.js           # 全部 API 封装，唯一出网口
src/composables/useSignatureMeta.js        # 并行取 5 个 ui-meta，进程内缓存
src/views/signature/SignatureRequestListPage.vue
src/views/signature/SignatureRequestDetailPage.vue
src/views/signature/SignRequestPage.vue    # 公开签署页
src/views/signature/components/
  SignatureActionBar.vue   # 只消费 allowed_actions
  SignatureSubTable.vue    # 子表通用渲染（列来自子对象 ui-meta）
  SignatureEventTimeline.vue
src/router/modules/signature.js            # custom_page 静态路由（/signature-requests、/sign/:token）
```

### 3.2 列表页数据流

```
useSignatureMeta(['signature_request', 'signature_task', ...])
  ├─ GET /api/v1/meta/signature_request/ui-meta   → 列/筛选/徽标色
  └─ 子对象 ui-meta（详情页才需要，列表页可懒加载）
signatureService.list(query) → {items, total}
每行渲染：columns（ui-meta）+ row.allowed_actions（后端派生）
```

- 列宽、标题、`enum_values`、`badge_colors` 全部透传，组件不写 map
- 筛选控件按 `list.filters` 生成；缺省按 `columns[].filterable/filter_type` 兜底
- 查询条件 ↔ URL query 双向同步

### 3.3 详情页

- 基本信息：`ui-meta detail.tabs` 通用渲染
- 参与方/任务/文件：`SignatureSubTable` + 各自 ui-meta 列
- 事件时间线：`events` API；类型/来源标签来自 `signature_event` 枚举
- 动作区：`allowed_actions` 全量渲染，`admin_only` 项由后端已过滤

### 3.4 签署页

- 独立路由布局（无侧边栏/用户信息），`meta.public = true`
- `mode='hosted'` → `location.replace(sign_url)`；失败则终态页「无法跳转，请联系发起人」
- `mode='embedded'` → 渲染预览 + 操作条；水印用 `watermark_text`
- 终态页文案由返回的 `status` 命中枚举 label，不写死中文

### 3.5 禁止清单（可 CI grep）

```bash
# .vue / composables 中出现即失败
rg "'草稿'|'待签署'|'已拒签'" src/views/signature src/composables
rg "#10b981|#f59e0b" src/views/signature
rg "status\s*===\s*'draft'" src/views/signature
rg "e签宝|esign|docusign" src/views/signature
```

---

## 4. 交付阶段

| 阶段 | 内容 | 验收 |
|---|---|---|
| S1 | YAML 补齐、`ui.py` 动作派生、scenes/list/events/文件路由、sign `mode` | 后端 pytest 全绿；ui-meta 返回含 `badge_colors` 与 `allowed_actions` |
| S2 | 列表页 + 详情页 + 菜单迁移 + 权限码校验 | `allowed_actions` 驱动按钮；筛选/分页可用；菜单可见 |
| S3 | 签署页（embedded/hosted 双形态）+ 移动端 | A-UI-05/07/08/09 通过 |
| S4 | 契约测试、单一事实 grep、Playwright 冒烟（可选） | 禁止清单 0 命中 |

---

## 5. 测试计划

| 类型 | 文件 | 覆盖 |
|---|---|---|
| 后端单测 | `meta/tests/service/test_signature_ui_actions.py` | 动作矩阵（状态 × 来源 × 管理员） |
| 后端单测 | `meta/tests/service/test_signature_api_list.py` | 分页、q、scene、origin、多值 status、total |
| 后端单测 | `meta/tests/service/test_signature_events_api.py` | 事件顺序、租户隔离、404 |
| 后端单测 | `meta/tests/service/test_signature_document_preview.py` | 管理端/签署页两种鉴权、signed 优先、token 越权拒绝 |
| 后端单测 | `meta/tests/service/test_signature_sign_page.py`（扩展） | mode/sign_url/watermark 字段 |
| 元数据契约 | `meta/tests/service/test_signature_ui_meta.py` | 5 个 ui-meta 均 200；列 label 与枚举 batch 一致；`hosted_sign` parity |
| 前端单测 | `src/**/__tests__/useSignatureMeta.spec.js` | 缓存、兜底、query 映射 |
| E2E（可选） | 列表筛选→详情→签署页 | A-UI-01/05/09 |

统一入口：`python d:\filework\test.py --file <path>`（L1）。

---

## 6. 风险与处置

| # | 风险 | 处置 |
|---|---|---|
| 1 | `signature_request:read` 权限码未播种 → 菜单被守卫拦下 | S2 前先查 `PermissionSyncService` 输出，必要时在私有权限清单补声明 |
| 2 | 4 个子对象 ui-meta 请求数偏多 | `useSignatureMeta` 并行 + 会话级缓存；仅详情页加载子对象 |
| 3 | `hosted_sign` 属能力枚举变更 | `constants` 与 `signature_provider.yaml` 同步，补 parity 测试 |
| 4 | 动作文案放后端，i18n 暂不覆盖 | 本期接受；后续接入 `i18n_service` 时 action label 走 key |
| 5 | 签署页 token 越权预览他人文档 | 预览路由二次校验 document 归属，补负向测试 |
| 6 | 通用组件复用不足导致重复实现 | 先复用 ui-meta 列渲染与徽标；确有必要才抽 `SignatureSubTable` |