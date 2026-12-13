# 招聘 ATS（B2）缺口维度竞品研究：9 个未覆盖能力

- 日期：2026-12-13｜用途：为 `spec-hcm-recruiting-b2` 补「值得进规格 / 明确不做」的判定
- 方法：厂商帮助中心/开发者文档（A）> 产品页（B）> 第三方案例（C，仅旁证）；拿不到即标「未验证」，不编造功能名与字段名；只读研究，不含 DDL/接口签名，不改既有文件

## §0 结论先行

1. 排期必须补「可用时间 → 冲突 → 改期 → 通知」闭环，只加一个面试时间是假排期（Workable / Ashby / 大易）。
2. 阶段 SLA 的前提是数据：进入阶段时间必须是独立字段并保留阶段历史，现有 `stage_changed_at`（最后修改）算不出 aging。
3. Time-to-hire 在行业里是「口径 = 事件对」：Greenhouse 取投递→Offer，Time-to-fill 取职位开放→入职，必须写死口径而不是只存一个天数。
4. 入职前协同只做任务层（类型 / 责任人 / 依赖 / 到期 / 外部引用），背调与工位账号用任务引用外部系统，不自建候选人门户。
5. Offer 缺的是模板变量、审批时所见版本快照、外部签署状态枚举三件事，签章本体继续不做。
6. PII 补「按状态分别计时 + 到期匿名化 + 删除请求任务单」，现有保留期参数只是半个能力。
7. 重复候选人按行业做法做「可配精确匹配键 + 自动合并开关 + 人工合并」，模糊查重与相似度评分不做。
8. 需求侧补「状态枚举 + headcount 变更记录 + 批量导入 / 批量转段」；冻结用状态表达，不新建对象。
9. 出站事件只做「固定事件名 + 最小载荷 + HMAC 签名 + 重试」，幂等写进规格、由消费方按事件 id 去重。
10. 明确不做：外部日历双向同步、会议链接、电子签自建、候选人自助门户、虚拟职位独立对象、简历解析/模糊查重、现场叫号。

## §1 维度矩阵

| 维度 | 头部做法（点名产品） | 证据 | 判定 | 最小可实现形态（枚举 + 字段 + 服务方法 + 事件） |
|---|---|---|---|---|
| 1 入职前协同 | Greenhouse Onboarding：pending hire + onboarding plan + 任务派给第三方任务系统 + 背调任务 + 经理会签 | A | 必须补 | 枚举 hire_status(PENDING_HIRE/READY/STARTED) + preboarding_task(type/owner_role/due_at/depends_on/external_ref/status) + 生成清单/完成任务/升级 + `application.preboarding_task_completed` |
| 2 面试排期 | Workable 面试官可用时段取共同可用、自助改期需原因与截止窗口；Ashby meeting hours 仍计日历冲突；大易 面试官日历 + 自助预约 | A | 必须补 | interviewer_availability(weekday/start/end) + interview_slot(status=PROPOSED/CONFIRMED/CANCELLED/SUPERSEDED, reason_code) + 冲突检查/改期/通知 + `interview.rescheduled` |
| 3 SLA 与报表 | Greenhouse TTH=投递→Offer、TTF=职位开放→入职；Ashby 用阶段进入/离开算中位数并定时告警 SLA 违规 | A | 必须补 | stage_entered_at + stage_history(stage/entered_at/exited_at/actor) + 报表 3 张（aging/漏斗/TTH） + `stage.sla_breached` |
| 4 Offer 模板与签署边界 | Greenhouse 模板 token + Docusign/Adobe 签署；Workable simple/offer 两类模板 + 签署人变量 + offer 参与审批 | A | 必须补 | offer_template(type/version/variables) + offer.variables_snapshot（审批冻结）+ signature_status(NOT_SENT/SENT/VIEWED/SIGNED/DECLINED/external_ref) + `offer.signed` |
| 5 同意与 PII 保留 | Greenhouse 按 office 与状态设保留期、到期匿名化、可批量删；Teamtailor 按缺同意/过期/被拒/不活跃自动删 | A | 必须补 | consent(scope/granted_at/expires_at/source) + retention_rule(status_scope/days/action) + anonymize_fields 清单 + 删除请求任务 + `candidate.anonymized` |
| 6 重复合并与再投递 | Greenhouse 匹配键=邮箱/电话/LinkedIn URL（name 可选）+ auto-merge；谷露 精准查重=联系方式或 URL | A | 必须补 | match_key 参数（多选）+ candidate.duplicate_of + merge（application 改挂）/reapply（保留旧申请） + `candidate.merged` |
| 7 需求变更/冻结/批量 | Greenhouse openings 变更走 Approvals、单个 opening 可 Closed、职位发布 Live/Offline；Workable CSV 导入 + bulk move | A | 必须补 | requisition_status(DRAFT/OPEN/FROZEN/CLOSED) + headcount_change(old/new/reason/approval_ref) + 批量导入/批量转段动作 + `requisition.headcount_changed` |
| 8 自动化与 Webhook | Greenhouse 失败最多 7 次/15h、默认 5 次、HMAC 签名；Lever 4 类事件；Zoho 事件需绑工作流 | A | 必须补 | 事件名固定集 + 载荷最小集(event_id/type/occurred_at/resource/changed_fields/version) + 订阅(url/secret/event_types) + 投递重试 + `event.delivery_failed` |
| 9 批量校招与常青职位 | Lever evergreen（建议 90 天关闭重建）；大易 大批量面试/现场叫号；谷露 校招按批次汇总 | A/B/C | 可选 | requisition.is_evergreen + review_cycle_days + application.batch_code + 批量评估动作 + `application.batch_assigned` |

## §2 入职前协同（preboarding）

- 可验证事实：Greenhouse Onboarding 把接受 Offer 的人建成 pending hire 并指派 onboarding plan，任务可指派给第三方任务系统、可设依赖、可发催办；E-Signature 文档入职前收集并需经理会签；背调用 HireRight 集成生成任务提示新人登录完成[1][2][3][4]；官方上线清单也把「任务邮件 / E-Signature 邮件 / onboarding goals 邮件」列为新人必查项[53]。SmartRecruiters 把 onboarding 作为独立 add-on「SmartOnboard」售卖[5]。
- 对我们的落差：B2 只有 offer accepted 这个状态，没有「入职前任务/材料/责任人/依赖/外部引用」对象，背调、工位、账号无处挂。
- 最小实现建议：offer accepted 触发按需求模板生成 preboarding_task 清单（type 枚举 DOCUMENT/BACKGROUND_CHECK/EQUIPMENT/ACCOUNT/OTHER，owner_role、due_at、depends_on、external_ref）；服务方法：生成清单、完成任务、逾期升级；事件 `preboarding_task.completed`、`preboarding_task.overdue`。
- 判定：必须补（轻量任务层）。不做候选人门户、不做背调供应商对接，只存 external_ref 与状态。

## §3 面试排期与日历

- 可验证事实：Workable 由面试官维护每周可用时段，系统取全体面试官共同可用，无共同可用则无法发自助链接；候选人可自助改期，但需填改期原因，且可配置改期截止窗口（例：面试前 24 小时）[6][7][8]。Ashby 的 meeting hours 分公司/用户/活动三级，展示可用时仍考虑 Google 日历冲突，panel 每位面试官各收一份日历事件，且已排期不可换日历、只能取消重排[9][10]。Paradox 走对话式自动给 3 个时段并做 24h/1h 提醒[11]；大易产品页写有面试官同步日历、候选人自助预约、微信/短信/邮件通知[12]。
- 对我们的落差：B2 只有 interview 的轮次与时间，没有可用时段、冲突检查、改期链、取消原因与通知闭环。
- 最小实现建议：interviewer_availability（weekday/start/end/timezone）+ interview_slot（status 枚举 PROPOSED/CONFIRMED/CANCELLED/SUPERSEDED，reschedule_reason_code，ics_uid）；服务方法：汇总可用、查内部冲突（只与 interview 表比对）、改期（新 slot + 旧 slot 置 SUPERSEDED）、通知（复用平台通知）；事件 `interview.scheduled/rescheduled/cancelled`。
- 判定：必须补（内部冲突 + 改期链 + 通知）。外部日历双向同步与会议链接不做。

## §4 阶段 SLA 与招聘报表

- 可验证事实：Greenhouse Time to hire = 投递日期到 Offer 日期，Time to fill = 职位开放到入职，报表同时暴露 Offer/接受/入职日期[13][14]（第三方也据此指出「要命名事件而不是假设」[52]）。Ashby 的 Time in Process 用阶段进入/离开时间算各阶段中位数，另有 Funnel 报表[15][16]；Ashby 建议用自定义报表 + 定时告警发现 SLA 违规与长期停留[18]，其 Scheduled Agents 也以「长期停在同一阶段」为例[19]；另有按阶段组的面试官负载报表（1 小时 2 人计 2 小时），说明报表必须写清人数×时长口径[17]。
- 对我们的落差：`stage_changed_at` 是「最后修改」，字段编辑也会变；没有阶段进入时间与阶段历史，SLA 与 aging 无法计算。
- 最小实现建议：application.stage_entered_at（仅在进入阶段时写）+ stage_history；stage 级 sla_days 参数；报表三张（阶段 aging、漏斗转化、TTH/TTF，均标注事件对）；服务方法：compute_aging、funnel、time_to_hire、扫描超期发 `stage.sla_breached`；需求达成率用 openings 的 planned/filled 派生。
- 判定：必须补（数据模型 + 固定报表）。不建 BI/数仓，图表沿用平台能力。

## §5 Offer 模板与电子签边界

- 可验证事实：Greenhouse Offer Letter 由模板 + token 生成，Docusign 集成额外提供 8 个签署类 token（候选人签名/签名日期/地址等），可 Send with Greenhouse / Docusign / Adobe Acrobat Sign，签署在外部完成[22][23][24]。Workable 区分 simple 与 offer 两类模板，offer 模板含薪资、入职日、直属经理等变量，公司签署人用 `[company_signature]` 变量且签署人必填、可设用户组，offer 文档进入审批流与报表[25][26]。Greenhouse 两阶段需求审批的第二阶段即用于「为候选人生成 Offer」时[27]。
- 对我们的落差：B2 有 Offer 版本化，但模板变量、审批时看到的版本快照、签署状态回传都没有定义。
- 最小实现建议：offer_template（type/version/variables 枚举）+ 生成 Offer 时写 variables_snapshot（审批与归档以此为准）+ offer.signature_status 枚举（NOT_SENT/SENT/VIEWED/SIGNED/DECLINED）+ external_ref；服务方法：render_offer（产物走统一附件表）、record_signature_status（接收外部回调结果）；事件 `offer.sent`、`offer.signed`、`offer.declined`。
- 判定：必须补（模板 + 快照 + 状态）。电子签自建、模板设计器不做。

## §6 候选人同意与 PII 保留（GDPR/PIPL 口径）

- 可验证事实：Greenhouse 可按 office 配置保留天数，并分别对 rejected 与 hired 生效，到期进入 Due for anonymization；支持按「被拒 + 到期」筛选后批量删除；删除清单细到字段（姓名替换为 Anonymized #、代词、当前公司等），但活动日志仍可能留痕[28][29][30]。Teamtailor 的自动删除规则覆盖「缺同意 / 同意过期 / 被拒 / 不活跃」四种场景，期限由客户设[31]；Teamtailor 还区分「主动投递」与「被寻访」设置不同期限，到期先标记并通知 GDPR Manager[32]。Personio 也以「按状态到期自动匿名化/删除」为卖点[33]。
- 对我们的落差：B2 有同意范围与保留期参数，缺「按状态分别计时」「到期自动匿名化」「删除请求建单与取证」「合并后子记录归属」。
- 最小实现建议：consent(scope/granted_at/expires_at/source) + retention_rule(status_scope=REJECTED/HIRED/WITHDRAWN，days，action=ANONYMIZE/DELETE) + anonymize_fields 字段清单 + 删除请求走平台任务引擎建单；服务方法：到期扫描、批量匿名化、导出匿名化证据；事件 `candidate.anonymized`、`consent.expired`。附件与面试反馈按同一规则处理。
- 判定：必须补（规则 + 批量 + 任务单）。不做同意自助门户、不做跨系统删除编排。

## §7 重复候选人合并与再投递

- 可验证事实：Greenhouse 的 Duplicate tag 匹配键为邮箱、电话、LinkedIn URL，可选姓名；auto-merge 比 tag 更严格，要求所选键全等；人工 merge 把多份 application 合到一个 candidate profile[34][35]。Zoho Recruit 用「唯一字段」做重复检查[36]。谷露精准查重为「联系方式相同或 URL 相同」，模糊查重按简历内容相似度，合并时按规则确定「主体候选人」（最新且有联系方式者优先）[37]。
- 对我们的落差：candidate 与 application 已分离，但没有匹配键配置、没有 duplicate 标记、没有合并动作，也没有「同人再投递」的语义。
- 最小实现建议：match_key 参数（EMAIL/PHONE/ID_CARD/EXTERNAL_URL 多选）+ candidate.duplicate_of、match_key_value；服务方法：入池/导入时 detect_duplicate（只做精确键，标可疑不自动合）、merge（application 改挂 + 子记录迁移 + 源标记 MERGED）、reapply（保留旧 application，新建带 source=REAPPLY）；事件 `candidate.merged`、`application.created`。
- 判定：必须补（精确键 + 合并 + 再投递）。模糊相似度与简历解析不做。

## §8 需求变更/冻结与批量导入

- 可验证事实：Greenhouse 两阶段审批下，openings 增减必须在 Approvals 页编辑；单个 opening 可置 Closed；职位可 Close 后重新审批 Re-open；职位发布有 Live/Offline 两态，Offline 时仍可继续面试[20][21][38][39][40]。Workable 用 Excel/CSV 模板导入候选人，并支持列表批量转段（bulk move）[41][42]。大易产品页写有「关联 HC、一键暂停」[12]。作为独立状态的「freeze」未在以上文档中验证。
- 对我们的落差：有 headcount 与需求类型，但 headcount 变更不留版本、需求没有状态机、导入与转段都是单条。
- 最小实现建议：requisition_status 枚举 DRAFT/OPEN/FROZEN/CLOSED（冻结=暂停新增申请，不关流程）+ requisition_change（old/new/reason/approval_ref，append-only）+ job_post_status LIVE/OFFLINE；批量动作走平台导入与批量能力：create_applications（字段映射）、move_stage（batch_id，逐条写 stage_history）；事件 `requisition.headcount_changed`、`application.stage_changed`（带 batch_id）。
- 判定：必须补（状态 + 变更记录 + 批量动词）。不新写文件解析器，不引入「freeze 对象」。

## §9 自动化与 Webhook 事件口径

- 可验证事实：Greenhouse webhook 失败会重试，最多 7 次跨 15 小时，支持才可在配置中改重试次数（默认 5），创建时发 ping 验证；签名是 secret 与 body 的 HMAC，放在 Signature 头[43][44][45]。Greenhouse 事件至少包括新申请、阶段变更、淘汰、撤销淘汰、入职[54]。Lever 的事件为 applicationCreated、candidateStageChange、candidateArchiveStateChange（archived/unarchived）、candidateHired，载荷用 opportunityId 取代已弃用的 candidateId[46][47]。Zoho 的 webhook 必须挂到工作流规则才触发[48]。幂等键：以上厂商文档未提供，标「未验证」。
- 对我们的落差：B2 只有内部动作记录，没有出站事件、订阅配置、投递重试。
- 最小实现建议：固定事件名（application.created/stage_changed/rejected、offer.sent/signed、candidate.merged/anonymized、requisition.approved）；载荷最小集 event_id、event_type、occurred_at、tenant、resource{type,id}、changed_fields、version、actor_id；订阅表（url/secret/event_types/active）+ 投递记录（attempt/status/next_retry_at，复用平台后台任务）；服务方法：emit_event、deliver、replay；幂等规则写进规格（消费方按 event_id + resource version 去重）。
- 判定：必须补（事件表 + 订阅 + 重试）。消息总线/事件溯源平台不做。

## §10 批量校招与虚拟/常青职位

- 可验证事实：Lever 把长期开放岗位定义为 evergreen job postings，并建议至少每 90 天关闭重建一次[49]。大易产品页提供大批量面试、现场叫号、扫码签到、批量通知[12]；其校招案例强调批量筛选与批量邀约[50]。谷露校招方案按宣讲会批次、项目、投递职位汇总简历并批量邀约（第三方案例，C 级）[51]。Paradox 以高频招聘的自动排期与提醒为主要场景[11]。「virtual job」作为独立对象未验证。
- 对我们的落差：一个需求对应一个职位，没有 evergreen 标记、没有批次维度、没有批量评估节奏。
- 最小实现建议：requisition.is_evergreen + review_cycle_days（默认提示 90 天）；application.batch_code（宣讲会/校招场次，用于筛选与报表）；批量评估复用 §8 的批量转段；服务方法：batch_assign、review_due 扫描；事件 `application.batch_assigned`、`requisition.review_due`。
- 判定：可选（批次 + evergreen 标记值得做）。线下叫号、宣讲会报名页、虚拟职位独立对象不做。

## §11 来源
1. https://support.greenhouse.io/hc/en-us/articles/360000683352-Add-a-new-hire-to-Greenhouse-Onboarding （A）
2. https://support.greenhouse.io/hc/en-us/articles/360022405211-Assign-tasks-to-a-3rd-party-task-system （A）
3. https://support.greenhouse.io/hc/en-us/articles/51648247226907-HireRight-integration-for-Greenhouse-Onboarding （A）
4. https://support.greenhouse.io/hc/en-us/articles/360000857512-Greenhouse-Onboarding-guide-for-managers （A）
5. https://ta.smartrecruiters.com/rs/664-NIC-529/images/SmartRecruiters-Overview.pdf （B）
6. https://help.workable.com/hc/en-us/articles/9005411652503-Setting-your-interview-availability （A）
7. https://help.workable.com/hc/en-us/articles/8364275791383-Self-scheduling-FAQs （A）
8. https://help.workable.com/hc/en-us/articles/360007483594-Self-scheduled-events （A）
9. https://docs.ashbyhq.com/setting-up-schedule-interview-activities （A）
10. https://ashbyhq.notion.site/Meeting-Hours-367fd250ddef47b2b44e374b0caedb79 （B）
11. https://www.paradox.ai/products/conversational-scheduling （B）
12. https://www.dayee.com/product/ATS-TRM.html （B）
13. https://support.greenhouse.io/hc/en-us/articles/203940469-Time-to-hire-by-candidate-report （A）
14. https://support.greenhouse.io/hc/en-us/articles/204635705-Time-to-fill-by-job-report （A）
15. https://docs.ashbyhq.com/job-dashboard （A）
16. https://docs.ashbyhq.com/understanding-funnel-metrics （A）
17. https://docs.ashbyhq.com/core-dashboards （A）
18. https://docs.ashbyhq.com/best-practices-maintaining-data-quality （A）
19. https://www.ashbyhq.com/product-updates/scheduled-agents （B）
20. https://support.greenhouse.io/hc/en-us/articles/360027663351-Add-openings-to-a-job-with-two-stage-job-approvals （A）
21. https://support.greenhouse.io/hc/en-us/articles/360028432171-Close-openings-on-a-job-with-a-two-stage-approval-process （A）
22. https://support.greenhouse.io/hc/en-us/articles/200485589-Generate-and-send-offer-letter （A）
23. https://support.greenhouse.io/hc/en-us/articles/205633569-Docusign-integration （A）
24. https://support.greenhouse.io/hc/en-us/articles/22869500774043-Send-offers-for-e-Signature-with-Adobe-Acrobat-Sign （A）
25. https://help.workable.com/hc/en-us/articles/360039944593-Setting-up-offer-and-e-signature-templates （A）
26. https://help.workable.com/hc/en-us/articles/360001165533 （A）
27. https://support.greenhouse.io/hc/en-us/articles/360025776391-Configure-two-stage-job-approvals （A）
28. https://support.greenhouse.io/hc/en-us/articles/360002418112-Configure-a-data-retention-rule （A）
29. https://support.greenhouse.io/hc/en-us/articles/360021279112-Data-to-delete-glossary （A）
30. https://support.greenhouse.io/hc/en-us/articles/360035611911-Delete-candidates-personal-data-in-bulk （A）
31. https://support.teamtailor.com/en/articles/1909070-data-privacy-settings （A）
32. https://www.teamtailor.com/en/productnews/new-gdpr-features/ （B）
33. https://www.personio.com/product/recruiting/ （B）
34. https://support.greenhouse.io/hc/en-us/articles/115004506466-Merge-duplicate-candidate-profiles （A）
35. https://support.greenhouse.io/hc/en-us/articles/208063316-Auto-merge （A）
36. https://www.zoho.com.cn/recruit/userguide/miscellaneous/check-email-address-duplication.html （A）
37. https://support-cn.gllue.com/kb/gllue_agent_g/ （A）
38. https://support.greenhouse.io/hc/en-us/articles/360025499691-Close-a-job （A）
39. https://support.greenhouse.io/hc/en-us/articles/360025208872-Re-open-job （A）
40. https://support.greenhouse.io/hc/en-us/articles/16183212618139-Change-a-job-post-s-status （A）
41. https://help.workable.com/hc/en-us/articles/115012497707-Importing-candidate-data-from-spreadsheet （A）
42. https://help.workable.com/hc/en-us/articles/8495289154839-Moving-candidates-through-the-pipeline （A）
43. https://docs.greenhouse.io/webhooks.html （A）
44. https://docs.greenhouse.io/onboarding_webhooks.html （A）
45. https://support.greenhouse.io/hc/en-us/articles/360005574531-Create-a-webhook （A）
46. https://help.lever.co/hc/en-us/articles/4402565460237-What-is-Lever-s-Webhooks-Subscription-API- （A）
47. https://hire.lever.co/developer/documentation （A）
48. https://www.zoho.com.cn/recruit/userguide/automation/webhooks.html （A）
49. https://help.lever.co/hc/en-us/articles/20087259055133-Managing-evergreen-job-postings （A）
50. https://www.dayee.com/index.html （B）
51. https://www.36dianping.com/case/8540 （C）
52. https://join.com/en/glossary/time-to-fill （C）
53. https://greenhouse.zendesk.com/hc/en-us/articles/360013224211-Checklist-for-launching-Greenhouse-Onboarding （A）
54. https://support.greenhouse.io/hc/en-us/articles/49502007462683-Dataleap-integration （B）

## §12 不建议采纳清单
1. 候选人自助门户（查进度、上传材料、签文件）—— 破「不做门户」边界，且需外部账号与 PII 暴露面；用邮件通知 + 平台内展示替代。
2. 自建电子签/签章——资质与法律效力问题，头部产品也是接 Docusign/Adobe/HelloSign[24][25]；只存状态与回执。
3. 外部日历双向同步 + 会议链接生成——需 OAuth 与外部日历写权限，只做内部冲突检查与 ics 附件。
4. 虚拟职位/人才池独立对象——evergreen 用标记位 + 批次就能表达，独立对象会长出第二套职位模型。
5. 简历解析、模糊相似度查重、AI 匹配评分——均在边界外；重复只做精确键[34][37]。
6. 渠道直连/RPO 分发/宣讲会报名页——渠道是分发层，导入 + 事件已够。
7. 把 Webhook 升级为消息总线/事件溯源平台——投递表 + 重试已满足，避免第二套基础设施。
8. 为招聘单独建 BI/数仓——固定三张报表 + 导出即可，指标口径写死在规格里。