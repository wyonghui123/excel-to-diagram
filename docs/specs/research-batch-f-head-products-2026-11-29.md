# 批次 F 头部产品二次研究（2026-11-29）

- 性质：**官方文档二手研究**（未做产品实测、未登录租户）
- 范围：CAP-24 会计事件与分录、CAP-25 期间关账、CAP-26 审批委托与超时升级、CAP-27 单据留言与活动
- 样本：Oracle Fusion Cloud ERP（SLA）、SAP S/4HANA、Microsoft Dynamics 365 Finance、Odoo 19、NetSuite；Workday 仅作旁证
- 用途：为 `spec-batch-f-platform-foundation-2026-11-29.md` 提供对照与修正依据；财务类（CAP-24/25）归入后续规划，本次不出实施排期

## 0. 结论先行

1. 五家都把「业务单据 → 会计事件 → 凭证/分录 → 总账」拆成两层以上，**事件状态与分录状态独立**；失败事件可重跑，不必重建单据。
2. 冲销一律**生成反向凭证并链接原凭证**，不修改原凭证；冲销原因与日期是必填审计信息（Oracle / SAP / D365 / Odoo 一致）。
3. 科目确定是**规则表 + 显式优先级**，不是代码分支：Oracle 事件类型优先于事件类；D365 posting profile 按 Table > Group > All 匹配。
4. 期间状态至少三态：Open / On hold（或 Close pending）/ Permanently closed；**子账（模块）期间与总账期间分开关闭**，关账前校验未处理事件与未转分录。
5. 锁账后上期反冲**只能落开放期**，或走授权重开；没有产品允许静默重开或直接改历史凭证。
6. 审批委托在 D365 / Odoo / NetSuite 均为**一层委托**（不递归），可按模块/工作流/时间段限定；**委托不改变审批限额**（NetSuite 明确）。生效方式主流是 **on-behalf**（Oracle / D365 / ServiceNow / Workday，4/7），替换式路由仅 NetSuite。
7. 超时语义分三档：催办提醒（Odoo / NetSuite 默认）、升级改派（D365 原生 escalation path、SAP deadline monitoring）、自动通过（**无产品默认**）。
8. Chatter 的通用对象模型是 message / activity / follower / subtype；系统事件与人工留言在 Odoo 混流可过滤、D365 合并单流可过滤、NetSuite 分栏独立，**没有统一答案**；内部 / 对外两级可见性则是协作型产品通用设计（ServiceNow / Salesforce / Jira）。
9. 头部产品的期间关账都配「检查清单 + 任务依赖」工作区（D365 / NetSuite 原生）；Odoo 只有锁账日期，无清单。
10. 对我们的取舍：CAP-26 F-1 与 CAP-27 不依赖财务，可先做；CAP-24/25 等财务规划立项后再做，且需先答 P1~P4。

---

## 1. CAP-24 会计事件与分录层

### 1.1 产品机制对照

| 维度 | Oracle Fusion SLA | SAP S/4HANA | D365 Finance | Odoo 19 |
|---|---|---|---|---|
| 事件模型 | 事件实体 → 事件类 → 事件类型；同一业务可产多类型事件 | 业务事务直接生成会计凭证行（ACDOCA），无独立「事件」对象 | 单据过账即生成 voucher，无独立事件对象 | `account.move` 即凭证，无独立事件对象 |
| 科目确定 | accounting method 绑 ledger；事件类型 → journal entry rule set；科目规则按 priority，首个命中 | 科目确定（account determination）按业务事务/科目修改码/评估类；配置表驱动 | posting profile（Table > Group > All）+ posting type + 库存/税过账设置；可换 posting definitions | journal 默认科目 + 产品类别科目 + 税码科目 + partner 应收付 + fiscal position 映射 |
| 状态机 | 事件 Unaccounted / Accounted / Error；分录 Draft / Final / Transferred to GL / Posted / Reversed | 凭证过账后即生效；冲销生成新凭证；期间控制独立 | voucher 过账即生效；期间 Open / On hold / Permanently closed | draft → posted → cancel；posted 后不可编辑，只能 reset（需权限且未锁账）或冲销 |
| 冲销 | 生成反向分录，可指定反冲日期/方法，原分录保留 | 独立反冲凭证，必填冲销原因（STGRD），可换记账日期/期间 | 生成反向凭证，原期间关闭时须填新日期与备注 | credit note / reverse entry，必填 Reason + Reversal date，可部分冲销 |
| 金额维度 | 交易币 / 本位币 / 报告币 | 交易币 / 本位币 / 集团币（每 ledger 一行集） | 交易币 / 本位币 / 报告币，分别平衡校验 | 交易币 + 公司本位币 |
| 失败处理 | 无效科目落 suspense，可按 Errors / Invalid Accounts 重跑 | 过账失败即拒绝，需修正后重过账 | 过账失败拒绝，无 suspense 概念 | 校验失败拒绝，不生成分录 |

### 1.2 对草案的启示

1. **事件与分录分层保留**（草案已做），但事件状态要能表达「失败可重跑」：建议 `unaccounted / accounted / error`，分录最小 `posted / reversed`；不引入 Oracle 的 Transferred 态（我们没有独立 GL）。
2. **规则优先级显式化**：`posting_rules.priority` + 「事件类型 > 事件类」的解析顺序写进接口契约，避免同事件多规则时结果依赖插入顺序。
3. **冲销口径已正确**：反向分录 + `reversal_of_id` + 必填 reason；补充「原期间已关则只能落开放期」。
4. **币种**：草案单币种偏弱。最小可行是「原币金额 + 本位币金额 + 汇率快照」三列；报告币与重估属 G6，另立。
5. **失败落点**：头部两家用 suspense 科目兜底；我们建议**先不做 suspense**，事件置 `error` 并保留错误信息，由人工修正后重跑，避免把错误金额静默入账。
6. 科目表最小化：只做 `gl_accounts` 种子 + `posting_rules`，不做多账簿/次级账簿（与草案边界一致）。

---

## 2. CAP-25 会计期间与关账门禁

### 2.1 产品机制对照

| 维度 | Oracle | SAP | D365 | Odoo 19 |
|---|---|---|---|---|
| 期间状态 | Never Opened / Future Enterable / Open / Close Pending / Closed / Permanently Closed | 期间按期间变式与科目类型控制；正常期间、关账调整期间、特殊期间 13~16 | Open / On hold（禁过账、可重开）/ Permanently closed | 锁账日期：Lock Everything（软锁、可配例外）/ Lock Tax Return / Hard Lock（不可逆） |
| 分层 | 子账期间与 GL 期间分开关闭；有开放子账则阻止 GL 关账 | MM 物料期间与 FI 会计期间独立（MMPV / OB52 各自校验） | 按法人 + 模块关账；财务期间关账工作区含任务与依赖 | 锁账日期全局生效，无模块分层 |
| 关账前校验 | 未处理事件、未转 GL 分录、异常科目 | 未清项、期间未过账凭证、物料期间一致性 | 各模块完成、日记账全部过账、外币重估、科目结算 | 无清单；仅锁账 |
| 上期反冲 | 需原期间开放或重开 | 记入开放期，或授权重开 | 原期间关闭须用新日期并备注 | 只能落当期（自动顺延） |
| 重开 | 授权 + 审计 | 授权（无永久关闭概念） | On hold 可重开；Permanently closed 不可逆 | Hard Lock 不可逆；软锁可移除但留痕 |

### 2.2 对草案的启示

1. 草案 `open / closed / locked` 语义混淆：`locked` 更像「永久关闭」。建议改为 **`open / close_pending / closed / permanently_closed`**，首期只实现 `open / closed`，其余枚举预留。
2. 我们没有独立 GL，**不做子账/总账双层期间**；但要在关账前检查「未处理事件 + 未过账分录」，等价于 Oracle 的开放子账阻止关账。
3. 默认策略：**上期反冲落当期**（D365 / Odoo 口径），`reopen_period` 需 reason + 审计 + 权限，不静默重开。
4. 关账清单先做「自动校验结果」，不做任务编排工作区（D365/NetSuite 的工作区属后续增强）。
5. 不做 SAP 式特殊期间 13~16 与期后调整期间，避免首期复杂度。

---

## 3. CAP-26 审批委托与超时升级

### 3.1 产品机制对照

| 维度 | D365 Finance | Odoo 19 | NetSuite | 备注 |
|---|---|---|---|---|
| 委托是否原生 | 是（User options 自动委托 + 单次改派） | 是（Studio 审批规则，按规则批量委托 1~N 人） | 是（员工级 Delegate To，限同子公司） | 均为**一层**，无递归配置 |
| 委托范围 | 全部 / 模块 / 工作流 + 起止时间 | 全部记录 + 截止日（空=永久） | 员工 + 起止日期（可无限期） | 无「按单据类型 + 金额段」的细粒度 |
| 是否改审批限额 | — | — | **明确不改变审批限额** | 关键口径：委托只换处理人 |
| 超时提醒 | Escalate 通知 + 每级独立时限 | 待办过期红色提示 | 邮件通知 | |
| 超时升级 | 原生 escalation path：按用户/层级/参与者逐级改派，末级配 End action（示例 Reject） | 无原生升级 | 无原生升级，需 SuiteFlow 扩展 | |
| 自动通过 | 不默认；终态动作显式配置 | 无 | 无 | 无产品默认自动通过 |
| 审计 | 委托/升级/终态均有事件与通知 | 审批动作写 chatter | 系统备注 | 均应可追溯 |

### 3.2 对草案的启示

1. **修正 P5**：草案「委托覆盖全部审批步骤」易被误解为继承权限。应明确：**委托只改变处理人，不继承审批限额、不继承金额升级资格**（NetSuite 口径），且只展开一层。
2. `delegate` / `transfer` / `escalate` 三个动作要在接口与事件里分开命名：委托=时间段内代理；转交=一次性改派；升级=超时后改派。
3. 首期只做**单级升级**（超时 → 指定人/角色），字段预留多级链；末级动作必须显式配置，**默认拒绝或回原审批人，不自动通过**（D365 例）。
4. 升级计时起点用任务 `due_at`（已有），不另建计时器；开关沿用现有 `sla_on_breach` 风格，新增 `approval.escalation_enabled` 默认关闭。
5. 所有动作写 `task_events`，与现有任务事件流一致，不新建审批事件表。

### 3.3 委托语义专项复核（2026-11-29，对应 F-1 三个待定项）

| 产品 | A 生效后谁在处理 / 留痕 | B 受托人=提交人 | C 受托人权限 / 限额 |
|---|---|---|---|
| Oracle Fusion ERP | **on-behalf**：任务仍归原审批人 | 未写明（仅「提交人不能自批」） | 需是「其他审批人」；限额继承未写明 |
| D365 Finance & Operations | 工作项重分配给受托人，但系统按「代表委托人」处理 | 未写明 | 未写明 |
| ServiceNow | **on-behalf**：审批记录不转交 | **明文禁止**：请求人=委托人时受托人无权处理 | **不继承**：受托人自身须有 approver 角色 |
| Workday | **on-behalf**：任务所有权不转移 | 未写明 | 混合：继承可办任务范围，但受自身安全权限限制 |
| NetSuite | **替换式**：记录路由给受托人，历史仅记 Action Owner | 未写明 | **明文继承**原审批限额 |
| SAP S/4HANA | 存在 substitution 规则；公开文档未给出 A/B/C 明确条款 | — | — |
| Odoo 19 | 委托的是「审批权」，未使用 on-behalf 表述 | — | 对全部记录生效 |

关键原文：

- Oracle："Delegate means someone else is addressing the task on your behalf, so the task is still assigned to you."
- ServiceNow："Delegation does not grant the delegate access to tasks where the caller or requester is the user for whom the delegate was created."
- NetSuite："When you delegate approval, your approval limits still apply."

对 F-1 三问的取舍建议：

1. **A：采用 on-behalf，不替换候选池。** 4/7 明确 on-behalf，仅 NetSuite 替换式；本仓库已有 `task_participations.on_behalf_of` + `decide_with_participation` 代投通道，改造与审计成本最低。
2. **B：保留四眼拒绝。** ServiceNow 明文；本系统 `task_participation.py:358` 已按 409 拒绝「提交人代投」。on-behalf 下不会产生「唯一候选人不可决策」死单，无需在建单期改写候选池。
3. **C：受托人须自身具备 `{bo}:approve`，不因委托自动提权。** 与 ServiceNow / Workday 一致；金额仍按单据策略求值，不存在「继承限额」问题。

结论：`expand_delegates` 的「替换候选人」应回退；F-1 收敛为「可见性 + 代投 + 代投留痕 + 权限口径」，其中可见性（`task_inbox.is_delegate_for`）与代投留痕（`on_behalf_of`）在 M4-3 已具备。

---

## 4. CAP-27 单据留言与活动

### 4.1 产品机制对照

| 维度 | Odoo 19 | D365 | NetSuite |
|---|---|---|---|
| 对象模型 | `mail.thread`（message + follower + subtype）+ `mail.activity.mixin`（activity：类型/摘要/负责人/到期日） | Timeline 单流合并 Notes / Posts / Activities | Communication 子页签分列 Messages / Activities / Files / User Notes |
| 系统事件 | OdooBot 等系统变更与人工 note 同流，可按 subtype 过滤 | 单流内可过滤 | System Notes、Workflow History **独立**，不与人工留言混流 |
| @提及 | 原生，通知并成为 follower | 原生（Timeline 内） | 原生 |
| 活动到期 | 过期红色提示；活动独立于消息 | 活动有负责人 + 截止日，Timeline 可过滤 Active/Overdue/Closed | Activities 有状态与到期 |
| 分页/归档 | 加载更多 | 加载更多 + 过滤 | 分页 + 过滤；审计轨长期保留 |
| 首期可借鉴 | 四对象模型；note/activity 分离 | 单流可过滤；活动负责人+截止 | 系统事件独立，避免双写 |

### 4.2 对草案的启示

1. 草案 `activity_log.kind` 含 `system` 会诱导**双写**：系统事件已在 `audit_logs` / `change_events`，不应复制进 `activity_log`。建议 `kind ∈ {note, activity}`，系统事件只由 `activity_timeline` 合并展示（NetSuite 口径）。
2. `follower / subtype` 首期不做，但表预留 `mentions_json`；@提及走现有通知链路，不新建通知表。
3. 活动到期复用现有任务引擎（`task_tick`），不另建调度；首期开关默认关闭。
4. 分页用 `before_id` 游标（草案已有），不做全文检索与自动归档。
5. 混流展示策略作为**对象级配置**（`sources` 列表）而不是代码写死，便于后续按对象灰度。

### 4.3 专项复核：留言与活动（2026-11-30，7 家）

补充 ServiceNow / Salesforce / Jira / Workday 四个协作型产品，重点看「内部 vs 对外可见」与「系统事件是否同流」。

| 维度 | ServiceNow | Odoo 19 | D365 | NetSuite | Salesforce | Jira |
|---|---|---|---|---|---|---|
| 对象模型 | journal 字段 `work_notes` / `comments`，条目进 Activity 流 | `mail.message` + `mail.activity` + follower + subtype | Timeline 聚合 Note / Post / Activity 实体 | System Notes / Communication / User Notes / Files 四栏 | CaseComment / FeedItem / EmailMessage / Task | Comment + Worklog + issue history + watcher |
| 内部 vs 对外 | Work notes 仅 ITIL 用户；Additional comments 对客户可见 | internal subtype 仅员工可见 | Notes/Posts 内部协作；对外依门户配置（未明确） | System Notes 内部；Communication 对外 | `IsPublished` / `Visibility=InternalUsers` | 评论可按 group / 项目角色限制 |
| 系统事件混流 | 混流，按字段过滤 | 混流，按 subtype 过滤 | 混流，可按类型/日期/负责人过滤 | **独立分栏** | 统一 Case Feed，可过滤 | 合并区，可按类型排序 |
| @提及 | watch list / 通知（原生 @ 未明确） | 原生 @，follower 通知 | Post 支持 @mention | 未明确 | Chatter / Feed 支持 | 原生 @，被提及者收通知 |
| 活动 | task 记录（assignee + due date），独立于消息 | `mail.activity` 三字段，独立于消息 | activity 实体独立，有 owner / 到期 | Activities 子页签独立 | Task / Event 独立对象 | 无到期日；工时用 Worklog |
| 编辑/删除 | 追加式（细节未明确） | 默认不可编辑，删除受权限 | 活动可改；Note 可改，留审计 | System Notes 不可改；User Notes 可增删 | 评论除 `IsPublished` 外不可改，删除需 Modify All | 可编辑并标 edited；删除受权限 |
| 分页 | activity 流分页 | 分页 + subtype 过滤 | 分页 + 过滤 | 列表 + 搜索 | queryMore 分页 | 分页 + JQL |

关键原文：

- ServiceNow："Additional comments Customer-viewable comments."（[表单字段](https://www.servicenow.com/docs/r/australia/customer-service-management/r_CustomerServiceCaseForm.html)）
- Salesforce："Indicates whether the CaseComment is visible to customers in the Self-Service portal (true) or not (false)."（[CaseComment](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_casecomment.htm)）
- Jira："click the lock icon under it and choose a Jira group or project role to restrict it to."（[评论可见性](https://support.atlassian.com/jira-software-cloud/docs/watch-share-and-comment-on-an-issue/)）
- Odoo："Pending activities are visible above the message history in the chatter widget."（[Mixins](https://www.odoo.com/documentation/19.0/developer/reference/backend/mixins.html)）

对 CAP-27 的追加结论：

1. **可见性用枚举，不用布尔**：`internal` / `customer` 两级；首期只实现 `internal`，但 `visibility` 列必须建，否则接入供应商门户时要重写数据。
2. **系统事件仍不双写**：7 家中 5 家同流可过滤、2 家独立分栏；我们已有 `audit_logs`，坚持「只合并展示、不复制」，同流/分栏由 `sources` 配置决定。
3. **留言不可原地编辑、只软删留痕**：对齐 Salesforce（仅放开 `IsPublished`）与 NetSuite（System Notes 不可改）；编辑会破坏审计证据。
4. **活动独立表**，完成时回写一条系统事件（Odoo 置顶做法），到期复用 `task_tick`。
5. **@提及**首期只做「解析 + 通知」，不做 follower/subtype；`mentions_json` 预留。
6. **附件继承条目可见性**：对外可见条目的附件不得携带内部文件；首期虽只有 internal，规则先写入契约。

---

## 5. 对草案的修正清单

| # | 草案位置 | 原内容 | 二次研究结论 | 建议动作 |
|---|---|---|---|---|
| R1 | §1.2 事件状态 | `pending / posted / reversed` | 头部产品事件可失败重跑 | 改 `unaccounted / accounted / error`；分录 `posted / reversed` |
| R2 | §1.2 币种 | 单一 `currency + amount` | 至少交易币 + 本位币 + 汇率快照 | 加 `amount_local`、`fx_rate`；报告币与重估归 G6 |
| R3 | §1.3 规则 | `priority` 未定义解析顺序 | Oracle 事件类型 > 事件类 | 契约写明顺序与 tie-break |
| R4 | §2.2 期间状态 | `open / closed / locked` | 行业为 Open / On hold / Permanently closed | 改 `open / close_pending / closed / permanently_closed`，首期实现前两态 |
| R5 | §2.4 接入点 | 只列入口 | 关账前需校验未处理事件/未过账分录 | `close_period` 增加两项自动校验 |
| R6 | §0.1 P5 | 委托覆盖全部步骤 | 委托不改审批限额（NetSuite） | 明确「只换处理人，不继承限额」；升级末级默认拒绝 |
| R7 | §3.2 F-1 | 未区分动作词 | 委托/转交/升级语义不同 | 接口与事件分名；只展开一层 |
| R8 | §4.3 `kind` | `note / activity / system` | system 入 activity_log 会双写 | 改 `note / activity`；系统事件只由时间线合并 |
| R9 | §6 顺序 | 26→27→25→24 | 财务属后续规划 | 26 F-1、27 可先做；24/25 等财务立项 |
| R10 | §4.3 可见性 | 无可见性字段，默认全内部 | ServiceNow / Salesforce / Jira 均为内部 / 对外两级 | 加 `visibility`（首期恒 `internal`），附件继承条目可见性 |
| R11 | §4.3 留言编辑 | 未定义 | 头部产品人工留言默认不可改 | 禁止原地编辑正文；只允许软删 + 留痕 |

---

## 6. 排期含义（结合「财务模块是后续规划」）

- **可近期独立推进**：CAP-26 F-1（委托接线，零 DDL）、CAP-27（留言与活动，一张新表）。两者不依赖会计科目与期间，失败不影响财务链路。
- **归入财务后续规划**：CAP-24（事件与分录）、CAP-25（期间关账）、CAP-26 F-2 中依赖策略表字段的部分可随 CAP-24 一起评审。开工前必须先答 P1（过账单据清单）、P2（业务日期口径）、P3（科目来源）、P4（期间粒度）。
- 财务立项建议：先做 CAP-25（门禁轻、可独立验证），再做 CAP-24（重，需科目与规则种子）；不建议反过来。

## 7. 参考来源

| # | 主题 | 链接 |
|---|---|---|
| 1 | Oracle SLA 使用手册（事件/分录/冲销/状态） | https://docs.oracle.com/en/cloud/saas/financials/25d/fausl/using-subledger-accounting.pdf |
| 2 | Oracle SLA 实施手册（会计方法/规则优先级） | https://docs.oracle.com/en/cloud/saas/financials/25d/faisl/implementing-subledger-accounting.pdf |
| 3 | Oracle GL 期间开关 | https://docs.oracle.com/cd/A60725_05/html/comnls/us/gl/openper.htm |
| 4 | Oracle：开放子账阻止 GL 关账 | https://docs.oracle.com/en/cloud/saas/financials/25a/faugl/how-to-prevent-a-general-ledger-period-from-closing-when-open.html |
| 5 | SAP 过账期间开关（MM/FI、特殊期间） | https://help.sap.com/doc/8353d7531a4d424de10000000a174cb4/700_FSVA3R%200006/en-US/eb7fd1538cdf4608e10000000a174cb4.content.htm |
| 6 | SAP Universal Journal 介绍材料 | https://assets.dm.ux.sap.com/nl-sap-innovation-day-for-finance-2025/pdfs/5.pdf |
| 7 | D365 posting profiles | https://learn.microsoft.com/en-ca/dynamics365/finance/general-ledger/pstg-prfles-ovrvw |
| 8 | D365 凭证冲销 | https://learn.microsoft.com/en-us/dynamics365/finance/general-ledger/reverse-journal-posting |
| 9 | D365 期末关账 | https://learn.microsoft.com/en-us/dynamics365/finance/general-ledger/close-general-ledger-at-period-end |
| 10 | D365 委托工作项 | https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/fin-ops/organization-administration/tasks/delegate-work-items-workflow |
| 11 | D365 审批步骤与升级 | https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/fin-ops/organization-administration/configure-approval-step-workflow |
| 12 | D365 财务期间关账工作区 | https://learn.microsoft.com/en-us/dynamics365/finance/general-ledger/financial-period-close-workspace |
| 13 | D365 Timeline | https://learn.microsoft.com/en-us/power-apps/user/add-activities |
| 14 | Odoo 19 客户发票与状态机 | https://www.odoo.com/documentation/19.0/applications/finance/accounting/customer_invoices.html |
| 15 | Odoo 19 贷项通知/冲销 | https://www.odoo.com/documentation/19.0/applications/finance/accounting/customer_invoices/credit_notes.html |
| 16 | Odoo 19 年结与锁账 | https://www.odoo.com/documentation/19.0/applications/finance/accounting/reporting/year_end.html |
| 17 | Odoo 19 审批规则（委托） | https://www.odoo.com/documentation/19.0/zh_CN/applications/studio/approval_rules.html |
| 18 | Odoo 19 Chatter | https://www.odoo.com/documentation/19.0/applications/productivity/discuss/chatter.html |
| 19 | NetSuite 委托审批 | http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/bridgehead_1506060872.html |
| 20 | NetSuite 记录 Communication 子页签 | http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/subsect_161887259374.html |
| 21 | Oracle 24D Vacation Rules（代投） | https://docs.oracle.com/en/cloud/saas/applications-common/24d/oacpr/define-vacation-and-other-rules-for-workflow-tasks-assigned-to-me.html |
| 22 | ServiceNow 委托审批与任务 | https://www.servicenow.com/docs/r/servicenow-platform/self-service/t_DelegateApprovalsTasks.html |
| 23 | ServiceNow Service Delegation | https://www.servicenow.com/docs/r/servicenow-platform/self-service/c_ServiceDelegation.html |
| 24 | Workday 业务进程委派 | https://doc.workday.com/admin-guide/en-us/manage-workday/business-processes/delegate-business-processes/cxi1568047444210.html |
| 25 | SAP My Inbox（替代规则） | https://fioriappslibrary.hana.ondemand.com/sap/fix/externalViewer/#/detail/Apps('F0862')/S21OP |
| 26 | ServiceNow 工单 work notes / comments | https://www.servicenow.com/docs/r/australia/customer-service-management/r_CustomerServiceCaseForm.html |
| 27 | ServiceNow 任务 journal 字段 | https://www.servicenow.com/docs/r/platform-administration/table-administration-and-data-management/r_ImportantTaskTableFields.html |
| 28 | Odoo 19 Mixins（mail.thread / subtype） | https://www.odoo.com/documentation/19.0/developer/reference/backend/mixins.html |
| 29 | Odoo 19 Activities | https://www.odoo.com/documentation/19.0/applications/essentials/activities.html |
| 30 | D365 Timeline 概述 | https://learn.microsoft.com/en-gb/training/modules/describe-foundations-customer-engagement-apps/5-describe-timeline-dynamics-365-customer-engagement/ |
| 31 | NetSuite 交易 System / Communication 子页签 | http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N554714.html |
| 32 | Salesforce CaseComment | https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_casecomment.htm |
| 33 | Salesforce FeedItem 可见性 | https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_feeditem.htm |
| 34 | Jira 评论可见性 | https://support.atlassian.com/jira-software-cloud/docs/watch-share-and-comment-on-an-issue/ |
| 35 | Workday 业务流程管理（评论删除） | https://doc.workday.com/admin-guide/en-us/manage-workday/business-processes/manage-business-processes/ikj1637605088663.html |

## 8. 研究局限

1. 全部结论来自公开文档，未在真实租户验证；部分产品版本（Oracle 25D、Odoo 19、D365 当前 GA）行为可能随版本变化。
2. NetSuite 的升级能力依赖 SuiteFlow 扩展，本文按「非原生」处理；Workday 仅作旁证，未列入对照表。
3. SAP 凭证结构部分引用官方介绍材料而非配置手册，细节（如冲销原因必填）以 FI 配置文档为准。
4. 本文只服务平台基座取舍，不构成财务功能清单；收入确认、成本计价、授信催收等仍在 G1~G7 另立。
5. 留言与活动专项（§4.3）中，ServiceNow / Salesforce 部分页面由脚本渲染，引用取自官方站内摘要；SAP S/4HANA 未找到清晰单据备注子模型文档，故以 Workday 替补。