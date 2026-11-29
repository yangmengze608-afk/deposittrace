# 复现说明

## 0. 环境（作者实测）
| 项 | 值 |
|---|---|
| 硬件 | Apple M3，16 GB 统一内存，macOS 26.5 |
| Python | 模型环境 3.12.12（torch + transformers）；系统 python3（作者为 3.13）用于技能脚本、测试与录制 |
| 框架 | transformers 4.57.1（模型卡要求版本），torch 2.14.1，MPS |
| 模型 | `XHToken/Spark-X2.6-4B` revision `d1b5f26071101c27fcd07728e7a7770e428281f4`；5 个 safetensors 分片的 LFS 哈希与 2026-11-06 的 main（`64ca8f2a`）一致 |
| 精度 | bfloat16，无量化 |
| 解码 | 贪心（`do_sample=False`），`enable_thinking=False`，`max_new_tokens=120` |
| 技能 | `global/tenancy-evidence-loop` 2.1.0，versionId 29136，指纹 `sha256:643350d8…a3b7` |
| CLI | `@astron-team/skillhub` 0.3.1 |

## 1. 模型与 Python 环境
本项目**不自带** `.venv` 和权重（公开包里也没有）。需要一个装有 torch 与 transformers 的 Python，以及 Spark-X2.6-4B 权重。

**作者本机的实际做法**：复用第 7 期项目已有的 Python 3.12 环境（torch 2.14.1、transformers 4.57.1）和同一份 BF16 权重，没有新建 `.venv`，也没有重新下载；`models/Spark-X2.6-4B` 是指向那份权重的本地软链接（不进入公开包）。

**从零开始**（约 7.7 GB，下载前请确认磁盘空间）：
```bash
hf download XHToken/Spark-X2.6-4B --revision d1b5f26071101c27fcd07728e7a7770e428281f4 --local-dir models/Spark-X2.6-4B --exclude "images/*"
python3.12 -m venv .venv && .venv/bin/pip install transformers==4.57.1 torch==2.14.1 safetensors accelerate
```
**已有环境或权重**：不必复制。在项目根目录建一个 `local.env`（已被 .gitignore 忽略，不进入公开包），或直接用环境变量：
```
SPARK_PYTHON=/path/to/python            # 含 torch + transformers 的解释器
SPARK_MODEL_DIR=/path/to/Spark-X2.6-4B  # 默认 models/Spark-X2.6-4B
```
`start_mac.sh` 找 Python 的顺序：`SPARK_PYTHON`（环境变量或 local.env；指定了就只用它，不静默换用别的）→ 项目内 `.venv` → PATH 中的 `python3.12` → `python3`。找到的 transformers 不是 4.57.1 时会提示。新建环境可用 `pip install -r requirements-model.txt`。

## 2. 安装技能（项目级，固定版本）
```bash
mkdir -p tools/skillhub-cli && cd tools/skillhub-cli
npm init -y && npm install --ignore-scripts --save-exact @astron-team/skillhub@0.3.1
cd ../..
./tools/skillhub-cli/node_modules/.bin/skillhub install global/tenancy-evidence-loop \
  --version 2.1.0 --scope project --agent claude-code --registry https://skill.xfyun.cn --json
```
不需要登录。核对文件哈希：
```bash
cd .claude/skills/tenancy-evidence-loop && python3 -c "import json,hashlib,pathlib;m=json.load(open('.skillhub/metadata.json'));print([f for f,h in m['files'].items() if hashlib.sha256(pathlib.Path(f).read_bytes()).hexdigest()!=h])"
```
应输出 `[]`。技能原生测试：在去掉 `.skillhub/` 的副本上运行 `python3 -m unittest discover -s tests`（72/72）与 `python3 scripts/run_evals.py --skill-path .`（94/94）。在安装目录直接跑会有 2 项失败，原因是安装器写入的 `.skillhub/metadata.json` 含 registry 域名，被技能自检判为外部引用（见 `p0_skill_verification/P0_REPORT.md`）。

## 3. 确定性测试（不需要模型）
```bash
python3 -m unittest discover -s tests -v
```
14 项。覆盖：原文校验门、规则类型、只改目标项（哈希证明）+ 技能 validate_case 通过、重复收据不重复计金额、金额不一致记为 partial、拒绝时不改任何扣款项、审计日志格式与本机路径清洗、争议对照视图（只读：显示字段不进入 Spark 输入；对照行存在；已确认的证据按项列出）。

## 4. 归项评测
```bash
$SPARK_PYTHON eval/run_linking_eval.py dev eval/runs/dev_new
$SPARK_PYTHON eval/run_linking_eval.py heldout eval/runs/heldout_new
python3 eval/score_linking.py eval/runs/heldout_new/predictions.json
```
- 不重跑模型也能核对：`python3 eval/score_linking.py eval/runs/heldout_final/predictions.json`，原始输入/输出在 `eval/runs/heldout_final/raw.jsonl`（含完整提示词、Spark 原文、token 数、耗时）。
- 冻结记录：`eval/FREEZE_heldout.json`（集合）与 `eval/FREEZE_system.json`（配置、提示词、规则、评分器）。`shasum -a 256 eval/heldout.json` 应为 `f7583df06b5f246902d34bbaa9137905e888d85b88c4124c5da8c9be4a5d8c45`。
- 贪心解码在同一硬件上应可复现；不同设备或后端（GGUF、MLX）可能得到不同输出。

## 5. 端到端
```bash
./start_mac.sh --check      # 只检查环境：Python、torch/transformers 版本、权重、技能、端口
./start_mac.sh              # 启动并打开浏览器；保留当前案件进度（Finder 中可双击 start_mac.command）
./start_mac.sh --fresh      # 把演示案件重置到第 1 版再启动（会先询问）
./start_mac.sh --restart    # 端口上是本项目的旧工作台时，停掉它再启动
PRELOAD=1 PORT=8771 ./start_mac.sh                      # 预先加载 Spark；换端口
$SPARK_PYTHON scripts/run_demo_cli.py runs/p1_demo      # 脚本化审核（照单接受 Spark 建议），用于回归检查
```
端口处理：如果端口上已经是当前版本的工作台，脚本直接打开它；如果是旧版工作台，提示用 `--restart`；如果是其他程序，提示换端口，不会停止不属于本项目的进程。工作副本与当前演示数据不一致时会提示可用 `--fresh`。

`start_mac.sh` 只检查与启动，不安装、不下载。工作台只监听 127.0.0.1，拒绝非本机 Host / Origin，只接受 JSON POST。所有改动写在 `runs/workbench_case/`，`cases/demo/` 保持第 1 版。右上角可切换“用户视角 / 技术视角”，也可以用 `?view=tech` 直接打开技术视角。

## 6. 录制演示
```bash
python3 -m pip install playwright        # 系统 python3；使用本机已安装的 Chrome（channel="chrome"），不下载浏览器
PRELOAD=1 PORT=8772 ./start_mac.sh --fresh   # 另一个终端；录制脚本开始时也会重置
DT_URL=http://127.0.0.1:8772/ python3 scripts/record_demo.py
python3 scripts/cut_waits.py             # 只剪去 Spark 推理时的静止等待，生成 demo/CUTS.md
```
视频与截图来自真实运行，字幕为页面上的叠加层。改版前的 V1 视频与截图保存在 `archive/v1_20261129/`。
