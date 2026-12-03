# 电子签署头部产品横向研究（2026-12-03）

> 状态：研究完成（供 [平台级电子签署 Spec](./spec-platform-e-signature-2026-12-03.md) 选型参考）
> 方法：公开资料检索（厂商官网 / 官方文档 / 第三方评测），**未做付费测评与商务询价**
> 证据等级：`F` = Oracle/SAP 官方文档；`V` = 厂商官网自述（未第三方核实）；`W` = 第三方媒体/评测；`D` = 本研究结论
> 声明：所有价格均为公开页面信息，实际以商务报价为准；厂商自述的市占率、判例数未经独立审计

---

## 0. 结论先行

### 0.1 五条核心结论

1. **功能高度同质化，差异在资质与交付形态**——发起、顺序签署、催办、模板、API、Webhook 已是标配；真正的分水岭是**是否持牌 CA、是否支持国密、能否私有化、能否出证**。
2. **中国境内对外合同，绕不开四家**：e签宝、法大大、契约锁、上上签。前两家偏 SaaS + 生态，契约锁偏私有化 + 涉密，上上签偏 API 嵌入。
3. **Oracle Fusion Enterprise Contracts 只有两个官方选项**：DocuSign 或 OneSpan（`F`，Contract Type 的 Solution Provider 字段仅此二值），没有第三家，也没有自建通道。
4. **国际产品进不了中国合规闭环**——DocuSign / Adobe / OneSpan 能签，但无法提供中国持牌 CA 证书、国密算法、境内司法存证；跨境场景可用，境内正式合同不可单独使用。
5. **平台侧不应锁定单一厂商**——本平台 Spec 的 provider 适配器抽象是正确形态；选型应按"场景 → 合规要求 → 部署形态"三条轴分别落厂商，而不是选一个"最好的"。

### 0.2 一句话选型

| 场景 | 首选 | 备选 | 理由 |
|---|---|---|---|
| 境内对外正式合同（SaaS） | **e签宝** | 法大大 | 市场份额与生态最广（`V`），API 分层清晰 |
| 境内私有化 / 涉密 / 国密 | **契约锁** | e签宝私有化 | 商用密码产品认证 + 等保三级 + 涉密认证（`V`） |
| 纯 API 嵌入自有系统 | **上上签（工具版）** | e签宝专业版 API | 产品定位即"嵌入签署能力、自定义签署逻辑"（`V`） |
| Oracle Fusion Contracts 已上线 | **DocuSign** | OneSpan | Oracle 官方仅支持这两家（`F`） |
| 跨境 / 海外主体 | **DocuSign** | Adobe Acrobat Sign | 全球认可度与 IDV 能力最强 |
| 内部低风险 / 预算为零 | 开源自托管（DocuSeal） | — | 见 §7.3，仅解决流程不解决举证 |

---

## 1. 市场分层

| 层 | 代表 | 本质 | 采购决策点 |
|---|---|---|---|
| **合规签署平台（境内）** | e签宝、法大大、契约锁、上上签 | 持牌 CA + 实名 + 签署 + 存证 + 出证 | 资质、部署形态、司法认可 |
| **全球签署平台** | DocuSign、Adobe Acrobat Sign、OneSpan | 全球信封流转 + 身份验证 + 生态集成 | 跨国可用性、IDV、ERP 原生集成 |
| **轻量 SaaS** | SignWell、Dropbox Sign、Sign.Plus | 低频签署 | 价格、免费额度 |
| **开源自托管** | DocuSeal、Documenso、OpenSign、开放签 | 流程电子化 | 无法律举证能力，需自接 CA |

**结构性判断**（`D`）：前两层是"卖资质 + 卖合规"，第三层是"卖工具"，第四层是"卖代码"。价格差异 10–100 倍，根源不在功能，而在**谁承担法律责任**。

---

## 2. 国际产品画像

### 2.1 DocuSign

| 维度 | 事实 | 等级 |
|---|---|---|
| 定位 | 全球 eSignature 事实标准，扩展至 CLM（合同全生命周期） | `V` |
| 核心模型 | Envelope（信封）→ Recipients（角色）→ Tabs（字段）→ 顺序路由 | `V` |
| 身份验证 | ID Verification：政府证件 + 生物识别活体 + 电子身份证 / 银行 ID；另有访问码、短信、电话、KBA | `V` |
| API | eSignature REST API；默认 **3000 请求/小时/账号**，**burst 500 请求/30 秒**；超额返回 429，响应头带 `X-RateLimit-*` | `F`（developers.docusign.com） |
| 回调 | Connect（webhook），支持事件订阅与重试 | `V` |
| 定价 | 个人版低至约 $11/月；**API 套餐另计**，公开渠道约 $50/月起（40 信封/月）；身份验证为附加包 | `W` |
| 中国合规 | 无中国持牌 CA、无国密、境内无司法存证体系 | `D` |

### 2.2 Adobe Acrobat Sign

| 维度 | 事实 | 等级 |
|---|---|---|
| 定位 | 与 Adobe PDF 生态深度绑定，文档处理 + 签署一体 | `V` |
| 身份验证 | 邮箱、密码、电话、KBA、政府 ID；认证方式按签署人配置 | `V` |
| API | Pro 及以上含 API；批量发送在低档位有每月上限（第三方口径 50/月，需核实） | `W` |
| 优势 | 已有 Acrobat 授权的企业边际成本低；表单/PDF 处理强 | `D` |
| 劣势 | Web 端体验与工作流编排弱于 DocuSign（厂商对比口径，需反向验证） | `W` |
| 定价 | Acrobat Standard 约 $14.99/月起（个人，年付月扣）；企业 Sign 方案需询价 | `W` |

### 2.3 OneSpan（原 Silanis / eSignLive）

| 维度 | 事实 | 等级 |
|---|---|---|
| 定位 | 金融级签署，强身份验证与合规审计见长 | `V` |
| 身份验证 | 政府证件 + 人脸比对 + 活体检测；passkey、SMS OTP、KBA、Q&A | `V` |
| 定价 | 身份验证 **$2.50/次起**，按量阶梯，有最低承诺 | `V` |
| Oracle 关系 | Oracle Fusion Enterprise Contracts 官方支持的第二个 Solution Provider | `F` |
| 中国市场 | 无境内 CA / 国密能力 | `D` |

---

## 3. 国内产品画像

### 3.1 e签宝

| 维度 | 事实 | 等级 |
|---|---|---|
| 规模 | 自述 502 万+ 企业、2.7 亿+ 个人用户；2021–2025 连续 5 年份额第一，2025 市占 35% | `V`（未独立审计） |
| 产品分层 | 基础版（小微企业最小闭环）→ 专业版（含基础 API）→ 旗舰版（集团统一管理 + 高级 API） | `V` |
| 能力 | 签管一体化、AI 合同 Agent、AI 法律服务；模板、批量、印章管控 | `V` |
| 生态 | 与钉钉/企微/飞书及主流 ERP 的集成最广（行业共识，未逐项核实） | `D` |
| 部署 | SaaS 为主，支持私有化（大型客户） | `V` |
| 强项 | 生态与开箱即用；中小企业到集团的全档位覆盖 | `D` |
| 弱项 | 私有化与涉密场景不是主战场；深度定制依赖商务 | `D` |

### 3.2 法大大

| 维度 | 事实 | 等级 |
|---|---|---|
| 司法认可 | 自述全国 574 家法院、5400+ 判例认可其电子合同效力 | `V`（厂商口径） |
| 链路 | 签前（模板库 + iTerms 法务 AI 审查）→ 签中（人脸/短信/密码、批量发起）→ 签后（归档 + 履约提醒） | `V` |
| 部署 | SaaS、OpenAPI、本地化部署 | `V` |
| 强项 | 法务侧能力（合同审查、判例背书叙事）最完整 | `D` |
| 弱项 | 集团级统一管理与生态集成略逊 e签宝 | `D` |

### 3.3 契约锁

| 维度 | 事实 | 等级 |
|---|---|---|
| 定位 | 中大型组织**私有化电子签章**，以 OA/ERP/HRM/CRM/SCM 集成为入口 | `V` |
| 合规资质 | 商用密码产品认证、等保三级、涉密信息系统产品检测证书；SM2/SM3/SM4 国密；持牌 CA 直验直签 | `V` |
| 部署 | 公有云 / 私有云 / 混合云，私有化为核心卖点 | `V` |
| 强项 | 印章分级分权、全程留痕、本地化部署、涉密场景 | `V` |
| 弱项 | SaaS 开箱体验与中小企业生态不如 e签宝；项目制交付周期长 | `D` |

### 3.4 上上签

| 维度 | 事实 | 等级 |
|---|---|---|
| 产品分层 | 旗舰版（集团多业务协同）→ 工具版（嵌入签署能力，企业自定义签署逻辑） | `V` |
| 定位 | 电子签约云平台，强调 API/嵌入与业务系统深度对接 | `V` |
| 强项 | 纯 API 嵌入、按业务定制签署流程 | `D` |
| 弱项 | 品牌与生态规模小于 e签宝/法大大 | `D` |

---

## 4. 横向对比矩阵

### 4.1 能力与合规

| 维度 | e签宝 | 法大大 | 契约锁 | 上上签 | DocuSign | Adobe Sign | OneSpan |
|---|---|---|---|---|---|---|---|
| 中国持牌 CA | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ |
| 国密 SM2/SM3/SM4 | ✅ | ✅ | ✅（重点） | ✅ | ❌ | ❌ | ❌ |
| 等保三级 | ✅ | ✅ | ✅ | ✅ | — | — | — |
| 涉密信息系统认证 | 少 | 少 | ✅ | — | ❌ | ❌ | ❌ |
| 境内司法存证/出证 | ✅ | ✅（判例背书） | ✅（区块链存证） | ✅ | ❌ | ❌ | ❌ |
| 人脸/活体 | ✅ | ✅ | ✅ | ✅ | ✅（IDV） | ✅ | ✅（强） |
| 视频双录 | ✅ | ✅ | ✅ | 部分 | ❌ | ❌ | 部分 |
| 私有化部署 | 支持 | 支持 | **核心** | 支持 | ❌ | ❌ | 支持 |
| 全球跨境签署 | 有限 | 有限 | 有限 | 有限 | ✅ | ✅ | ✅ |
| 强 IDV（证件 + 活体） | ✅ | ✅ | ✅ | 部分 | ✅ | ✅（政府 ID） | ✅（$2.5/次起） |

> 图例：✅ 支持；❌ 不支持；— 不适用。国内厂商能力来自官网自述（`V`），国际厂商来自官方产品页（`V`/`F`）。

### 4.2 集成与 API

| 维度 | e签宝 | 法大大 | 契约锁 | 上上签 | DocuSign | Adobe Sign |
|---|---|---|---|---|---|---|
| REST API | ✅ 分层（基础/高级） | ✅ OpenAPI | ✅ 标准接口 | ✅ 工具版核心 | ✅ | ✅（Pro 起） |
| Webhook / 回调 | ✅ | ✅ | ✅ | ✅ | ✅ Connect | ✅ |
| 嵌入式签署 | ✅ | ✅ | ✅ | ✅ | ✅ Embedded | ✅ |
| 限频公开 | 未公开 | 未公开 | 未公开 | 未公开 | **3000/h，burst 500/30s**（`F`） | 未公开 |
| Oracle Fusion 原生 | ❌ | ❌ | ❌ | ❌ | ✅（Contracts/Procurement） | 部分模块 |
| SAP Ariba 原生 | ❌ | ❌ | ❌ | ❌ | ✅ | ✅ |

**关键事实**（`F`）：Oracle Fusion Enterprise Contracts 的 Contract Type 设置中，`Solution Provider` 只接受 **DocuSign 或 OneSpan**；且需勾选 `Requires signature` + `Electronic signature`，并配置邮件主题与正文。这意味着**在 Oracle 体系内，"换厂商"不是配置项，而是不可选项**。

### 4.3 商务模式

| 产品 | 计价方式 | 说明 |
|---|---|---|
| e签宝 / 法大大 / 上上签 | 套餐 + 签署份数 + 增值服务 | 基础版按年，超出按份；出证、存证、API 高级能力另计（`V`） |
| 契约锁 | 私有化 license + 实施 + 维保 | 项目制，首年含实施；适合中大型（`V`） |
| DocuSign | 席位 + 信封量 + API 包 + IDV 附加 | API 与 IDV 分开计价（`W`） |
| Adobe Sign | 席位（与 Acrobat 捆绑）+ 企业协议 | 已有 Acrobat 的企业边际成本低（`W`） |
| OneSpan | 席位 + 按次身份验证（$2.50/次起） | 金融场景常见（`V`） |
| 开源自托管 | 0 软件费 + 服务器 + 自接 CA 费用 | CA/时间戳/存证仍需外购（`D`） |

---

## 5. 与 Oracle / SAP 的集成对照

| 平台 | 原生支持的签署厂商 | 集成方式 | 可替换性 |
|---|---|---|---|
| Oracle Fusion **Enterprise Contracts** | DocuSign、OneSpan（仅此二家） | Contract Type 配 Solution Provider；OAuth 连接；合同接受/激活时触发 | 不可换成第三方 |
| Oracle Fusion **Procurement** | DocuSign | 采购单据内建签署动作 | 不可换 |
| SAP **Ariba Contracts** | DocuSign、Adobe Sign | REST + OAuth；合同工作流节点 | 可在二者间切换 |
| SAP **S/4HANA** | 无统一 SaaS 签署流程 | 需自建旁路（BAdI / 自定义 Fiori 动作） | 完全自建 |

**对本平台的含义**（`D`）：如果客户的合同在 Oracle Fusion Enterprise Contracts 里，平台侧再做一层签署编排是**重复建设**——应直接消费 Oracle 的签署结果（状态 + 签署件），而不是自己发起。平台自建签署能力的价值场景是：**BO 不在 Oracle/SAP 内**（如自研采购合同、供应商门户、对账单）。

---

## 6. 五条关键差异（非功能层面）

1. **责任主体不同**：境内四家是"签署服务提供方 + 存证方"，出问题时能出具证明；DocuSign/Adobe 在中国境内不具备该角色。
2. **合规资质不可追赶**：商用密码产品认证、涉密认证是准入制，不是功能迭代能补齐的。
3. **私有化是分水岭**：契约锁与其余三家的差异不在功能，而在"能否部署进客户机房"。
4. **API 成熟度被高估**：除 DocuSign 公开限频与错误码规范外，国内厂商的 API 文档深度、限频透明度、沙箱完整度普遍不公开，**集成成本要在 POC 阶段实测**。
5. **生态锁定真实存在**：Oracle 只认两家、Ariba 只认两家，说明"签署厂商"在 ERP 语境里是**配置项而非可插拔组件**；平台自建的适配器抽象只在自有 BO 场景成立。

---

## 7. 对本平台选型的建议

### 7.1 按场景分配，而非选唯一厂商

| 平台场景 | 建议厂商 | 接入方式 |
|---|---|---|
| 自研 BO 的对外正式合同（境内） | e签宝 或 法大大 | `signature/providers/esign_cn.py`（REST + 回调） |
| 客户要求私有化 / 涉密 / 国密 | 契约锁 | 私有化部署 + 内网 API，适配器同构 |
| 纯嵌入、深度定制签署流程 | 上上签工具版 | REST + 嵌入式签署页 |
| 跨境主体 | DocuSign | REST + Connect webhook |
| 已用 Oracle Fusion Contracts | **不重复建设**，消费其结果 | 只读同步，不发起 |
| 内部低风险 / POC 验证模型 | DocuSeal 自托管 | 先验证 Spec 的领域模型与事件流 |

### 7.2 对 Spec 的修订建议

1. **`signature_providers.capabilities_json` 增加合规维度**：`cn_ca` / `gm_algorithm` / `onsite_evidence` / `private_deploy`，用于场景匹配时 fail-fast。
2. **场景 profile 增加 `jurisdiction` 与 `deployment` 约束**：境内正式合同不得路由到无中国 CA 的 provider。
3. **新增"外部系统托管签署"模式**：BO 在 Oracle/SAP 内时，平台只做**结果同步**（`source=external` 事件），不发起签署——避免与 ERP 双写。
4. **限频与重试**：参考 DocuSign 的 3000/h + 500/30s 与 429 语义，适配器契约增加 `rate_limit()` 声明与退避策略。

### 7.3 免费方案的位置

免费/开源自托管（DocuSeal / Documenso / OpenSign / 开放签）只适用于：
- 内部单据与意向确认；
- 平台能力的 POC 验证（跑通事件流、证据包、状态重建）。

**不能**用于对外正式合同——缺持牌 CA、实名、时间戳、司法存证，不满足《电子签名法》第 13 条"可靠电子签名"要件。详见前一版调研结论。

---

## 8. 信息缺口与风险

| # | 缺口 | 影响 | 建议 |
|---|---|---|---|
| G-01 | 国内四家的 API 限频、沙箱、SLA 未公开 | 集成工期与稳定性无法预估 | POC 阶段实测，写入选型评分表 |
| G-02 | 厂商自述市占率/判例数无独立审计 | 品牌判断可能失真 | 以 IDC/艾瑞报告交叉验证 |
| G-03 | 定价均为公开页面片段，口径不一（个人版 vs API 版） | 成本模型偏差 | 商务询价后再定预算 |
| G-04 | 契约锁私有化的硬件与实施成本不透明 | 总拥有成本不明 | 索取 TCO 清单 |
| G-05 | OneSpan 在中国境内的可用性未验证 | 不能作为境内备选 | 仅限跨境/Oracle 场景 |

---

## Sources

- [Oracle Fusion Cloud Sales — Set Up Electronic Signature（Solution Provider 仅 DocuSign / OneSpan）](https://docs.oracle.com/en/cloud/saas/sales/oacts/set-up-electronic-signature.html)
- [Docusign API Usage Guidelines（3000/h，burst 500/30s）](https://developers.docusign.com/platform/api-guidelines/)
- [Docusign API Resource Limits](https://developers.docusign.com/platform/resource-limits/)
- [Docusign ID Verification](https://www.docusign.com/en-gb/products/identify)
- [Docusign vs. Adobe Sign（厂商对比页）](https://www.docusign.com/vs/docusign-vs-adobe-sign)
- [Adobe Sign vs DocuSign (2026): Pricing & Features](https://www.sign.plus/resources/compare/review/adobe-sign-vs-docusign)
- [DocuSign vs Adobe Sign 2026: Pricing, Limits](https://versustool.com/docusign-vs-adobe-sign)
- [OneSpan eSignature Pricing（身份验证 $2.50/次起）](https://www.onespan.com/digital-agreements/esignature/plans-pricing)
- [OneSpan Sign 产品能力](https://www.onespan.com/digital-agreements/products/electronic-signature)
- [e签宝官网 — 产品分层](https://www.esign.cn/)
- [e签宝 — 关于我们（份额自述）](https://www.esign.cn/site/about)
- [法大大 — 电子合同选购六维度](https://www.fadada.com/article/Basics-020959)
- [契约锁 — 私有化电子签章系统](https://www.qiyuesuo.com/sign/detail/3119525714047811709)
- [契约锁 — 国密与资质说明](https://www.qiyuesuo.com/en-US/us/blog/3546382923022467413)
- [上上签官网 — 旗舰版/工具版](https://www.bestsign.cn/)
- [Oracle Marketplace — Document & Contract e-Signing for Fusion HCM](https://marketplace.oracle.com/fusion+applications/listings/document-contract-e-signing-for-oracle-fusion-cloud-hcm/ocid1.mktpublisting.oc1.iad.amaaaaaakybrbaaav37vw6tlorzfh3e6ioorwbtisqi7avnfkwwcmumpoxya)