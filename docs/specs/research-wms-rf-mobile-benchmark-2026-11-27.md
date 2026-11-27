# WMS 头部产品 RF / 移动端能力研究（2026-11-27）

> 目的：为「P3-B 批 2：RF/移动端最小可用」定范围。研究对象为头部 WMS 的手持终端（RF）与移动执行能力。
> 证据分级：`[P0]` 厂商官方文档/公告；`[P1]` 权威二手资料；`[P2]` 咨询/社区文章（仅作旁证）。
> 局限：SAP/Manhattan/Infor 的部分细节来自非官方文档站 [P2]；未获取任何厂商许可证报价。
> 2026-11-27 补充：第 7 章为国内头部产品研究（富勒、唯智、弘人 C-WMS、用友、金蝶、鼎捷、聚水潭、旺店通、京东物流、菜鸟）。

---

## 1. 结论摘要

1. **形态已收敛为「浏览器/PWA + 硬件扫码枪」**：Oracle 从字符终端 RF（SSH）迁移到 Redwood Mobile WMS PWA（24D 起 GA），保留键盘导航、新增触屏与摄像头扫码 [P0]；传统「绿屏 RF」在头部产品中进入退场期。
2. **任务由服务端下发，终端不做业务决策**：SAP 用 RF Queue（优先级 + 容量 + 队列判定）派工 [P2]，Infor 按波次/库位序列下发 [P0]，D365 用工作池 + 菜单项驱动 [P0]。终端只负责「取任务 → 扫码 → 确认/报异常」。
3. **菜单/流程按角色配置，而非一个万能表单**：SAP 明确建议「一个角色一套 RF 菜单」[P2]；D365 用菜单项（work / indirect）拼装流程 [P0]。
4. **校验是硬约束，且确认粒度可配置**：D365 可要求确认物料/库位/数量，并定义无效容器码的处理方式 [P0]；行业实践对「错料/错批/过期/冻结」为硬阻断，只有受控例外才允许覆盖 [P2]。
5. **离线不是头部产品的标配**：主流 RF 强依赖在线（SAP 的 Wi-Fi 抖动直接导致会话超时 [P2]）；少数产品支持「已领取任务离线执行、联网回传」（如 A-WMS [P2]、BC 第三方插件 [P2]）。**MVP 不应以离线为前提。**
6. **扫码输入统一抽象为「键盘楔入」**：Oracle 同时支持硬件扫码枪（转键盘输入）与摄像头 [P0]；这正好可以用一个输入组件覆盖两类设备。
7. **设备治理是必答题**：D365 有连接设置锁 / MDM / QR 配置，且锁在离线重启后仍生效 [P0]；Oracle 支持 SSO/2FA [P0]。共享手持设备必须有设备绑定与自动登出。
8. **国内头部以「安卓 PDA 原生 App / 厂商 RF 模块」为主**：唯智、聚水潭、旺店通、弘人 C-WMS 均为 PDA App 或内嵌 RF 模块，金蝶甚至限定配套 PDA 型号；用友 U9 cloud 是少数纯 B/S。离线执行普遍缺位（金蝶仅提供「离线条码库」配置）。详见第 7 章。

---

## 2. 头部产品能力矩阵

| 维度 | SAP EWM | Oracle WMS Cloud | D365 SCM | Manhattan | Blue Yonder | Infor WMS |
|---|---|---|---|---|---|---|
| 客户端形态 | RF Framework：RF Environment + 菜单，字符终端/ITS [P2] | Redwood Mobile WMS：**PWA**，浏览器运行，取代 SSH 字符 RF [P0] | Warehouse Management 移动 App（Android/iOS）[P0] | 多形态：语音、指环扫描、穿戴、车载屏、手持触屏 [P1] | Warehouse Operator App + 角色化移动应用 [P0] | 手持扫描器上的 **Web 菜单** [P0] |
| 任务来源/排序 | RF Queue：队列判定 + 优先级 + 容量 [P2] | 任务/菜单体系，单/多字段条码配置 [P0] | 工作池 + 菜单项（work/indirect）+ 定向作业 [P0] | 实时任务下发，支持多设备形态 [P1] | 托盘级流程（库存/收货/拣货/装车）可配置 [P0] | 波次/集群拣货按库位序列下发 [P0] |
| 扫码 | RF 屏幕字段输入 | 摄像头 + 硬件扫码枪；单/多字段条码 [P0] | 扫描字段 + 无效容器码处理 [P0] | 触发式扫描/穿戴输入 [P1] | 手持设备扫码（Zebra/Honeywell/iOS/Android）[P1] | GS1-128（UCC/EAN-128）AI 解析 [P2] |
| 校验/确认 | RF 步骤逐步确认 | 流程内字段校验 | 可配置「确认物料/库位/数量」[P0] | 图像化引导，降低错拣 [P1] | 流程内校验 | 特殊指令展示 + 屏幕校验 [P0] |
| 异常处理 | RF 例外流程 | 移动端异常/差异流程 | 无效容器码等专门处理页 [P0] | 异常上抛主管 | 异常与 AI 洞察结合 [P0] | RF 屏幕异常分支 |
| 离线 | 无（强在线，弱网会超时）[P2] | 无离线执行（PWA 在线）[P0] | 未见官方离线执行；设备锁离线仍生效 [P0] | 未检索到离线执行 | 未检索到离线执行 | 未检索到离线执行 |
| 认证/设备 | RF 登录 + RF Profile | SSO / 2FA [P0] | 设备连接锁、MDM、QR 配置 [P0] | 设备集成框架 [P0] | 企业级身份集成 | 操作员权限 |
| 打印 | RF 触发，服务端模板 | 标签打印集成 | 移动端打印容器标签 | 打印贴标集成 | 打印/贴标 | 标签打印 |

> 说明：Manhattan 资料主要来自 2017 产品手册 [P1]，近年版未逐条核实；表中「未检索到」= 未找到官方证据，不代表不支持。

---

## 3. 设计共识（可直接照搬）

### 3.1 交互
- **一屏一步、少击键**：扫码即推进；只有数量需要手工输入。
- **大按钮 + 声音/颜色双反馈**：成功绿/失败红 + 提示音，适配手套与嘈杂环境（Manhattan 的「visual UI + 易跟随提示」[P1]）。
- **角色化入口**：拣货/收货/盘点各自菜单，避免长列表滚动（SAP 明确建议 [P2]）。
- **扫码优先于输入**：所有关键字段（任务、库位、物料、批次/容器、数量）都能扫。

### 3.2 数据与业务
- 终端不持有库存真相；确认请求必须带 `client_token` 做幂等（D365/Infor 均为服务端权威）。
- 任务列表排序建议：优先级 → 计划时间 → 库位序列（SAP 队列优先级 [P2]、Infor 库位序列 [P0]）。本项目波次侧已实现 `location_seq`，可直接复用。
- 异常必须落库并广播（本项目已有 `task_exception` 事件）。

### 3.3 条码
- 统一「键盘楔入」输入：硬件枪以 Enter 结尾，摄像头解码后写回同一输入缓冲。
- MVP 只支持内部码（任务号/库位/物料/批次/容器）；GS1-128 的 AI 解析放到后续（Infor 的做法是模板化解析 [P2]，GS1 有官方测试套件 [P0]）。
- 扫码失败/不匹配 = 硬阻断 + 明确文案，不允许「跳过继续」。

### 3.4 设备
- 设备绑定（设备码 → 仓库/作业区），共享设备设空闲自动登出。
- PWA 必须有版本号与强制刷新机制，避免缓存旧页面造成「假成功」。

---

## 4. 对本项目的落地建议（批 2 最小可用）

### 4.1 已有可复用资产
- 后端：`tasks` / `warehouse_tasks`、[work_execution_service.py](../meta/services/work_execution_service.py) 的 `confirm_task`（幂等 + 事件广播）、`task_exceptions`、HU 扫码接口、`items.barcode`。
- 前端：Vue 3 + Vite + Element Plus + Pinia + `socket.io-client`（PWA 能力现成）。
- 事件：确认后已广播 `task.state_changed` / `task_exception.created`（批 1 交付）。

### 4.2 MVP 范围（建议）
1. **独立移动布局** `/m`：全屏、大字号、底部主操作区，不复用桌面的多栏布局。
2. **任务列表**：`GET /api/work-execution/my-tasks`（新增只读聚合）：按优先级/计划时间/库位序列排序，支持扫码任务号直达。
3. **单步执行页**：库位 → 物料 → 批次/HU → 数量 → 确认；每步扫码校验，不匹配即阻断。
4. **确认与部分确认**：复用 `confirm_task` + `client_token`；成功后自动串下一单。
5. **异常上报**：数量不符/破损/质量异常，必填原因；复用异常事件。
6. **实时刷新**：订阅现有 WebSocket 事件更新列表与看板。
7. **扫码组件**：`ScanInput` 统一监听键盘楔入 + 摄像头兜底（`BarcodeDetector`，不可用则 ZXing）。

### 4.3 明确不做（本批）
离线执行、语音拣货、RFID、标签打印、GS1-128 AI 解析、多语言、3D/装箱。

### 4.4 验收标准（可直接转测试）
- 错料/错批/错库位/过期或冻结库存：**零放行**，且提示可读。
- 重复提交/网络重放：不产生重复库存事务（幂等键生效）。
- 断网：明确提示「未提交」，不出现本地假成功。
- 任务确认成功后：列表与订阅端在一个轮询周期内收到状态事件。
- 主流程单手可完成；除数量外无需键盘输入。

---

## 5. 风险与开放问题

| 风险 | 说明 | 对策 |
|---|---|---|
| 摄像头在工业手持设备不可用 | 浏览器权限/机型差异 | 以硬件扫码枪键盘楔入为主路径，摄像头仅兜底 |
| PWA 缓存版本漂移 | 现场长期不刷新 | 版本号 + 启动校验 + 强制刷新 |
| 共享设备串号 | 多人共用一台手持 | 设备绑定 + 空闲自动登出 |
| 条码不规范 | 供应商码非内部码 | 后续做 GS1 AI 解析，MVP 限定内部码 |
| 现场 Wi-Fi 抖动 | SAP 案例显示会话超时高发 [P2] | 请求超时/重试提示；不把离线作为 MVP 前置 |

---

## 6. 来源

- [P0] Oracle Redwood Mobile WMS（26C）：https://docs.oracle.com/en/cloud/saas/warehouse-management/26c/owmma/redwood-mobile-wms.html
- [P0] Oracle Redwood Mobile WMS Guide（26B，PDF）：https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmma/redwood-mobile-wms-guide.pdf
- [P0] Oracle WMS Cloud Mobile Application Overview（21C）：https://docs.oracle.com/en/cloud/saas/warehouse-management/21c/owmma/overview--oracle-wms-cloud-mobile-application.html
- [P0] Oracle WMS Cloud Technical Requirements（26B，PDF）：https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmms/technical-requirements-guide.pdf
- [P0] D365 创建与配置移动设备菜单项：https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/configure-mobile-devices-warehouse
- [P0] D365 Warehouse management overview：https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/warehouse-management-overview
- [P0] D365 Warehouse Management 移动应用客户端设置：https://learn.microsoft.com/en-au/dynamics365/supply-chain/warehousing/warehouse-app-client-settings
- [P0] D365 Warehouse Management 移动应用用户设置：https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/warehouse-app-user-settings
- [P2] SAP EWM RF Menu：https://sap.gugulii.com/docs/s4-ewm/ewm-a09-03/
- [P2] SAP EWM RF Queue：https://sap.gugulii.com/docs/s4-ewm/ewm-a09-05/
- [P2] SAP EWM 队列判定与资源路由：https://howtoewm.com/2026/08/28/wocr-resource-routing-activity-areas-queues/
- [P2] SAP EWM RF 手持设备挑战（弱网/时延/电量）：https://www.rspinfotech.com/blogs/rf-framework-1/2618604_challenges-in-rf-handheld-device-usage-with-sap-ewm
- [P1] Manhattan Warehouse Management 产品手册（2017）：https://www.manh.com/sites/default/files/sys/documents/2017/10/manh-warehouse-management-brochure-en.pdf
- [P0] Manhattan SCALE 产品页：https://www.manh.com/solutions/supply-chain-management-software/manhattan-scale
- [P0] Blue Yonder 2026 移动与 Agentic AI 公告：https://blueyonder.com/media/2026/blue-yonder-expands-agentic-ai-and-mobile
- [P1] Blue Yonder Store Execution 移动工作流：https://info.blueyonder.com/order-management-commerce/what-is-blue-yonder-store-execution-inventory-management
- [P0] Infor WMS 波次集群拣货（库位序列）：https://docs.infor.com/wms/2022.x/en-us/useradminlib_op/scepickug/xbf1612893866661.html
- [P0] Infor Warehouse Mobility（手持 Web 菜单）：https://docs.infor.com/factorytrack/5.0/en-us/ftslolh/mergedProjects/wh_mobility/other/overview/using_warehouse_mobility_on_a_handheld_device.htm
- [P2] Infor WMS RF 与 GS1-128 解析实践：https://samaconsultinginc.com/blogs/mastering-infor-wms-rf-device-integration/
- [P2] A-WMS 移动端离线执行说明：https://awms.ru/articles/m_faq.html
- [P2] Business Central WMS 移动（离线队列）：https://ecosire.com/de/apps/dynamics-365-business-central/d365-bc-wms-mobile-warehouse
- [P0] GS1 US Barcode Capabilities Test Kit：https://documents.gs1us.org/adobe/assets/deliver/urn:aaid:aem:4e8499d6-f8b7-46e2-a84c-2c342dc20951/GS1-US-Barcode-Capabilities-Test-Kit-Version-1.pdf

---

## 7. 国内头部产品（补充研究）

> 目的：看国内头部 WMS 在**现场可用性**上的具体做法（安卓 PDA、弱网、电商仓流程），用于校正第 4 章的批 2 范围。
> 证据分级沿用全文：`[P0]` 厂商官方页面/官方帮助文档；`[P1]` 厂商官方文章/案例（营销内容，功能细节可信度中等）；`[P2]` 第三方教程/媒体；`[P3]` 渠道宣传语。

### 7.1 样本选择

- 专业 WMS：富勒 FLUX、唯智 vTradEx、弘人 C-WMS（SaaS）
- ERP 附带 WMS：用友 U9 cloud 移动条码、金蝶云星空条码管理、鼎捷厂内智能物流
- 电商仓 SaaS：聚水潭、旺店通（慧策）
- 自研/供应链平台：京东物流（JWMS / WES）、菜鸟 WMS

### 7.2 能力矩阵

| 产品 | 客户端形态 | 任务下发与排序 | 扫码/校验 | 异常 | 离线 | 设备/认证 | 打印 | 配置扩展 |
|---|---|---|---|---|---|---|---|---|
| 富勒 FLUX WMS | RF 手持终端，覆盖收货/上架/拣货/装箱/发货/补货/盘点/移库/质检/查询 [P0] | 作业员按所在工作区域用 RF 自动取任务；波次、拣货路径、任务分配策略可配 [P0] | 拣货扫库位确认后实时回传；复核扫订单号/箱号自动带出明细再扫实物 [P0] | 拣货异常处理、取消发货/取消收货等专门流程 [P0] | 未检索到离线执行 | RF 操作员登录 | 自动打印、单证在线打印 [P0] | 1000+ 客户规则沉淀，宣称"极少二次开发" [P0]；对接 Vocollect 语音拣选 + 指环枪 [P1] |
| 唯智 vTradEx WMS | 基于安卓的 RF 模块，按 APP 方式安装与升级 [P0] | 作业任务自动分配；作业规则策略可配 [P0] | 提供现场全面 RF 功能、无纸化作业 [P0] | 未公开细节 | 未检索到；官方仅称"网络要求低" [P0] | 未公开细节 | 未公开细节 | 与 AS/RS 集成；多仓库存/库区图形化可视化 [P0] |
| 弘人 C-WMS | PDA / RF 全流程扫码作业 [P0] | "波次魔方"自动聚单；上架/周转/波次/拣货策略可配 [P0] | 上架先扫库位码再扫商品码，两者匹配才允许确认；收货按"外箱码→批次→数量"核对，数量/批次/效期异常按规则提示 [P1] | 快速补拣：库存异常时推荐最优储位并自动调整异常库存 [P0] | 未检索到 | 未公开细节 | 快递交接热敏打印、物流交接车辆预调度 [P0] | 多仓协同、多货主/3PL；AGV、电子标签、RFID 集成 [P0] |
| 用友 U9 cloud 移动条码 | 纯 B/S，浏览器直接访问；终端以安卓 PDA 为主，兼容手机/平板 [P0] | 出库给批号 FIFO / 库位优先级拣货建议；入库按料品档、库位料品交叉档、最近入库库位给出理货建议 [P0] | 出库扫码自动带出存储地点 + 库位；支持托码/箱码批量匹配 [P0] | 提交异常语音播报；扫码暂存且暂存条码被锁定、禁止重复扫描 [P0] | 未提供离线执行 | B/S 登录（未细述设备绑定） | 移动打签：网络/蓝牙打印，支持补签场景 [P0] | 移动端 UI 个性化配置（显示字段、控件、精度）[P0] |
| 金蝶云星空 条码管理 | PC 扫描枪（任意解析条码的型号）+ PDA（**仅限金蝶配套指定型号，其他型号无法使用**）[P0] | 由"扫描配置"预置 PDA 菜单项与扫描界面字段；支持生成单据/盘点/校验三种模式 [P0] | 字段级扫描，按扫描配置校验 | 未公开细节 | 提供"离线数据库配置"，仅配置已出库条码的离线范围，**不是离线作业** [P0] | PDA 经 Wi-Fi 直连服务器，数据实时交互 [P0] | PDA 条码模板、无箱号装箱模板打印 [P0] | 配置化程度高，但硬件强绑定、生态封闭 [P0] |
| 鼎捷 厂内智能物流 WMS | 手机、平板、工业 PDA 多端 [P0] | 生产任务自动生成领料单；移动拣货、扫码下架、拣货引导 [P0] | 扫码防呆，条码串联储位/批号 [P0] | 未公开细节 | 未检索到 | 未公开细节 | 条码标签打印（与 ERP 串联）[P0] | 条码 + 移动设备 + 电子看板 + ERP 一体化 [P0] |
| 聚水潭 WMS | PDA App，支持 PDA 播种拣货 [P0] | 波次/拣货批次驱动；PDA 按库位优先级推送下一个目标货位 [P2] | 扫商品码与订单码校验匹配；播种框号与批次商品一一对应 [P0][P2] | 异常商品即时提示，无需纸质复核单 [P2] | 未检索到官方离线能力 | 未公开细节 | 配货单/面单打印（PC 端为主）[P2] | 开放平台提供拣货批次、播种车绑定/解绑、播种回传 API [P0] |
| 旺店通（慧策） | 专用 PDA 界面（大字体、宽按钮、戴手套可点）；手机 + 蓝牙扫描枪；固定式扫描器；语音耳机；电子标签；叉车屏 [P1] | 手持设备接收任务，逐项确认后自动推进下一任务 [P1] | 复核扫商品码 + 订单码校验是否匹配 [P1] | 异常商品即时提示 [P1] | 仅有渠道宣传"离线也能录" [P3]，未见官方确认 | 未公开细节 | 电子标签/播种墙为硬件集成 [P1] | 多硬件协议接入，宣称即插即用 [P1] |
| 京东物流（JWMS/WES） | SaaS JWMS + 自研仓储 PDA：4 英寸屏、8 核、RAM4G+ROM64G、5000mAh、一二维扫码、OCR、Wi-Fi 漫游优化、仓储专用键盘布局 [P0] | 波次策略 + 拣货路径优化；WES 任务中心协同机器区与人工作业 [P0] | 商品码、箱码、托盘码分层管控 [P0] | 未公开细节 | 未检索到 | 未公开细节 | 未公开细节 | 模块化 + 二次开发 + 数据交换平台；聚焦医药/消费品/3C/能源 [P0] |
| 菜鸟 WMS | 面向仓库操作员提供出入库/上架/拣货系统指引；含无人仓方案 [P1] | 未公开 | 未公开 | 未公开 | 未公开 | 未公开 | 未公开 | 官网产品页以图片/表单为主，公开技术细节有限 [P0]（信息不足） |

> 表中「未公开细节 / 未检索到」= 未找到公开证据，不代表产品不支持。

### 7.3 国内外三个关键差异

1. **客户端路线不同**：国际头部已转向浏览器/PWA（Oracle Redwood、D365 移动 App）；国内头部仍以**安卓 PDA 原生 App / 厂商 RF 模块**为主（唯智 APP 式 RF、聚水潭/旺店通/C-WMS 的 PDA App、金蝶配套 PDA），只有用友 U9 cloud 明确是纯 B/S。我们用 Web/PWA 属超前选择，代价是要兼容现场老旧的 Android WebView。
2. **硬件绑定 vs 软硬解耦**：金蝶限定配套 PDA 型号（交付确定、生态封闭），京东自研仓储 PDA（体验最优、成本最高）。我们走解耦路线，必须补「机型兼容清单 + 扫码枪键盘楔入兜底」两项工程措施。
3. **场景重心不同**：国内电商/SaaS 产品重「波次聚单 → 播种分播 → 电子标签 → 语音 → 快递交接打印」；国际产品重「队列/角色菜单/设备治理」。我们不抢播种与硬件集成，但**双码校验、语音反馈、PDA 专用界面**这三项是国内验证过的低成本高收益点，应纳入批 2。

### 7.4 可直接借鉴到批 2 的做法

| 借鉴点 | 国内来源 | 落到我们的批 2 |
|---|---|---|
| 双码校验（库位码 + 商品码都匹配才允许确认） | C-WMS 上架 [P1]、FLUX 拣货扫库位 [P0] | 单步执行页库位、物料各一扫，任一不匹配硬阻断 |
| 按作业区域领取任务 | FLUX「按所在工作区域自动取任务」[P0] | `my-tasks` 增加作业区/库区过滤参数 |
| 成功/失败语音播报 | 用友 U9 cloud「全场景盲扫语音提示、异常播报」[P0] | 提示音 + 可选 TTS，置于扫码组件内，成本极低 |
| 扫码暂存并锁定，防重复扫 | 用友「暂存条码锁定，不允许再次扫描」[P0] | 会话内已扫 HU 加锁，与 `client_token` 幂等互补 |
| 复核扫订单号/箱号带出明细 | FLUX 复核流程 [P0] | 批 3 复核页设计参考，批 2 不做 |
| 移动端字段/精度可配置 | 用友「移动端 UI 个性化配置」[P0] | 批 2 先固定字段，schema 预留可见性配置位 |
| 多仓多货主强隔离 | C-WMS/聚水潭/旺店通均为多货主 SaaS [P0] | 任务查询与确认接口强制带 tenant + owner 过滤，防串单 |

### 7.5 国内现场适配注意

- **老安卓 WebView**：现场 PDA 常见 Android 7–11、WebView/Chrome 70–90。构建目标建议降到 es2019 及以下；避免顶层 `await`、`Array.at`、`structuredClone` 等新 API；`BarcodeDetector` 几乎不可用，摄像头仅作兜底，**键盘楔入为主路径**（与第 3.3 节一致）。
- **弱网是常态而非离线需求**：唯智"网络要求低"、京东"Wi-Fi 漫游优化"都说明漫游/抖动是现场痛点，但两家都未提供离线执行。我们做请求超时 + 重试 + 明确"未提交"提示，不做本地假成功。
- **微信/钉钉不是主作业端**：本次检索未发现头部 WMS 把微信/钉钉作为仓库主作业入口 [P2 观察]。两者适合管理者查询与审批，作业端仍应是硬件枪 + 专用界面。
- **打印与快递交接是国内刚需**：C-WMS 热敏打印/快递交接、用友移动打签均属高频需求。MVP 不做，但事件模型应预留"打印任务"类型，避免后续改表。
- **多货主隔离**：SaaS 产品天然多货主，我们的查询/确认 API 若未来接多货主，必须在服务层强制 owner 过滤，不能只靠前端筛选。

### 7.6 小结

国内头部产品的优势在**现场可用性细节**（双码校验、语音反馈、PDA 专用 UI、戴手套操作、弱网容错），弱项在**设备治理与离线能力**；国际头部强在**角色化菜单、队列与幂等模型、设备治理规范**。批 2 的正确组合是：国际的「角色菜单 + 服务端权威 + 幂等」，加国内的「双码校验 + 语音反馈 + 大按钮专用界面」。

### 7.7 来源

- [P0] 富勒 FLUX WMS 产品页（RF 作业管理九类作业、策略清单）：http://www.wms.com.cn/fluxwms
- [P0] FLUX WMS 白皮书（RF 拣货扫库位回传、复核扫订单号/箱号）：https://mkp-res.hc-cdn.com/marketplace/public/appv2/attachment/62A/7F1/7F6/000000000062A7F17F6.20250515035843.429d86e3ddb747ed99cc656d2d944831.pdf
- [P1] FLUX 客户案例（Vocollect 语音拣选 + 指环枪）：https://www.flux.com.cn/CustomerCase/info/889
- [P1] FLUX 客户案例（全程 RF 指导收货/上架/拣货/复核/发运）：https://www.flux.com.cn/CustomerCase/info/5876
- [P0] 唯智 vTradEx WMS 产品页（安卓 RF 模块、任务自动分配）：https://www.vtradex.com/pro_wms.html
- [P0] 唯智荣誉页（RF 模块基于 Android、部署便捷、网络要求低）：https://vtradex.com/about_honor_cczdhtp.html
- [P0] 弘人 C-WMS 产品页（PDA 全流程、快速补拣、多仓多货主、硬件集成）：https://www.c-wms.net/Cn/Index/pageView/catid/2.html
- [P1] C-WMS 上架作业（先扫库位码再扫商品码，匹配才允许确认）：http://www.c-wms.com/mobile/new/end.asp?Id=3777
- [P1] C-WMS 到货验收（外箱码→批次→数量，效期异常提示）：http://www.c-wms.com/mobile/new/end.asp?Id=3717
- [P0] 用友 U9 cloud 移动条码（B/S、安卓 PDA、语音提示、扫码暂存、移动打签、拣货/理货建议、UI 配置）：https://u9cloud.yonyou.com/news/detailes/industry/651
- [P0] 金蝶云星空条码管理帮助（PDA 仅限指定型号、离线数据库配置、PDA 模板）：https://help.open.kingdee.com/dokuwiki/doku.php?id=%E6%9D%A1%E7%A0%81%E7%AE%A1%E7%90%86
- [P0] 金蝶扫描配置（PDA 菜单项与字段预配置、生成单据/盘点/校验三模式）：https://help.open.kingdee.com/dokuwiki_std/doku.php?id=%E6%89%AB%E6%8F%8F%E9%85%8D%E7%BD%AE
- [P0] 鼎捷智能仓储方案（条码 + PDA、收货即入账、领料扫码防呆）：https://www.digiwin.com.tw/asean/cn/solutions/wms/
- [P0] 鼎捷厂内智能物流（移动拣货、扫码下架、电子看板串联 ERP）：http://www.digiwin.com/project/smartFactory/smartFactory.html
- [P0] 聚水潭帮助中心 PDA 播种拣货：https://hupun-service.cus.dingtalk.com/page/knowledge?pageId=6&category=1004788120&knowledge=1007286680&language=zh
- [P0] 聚水潭开放平台（拣货批次、播种车绑定/解绑、播种回传 API）：https://openweb.jushuitan.com/dev-doc?docType=51&docId=111
- [P2] 聚水潭 PDA 扫码出入库教程（第三方）：https://m.oppozhijia.com/wz/1061242.html
- [P1] 旺店通 WMS 移动设备支持（PDA 专用界面、手机+蓝牙枪、语音、电子标签、叉车屏）：https://m.wangdian.cn/special/69113
- [P1] 旺店通无纸化作业（PDA 推任务、扫商品码+订单码复核）：https://m.wangdian.cn/special/69578
- [P0] 京东物流 WES（任务中心、机器区+人区协同、模块化与二开）：https://www.jdl.com/WES/
- [P0] 京东物流自研仓储 PDA（4 英寸键盘机、一二维扫码、OCR、Wi-Fi 漫游优化）：https://www.jdl.com/PDA
- [P0] 京东物流开放平台 WMS（库位/波次/拣货路径、商品码/箱码/托盘码、云端部署）：http://open.jdl.com/#/productDetail/WMS
- [P0] 菜鸟 WMS 标品页（公开信息以图片为主，细节有限）：https://market.cainiao.com/cn_market/CNWMS-orderonline
- [P1] 菜鸟仓储解决方案概述（无人仓、操作员系统指引）：https://www.foodtalks.cn/product/674
