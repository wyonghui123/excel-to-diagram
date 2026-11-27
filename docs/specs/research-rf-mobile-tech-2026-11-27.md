# 国内 WMS RF / 移动端技术实现研究（2026-11-27）

> 定位：产品层对标见 `research-wms-rf-mobile-benchmark-2026-11-27.md`；本文只研究**技术实现**（RF 前端接入方式、扫码链路、离线架构、后端任务下发与一致性），并给出与本项目（Vue3 + Flask + SQLite）的差距与可执行补强。
> 结论以可落地为准，不做厂商功能罗列。

---

## 1. 结论摘要

| # | 结论 | 依据 |
|---|---|---|
| T1 | 国内 RF 前端只有三条工程路线：原生 App + 厂商扫码 SDK、H5/WebView + 键盘楔入、混合容器（Capacitor/Ionic）。SaaS WMS 主流选 H5 + 楔入（零安装、跨品牌），高性能仓选原生 | DataWedge 三种输出、ACC iWMS 的 Ionic+Vue3+Capacitor 迁移案例 |
| T2 | H5 路线的技术风险不在业务，而在**扫码输入链路**：输入法吞字、丢字符、Enter 误提交、失焦、重复触发。这 5 类必须在 ScanInput 层一次治完 | Zebra 官方 Keystroke/KeyEvent 配置、字符间延迟 30–50ms 建议 |
| T3 | 后端防重的成熟做法是**三层叠加**：唯一业务号 → 状态机 → 幂等键表。本项目前两层已有，第三层只覆盖 confirm，异常上报缺失 | 通天晓《订单下发幂等性》三思路 |
| T4 | 国内离线作业的标准形态是「终端本地暂存 + 补传 + 冲突队列 + 事后对账」四件套；**不做离线执行也必须预留 `client_token`**，否则未来补传无法幂等 | 通天晓《仓库断网了怎么作业》 |
| T5 | 抢单正确实现是 `UPDATE ... WHERE status='ready'` 条件更新，不是「先查后写 + 分布式锁」。本项目 [`_persist_claim`](../meta/core/task_assignment.py) 已是正确形态 | C-WMS 全员抢单技术要求、本项目实现 |
| T6 | 本项目的真实吞吐约束是 **SQLite 单写者 + 写队列串行化**，不是 Flask 并发。移动端 confirm 是重事务，必须按「串行写」估算容量 | 本项目 `sql_write_queue` + WAL |
| T7 | 实时通道用现有 socket.io 即可；MQTT 只在「设备直连、弱网、海量终端」时才值得引入。移动端复用现有连接，禁止新建第二个 `io('/')` | 工业实时看板协议对比、本项目 notificationStore |

---

## 2. RF 前端技术研究

### 2.1 三条接入路线对比

| 维度 | ① 原生 App + 厂商 SDK | ② H5 / WebView + 键盘楔入 | ③ 混合容器（Capacitor/Ionic） |
|---|---|---|---|
| 扫码方式 | Scanner SDK 回调（Zebra EMDK、新大陆、优博讯 SDK） | 系统把条码转按键/Intent，Web 监听 DOM | 同 ②，或加插件桥接 Intent |
| 首字延迟 | 最低（直接回调） | 中（受字符间延迟拖累，30–100ms/字符） | 中 |
| 跨品牌 | 差（每家 SDK 不同） | 好（配置即可） | 好 |
| 升级 | 需发版/装包 | 刷新即生效 | 需发版（或热更） |
| 离线 | 强（本地库 + 完整离线逻辑） | 弱（浏览器存储受限） | 中（可落 SQLite） |
| 成本 | 最高 | 最低，复用现有 Vue 资产 | 中 |
| 典型用户 | 大仓高吞吐、语音拣选 | SaaS WMS、快速上线 | 需要离线/打印的中型仓 |

**本项目选择 ②**：已有 Vue3 资产、零安装、跨品牌；代价是必须治理 2.3 的输入链路问题，并在设备验收时固化扫码枪配置。

### 2.2 键盘楔入的真实机制（决定前端实现）

Zebra DataWedge 提供三种输出，Web 应用只能吃前两种：

| 输出 | 机制 | Web 可用性 |
|---|---|---|
| Keystroke | 把条码模拟成按键序列，末尾可自动加 Enter/Tab | 可用，最通用 |
| Intent | 广播 `android.intent.action.RECEIVE_SCAN` 等，由 App 接收 | 纯 Web 不可用，需容器桥接 |
| IP 输出 | 通过 TCP/UDP 发给 Windows 上的 IPWedge | 不适用移动端 |

关键配置项（必须在设备封样时写进验收清单）：

- **字符间延迟（Inter-character delay）**：默认过低会丢字符，建议 30–50ms，仍丢则 100ms；按键事件延迟 20–50ms。
- **后缀**：统一配置 Enter（或 Tab），前端只按一种后缀解析，不要同时兼容两种。
- **特殊字符**：默认以字符串发送，需在 DataWedge 勾选「Send Control Characters as Events」才能变成 Android KeyEvent；Web 侧监听的是 DOM keydown。
- 前缀：建议关闭或固定单字符，前端按固定规则剥离，避免把前缀当条码内容。

### 2.3 前端必须治理的 6 个坑（ScanInput 规格）

| # | 坑 | 现象 | 对策（实现级） |
|---|---|---|---|
| F1 | 中文输入法组字 | 扫码字符被 IME 吞掉或变成候选词 | 隐藏输入框 `inputmode="none"`、`autocomplete="off"`、`spellcheck=false`；以 `keydown` 为主通道，不依赖 `input` 事件组字；设备侧锁定英文键盘 |
| F2 | 快速扫码丢字符 | 长条码只收到后半段 | 缓冲 + 时间窗（本项目 120ms 间隔判定）；必要时提高设备字符间延迟到 50–100ms |
| F3 | Enter 触发默认行为 | 表单提交、页面刷新、按钮误点 | 全局捕获阶段监听，`Enter` 一律 `preventDefault()` |
| F4 | 失焦 | 弹窗关闭/路由切换/软键盘收起后扫码无效 | `focusGuard`：`blur` 后 50ms 内重新 focus；`visibilitychange` 恢复；弹窗关闭回调里再 focus |
| F5 | 扫入其他输入框 | 数量框、搜索框抢走字符 | 全局 `keydown` 捕获阶段统一进缓冲，命中业务框时 `preventDefault` 并路由到当前步骤 |
| F6 | 重复触发 | 长按/连扫产生双提交 | 去重窗口（同码 300ms）+ 最小长度（≥4）+ 提交中禁用 |

补充：扫码得到的不一定是纯条码，可能是 GS1-128（含 `(01)(10)(17)(21)` 等 AI）。批 2 只做「字符串精确匹配」，但要在解析函数里预留 AI 剥离入口，避免批 3 接 GS1 时重写扫描链路。

### 2.4 兼容性矩阵（Android 7–11 WebView 60–90）

| 能力 | 安全下限 | 说明 |
|---|---|---|
| 可选链 / 空值合并 | WebView 80+ | 构建目标设为 `es2019` 后由构建转译，安全 |
| `Promise.allSettled` | 76+ | 转译/降级可用 |
| `Array.prototype.at` | 92+ | **禁用** |
| `structuredClone` | 98+ | **禁用**，用 JSON 深拷贝 |
| flex `gap` | 84+（部分 63+） | 关键布局不要依赖 `gap`，用 margin 兜底 |
| CSS `dvh` | 108+ | 必须写 `100vh` 回退（项目 `#app` 已有先例） |
| Service Worker | 需 HTTPS/localhost | 内网 HTTP 部署时不可用；批 2 不依赖 |
| `matchMedia().addEventListener` | 现代；老 WebView 需 `addListener` | 项目 `useBreakpoints` 已兼容 |

### 2.5 性能与首屏

- 移动端不做 keep-alive（进出即重置扫码状态），避免状态残留。
- 列表单页 ≤50 行，超长列表用「加载更多」而非一次渲染全部。
- 首屏只加载当前 Tab 数据，切 Tab 再拉；不预取三份。
- 构建版本号展示 + 强制刷新入口：RF 现场最常见的故障是「旧 chunk 缓存」，必须有逃逸口。

---

## 3. 后端技术研究

### 3.1 任务下发链路（国内主流 vs 本项目）

国内成熟链路：

```
订单/波次 → Task Engine（拆单/合单/优先级/分配策略）
          → Message Broker（Kafka/RabbitMQ/MQTT，含重试 + 死信）
          → 终端（拉取或推送）→ 执行 → 确认回执 → 状态机迁移
```

本项目现状：`tasks` + `warehouse_tasks` 已承担 Task Engine 的产物；终端通过 `GET /task-board` 拉取，`confirm` 写回；无 Broker。**批 2 不需要 Broker**（单仓、终端数十台、HTTP 拉取足够），但要注意：

- 拉取式列表需支持「领取原子性」，否则多人看到同一任务。本项目 `claim` 的条件 UPDATE 已解决。
- 推送只用于「列表失效通知」，不作为任务真源；真源始终是 HTTP 查询。这样 WS 断线不影响正确性。

### 3.2 并发与抢单

正确形态（本项目已实现）：

```sql
UPDATE tasks SET status='claimed', executor_assignee=?, updated_at=?
WHERE id=? AND status='ready'
```

- 影响行数 = 0 → 已被他人抢走，返回业务错误。
- 单库场景**不需要** Redis 分布式锁；引入锁反而增加故障面。
- 高并发库存定位场景（京东 WMS6.0）的治理手段是「MQ 削峰 + 拆小事务 + 整合器保证最终一致」，这对本项目是远期参考，批 2 不适用。

### 3.3 幂等三层与本项目差距

| 层 | 机制 | 本项目现状 | 差距 |
|---|---|---|---|
| L1 唯一业务号 | 同一单据/任务只创建一次 | `tasks.id` + `origin_key` 已有 | 无 |
| L2 状态机 | 非法迁移直接拒绝 | `require_transition` + `CONFIRMABLE_STATUSES` 已有 | 无 |
| L3 幂等键表 | 同 client_token 只执行一次 | `confirm` 有 partial unique index（`confirm/production_report`） | **异常上报的 `exception_report` 不在索引内** |

结论：批 2 新增的异常上报要么扩索引，要么接受「事务内先查后写」的弱保障。单写者 SQLite 下后者实际可行，但需在文档与测试中写明（并发用例 AC-M17 必须覆盖）。

### 3.4 实时通道选型

| 协议 | 单连接延迟 | 适合 | 本项目结论 |
|---|---|---|---|
| WebSocket（socket.io） | 10–50ms | 双向、浏览器友好、已有实现 | **采用**（复用现有连接） |
| SSE | 50–100ms | 只下行、HTTP 友好 | 备选，不引入 |
| MQTT | 20–80ms | 弱网、海量设备、设备直连 | 批 3+ 若接 PDA 原生或 AGV 再评估 |

运维现实：MQTT 需要独立 Broker 与高可用，团队无运维能力时风险高于收益（业界有 broker 挂三天无人发现的案例）。

### 3.5 本项目真实吞吐约束：SQLite 单写者

事实（已核实代码）：

- 使用 WAL + 独立 `sql_write_queue` 写线程，**所有写操作串行化**。
- `confirm` 是重事务：读任务/物理事实 → 参数校验 → 库存事务成对写入 → 任务状态 → 异常 → 事件 → 预留投影重算。
- 因此移动端吞吐上限 = 1 / 单次 confirm 事务耗时，与终端数量无关。

工程含义：

1. 终端数量不是瓶颈，**事务时长**才是。移动端高频小确认比桌面端大确认更友好。
2. 不要在 confirm 事务内做任何网络/推送（项目已在事务外发事件，正确）。
3. 列表查询不要逐行聚合（会造成 N 次查询挤占读连接）；用单次批量聚合。
4. 压测口径应是「并发 N 终端、每终端 M 秒一单，P95 confirm 延迟与排队长度」，而不是单纯 QPS。

### 3.6 离线补传架构（批 2 不做，但必须预留）

标准四件套（国内实践）：

```
点击提交 → 先写本地（成功才提示"已暂存"）→ 再上传 → 成功标记已同步
本地状态机：待传 / 传输中 / 已同步 / 待人工
```

恢复后三类冲突：

| 冲突 | 场景 | 处理 |
|---|---|---|
| 重复操作 | 两人离线动了同一库位 | 按操作时间 + 库位锁规则仲裁 |
| 库存基线漂移 | 离线无实时校验 | 补传后对高风险库位触发盘点/核对 |
| 单据状态竞态 | 离线完成的收货撞上已取消订单 | 业务规则定义优先级 |

无法自动仲裁的进**冲突队列**（人工处理），禁止静默覆盖；补传完成当日做专项对账。

对本项目的直接影响：`client_token` 已在 confirm 中承担幂等锚，**移动端必须在进入执行页时生成并持久化一个 token**（即使当前在线提交），这样未来加离线补传不需要改服务端契约。

### 3.7 状态机终态约束

- `done` 无出边，撤销只能冲销 + 新任务（既有设计）。
- `blocked` 的出口目前只有主管处置（reallocate/adjust/reserve_release/return_to_stock → done；manual_review/escalate_case → 仍 blocked）。
- 移动端不得把 `blocked` 推回 `ready`；否则绕过异常处置，属于越权。

---

## 4. 与本项目的差距矩阵

| 能力 | 国内成熟做法 | 本项目现状 | 批 2 动作 |
|---|---|---|---|
| 扫码接入 | 键盘楔入 + 固定设备配置 | 无 ScanInput | 新建，含 F1–F6 治理 |
| 扫码配置固化 | 设备封样清单 | 无 | 新增《RF 设备验收清单》条目 |
| 任务拉取 | 拉取为主、推送为辅 | task-board 可复用 | 扩展 scope + 批量聚合 |
| 抢单 | 条件 UPDATE | 已实现 | 直接复用 |
| 防重 | 三层 | L1/L2 完整，L3 部分 | 异常上报补幂等 |
| 实时 | WS + 轮询兜底 | 已有 socket.io + 轮询 | 复用，不新建连接 |
| 离线 | 本地暂存 + 补传 + 冲突队列 | 无 | 不做，但预留 client_token |
| 吞吐 | MQ 削峰 | SQLite 单写者 | 定压测口径，不引入 MQ |
| 路径优化 | S 型/最大间隙/A* | 无 | 不做（需库位拓扑与巷道数据） |
| GS1 | AI 解析 | 无 | 不做，但扫描解析预留剥离入口 |

---

## 5. 批 2 技术补强建议

| 优先级 | 项 | 说明 |
|---|---|---|
| P0 | ScanInput 六项治理 | F1–F6 全部实现；单测覆盖丢字符、Enter、去重 |
| P0 | 列表批量聚合 | `qty_confirmed` 单次聚合，禁 N+1 |
| P0 | 异常上报幂等 | 扩 partial unique index 或事务内串行化，二选一并写测试 |
| P0 | 复用现有 socket | 抽单例或 store 分发，禁止第二个 `io('/')` |
| P1 | 设备验收清单 | 字符间延迟、后缀、特殊字符、键盘语言四项固化 |
| P1 | 压测口径 | 并发终端 × 每单耗时，测 P95 confirm 延迟与排队 |
| P1 | client_token 持久化 | 进入执行页即生成并 localStorage 暂存，为离线预留 |
| P2 | GS1 解析入口 | 仅预留函数，不实现 AI 规则 |
| P2 | 路径优化 | 需库位坐标/巷道数据，本批无数据基础，不做 |

---

## 6. 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 设备扫码枪未按规范配置 | 丢字符/双 Enter，现场误判为系统 bug | 设备验收清单 + 首次部署现场联调 |
| 中文输入法未锁定 | 条码被吞 | 隐藏输入 `inputmode="none"` + 设备锁定英文键盘 |
| SQLite 写队列排队 | 高峰 confirm 变慢 | 压测定容量；事务内不做推送；必要时限流 |
| 异常上报并发重复 | 重复异常行与重复事件 | 扩索引或事务串行 + AC-M17 |
| 旧 WebView 不支持新语法 | 白屏 | `es2019` + 禁 `at`/`structuredClone` + 构建版本逃逸口 |
| 离线被临时要求上线 | 无本地暂存能力 | 明确批 2 非目标，`client_token` 已预留 |

---

## 7. 来源

- [Zebra DataWedge 官方文档（Keystroke 输出）](https://techdocs.zebra.com/datawedge/11-0/guide/output/keystroke/)
- [Zebra DataWedge 使用入门（按键 / Intent / 网络输出）](https://techdocs.zebra.com/datawedge/dw-cn/7-4/guide/gettingstarted/)
- [Zebra DataWedge 产品页](https://www.zebra.cn/cn/zh/software/mobile-computer-software/datawedge.html)
- [Zebra 支持：第三方与 Web 应用扫码问题（特殊字符按 KeyEvent 发送）](https://support.zebra.com/article/000028266)
- [DataWedge 配置实战：字符间延迟 30–50ms](https://barcodeaccuracy.com/zebra-mc9400-datawedge-app-configuration-guide/)
- [Web 应用扫码输入框焦点与原生 input 要求](https://www.szqunsuo.com/faqsinfo17.html)
- [停机 / 离线作业与纸质回退](https://www.cleverence.com/articles/3pl-reviews-zh/it-downtime-in-logistics-wms-tms-outage-preparedness-guide-38492017/)
- [通天晓：仓库断网怎么作业（离线模式、补传与冲突处理）](https://www.ittx.com.cn/article/wms-offline-operations-resilience.html)
- [通天晓：订单下发幂等性（唯一业务号 / 状态机 / 幂等校验）](https://www.ittx.com.cn/article/order-dispatch-idempotency.html)
- [通天晓：多级条码规则与 PDA 扫码防呆](https://www.ittx.com.cn/article/qiye-wms-ruanjian-tiaoma-guize-pda-saoma.html)
- [京东云：WMS6.0 爆品库存定位并发行锁治理](https://developer.jdcloud.com/article/4316)
- [C-WMS：全员抢单的技术支撑](http://www.c-wms.com/mobile/new/end.asp?Id=3521)
- [实在智能：拣货任务推送到 PDA 的流程与组件（Task Engine / Broker）](https://www.ai-indeed.com/encyclopedia/19478.html)
- [万里牛：拣货路径优化三大启发式算法](https://www.hupun.com/articles/wms-picking-path-routing-optimization-algorithms.html)
- [工业实时看板：WebSocket / SSE / MQTT 对比](https://juejin.cn/post/7613680097549336591)
- [WMS 对接 AGV 的四种架构与协议分层](https://news.sohu.com/a/1090556559_120626425)
- [ACC iWMS 移动端：Ionic Vue3 + Capacitor 迁移案例](https://www.proginn.com/w/1581338)
- [SAP ITSmobile RF 技术说明](https://www.jiuyisoft.com/html/article_content/201606/2e7384632cd74a02a718548a769e690a.html)
