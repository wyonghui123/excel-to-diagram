# 平台级文档抽取 / OCR Spec（Document Extraction）

> 版本：v1.3（已实现；2026-12-02 M0~M6 交付，同步迁移号 v430 与实测测试落点）｜ 状态：已交付
> 实现方案：[plan-document-extraction-impl-2026-12-02.md](./plan-document-extraction-impl-2026-12-02.md)
> 前置已实现：[平台级附件对象 Spec](./spec-platform-attachment-2026-11-13.md)（`attachments` / `attachment_links` 已落地，迁移 v269）
> 承接对象：`vendor_invoice`（[spec-vendor-invoice-object-model-2026-11-11.md](./spec-vendor-invoice-object-model-2026-11-11.md)）
> 定位：把用户上传的发票文件（XML / OFD / PDF / 扫描件 / 照片）解析为**带置信度与坐标的结构化字段**，并生成**采购发票草稿**，人工确认后落单。
> 证据等级：`C` = 仓内代码已核实；`S` = SAP；`F` = Oracle Fusion / EBS；`DV` = D365；`R` = Rossum / Coupa；`K` = 金蝶；`Y` = 用友；`A` = Ardent Partners 行业基准；`D` = 本 Spec 决策

---

## 0. 结论先行

### 0.1 一句话结论

文档抽取是**附件的下游旁挂能力**，不是新的单据域：`attachments` 保持"不可变原始件"，抽取结果写入 `attachment_extractions` + `attachment_extraction_fields`（含 `confidence` 与 `bbox`），**只生成 `vendor_invoice` 草稿，绝不直接落单、不过账、不改业务单据**。

P1 范围锁定**中国大陆增值税发票**（`jurisdiction='CN'`）；**未通过税局查验（`verify_status≠verified`）不得建草稿**，境外票只识别、不建草稿（§1.6、V-DE-14/15）。

```
上传（已有）                抽取（本 Spec）                       落单（已有）
attachments ──► [通道路由] ──► attachment_extractions（发票池 / 字段+置信度+坐标 / 处置） ──► 草稿 vendor_invoice(draft)
                    │                └─► *_extraction_fields      └─ 人工确认 → submit/post
              XML / PDF文本层 / OFD / OCR          （字段级置信度 + 坐标）
```

### 0.2 通道优先级（核心决策）

| 优先级 | 通道 | 适用文件 | 依赖 | 精度定位 |
|---|---|---|---|---|
| ① | 数电票 XML 直解 | `.xml`（全国统一电子发票 XML） | stdlib `xml.etree` | 结构化，置信度 1.0 |
| ② | PDF 文本层 | 有文本层的 `.pdf`（含数电票 PDF） | `pdfplumber` | 坐标 + 文本，置信度 0.95+ |
| ③ | OFD 直解 | `.ofd`（zip + XML） | stdlib `zipfile` / `xml.etree` | 文本块，置信度 0.95 |
| ④ | OCR | 扫描 PDF / `.jpg` / `.png`（照片） | `rapidocr` + `onnxruntime`（纯 CPU） | 字段级 0.7–0.95 |

**判定顺序**：先看文件魔数 → 再探测 PDF 文本层（`pdfplumber` 能取到 ≥ N 个字符则走 ②）→ 否则降级 ④；**禁止仅凭扩展名选通道**（改了后缀的扫描 PDF 很常见）。全流程**无 GPU 依赖**。

### 0.3 Decision Log

| ID | 决策 | 备选 | 理由 |
|---|---|---|---|
| **D-DE-01** | 抽取为异步任务，上传接口不等结果 | 同步 OCR 后返回 | 50MB 扫描件 OCR 数十秒，同步会打满 Waitress 线程；`DV`/`S` 均为异步 |
| **D-DE-02** | 只生成 `vendor_invoice` 草稿（可配置自动建草稿），提交/过账必须人工 | 自动提交/自动过账 | 头部产品（`DV` Invoice capture、`F` Invoice Imaging）都是"自动建单 + 异常路由人工"；草稿≠已发生事实，提交/过账仍需人闸口 |
| **D-DE-03** | 通道按"内容探测"路由，不按扩展名 | 扩展名映射 | 扫描 PDF 常被改名；魔数 + 文本层探测更可靠 |
| **D-DE-04** | OCR 用 RapidOCR（ONNX Runtime + PP-OCRv5 mobile，**CPU**） | PaddleOCR / 云 OCR | 用户已否决 GPU 前提；RapidOCR Apache-2.0、pip 安装、无系统级二进制 |
| **D-DE-05** | 字段级 `confidence` + 坐标 `bbox` 必须落库 | 只存整单置信度 | 头部产品（`S` Document AI / `F` IDR）都以字段置信度驱动人工复核；无 bbox 无法原图对照 |
| **D-DE-06** | 幂等键 = `sha256 + doc_type + engine + engine_version` | 按 attachment_id 去重 | 同一文件重复上传（不同附件行）只算一次；引擎升级可重跑并留痕 |
| **D-DE-07** | 抽取在**独立子进程**执行，硬超时 | 主进程线程内跑 | onnxruntime 原生崩溃/卡死不得拖垮 API 进程 |
| **D-DE-08** | 默认单 worker 串行，可配置 | 多 worker 并发 | SQLite 单写者；OCR 是 CPU 密集，并发收益低 |
| **D-DE-09** | 引擎可插拔（`engine` + 注册表），默认 `rapidocr` | 写死单一引擎 | 便于 P2 接云 OCR 或 PaddleOCR-VL 兜底，不改表 |
| **D-DE-10** | 供应商/物料匹配走"精确命中才填"，不猜测 | 模糊匹配自动填 | 错挂供应商会污染 `supplier_party_id` 与三单匹配；错配成本远高于少填 |
| **D-DE-11** | 票面号码只写 `supplier_invoice_no`；发票代码单独留字段 | 代码+号码拼接写入 | 拼接会破坏 R-VI-14 归一化口径（`supplier_account_id + normalized(supplier_invoice_no)`），P1 不动 `vendor_invoices` 结构 |
| **D-DE-12** | 行项目识别为"尽力而为"，头字段为必须 | 要求行级也 100% | 扫描件表格结构识别不稳；先把头字段做可靠 |
| **D-DE-13** | 抽取结果不写 `doc_flow`、不改匹配状态 | 预填三单匹配 | 草稿阶段无采购订单锚点，预填会污染 `match_status` |
| **D-DE-14** | 一个附件 P1 只按"一张票"解析 | 自动拆多票 | 多票拆分需要版面切分，准确率不可控；检测到多票只取首页并 `warnings` |
| **D-DE-15** | 不引入 Tesseract / 系统级 OCR / 云服务（P1） | 多引擎并联 | 部署简单优先；云 OCR 涉及数据出境与计费，P2 再评估 |
| **D-DE-16** | 上传后**自动排队**（白名单类型 + 预分类为发票），不再要求点按钮 | 显式触发 | 头部一致：`DV` "automatically creates vendor invoices from digital invoice images"、`F` "automatic invoice creation"、`S`/`R` 摄入即分类抽取；显式触发会漏识别 |
| **D-DE-17** | 单据类别/类型**自动推断 + 人工可改**，不强制手选 | 必须手选 | `S` Document AI 先做文档类型分类再抽取；电子票票面自带票种/红蓝字，可确定性映射 |
| **D-DE-18** | 自动建草稿由 `AUTO_CREATE_DRAFT_THRESHOLD` 控制，P1 默认关闭 | P1 默认开启 | 内部发票号取号后不可变（R-VI-1），误建会消耗号段；先保留人工一键，待号段可作废方案落地再开 |
| **D-DE-19** | 抽取结果先落**发票池**（`disposition`），只有本组织 + 供应商可匹配的票才建 AP 草稿 | 所有识别结果直接建草稿 | 金蝶"暂存收票单"、用友"进项发票台账"都是先入池再匹配；非本组织/员工报销/无供应商的票直接建单会污染应付 |
| **D-DE-20** | 查验字段与状态 P1 建列，**税局接口 P2 对接**，结果缓存不重复查验 | P1 就接查验 | 查验平台每票每天限 5 次；查询需证书与频控，接入成本高；但状态列不预留将导致 P2 改表 |
| **D-DE-21** | 原件以**含签名的 XML** 为权威源；新增 zip 电子凭证包解包（XML 优先于 OFD/PDF） | 只按单文件扩展名 | 财会〔2020〕6 号：仅 XML 可作报销入账归档原件；用友/金蝶均支持 zip 包采集 |
| **D-DE-22** | P1 票种白名单只含增值税发票（数电专/普、纸质专/普、机动车、通行费），其余 `unsupported` | 全票种一次做齐 | 旅客运输/海关缴款书/财政票据涉及计算抵扣与不同解析规则，算法与验收口径都不同 |
| **D-DE-23** | 红字票必须回指蓝字票/《红字发票信息确认单》，否则阻断建草稿 | 仅按负数判红字 | 税局公告 2024 年第 11 号要求红冲基于确认单；仅看负数会把折扣行误判为红字票 |
| **D-DE-24** | 按购买方税号推断 `buyer_org_id`；全平台"一票一用"查重 P1 出 warning | 只按供应商匹配 | 多组织场景必须由税号决定归属；同一票同时进 AP 与报销是国内最常见的重复入账来源 |
| **D-DE-25** | **查验门禁**：建草稿前 `verify_status` 必须为 `verified`；`mismatch`/`voided` 阻断 | 查验仅提示不阻断 | 用户已确认"需要查验"；用友/金蝶均是"查验相符才入账"，未查验建单会把作废票/不一致票带进应付 |
| **D-DE-26** | P1 只做中国境内票；识别到境外票 → `jurisdiction` 记录 + `disposition=unsupported`，不建草稿 | 境外票也按中国口径建草稿 | 境外票无中国票号/税率/红冲规则，错映射比不识别更危险；字段与解析器 P2 扩展 |
| **D-DE-27** | 日期/金额按来源 locale 归一；出现 `03/04/2026` 这类歧义 → `warning: ambiguous_value`，不静默取值 | 统一按 `MM/DD/YYYY` 或 `DD/MM/YYYY` 猜 | 海外票日期与小数分隔符差异大，静默误解析会产生错期间的应付事实 |
| **D-DE-28** | 查重键按辖区切换：CN = `代码-号码`；海外 = `辖区+供应商税号+号码+日期+价税合计`（P2） | 全局统一用票号 | 美国无全国票号、EU 由供应商自编号，票号不具备全局唯一性 |

### 0.4 不采纳

| # | 不采纳项 | 理由 |
|---|---|---|
| N-DE-01 | 把抽取字段塞进 `attachments.description` / 新 JSON 列 | 无法按字段修正、无置信度、无坐标，前端无法做原图高亮 |
| N-DE-02 | 抽取即建单（`vendor_invoice` 直接 status=submitted） | 违反 D-DE-02；误识别会生成无法追溯的应付事实 |
| N-DE-03 | 用 `pytesseract` | 需要系统安装 Tesseract 二进制 + 中文语言包，Windows 部署负担大 |
| N-DE-04 | 以 PaddleOCR-VL / 大模型 OCR 为主通道 | 依赖重（模型 + GPU 才现实）；P1 只作为 P2 兜底备选 |
| N-DE-05 | 抽取结果回写 `attachments` 记录 | 附件内容不可变（D-AT-01）；抽取是派生数据，必须独立表 |
| N-DE-06 | 引擎原始 JSON 拆成多列 | 引擎之间结构差异大；`raw_json` 保留原文，公共字段抽到独立列 |
| N-DE-07 | 自动创建缺失的供应商主数据 | 主数据必须人工建档；自动建供应商会绕过审核与重复检查 |

---

## 1. 定位与边界

### 1.1 定位

`attachment_extraction` 是**派生的识别结果对象**：输入是附件字节，输出是"字段 + 置信度 + 坐标 + 引擎版本"，下游只接草稿。它与业务对象的关系是：

| 层 | 对象 | 生命周期 |
|---|---|---|
| 原始件 | `attachments` | 不可变；抽取不修改它 |
| 识别结果 | `attachment_extractions` / `attachment_extraction_fields` | 可重跑、可修正、随附件删除而失效 |
| 业务草稿 | `vendor_invoices`（status=draft） | 人工确认后进入既有审批/过账流程 |

### 1.2 明确不做（P1）

| 不做 | 归属 |
|---|---|
| 自动过账 / 自动三单匹配 | 既有 `vendor_invoice` 匹配流程（人工触发） |
| 自动建供应商 / 物料主数据 | 主数据流程 |
| 邮件/IM 收票、批量文件夹扫描 | P2（收单渠道） |
| 多票拆分、跨页合并 | P2 |
| 版面模板学习（`F` Forms Recognition 式） | P2 |
| 印章/签名真伪校验 | P2（合规域） |
| 税局查验**接口对接**（含频控/证书） | P2 对接；**P1 人工登记/批量导入查验结果 + 建草稿门禁**（V-DE-14） |
| 境外发票（EU EN16931/Peppol、Factur-X/ZUGFeRD、US sales tax、ZATCA、CFDI、IRN） | P2；P1 仅识别并标 `jurisdiction` / `unsupported`（D-DE-26） |
| 多币种记账与汇率折算、reverse charge / import VAT 处理 | P2；P1 仅 CNY 与票面明确外币透传 |
| 旅客运输（火车票/机票行程单）计算抵扣、海关缴款书、财政非税票据 | P2；P1 白名单外统一 `unsupported` |
| 用途确认 / 抵扣勾选 | P2；P1 预留 `deduction_status` 列 |
| 电子会计档案 WORM / 哈希链归档 | P2；P1 依赖附件不可变 + sha256 |
| 附件预览器重写 | 复用现有下载/预览通道 |

### 1.3 头部对标（仅取与本 Spec 相关的机制）

| 产品 | 关键机制 | 本平台取舍 |
|---|---|---|
| **SAP Document AI / Central Invoice Management** | 30+ schema；先做文档类型分类；字段级置信度（0–100），关键字段阈值约 90% 时自动确认，低置信度进人工工作台；异步处理 | 采纳"分类 → 置信度门控 → 人工复核"全链路；不做 30+ schema，P1 只 `vendor_invoice` |
| **Oracle Fusion IDR / Invoice Imaging** | 扫描件导入 → 识别 → **自动建发票**；异常单路由给应付人员；版式自学习 | 采纳"自动建草稿 + 异常路由人工"作为配置项（D-DE-18）；自学习留 P2 |
| **D365 Invoice capture** | 上传即**自动创建供应商发票**；大批量/多页可开异步；连续学习记录人工选择模式 | 采纳上传即自动处理 + 异步；不做连续学习（P2） |
| **Coupa（2025 收购 Rossum，T-LLM）** | 宣称 98% touchless | **不作为目标口径**：厂商口径不可复现；本 Spec 用可自测的字段级准确率 + 直通率 |
| **用友 / 金蝶** | OCR + 电子发票（XML/OFD）+ 三单匹配；一次采集多流共享 | 采纳"电子票优先、扫描件兜底"的通道顺序；三单匹配留在人工流程 |
| **SAP / D365 全球本地化** | 同一入口按国家输出不同标准（Peppol/EN16931、ZATCA、CFDI、IRN），合规校验按辖区切换 | 只借 `jurisdiction` + `document_standard` 双字段的结构；P1 不实现海外标准（D-DE-26） |

> 行业基准（`A`，Ardent Partners 2026）：发票直通率平均 **38.3%**、Best-in-Class **55.2%**。本 Spec 的验收目标以此量级为参照（见 §9），**禁止**引用厂商"98%"作为承诺。

### 1.4 与既有能力的边界

| 能力 | 已有实现 | 本 Spec 关系 |
|---|---|---|
| 附件上传/下载/多态链接 | `meta/api/attachment_api.py`、`v269` | 复用；只读 `storage_key` / `sha256` |
| 枚举 / 码表 | `enum_types` / `enum_values` | 不新增码表；`doc_type` / `status` 用 YAML 内联枚举 |
| 元数据驱动 | `meta/schemas/*.yaml` → `generated_schema.sql` | 新增 2 个 YAML，DDL 由生成器产出（TR-DE-03） |
| 异步任务基础设施 | **无**（`spec-unified-async-job` 未实现，仓内无 job 表）`C` | 本 Spec 自带轻量队列（§5），不依赖未落地设施 |
| 单据编号 / R-VI-14 去重 | `vendor_invoice` 服务层 | 草稿创建走既有服务，编号与去重规则不变 |

### 1.5 国内特有约束（金蝶 / 用友 / 税局规则）

| # | 约束/实践 | 头部做法 | 对本 Spec 的影响 |
|---|---|---|---|
| CN-01 | 增值税发票需**查验**，结果状态为正常 / 作废 / 不一致；查验平台每张票每天最多 5 次、可查近 5 年 | 用友：采集 → 勾选 → 查验 →「相符」才保存；金蝶发票云同型 | **P1 查验即门禁**：`verify_status=verified` 才允许建草稿，`mismatch`/`voided` 阻断；P1 人工登记/批量导入，P2 接口自动查验；结果缓存，禁止重复调用 |
| CN-02 | 数电票原件 = **含数字签名的 XML**（财会〔2020〕6 号）；PDF/OFD 仅为版式文件 | 用友支持 zip 电子会计凭证包（XML+OFD+PDF）；金蝶同样以 XML 为数据源 | 通道①XML 优先；新增 **zip 电子凭证包**解包取 XML；附件原件不可变，抽取结果不替代原件 |
| CN-03 | 红冲需《红字发票信息确认单》，红字票须与蓝字票/确认单对应 | 税局公告 2024 年第 11 号 | 增加 `original_invoice_no` / `red_confirmation_no` 字段；`credit_memo` 无原票回指 → 阻断建草稿 |
| CN-04 | 进项发票先入**发票池/台账**再匹配建单；非本组织、员工报销、暂无法匹配的票停在池内 | 金蝶"暂存收票单 → 三单匹配 → 应付单"；用友"进项发票台账（报账中）→ 入账" | `extraction` 即池；新增 `disposition`（pending / ap_draft / expense / excluded / unsupported）与 `buyer_org_id`；P1 只自动建 AP 草稿，其余停在池内 |
| CN-05 | **一票一用**：同一发票不得同时进 AP 与报销，也不得重复进 AP | 头部均做全局查重（代码+号码+日期+金额） | 新增 `invoice_identity` + 全平台查重（跨 `vendor_invoices` 与池）；P1 warning，P2 硬拦 |
| CN-06 | 票种差异大：数电专/普、纸质专/普、机动车、通行费、旅客运输（火车票/机票行程单，计算抵扣）、海关缴款书、财政非税票据 | 用友支持 OFD 火车票/航空客票、PDF 海关缴款书、png 财政票据；金蝶支持旅客运输计算抵扣 | P1 白名单只做增值税发票；白名单外 → `disposition=unsupported`，不建草稿；P2 扩展 |
| CN-07 | 用途确认 / 抵扣勾选（数电票在电子发票服务平台确认用途） | 金蝶五步勾选（预勾选/专票/海关/旅客运输/自动） | P1 不实现；预留 `deduction_status`，避免 P2 改表 |
| CN-08 | 多组织按**购买方税号**归属 | 用友/金蝶多组织自动分派 | 新增 `buyer_org_id` 推断（税号精确匹配组织），作为草稿 `org_id` 来源 |
| CN-09 | 税号格式：统一社会信用代码 18 位（含校验位）/ 老税号 15 位 | 各厂商做格式校验 | 新增 V-DE-10；校验失败 → warning 且不自动匹配供应商 |
| CN-10 | 电子会计档案需长期保存原件（30 年），不可篡改 | 业财税票资档一体化 | 附件不可变已满足；P2 补 WORM / 哈希链与归档状态 |
| CN-11 | 查验所需要素：发票代码（旧版）、发票号码、开票日期、价税合计（或金额）、校验码后 6 位 / 购买方税号 | 金蝶/用友均要求票面要素齐全才允许查验 | 抽取必须落 `invoice_code` / `check_code` / `invoice_date` / `gross_amount` / `buyer_tax_no`；任一缺失 → 无法查验 → 阻断建草稿（V-DE-14） |

### 1.6 国内 vs 海外业务差异（P1 只做境内票）

> P1 的 `jurisdiction` 固定 `CN`；境外票只做"识别 + 标记 + 不建草稿"，避免按中国增值税口径错映射。

| # | 维度 | 中国境内 | 海外常见 | 对本 Spec 的影响 |
|---|---|---|---|---|
| OS-01 | 电子发票形态 | 税局赋码数电票，**含签名 XML** 为原件，OFD/PDF 仅版式 | 无全球统一：EU EN16931（UBL/CII）+ Peppol BIS；Factur-X/ZUGFeRD 为 **PDF/A-3 内嵌 XML**；ZATCA UBL+QR；印度 IRN+签名 QR；拉美 CFDI/NF-e 清关式 | `document_standard` 记录标准；P2 做"PDF 内嵌 XML 提取"与各辖区解析器 |
| OS-02 | 票号与唯一性 | 全国统一票号（+旧版发票代码），可作全局查重键 | 美国无全国票号规则；EU 由供应商自编号 + 各国序列规则 | 查重键按辖区切换（D-DE-28）；禁止假设票号全局唯一 |
| OS-03 | 价税口径 | 价税合计为主，`gross = net + tax` | US/EU 行单价通常不含税，行级税码/多税率，含 reverse charge、零税率跨境 B2B、import VAT | 行金额映射需区分含税/不含税；P1 只走 CN 口径 |
| OS-04 | 税率税种 | 增值税 13/9/6/3/1% + 征收率/免税/不征税 | 美国州+地方 sales tax（无联邦 VAT）；加拿大 GST/HST/PST；EU 各国 VAT；海湾 VAT | 不能用中国税率字典校验海外票；税率只透传票面值 |
| OS-05 | 供应商标识 | 统一社会信用代码 18 位 | VAT ID / EIN / ABN / GSTIN / CNPJ，同集团可多国税号 | 需 `supplier_tax_country`；校验规则按辖区（VIES 格式、GSTIN 校验位等） |
| OS-06 | 合规校验方式 | 国家税务总局发票查验（每票每天 ≤5 次） | 无"统一发票查验"：EU VIES 校验 VAT 号、印度 IRN 必须有效（否则不得抵扣）、墨西哥 CFDI 由 PAC 验证、ZATCA 清关 | 抽象为"辖区合规校验"：CN = 查验；海外 = 辖区规则；P1 只实现 CN |
| OS-07 | 日期 / 数字格式 | `YYYY-MM-DD`，`1,234.56` | `DD/MM/YYYY`（EU）、`MM/DD/YYYY`（US）、`1.234,56` | 歧义 → `warning: ambiguous_value`，不静默取值（D-DE-27） |
| OS-08 | 币种 / 汇率 | 基本 CNY | 多币种 + 记账本位币折算 | `vendor_invoice` 已有 `exchange_rate`；P2 海外启用，P1 仅 CNY / 明确外币透传 |
| OS-09 | 归档与数据合规 | 电子会计档案 30 年 | EU 8–10 年 + GDPR；US 7 年 + SOX | 云 OCR 涉数据出境，P1 维持本地 CPU；P2 按辖区选部署 |
| OS-10 | 红冲 / 贷记 | 需《红字发票信息确认单》 | 贷记通知单可自由开具，通常只需引用原发票号 | 红字回指按辖区：CN 必须确认单/原票；海外只要求引用原票（P2） |
| OS-11 | 组织归属 | 按购买方税号 → 组织 | 按 legal entity + 国家 + 常设机构；跨境需判 reverse charge | `buyer_org_id` 推断需加辖区维度；P1 只做境内税号命中 |
| OS-12 | 收单渠道 | zip 电子会计凭证包（XML+OFD+PDF） | Peppol 网络、邮件 PDF（含/不含内嵌 XML） | P1 不做 Peppol；P2 接入网络收单与邮件收单 |

**P1 结论**：所有校验以 `jurisdiction='CN'` 为前提；`jurisdiction != 'CN'` 一律 `disposition=unsupported`（`reason=overseas_jurisdiction`），保留识别结果供 P2 复用，不建草稿（V-DE-15）。

---

## 2. 需求

### 2.1 功能需求（FR）

| ID | 需求 | 验收信号 |
|---|---|---|
| FR-DE-001 | 对任一 `attachments` 记录可发起抽取（默认 `doc_type=vendor_invoice`） | `POST /attachments/{id}/extractions` 返回 202 + `status=queued` |
| FR-DE-002 | 支持 .xml / .ofd / .pdf / 图片四类输入，按内容路由通道 | `extractions.channel` 正确反映实际通道 |
| FR-DE-003 | 抽取结果含字段值、置信度、页码、bbox | `GET /extractions/{id}/fields` 每行含 `confidence/page_no/bbox_*` |
| FR-DE-004 | 头字段至少覆盖：供应商名称/税号、发票号码、开票日期、不含税金额、税额、价税合计、币种 | 数据齐全时字段齐全 |
| FR-DE-005 | 行项目尽力识别（名称/数量/单价/税率/金额），失败不阻断头字段 | 行缺失时 `warnings` 含 `lines_partial` |
| FR-DE-006 | 抽取失败可重试，最多 3 次，失败原因落库 | `attempts` / `error_code` / `error_msg` 可查 |
| FR-DE-007 | 人工可修正字段值，保留修正痕迹 | `corrected_by` / `corrected_at` 非空，原值仍在 `raw_json` |
| FR-DE-008 | 可一键生成采购发票草稿；同一抽取结果只能生成一次 | 第二次调用返回首次的 `draft_target_id` |
| FR-DE-009 | 相同文件（sha256）重复上传不重复 OCR | 第二次返回已存在的成功结果（D-DE-06） |
| FR-DE-010 | 前端可按字段点击定位到原图区域 | 预览面板高亮 bbox |
| FR-DE-011 | 字段落 `vendor_invoice` 时做金额/日期/重复预检 | `warnings` 列出违规码 |
| FR-DE-012 | 删除附件时其抽取记录级联失效 | 附件删除后 `extractions` 不可再访问 |
| FR-DE-013 | 只读用户可查看抽取结果但无法修正/建草稿 | 403 + 权限码口径 |
| FR-DE-014 | 可取消排队中的任务 | `status=cancelled`，不再被 worker 认领 |
| FR-DE-015 | 上传发票类附件后自动入队，无需手动点按钮（可按配置关闭） | 上传后 ≤2s 内出现 `queued/running` 记录 |
| FR-DE-016 | 自动推断单据类别/类型，并展示判定依据与置信度 | 红字票 → `credit_memo` 但 P1 不建草稿（`409 red_invoice_manual_flow`）；低置信度回退 `invoice` 并标记待确认 |
| FR-DE-017 | 高置信度时可自动生成草稿（开关默认关） | 开启后合资格单自动出现 `draft_target_id`；关闭时需人工一键 |
| FR-DE-018 | 抽取结果带处置状态与组织归属（`disposition` / `buyer_org_id`） | 非本组织票不出现"生成草稿"入口 |
| FR-DE-019 | 全平台一票一用查重（跨 AP 与池） | 重复票返回 `invoice_already_used` warning 并展示占用单据 |
| FR-DE-020 | 红字票必须回指蓝票或确认单 | 缺失回指时建草稿被阻断（V-DE-11） |
| FR-DE-021 | 支持登记/批量导入查验结果（正常/作废/不一致），未查验不得建草稿 | `verify_status` 可从 `unverified` 推进到 `verified`；`unverified` 调用建草稿返回 409 `verification_required`（V-DE-14） |
| FR-DE-022 | 判定单据辖区与标准；境外票只入池不建草稿 | `jurisdiction != 'CN'` → `disposition=unsupported`，无建草稿入口（V-DE-15） |

### 2.2 非功能需求（NFR）

| ID | 需求 | 指标 |
|---|---|---|
| NFR-DE-001 | 异步 | 上传/触发接口 P95 < 200ms（不含抽取耗时） |
| NFR-DE-002 | 单张耗时 | XML/OFD < 1s；PDF 文本层 < 3s；OCR 单页 5–15s（参考 `DV` 15–30s） |
| NFR-DE-003 | 隔离 | 引擎崩溃/超时不影响 API 进程；单任务硬超时 120s |
| NFR-DE-004 | 资源 | 纯 CPU；单任务峰值内存 < 1.5GB；不依赖 GPU |
| NFR-DE-005 | 可靠 | 进程重启后 `running` 僵尸任务可回收重排 |
| NFR-DE-006 | 可测 | 全部测试经 `python d:\filework\test.py --file <path>`（铁律 L1） |
| NFR-DE-007 | 可回滚 | 迁移可逆，只新增 2 表，不改既有表 |
| NFR-DE-008 | 安全 | zip 炸弹/超大页数/畸形 PDF 一律拒绝；上传侧沿用 50MB 上限 |

### 2.3 接口需求（IF）

| ID | 依赖 | 说明 |
|---|---|---|
| IF-DE-001 | `attachments.storage_key` + `UPLOAD_FOLDER` | 读取原始字节的唯一入口 |
| IF-DE-002 | `attachments.sha256` | 幂等键组成部分，不重复计算 |
| IF-DE-003 | `vendor_invoice` 创建服务 | 草稿创建、取号、R-VI-14 去重（保存时才硬拦） |
| IF-DE-004 | `vendor_account` / `party` / `currency` / `item` | 供应商、币种、物料精确匹配 |
| IF-DE-005 | `org`（组织税号） | 购买方税号校验 |
| IF-DE-006 | `check_permission` | 权限跟随附件目标（D-AT-05 沿用） |
| IF-DE-007 | `audit_aspect` | 修正与建草稿必须留审计 |

### 2.4 技术需求（TR）

| ID | 需求 | 落点 |
|---|---|---|
| TR-DE-001 | 迁移编号 `v430`（实施时 `v429` 已被 `sales_order_approval` 占用）`C` | `meta/migrations/v430__document_extraction.py` |
| TR-DE-002 | 新增依赖：`pdfplumber`、`rapidocr`、`onnxruntime` | `requirements.txt`（锁版本，写入 `engine_version`） |
| TR-DE-003 | Schema SSOT：先 YAML 后生成 DDL | `meta/schemas/attachment_extraction.yaml`、`attachment_extraction_field.yaml` |
| TR-DE-004 | 服务落点 | `meta/services/document_extraction/`（引擎层可插拔） |
| TR-DE-005 | 引擎版本入库 | `engine_version` 记录包版本 + 模型标识，便于回放 |
| TR-DE-006 | 不新增菜单 | 入口在附件面板/详情页（§7.2）；但必须补 `ui_view_config` 三态 |
| TR-DE-007 | 测试自查 | 新增测试文件先跑 `python scripts/lint_tests.py` |

---

## 3. 抽取通道策略

### 3.1 判定流程

```
文件字节
  ├─ 魔数 = PK 且内含 .xml / OFD.xml / .pdf（电子会计凭证 zip 包）──► ⑥ 解包（XML 优先，其次 OFD/PDF）
  ├─ 魔数 = PK 且扩展 .ofd / 内含 OFD.xml ──────────► ④ OFD 直解
  ├─ 魔数 = %PDF ──► pdfplumber 取文本层
  │                     ├─ 有效字符 ≥ 50 且命中"发票/价税合计"等锚点 ──► ② PDF 文本层
  │                     └─ 否则（扫描 PDF，无文本层）─────────────────► ⑤ 逐页渲染 → OCR
  ├─ 魔数 = <?xml / 含 <EInvoice> 等根节点 ─────────► ① 数电票 XML
  └─ 图片（JPEG/PNG/WebP）──────────────────────────► ⑤ OCR
```

补充规则：
- PDF 页数 > 20 → 拒绝（`extraction_pdf_page_limit`），防止资源耗尽。
- PDF 文本层存在但缺关键锚点（如纯图片票 + 少量水印文本）→ 仍降级 OCR（D-DE-03）。
- 检测到"多张发票"特征（多组发票号码/多个价税合计）→ 只解析第一组，`warnings[] += multi_invoice_detected`（D-DE-14）。
- Factur-X / ZUGFeRD 类 PDF/A-3 内嵌 XML（§1.6 OS-01）：P2 增加"内嵌 XML 优先"通道；P1 若结果呈境外特征（非 CNY、外文抬头、无中国票号/税号），按 §1.6 结论标 `unsupported`，**不以文本层结果建草稿**。

### 3.2 各通道实现要点

| 通道 | 输入 | 输出 | 坐标来源 |
|---|---|---|---|
| ① XML | UTF-8 XML 文本 | 字段字典（键值） | 无 → `page_no=1`、`bbox` 全 NULL、`confidence=1.0` |
| ② PDF 文本层 | `pdfplumber` words + 表格 | 按"标签-值"邻近关系配对；表格行 | words 自带 `x0/top/x1/bottom` → 归一化 bbox |
| ③ OFD | zip 内 `Doc_*/Pages/Page_*/Content.xml` 的 `TextCode` 元素 | 文本块 + 坐标 | OFD `Boundary` 直接映射 bbox |
| ④/⑤ OCR | 图片（PDF 页先渲染 200dpi） | 文本行 + 检测框 | 检测框四点 → 归一化 bbox |
| ⑥ zip 包 | zip 内 `*.xml` / `OFD.xml` / `*.pdf` | 按 XML → OFD → PDF 顺序取**第一个可解析件**，再走 ①–④ | 同所选子文件；容器类型记入 `raw_json.container` |

### 3.3 失败与降级

| 场景 | 行为 |
|---|---|
| XML 缺必需节点 | `failed` + `error_code=extraction_bad_xml`（不降级，XML 是权威源） |
| PDF 加密/损坏 | `failed` + `extraction_unreadable` |
| OCR 无有效文本 | `failed` + `extraction_no_text` |
| OCR 有文本但关键字段缺失 | `succeeded` + `confidence_avg` 低 + `warnings=[fields_missing]` |
| 引擎抛异常 | `failed` + 截断的 `error_msg`（≤500 字符） |

---

## 4. 对象模型

### 4.1 表结构

> 下列 DDL 仅为**业务列草案**：唯一真源是 `meta/schemas/attachment_extraction*.yaml`，最终建表语句由 `python -m meta.tools.sync_schema --generate` 产出（`generated_schema.sql`），迁移 `v430` 逐字复制生成产物。
> 生成器会额外追加：`tenancy: tenant` → `tenant_id INTEGER NOT NULL DEFAULT 1`；`aspects: [audit_aspect]` → `created_by` / `updated_by`（`updated_at` 为 virtual，不落库）；租户表唯一索引自动补 `tenant_id` 前导列。**不得手写这些列**。

```sql
-- 一次抽取 = 一次引擎执行（可重跑，历史保留）
CREATE TABLE attachment_extractions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attachment_id INTEGER NOT NULL,
    attachment_sha256 VARCHAR(64) NOT NULL,
    doc_type VARCHAR(40) NOT NULL DEFAULT 'vendor_invoice',
    engine VARCHAR(40) NOT NULL DEFAULT 'rapidocr',
    engine_version VARCHAR(80) NOT NULL,
    channel VARCHAR(20) NOT NULL,          -- xml | pdf_text | ofd | ocr（zip 包记最终子通道，容器记 raw_json）
    doc_subtype VARCHAR(40),               -- 数电专票/数电普票/纸质专票/纸质普票/机动车/通行费
    jurisdiction VARCHAR(20) NOT NULL DEFAULT 'CN', -- 辖区：CN | 海外 ISO 国家码（P2）
    document_standard VARCHAR(40),         -- CN_DIGITAL|CN_PAPER|EN16931|FACTURX|ZATCA|CFDI|IRN（P1 只前两者）
    invoice_identity VARCHAR(80),          -- 归一化查重键：CN=代码-号码；海外=辖区+税号+号码+日期+金额（P2）
    status VARCHAR(20) NOT NULL DEFAULT 'queued',   -- queued|running|succeeded|failed|cancelled|skipped
    disposition VARCHAR(20) NOT NULL DEFAULT 'pending', -- pending|ap_draft|expense|excluded|unsupported
    disposition_reason VARCHAR(60),        -- 处置原因：overseas_jurisdiction / not_our_org / unsupported_subtype 等
    buyer_org_id INTEGER,                  -- 购买方税号推断的组织
    verify_status VARCHAR(20) NOT NULL DEFAULT 'unverified', -- unverified|verified|mismatch|voided|error
    verify_result_json TEXT,
    verified_at DATETIME,
    verify_channel VARCHAR(20),            -- manual|import|api（P1 前两者，P2 接口）
    deduction_status VARCHAR(20) NOT NULL DEFAULT 'none',    -- none|pre_selected|selected|not_deductible
    used_by_type VARCHAR(40),              -- 该票已被哪个单据占用（一票一用）
    used_by_id INTEGER,
    page_count INTEGER,
    confidence_avg REAL,
    warnings_json TEXT,
    raw_json TEXT,                          -- 引擎原始输出（规范化后）
    error_code VARCHAR(60),
    error_msg TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER,
    draft_target_type VARCHAR(40),          -- 'vendor_invoice'
    draft_target_id INTEGER,
    draft_created_at DATETIME,
    requested_by VARCHAR(200),
    created_at DATETIME,
    started_at DATETIME,
    finished_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200)
);

-- 字段级结果（一行 = 一个字段/一个行项目字段）
CREATE TABLE attachment_extraction_fields (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    extraction_id INTEGER NOT NULL,
    field_key VARCHAR(80) NOT NULL,        -- 见 §4.4
    line_no INTEGER NOT NULL DEFAULT 0,    -- 头字段为 0；行字段为 1..N（R-11：NOT NULL 以支持 YAML 索引）
    field_value TEXT,
    value_type VARCHAR(20),                -- string|number|date|code
    confidence REAL,
    is_inferred INTEGER NOT NULL DEFAULT 0,   -- 1=推断值（非票面直读），前端需标注
    is_ambiguous INTEGER NOT NULL DEFAULT 0,  -- 1=解析歧义（如 03/04/2026），人工修正后置 0
    page_no INTEGER,
    bbox_x REAL, bbox_y REAL, bbox_w REAL, bbox_h REAL,  -- 0..1 归一化
    corrected_by VARCHAR(200),
    corrected_at DATETIME,
    created_at DATETIME,
    updated_by VARCHAR(200)
);
```

### 4.2 状态机

```
queued ──claim──► running ──ok──► succeeded ──(建草稿)──► succeeded + draft_target_id
   │                 │
   │                 ├─可重试错误──► queued（attempts+1，attempts≥3 则 failed）
   │                 └─不可重试───► failed
   └─cancel──────────────────────► cancelled
```

- 只有 `queued` 可被认领；`cancelled` 为终态。
- `succeeded` 允许重复发起**新**抽取（引擎版本变化），旧记录保留（D-DE-06 幂等键含 `engine_version`）。
- 建草稿失败不改抽取状态，只返回错误（抽取结果仍有效）。

### 4.3 索引

```sql
CREATE UNIQUE INDEX uq_extraction_dedup
  ON attachment_extractions(attachment_sha256, doc_type, engine, engine_version)
  WHERE status IN ('queued','running','succeeded');

CREATE INDEX ix_extraction_attachment ON attachment_extractions(attachment_id, created_at DESC);
CREATE INDEX ix_extraction_queue ON attachment_extractions(status, created_at);
CREATE INDEX ix_extraction_identity ON attachment_extractions(invoice_identity);
CREATE INDEX ix_extraction_disposition ON attachment_extractions(disposition, created_at);
CREATE UNIQUE INDEX uq_extraction_field
  ON attachment_extraction_fields(extraction_id, field_key, line_no);   -- R-11：普通列索引，可由 YAML 生成
CREATE INDEX ix_extraction_field_key ON attachment_extraction_fields(field_key);
-- 注：租户表（tenancy: tenant）的唯一索引由生成器自动补 tenant_id 前导列，
-- 实际以 generated_schema.sql 为准（R-12）。
```

### 4.4 字段字典（`field_key`）

| 分组 | field_key | 说明 |
|---|---|---|
| 头 | `supplier_invoice_no` | 票面发票号码（与目标列同名；内部号 `invoice_no` 永不由抽取写入） |
| 头 | `invoice_code` | 发票代码（旧版票；D-DE-11） |
| 头 | `check_code` | 校验码（专票查验要素，通常取后 6 位） |
| 头 | `invoice_date` | 开票日期 |
| 头 | `invoice_type` | 票种（数电专票/普票/机动车等） |
| 头 | `supplier_name` | 销方名称 |
| 头 | `supplier_tax_no` | 销方税号 |
| 头 | `buyer_name` | 购买方名称 |
| 头 | `buyer_tax_no` | 购买方税号 |
| 头 | `currency` | 币种代码（CNY 等） |
| 头 | `net_amount` | 不含税金额 |
| 头 | `tax_amount` | 税额 |
| 头 | `gross_amount` | 价税合计 |
| 头 | `drawer` | 开票人 |
| 行 | `item_name` / `item_tax_no` / `qty` / `uom` / `unit_price` / `tax_rate` / `line_net_amount` / `line_tax_amount` / `line_gross_amount` | 行项目（`line_no` 区分） |
| 国内 | `invoice_subtype` | 票种细分（数电专/数电普/纸质专/纸质普/机动车/通行费） |
| 国内 | `original_invoice_no` | 红字票对应的原蓝字发票号码 |
| 国内 | `red_confirmation_no` | 《红字发票信息确认单》编号 |
| 国内 | `remarks` | 备注栏（建筑/运输等强制项校验用，P2） |
| 海外（P2） | `supplier_tax_country` / `document_standard` / `tax_inclusive` | 辖区与标准；税额是否含税（P1 只记录，不建草稿） |

> 尚未识别的字段不写行（不写空值行），由 `warnings=[fields_missing:...]` 表达缺口。

### 4.5 国内合规字段（P1 建列、分期填充）

| 列 | P1 | P2 | 说明 |
|---|---|---|---|
| `doc_subtype` | 填 | — | 白名单判定依据；未知 → `unsupported` |
| `invoice_identity` | 填 | — | 归一化：`code-no` / `no`；去空格、大写、去分隔符 |
| `buyer_org_id` | 填 | — | 购买方税号精确命中 `org` 才填；未命中 → `pending` 不建草稿 |
| `disposition` | 填 | — | 见下方状态 |
| `verify_status` / `verify_result_json` / `verified_at` | 建列，默认 `unverified`；**必须 `verified` 才可建草稿**，支持人工登记/批量导入 | 对接税局查验 | 每票每天 ≤5 次；`verified` 后不重复查验，需显式"重新查验" |
| `verify_channel` | 填 `manual` / `import` | `api` | 记录查验来源，便于审计追溯 |
| `jurisdiction` / `document_standard` | 填 `CN` / `CN_DIGITAL`、`CN_PAPER` | 海外标准与解析 | 非 `CN` → `unsupported`，不建草稿（V-DE-15） |
| `deduction_status` | 建列，默认 `none` | 勾选对接 | 预勾选 / 已勾选 / 不抵扣 |
| `used_by_type` / `used_by_id` | 建列，**不写**（AP 占用只认 `draft_target_id`） | 报销域回写 | 非 AP 域占用锚点，避免与 `draft_target_id` 形成双真源 |

处置状态（`disposition`）：

```
pending ──本组织+供应商唯一命中──► ap_draft ──(建草稿)──► 回写 used_by_*
   │                                  └──(用户改判)──► expense / excluded
   ├─非本组织──────────────────────► excluded
   ├─白名单外票种────────────────────► unsupported
   └─用户标记员工报销───────────────► expense
```

---

## 5. 异步任务流

### 5.1 触发

| 时机 | 行为 |
|---|---|
| 上传附件（目标为 `vendor_invoice` 或上传时标记"发票"，且 `category ∈ {invoice, invoice_image, invoice_xml, invoice_ofd}`） | **自动排队**（D-DE-16）；上传侧需把 `xml/ofd/zip` 从既有黑名单改为**分类感知白名单**（当前 `attachment_service` 禁 `xml`），并禁 DTD、限制解压大小；先做轻量预分类（XML 根节点 / 文本锚点 / 文件名）判定是否发票；非发票 → `skipped`，票种白名单外 → `skipped + disposition=unsupported`，均不跑 OCR |
| 上传到非 `vendor_invoice` 目标且未标记发票 | 不入队，仅在 UI 手动触发（避免给合同/质检报告白跑 OCR） |
| 显式触发/重试 | 写 `queued` 行；命中幂等键则返回既有记录（FR-DE-009） |
| 重新识别 | `force=true` **且 `engine`/`engine_version` 变化** → 新建行；版本未变 → 更新原行（唯一索引不冲突且不产生重复历史） |

### 5.2 Worker

- 后端进程内**单线程轮询**（默认 2s），`BEGIN IMMEDIATE` 认领最早 `queued` 行并置 `running`（D-DE-08）。
- 认领超时（`running` 超过 10 分钟无心跳）→ 回收为 `queued`（NFR-DE-005）。
- 任务执行：`multiprocessing.Process` + `join(120)`，超时 `terminate()` → `failed: extraction_timeout`（D-DE-07）。
- 写库：子进程只返回结果对象，**由主进程统一写事务**，避免跨进程 SQLite 锁。

### 5.3 重试

| 错误类 | 可重试 | 说明 |
|---|---|---|
| `extraction_timeout` | 是（≤3） | 偶发资源竞争 |
| `extraction_engine_crash` | 是（≤3） | 原生崩溃 |
| `extraction_bad_xml` / `extraction_unreadable` / `extraction_no_text` | 否 | 文件本身问题，重试无意义 |
| `extraction_page_limit` | 否 | 需人工处理 |

### 5.4 并发与数据一致性

- P1 并发度固定 1（`EXTRACTION_WORKERS=1`）；提高并发前必须评估 SQLite 写放大。
- 建草稿动作在主进程同步执行（用户点击），不在 worker 内做（D-DE-02）。

---

## 6. 映射到 `vendor_invoice` 草稿

### 6.1 头字段映射

| 抽取字段 | `vendor_invoices` 列 | 规则 |
|---|---|---|
| `supplier_name` / `supplier_tax_no` | `supplier_account_id` / `supplier_party_id` / `supplier_tax_no` | 唯一真源 `party_tax_registrations.registration_number` → `parties` → 关系 → `vendor_accounts`；唯一命中才填，0/多命中 → 留空，前端必选（D-DE-10） |
| `supplier_invoice_no` | `supplier_invoice_no` | 去空格/统一大小写；不改写；归一化复用 `normalize_supplier_invoice_no` |
| `invoice_date` | `invoice_date` | `YYYY-MM-DD` |
| `net_amount` / `tax_amount` / `gross_amount` | 同名列 | 数值化，保留 2 位小数 |
| `currency` | `currency_id` | 代码精确命中才填；未命中 → 阻断建草稿 |
| `buyer_name` / `buyer_tax_no` | `org_id`（经 `buyer_org_id`） | 税号精确命中组织 → 用其 `org_id`；未命中 → `disposition=excluded`，阻断建草稿（V-DE-12） |

固定/派生值：
- `status = draft`；`document_category` / `direction` **由 `document_type_id` 指向的类型行派生**，不在抽取表重复保存：红字/负数票 → `VENDOR_CREDIT_MEMO`（category=credit_memo、direction=-1），判据（"红字""负数""价税合计<0"及 XML 红蓝字标志）写入 `raw_json.inference`；判据冲突或置信度 < 0.8 → 回退 `VENDOR_INVOICE` 并标"待确认"。
- `document_type_id`：按推断类别映射到 `type_definitions` 的代码常量（P1：`VENDOR_INVOICE` / `VENDOR_CREDIT_MEMO`；P2 改配置表）；不复用"调整单"类型（YAML `code__notin`）。
- **红字 P1 不建草稿**：`credit_memo` 草稿无法建立 `reversal_of_invoice_id` 与行级 `invoice_line_id`，会导致红字边缺失；建草稿接口返回 `409 red_invoice_manual_flow`，引导走既有红字流程（`create_red_document`）。
- `invoice_no`（内部号）由既有编号服务取号，**不来自票面**。

### 6.2 行字段映射

| 抽取字段 | `vendor_invoice_lines` 列 | 规则 |
|---|---|---|
| `item_name` | `item_id`（可空）/ `description` | 物料精确命中才填 `item_id`，否则只写 `description` |
| `qty` / `uom` / `unit_price` | `qty` / `uom_id` / `unit_price` | UOM 按代码精确命中，否则留空 |
| `tax_rate` | `tax_rate_percent` | 百分数（13 → 13） |
| `line_net_amount` / `line_tax_amount` / `line_gross_amount` | 同名列 | 优先用票面值，不用单价×数量重算 |
| `line_no` | `line_no` | 沿用票面顺序 |

### 6.3 校验规则（生成草稿前）

| ID | 规则 | 不满足时 |
|---|---|---|
| V-DE-01 | `gross ≈ net + tax`（容差 0.02） | `warning: amount_mismatch` |
| V-DE-02 | `Σ line_gross ≈ gross`（容差 `0.01 × 行数`，上限 0.5） | `warning: lines_total_mismatch` |
| V-DE-03 | `supplier_invoice_no` 非空，长度 ∈ [8, 20] | `warning: invoice_no_suspect` |
| V-DE-04 | `invoice_date` ≤ 今天 + 1 天 | `warning: invoice_date_future` |
| V-DE-05 | `buyer_tax_no` ∈ 本组织税号集合 | `warning: buyer_mismatch`（需二次确认） |
| V-DE-06 | 供应商唯一命中 | 否则阻断，要求手选 |
| V-DE-07 | 预检重复：同 `supplier_account_id` + 归一化 `supplier_invoice_no` 已存在；范围含 `draft`（`find_duplicate` 只查 submitted/posted，须另查草稿） | 已建草稿 → 阻断 `duplicate_invoice`；仅生效单 → `warning: duplicate_invoice_suspected`（硬拦由 R-VI-14 执行） |
| V-DE-08 | 币种已命中 | 否则阻断 |
| V-DE-09 | 类型推断置信度 ≥ 0.8 且判据一致（无"红字但金额为正"等冲突） | 回退 `invoice`，`warning: type_low_confidence`，前端高亮待确认 |
| V-DE-10 | 税号格式合法（18 位统一社会信用代码校验位 / 15 位老税号） | `warning: tax_no_invalid`，且不自动匹配供应商/组织 |
| V-DE-11 | 红字（`credit_memo`/`direction=-1`）P1 一律不建草稿；`original_invoice_no` / `red_confirmation_no` 仅作识别与展示 | 阻断建草稿，`error: red_invoice_manual_flow`（D-DE-23） |
| V-DE-12 | `doc_subtype` ∈ 白名单 且 `buyer_org_id` 已解析 | 阻断建草稿，`disposition` 置 `unsupported` / `excluded` |
| V-DE-13 | 全平台一票一用：`invoice_identity` 未被其他单据占用 | `warning: invoice_already_used`（P2 转硬拦） |
| V-DE-14 | **查验门禁**：`verify_status='verified'`，且查验要素齐全（`supplier_invoice_no`、`invoice_date`、`gross_amount`、`buyer_tax_no`；专票含 `check_code`） | 阻断建草稿：`unverified` → `error: verification_required`；`mismatch`/`voided` → `error: verification_failed`；要素缺失 → `error: verification_fields_missing`（D-DE-25、CN-11） |
| V-DE-15 | **辖区门禁**：`jurisdiction='CN'` 且 `document_standard ∈ {CN_DIGITAL, CN_PAPER}` | 阻断建草稿，`disposition=unsupported`，`reason=overseas_jurisdiction`（D-DE-26） |
| V-DE-16 | 无未确认歧义字段（不存在 `is_ambiguous=1 AND corrected_at IS NULL` 的字段） | `warning: ambiguous_value`，人工确认（修正后自动清标记）前不得建草稿（D-DE-27） |

### 6.4 幂等（草稿只建一次）

- `draft_target_type/id` 已存在 → 直接返回既有草稿（200，不重复建单）。
- 建单与回写 `draft_target_id` 在同一事务内；建单失败则整体回滚，抽取结果不受影响。

### 6.5 自动建草稿（可配置，默认关）

- 开关 `AUTO_CREATE_DRAFT_THRESHOLD`（默认 `null` = 不自动建；建议值 0.95）。
- 开启后，硬校验（V-DE-01..04、06、08、09、14、15、16）全部通过且 `confidence_avg ≥ 阈值` → worker 内直接建草稿，仍是 `status=draft`（歧义值视为不通过）。
- 未达标 → 停在 `succeeded`，走人工一键生成（P1 默认路径）。
- 自动建失败（取号冲突、供应商失效）→ 回退人工路径，不重试、不重复取号。
- **P1 状态**：未实现；P1 默认路径为人工一键生成。该开关随「号段作废」能力在 P2 落地。
- 关闭原因见 D-DE-18：内部发票号取号后不可变，需先确认号段可作废/可跳号。

---

## 7. 置信度与人工确认

### 7.1 置信度口径

| 来源 | 单字段置信度 | 说明 |
|---|---|---|
| XML | 1.0 | 结构化直取 |
| OFD | 0.95 | 文本块直取，坐标精确 |
| PDF 文本层 | 0.9–0.98 | 按"标签-值"邻近距离衰减 |
| OCR | 0.6–0.95 | 取检测框内识别得分；跨行拼接再乘 0.95 |
| 正则/规则推断（如金额反算） | 0.5 × 来源分 | 必须标记 `inferred=true`（写入 `raw_json.fields[key].inferred`） |

`confidence_avg` = 头字段加权均值：`supplier_invoice_no 0.25 / supplier_tax_no 0.25 / gross_amount 0.25 / invoice_date 0.15 / currency 0.10`；缺失字段按 0 计；只在 finalize 计算一次落库，前端不重算。

阈值（仅影响 UI 提示，不阻断）：
- ≥ 0.90 绿色；0.70–0.89 黄色（需复核）；< 0.70 红色（建议重拍/换源）。

### 7.2 前端（P1）

| 位置 | 内容 |
|---|---|
| 附件详情（`attachments`） | 新增"发票识别"按钮 + 抽取状态徽标（排队/识别中/已识别/失败） |
| 抽取结果抽屉 | 左：字段列表（值 + 置信度色条 + 页码）；右：原图/PDF 预览 |
| 交互 | 点击字段 → 预览滚动到对应页并高亮 bbox；修正后字段标"已修正" |
| 建草稿 | 底部"生成采购发票草稿"；单据类别/类型自动带出（标"自动判定"，可改）；缺供应商/币种/**组织归属**、**未查验/查验不符**、辖区非 CN 时按钮禁用并提示原因（V-DE-14/15） |
| 查验 | "登记查验结果"入口（正常/作废/不一致）+ 批量导入（Excel/CSV）；显示 `verified_at` 与来源；`verified` 后锁定，需显式"重新查验"；未查验单默认筛选可见 |
| 失败态 | 展示 `error_code` 的人话文案 + "重试"按钮 |

> 对象无独立菜单，但 `ui_view_config` 的 list/detail 三态仍需补齐（项目规则 meta-menu-retirement §1.3）。

### 7.3 修正留痕

- 修正：`PATCH /extractions/{id}/fields/{field_id}` → 写 `field_value` + `corrected_by/at`，原值保留在 `raw_json`（不覆盖）。
- 修正触发 `audit_aspect` 记录（`object_type=attachment_extraction`）。
- 生成草稿后不允许再修正字段（避免"草稿与来源不一致"）；需修正走 `vendor_invoices` 编辑。

---

## 8. 幂等与去重

| 场景 | 依据 | 结果 |
|---|---|---|
| 同一文件重复上传（新 `attachments` 行） | `attachments.sha256` 相同 | 返回既有 `succeeded` 抽取结果，不重复执行 |
| 同一附件重复点"识别" | 唯一索引 `uq_extraction_dedup` | 命中后**更新原行**（清错误、重置时间戳），不新插 |
| 引擎升级后重跑 | `force=true` + 新 `engine_version` | 新行；旧行保留 |
| 同一抽取重复生成草稿 | `draft_target_id` 非空 | 返回既有草稿 |
| 重复发票（同供应商） | R-VI-14（既有） | 保存时硬拦 |
| 一票多用（跨 AP / 报销） | `invoice_identity` + AP 占用 `draft_target_id` / 非 AP 占用 `used_by_*` | P1 warning，P2 硬拦 |
| 重复查验 | `invoice_identity` + `verify_status='verified'` | 按 `invoice_identity` **单事务 fan-out** 到同票全部抽取行，复用既有结果（含 `verify_channel`）；仅人工"重新查验"才刷新（税局结果可能变化） |

---

## 9. 指标与验收

### 9.1 指标定义（可自测）

| 指标 | 定义 |
|---|---|
| 字段级准确率 | 与人工确认后的最终值逐字段比对（头字段 5 个 + 行字段 4 个），完全一致才算对 |
| 单据级直通率（STP） | 已生成草稿且**未修正任何头字段**（`line_no=0` 无 `corrected_at`）的抽取单 / 全部抽取单（`GET /api/v1/extractions/metrics` 的 `stp.rate`） |
| 通道分布 | `channel` 占比，用于判断电子票覆盖率 |
| 平均耗时 | `duration_ms` 按通道分组的 P50/P95 |
| 失败率 | `failed / 总数`，按 `error_code` 分组 |

### 9.2 P1 验收目标（首批真实样本 ≥ 200 张）

| 项 | 目标 | 备注 |
|---|---|---|
| 数电票 XML/OFD 头字段准确率 | ≥ 99% | 结构化直取，仅校验口径差异 |
| 电子票 PDF 文本层头字段准确率 | ≥ 95% | 版面差异导致的标签错配是主要误差 |
| 扫描件/照片头字段准确率 | ≥ 85% | `gross_amount` / `supplier_tax_no` 优先保障 |
| 行项目准确率（扫描件） | ≥ 70% | 不纳入硬验收 |
| STP | ≥ 50% | 参照 Best-in-Class 55.2%，首版不承诺更高 |
| 查验覆盖率 | 建草稿单 100% 有 `verified` 结果 | 未查验/不符不得建草稿（V-DE-14）；登记来源可为人工/导入 |
| 失败率 | ≤ 3%（清晰样本集） | 超限需定位通道或预处理问题 |

### 9.3 DoD

1. 5 类输入（XML/OFD/文本 PDF/扫描 PDF/照片）端到端跑通，上传后自动入队，结果可查。
2. 字段级 `confidence` + `bbox` 在前端可高亮（PDF 与图片均可）。
3. 类型自动推断可用：红字票识别为 `credit_memo` + `direction=-1` 但**不建草稿**（引导既有红字流程），低置信度回退 `invoice` 且 UI 可改。
4. 生成草稿后：`invoice_no` 取号正确、R-VI-14 生效、`supplier_party_id` 与 `org_id` 正确。
5. 发票池可用：非本组织票/白名单外票种不出现建草稿入口；重复票命中"一票一用"提示。
6. 幂等 4 条路径（§8）全部有测试。
7. 迁移 `upgrade/downgrade` 双向可执行且幂等（连跑两次终态一致）。
8. `test.py` 全绿；`lint_tests.py` 无新增告警。
9. 查验门禁生效：`unverified` / `mismatch` / `voided` 均无建草稿入口；人工登记/批量导入可推进到 `verified`。
10. 辖区门禁生效：`jurisdiction != 'CN'` 的票落 `unsupported(overseas_jurisdiction)`，无建草稿入口。

---

## 10. 迁移与回滚

| 项 | 内容 |
|---|---|
| 迁移文件 | `meta/migrations/v430__document_extraction.py`（`v429` 已被 `sales_order_approval` 占用）`C` |
| 内容 | 2 表 + 5 索引（含 `jurisdiction` / `document_standard` / `verify_channel` 列）；**不新增码表**、**不改既有表**、**不新增菜单** |
| Schema | 新增 `meta/schemas/attachment_extraction.yaml`、`attachment_extraction_field.yaml`；重生成 `generated_schema.sql` |
| 回滚 | 删索引 + 2 表；已生成的 `vendor_invoices` 草稿**不删除**（业务数据，需人工处理），在 downgrade 输出中列出 `draft_target_id` |
| 幂等 | DDL 用 `IF NOT EXISTS` / `IF EXISTS`；重复执行不报错 |

---

## 11. 测试清单

> 唯一入口：`python d:\filework\test.py --file meta/tests/<...>`（铁律 L1，禁 pytest）。

| 测试文件（已实现） | 覆盖 |
|---|---|
| `meta/tests/service/test_extraction_router.py` | 通道判定：魔数、文本层探测、伪造扩展名、zip 包优先级、页数上限 |
| `meta/tests/service/test_extraction_gate.py` | 辖区/票种门禁与 `unsupported` 路由 |
| `meta/tests/service/test_extraction_classifier.py` | 票种分类与类型推断 |
| `meta/tests/service/test_extraction_pool.py` | `disposition` 流转、`buyer_org_id` 推断、白名单外票种、`invoice_identity` 归一与一票多用 warning |
| `meta/tests/service/test_extraction_parsers_xml_ofd.py` | XML/OFD 解析、bBox NULL、confidence=1.0/0.95 |
| `meta/tests/service/test_extraction_parsers_pdf.py` | 文本层配对、金额/日期归一化、表格行 |
| `meta/tests/service/test_extraction_parsers_ocr.py` | OCR 字段抽取（用合成图片，逐步校验；无真实票据 PII） |
| `meta/tests/service/test_extraction_archive.py` | zip 电子凭证包解包优先级 |
| `meta/tests/service/test_extraction_queue.py` | 排队/认领/超时回收/重试/取消；唯一索引幂等 |
| `meta/tests/service/test_extraction_draft.py` | 头/行映射、V-DE-01..16（含红字回指、组织缺失阻断、查验门禁、辖区门禁、歧义值）、草稿幂等 |
| `meta/tests/service/test_extraction_compliance.py` | 查验登记/导入/重新查验、查验要素缺失、`mismatch`/`voided` 阻断、查验结果复用 |
| `meta/tests/service/test_extraction_api.py` | 202/400/403/404、修正留痕、建草稿 200/409 |
| `meta/tests/service/test_extraction_metrics.py` | 指标口径：计数/通道/失败 Top/STP/日期区间 |
| `meta/tests/migrations/test_document_extraction_migration.py` | upgrade/downgrade/幂等/索引存在性 |

测试夹具：`meta/tests/fixtures/extraction/`（自制 XML/OFD/PDF/PNG，不含真实发票信息）；OCR 用例断言"关键字段存在 + 置信度区间"，不断言逐字一致（不同版本模型有字面差异）。

---

## 12. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| OCR 对照片倾斜/反光识别差 | 字段缺失、准确率不达标 | P1 只承诺清晰正中拍摄；预处理仅做灰度/二值；不达标提示"重拍" |
| 依赖体积大（onnxruntime + opencv + 模型 ~100MB+） | 部署包变大、离线环境需预置模型 | 依赖锁定在 `requirements.txt`；模型随包分发并校验 sha256；提供"仅电子票模式"（不装 OCR）开关 |
| onnxruntime 原生崩溃 | 拖垮服务 | 子进程隔离 + 硬超时（D-DE-07） |
| 版面变体多（各省数电票模板差异） | PDF 文本层配对错位 | 锚点正则 + 容差；不达标降级 OCR；样本集持续回归 |
| 恶意文件（zip 炸弹 / 畸形 PDF） | 资源耗尽 | 页数上限、解压后总大小上限、解析异常统一转 `extraction_unreadable` |
| SQLite 写竞争 | 抽取拖慢业务请求 | 单 worker、批量提交、写事务短小；必要时 P2 独立 worker 进程 |
| 误建草稿导致重复应付 | 财务数据污染 | 幂等 `draft_target_id`、R-VI-14 硬拦、预检 warning、人工确认闸口 |
| 引擎版本升级导致准确率回退 | 结果不可比 | `engine_version` 落库，按版本分组统计指标 |
| 类型误判（普票判成红字/贷项） | 方向与金额符号相反，草稿错误 | 判据落 `raw_json.inference`；低置信度或判据冲突回退 `invoice` 并高亮；保存侧金额/方向校验兜底 |
| 一票多报/重复入账（AP 与报销各一次） | 重复付款、审计风险 | `invoice_identity` 全平台查重 + `used_by_*` 回写；P1 warning、P2 硬拦 |
| 税号 OCR 错一位 | 供应商/组织错配 | 统一社会信用代码校验位校验（V-DE-10）；不通过不自动匹配，转人工 |
| 税局查验频控（每票每天 5 次） | 查验失败、无法入账 | 查验结果落库缓存，`verified` 后不再调用；P2 对接时做配额与退避 |
| 查验依赖人工登记，收票高峰积压 | 单据停在池内无法建草稿 | "待查验"筛选 + 批量导入；明确查验 SLA；P2 接口优先替换人工环节 |
| 境外票被误判为境内票 | 按中国税率/票号规则错建草稿 | `jurisdiction` 探测（币种/税号格式/版式/语言）+ 非 CN 一律 `unsupported`；默认 CN 需税号与版式证据一致 |
| 查验后发票被作废，状态不同步 | 已建草稿仍在使用失效票 | `verified_at` 留痕 + P2 接口定期复核/作废告警；P1 支持人工"重新查验"并回退 `draft` |

---

## 13. 分期

| 期 | 范围 |
|---|---|
| **P1**（本 Spec） | 四通道 + zip 电子凭证包 + 上传自动排队 + 类型自动推断 + 票种白名单 + 发票池处置（`disposition`/`buyer_org_id`/一票一用 warning）+ 红字回指 + **查验门禁（人工登记/批量导入，未查验不建草稿）** + **辖区门禁（仅 CN，境外票 `unsupported`）** + `vendor_invoice` 单票抽取 + 字段级置信度/bbox + 草稿生成（人工一键；自动建草稿开关默认关）+ 幂等 + 指标埋点 |
| P2 | 税局查验接口对接、抵扣勾选、旅客运输/海关缴款书/财政票据、多票拆分、邮件/批量收单、版面模板、云 OCR/T-LLM 兜底、WORM 归档、一票一用硬拦；**海外辖区**（EN16931/Peppol、Factur-X/ZUGFeRD 内嵌 XML、ZATCA、CFDI、IRN）、多币种/汇率、辖区合规校验 |
| P3 | 印章/签名校验、与三单匹配自动预填、查验后的持续复核/作废告警 |

---

## 附：与既有 Spec 的引用关系

- 附件对象（前置）：[spec-platform-attachment-2026-11-13.md](./spec-platform-attachment-2026-11-13.md)（`attachments` 不可变、多态链接、权限跟随目标）
- 采购发票（下游）：[spec-vendor-invoice-object-model-2026-11-11.md](./spec-vendor-invoice-object-model-2026-11-11.md)（R-VI-14 去重、取号不可变、状态机）
- 异步任务（未实现，仅参考）：[spec-unified-async-job-2026-11-14.md](./spec-unified-async-job-2026-11-14.md)
- 实现方案与任务：[plan-document-extraction-impl-2026-12-02.md](./plan-document-extraction-impl-2026-12-02.md)

---

## 附：修订记录（2026-12-02）

### v1.1 修订（SSOT 审视）

| # | 修订 | 原因 |
|---|---|---|
| R-01 | `status` 枚举补 `skipped` | §5.1 已使用该状态，原 DDL 无 |
| R-02 | 新增 `disposition_reason` | 处置原因无可落列 |
| R-03 | 字段表新增 `is_ambiguous`，V-DE-16 改为按该列判门禁 | 存 `raw_json` 无法在人工修正后清除，导致永久阻断 |
| R-04 | 字段表新增 `is_inferred` | 区分票面值与推断值，避免污染 `field_value` |
| R-05 | 税号解析改走 `party_tax_registrations.registration_number` | `vendor_account` / `party` 均无 `tax_no` 列 |
| R-06 | 抽取字段键 `invoice_no` → `supplier_invoice_no` | 与内部发票号同名易误写 |
| R-07 | 红字 P1 不建草稿（409） | `create_red_document` 依赖行级 `invoice_line_id`，草稿无法建立红字边 |
| R-08 | 上传侧 `xml/ofd/zip` 改分类感知白名单 | 现有 `BLOCKED_EXTENSIONS` 拦 `xml`，通道①不可用 |
| R-09 | 预检查重覆盖草稿 | `find_duplicate` 只查 submitted/posted |
| R-10 | 重复识别更新原行；`force` 必须换版本；查验按 `invoice_identity` fan-out | 防重复历史与同票多结论 |

### v1.2 修订（元数据模型驱动审视）

| # | 修订 | 原因 |
|---|---|---|
| R-11 | `line_no` 改 `INTEGER NOT NULL DEFAULT 0`；`uq_extraction_field` 去掉 `IFNULL(...)` 表达式 | YAML `indexes` 只支持列名，表达式索引无法由生成器产出 |
| R-12 | §4.1 DDL 降级为业务列草案；`tenant_id`/`created_by`/`updated_by` 由 `tenancy: tenant` + `aspects: [audit_aspect]` 生成 | 手写 DDL 与 `generated_schema.sql` 会漂移 |
| R-13 | 部分唯一索引用 YAML `type: partial` + `condition` 声明，迁移逐字复制生成产物 | 迁移与 YAML 必须同源 |