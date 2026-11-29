# 押金证据链 DepositTrace

**押金有争议？先从证据开始。 · Disagree on the deposit? Start with the evidence.**

HER Hack-Astron #8 · Spark × SkillHub · 个人参赛（Individual Entry）

> A local workbench for tenants who dispute move-out deductions. It lines up each deduction with the move-in record, the move-out record and every receipt or message that arrives later; local **Spark-X2.6-4B** decides which deduction a new piece of evidence belongs to; a person confirms; the SkillHub skill **安居证环** (`global/tenancy-evidence-loop` v2.1.0) validates every case version and drafts a neutral request to the landlord. It does not decide who is right.

![用户视角：争议总览](demo/screens/01_user_view_dispute_overview.png)

- 演示视频（3 分 14 秒，真实运行录制）：见本仓库 [Releases](https://github.com/yangmengze608-afk/deposittrace/releases) 中的 `DepositTrace_demo.mp4`，仓库内也有同一文件 [demo/DepositTrace_demo.mp4](demo/DepositTrace_demo.mp4)
- 14 张连续截图：[demo/screens/](demo/screens/)
- 复现步骤：[REPRODUCE.md](REPRODUCE.md) · 评测结果：[eval/HELDOUT_RESULTS.md](eval/HELDOUT_RESULTS.md)

---

## 1. 用户的问题

退租时，争议通常不是“有没有扣钱”，而是“**这一项凭什么扣**”。

- 房东给的是按项目写的扣款明细：“西屋纱窗清洗 60 元”“客厅东墙修补重刷 400 元”。
- 房客手里是入住交接单、退租检查记录和聊天记录；入住单上可能早就写着“客厅东墙约 10 厘米旧划痕”。
- 之后陆续到达的收据、报价单和转发截图用的是口语和指代：“睡觉那间的纱网”“上一张收据”“另一边的不用换”。

租客靠记忆逐项对照时，常见的错误是：对错项目、把报价当成已付款、同一张收据算两次、更新一项时把别的项目改乱，以及协商时说不清每一项的分歧在哪里。

## 2. DepositTrace 做什么

1. **逐项对照**：每项扣款并排显示 房东扣款 / 入住时 / 退租时 / 付款凭证 / 还缺什么 / 请对方提供什么；与入住记录有出入的项排在最前。
2. **新证据归项**：每到一份新材料，本地 Spark 给出“属于哪一项、是不是付款凭证”的建议，并逐字引用原文。
3. **人确认**：接受 / 改为其他项 / 不归项。没有人确认，任何建议都不会写入案件。
4. **只改确认的那一项**：确认后写入新版本，仅允许修改经人工确认的目标扣款项；未归项时不修改任何扣款项；其他项的规范化 JSON 哈希前后一致。
5. **技能收尾**：安居证环校验新版本、生成版本差异、行动卡、完整报告（含中性沟通草稿）和隐私分享版。

**边界**：不判断责任，不判断扣款是否合法，不替任何一方发送消息。全部演示与评测材料都是原创合成文本。

## 3. 两个视角，同一份案件

| 用户视角（给租客） | 技术视角（给评委和开发者） |
|---|---|
| 总账：有付款凭证 / 只有报价 / 还没有凭证 / 与入住记录有出入 | 材料行号、来源编号、安居证环 schema 的争议状态与六维证据覆盖 |
| 逐项对照卡、还缺什么、请对方提供什么 | Spark 原始 JSON、token 数、原文校验结果 |
| 人话的建议卡与“接受 / 改为 / 不归项” | 每次更新的哈希证明表、`validate_case` 与 `compare_cases` 结果 |
| 报告与沟通稿 | 只追加的 Spark 与技能调用记录、安装来源、评测表 |

两个视角共用同一个后端、同一份数据和同一套操作，只是显示层级不同（页面右上角切换，或打开 `?view=tech`）。

| 用户视角：Spark 建议 | 技术视角：同一步的原始输出 |
|---|---|
| ![](demo/screens/04_user_view_spark_suggestion.png) | ![](demo/screens/05_tech_view_spark_raw_output.png) |

## 4. 真实操作流程（演示案例）

押金 3000 元，房东扣 4 项共 670 元。入住交接单写着“东屋是书房，西屋是卧室”和“客厅东墙有约 10 厘米旧划痕（已拍照）”，房客已书面就“客厅东墙修补重刷 400 元”提出异议。之后到达 4 份材料：

| # | 新材料 | Spark 建议 | 人的决定 | 结果 |
|---|---|---|---|---|
| 1 | “睡觉那间的纱网清洗费 60 元已收” | 西屋纱窗清洗 · 已付款凭证 | 接受 | 只更新这一项；其他 3 项哈希不变 |
| 2 | 同一张收据的转发 | **东屋纱窗清洗（错误）** | 改为西屋纱窗清洗 | 程序识别为重复，不重复计金额；Spark 原始建议与人工改正都留在调用记录里 |
| 3 | 墙面报价单“尚未施工，未付款” | 客厅东墙 · 作废/未收款 | 接受（程序已按原文修正为“报价”） | 400 元只有报价、没有付款凭证，并与入住记录有出入 |
| 4 | 物业费收据 | 不归项 | 接受 | 只作为记录保存，不改动任何扣款 |

最后，安居证环 `render_report` 生成沟通草稿，逐项请对方提供凭证，并写明入住交接单已记录同位置旧划痕。

| 人工纠错 | 技能原生沟通草稿 |
|---|---|
| ![](demo/screens/08_duplicate_flag.png) | ![](demo/screens/12_skill_negotiation_draft.png) |

## 5. 分工：Spark、技能、程序和人

| 谁 | 做什么 |
|---|---|
| **本地 Spark-X2.6-4B**（官方 BF16 权重，revision `d1b5f260`，本机推理） | 每条新证据只做一个判断：属于哪一项扣款（或无法归项），以及它是已付款凭证、报价、作废/未收款，还是不是付款凭证。返回 `issue / kind / quote / context` 4 个字段的 JSON。 |
| **SkillHub 技能「安居证环」** `global/tenancy-evidence-loop` v2.1.0 | 案件结构（schema 1.1：押金争议模式、争议状态、六维证据覆盖、事实分层、`requested_resolution`、沟通记录）；`validate_case.py` 校验每个版本；`compare_cases.py` 版本差异；`render_report.py` 行动卡 / 完整报告与沟通草稿 / 隐私分享版。SKILL.md 中的规则写进 Spark 提示词。技能文件原样使用，未修改。 |
| **程序**（本项目，确定性代码） | 材料逐行编号；问题编号不存在或引用原文不是逐字出现时改为不归项，上下文行不存在时记录 `unknown_context_line` 并清空上下文（归项保留，仍由人确认）；逐字校验只证明原文存在，不保证它在语义上支持判断；原文含“未付款”“报价”等字样时修正类型；识别重复收据；只写入被确认的那一项并做哈希证明；只追加的审计日志。 |
| **人** | 对每条建议点“接受 / 改为 / 不归项”。 |

技能单独运行时缺少的一步，正是“把一条新证据对到具体哪一项”：技能要求 Agent 自己填写 `source_refs` 和 `evidence_coverage`，脚本本身不做语义归项。这一步交给本地 Spark。运行时不调用任何云端模型。

## 6. 实验结果（详见 [eval/HELDOUT_RESULTS.md](eval/HELDOUT_RESULTS.md)）

HELD-OUT：12 案 15 行，在写任何规则和提示词之前编写并记录 SHA-256；系统配置在 DEV（10 案 13 行）上确定并冻结后，只运行一次。

| HELD-OUT（n=15） | 归项正确 | 错误归项 | 无法归项识别 | 别称+指代（归项） | 凭证类型正确 | 归项与凭证类型均正确 | 上下文依据行正确 | 中位延迟/行 |
|---|---|---|---|---|---|---|---|---|
| 技能单独运行（没有归项步骤） | 2/15 | 0 | 2/2 | 0/6 | 2/15 | 0/15 | — | — |
| 强规则基线 | 8/15 | 0 | 2/2 | 0/6 | 13/15 | 7/15 | — | <1 ms |
| 普通 Spark | 13/15 | 2 | 1/2 | 5/6 | 12/15 | 11/15 | 3/5 | 7.0 s |
| 技能指导 Spark | 14/15 | 1 | 2/2 | 5/6 | 11/15 | 11/15 | 3/5 | 8.0 s |
| **完整系统** | **14/15** | **1** | **2/2** | **5/6** | 11/15 | 11/15 | 3/5 | 7.6 s |

- **Spark 的增量在语义理解**：别称（“租客自己那间”“西晒那边”）和指代（“前面那张收据”），强规则 0/6，完整系统 5/6（按冻结评分器的“归项与凭证类型均正确”分类指标同样是 5/6：别称 3/3、指代 2/3）。代价是 1 次错误归项，所以每条建议都必须由人确认。
- “上下文依据行正确”只在金标有上下文行的 5 行上计算；3/5 偏低的一部分原因是金标设计（一行需要两行上下文，金标只接受一行），按冻结口径计分。
- **端到端**（演示案例 4 份材料，工作台录制与脚本化回归各一次）：3 次归项更新都只修改了经人工确认的目标扣款项，第 4 次（未归项）没有修改任何扣款项，4/4 次 `validate_case` 0 错误，重复收据不重复计金额。
- 评测分数可以不跑模型，直接从 `eval/` 中保存的原始输出重算。

## 7. 局限

- 样本小（held-out 15 行，每臂只运行一次）；全部材料由同一个 AI 编写，没有独立标注者，也没有真实用户使用记录。这些数字只说明方向。
- held-out 唯一的错误归项：“另一边的纱门师傅说不用换”应归东侧，系统归到了西侧。
- 演示中 Spark 把转发的重复收据建议到东屋（贪心解码下稳定复现）。脚本化回归中审核照单全收，这个错误就进入了案件——人工确认不能省。
- 凭证类型判断弱于强规则（11/15 对 13/15），所以界面上类型也交给人确认。
- 技能指导版只在“无法唯一归项”上明显好于普通版，**不能说技能文字提高了整体准确率**。
- 只处理文字，没有测试照片、扫描件或 PDF。
- 本机 16 GB 内存下，工作台中单次推理 20–33 秒；评测时 6–8 秒。
- 不判断责任或扣款是否合法；不同地区的押金规则需要另行核验。

## 8. 快速开始（macOS，Apple Silicon）

需要 Spark-X2.6-4B 权重（约 7.7 GB）和装有 torch + transformers 4.57.1 的 Python。脚本**不会下载或安装任何东西**。完整步骤见 [REPRODUCE.md](REPRODUCE.md)。

```bash
python3 -m unittest discover -s tests     # 14 个确定性测试，只需标准库
```

```bash
./start_mac.sh --check                    # 只检查环境
```

```bash
./start_mac.sh                            # 检查环境 → 启动本地工作台（127.0.0.1:8770）→ 打开浏览器
```

- 已有环境与权重：在 git 忽略的 `local.env` 中写 `SPARK_PYTHON=...` 和 `SPARK_MODEL_DIR=...`。
- 新建环境：`python3.12 -m venv .venv && .venv/bin/pip install -r requirements-model.txt`。
- 默认保留当前进度；`--fresh` 重置演示案件（会先询问），`--restart` 换掉同端口上本项目的旧版服务。

## 9. 目录

```
deposittrace/linking.py      Spark 提示词、原文校验门、强规则基线
deposittrace/spark_local.py  本地 Spark-X2.6-4B（BF16，贪心，thinking 关闭）
deposittrace/core.py         编号、重复识别、版本写入、未变化证明、审计日志
deposittrace/skill.py        调用已安装技能脚本（子进程）
deposittrace/pipeline.py     端到端：登记 → 归项 → 人工决定 → 新版本 → 技能校验/差异/报告
web/                         本地工作台（只监听 127.0.0.1；用户视角 / 技术视角）
start_mac.sh                 macOS 一键启动（只检查与启动，不下载）
cases/demo/                  合成演示案例（第 1 版）
eval/                        DEV / HELD-OUT 集、冻结记录、运行器、评分器、原始输出
p0_skill_verification/       技能安装与原生功能验证记录
.claude/skills/tenancy-evidence-loop/   SkillHub CLI 项目级安装的技能（原样，含 MIT LICENSE.txt 与 NOTICE.md）
demo/                        视频、14 张截图、剪辑表、录制记录
```

## 10. 参赛与披露

- **个人参赛（Individual Entry）**：唯一的人类贡献者是 GitHub [@yangmengze608-afk](https://github.com/yangmengze608-afk) / Hugging Face [@Ykmmz](https://huggingface.co/Ykmmz)，负责选题决策、产品需求、方案评审、用户体验验收和最终投稿。
- **AI 辅助开发**（AI 不计入参赛成员）：
  - Claude Code（Anthropic Claude Opus 5.5）：技能安装与验证、代码、合成材料、评测运行、工作台、演示录制与文档初稿；
  - Codex：前期选题研究、第一轮可行性实验与交叉评审；
  - ChatGPT：选题讨论与产品定位评审。
- **许可与第三方署名**：见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。本仓库自有代码未附开源许可证；`.claude/skills/tenancy-evidence-loop/` 按其 MIT 许可证原样再分发。
