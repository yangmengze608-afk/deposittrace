# P0 技能验证报告：安居证环 global/tenancy-evidence-loop 2.1.0

结论：**通过**。技能可以安装、可以离线运行，所有原生功能均实测可用。可以进入 P1。

## 1. CLI 核查（【事实】2026-11-28 北京时间 23:40）
| 项 | 结果 |
|---|---|
| 包 | `@astron-team/skillhub` 0.3.1（npm latest），Apache-2.0，仓库 `github.com/iflytek/skillhub` |
| tarball 完整性 | `sha512-hgzJIUhC+hR6fJlkCfftYKFQzA5oVmfhJRxgPXOzAG+08jc+sjJegTdT2vz27BVbJpOdqyp5fEHhZJYNQwCjtQ==` |
| 安装生命周期脚本 | 无 preinstall/postinstall（只有 lint/test/build） |
| 安装方式 | **项目内**安装到 `tools/skillhub-cli/`，`npm install --ignore-scripts --save-exact`，未全局安装 |
| 子进程调用 | 编译产物中只有一处 `spawn(command, args, {detached: true, stdio: "ignore"})`（用于打开登录浏览器）；本次未登录、未触发 |
| `install` 参数 | `--namespace --scope --agent --dir --force --registry --token --json`，另支持 `--version`（README 记载，实测有效） |

## 2. 安装
```bash
./tools/skillhub-cli/node_modules/.bin/skillhub install global/tenancy-evidence-loop \
  --version 2.1.0 --scope project --agent claude-code --registry https://skill.xfyun.cn --json
```
输出：`{"ok":true,"namespace":"global","slug":"tenancy-evidence-loop","installed":[{"agent":"claude-code","dir":".../DepositTrace/.claude/skills/tenancy-evidence-loop"}]}`（见 `../skill_install_log.json`）。**无需登录。**

- versionId 29136，包指纹 `sha256:643350d863d33232b54ed004db585a1de3c318270b297d93cfe6024f631aa3b7`
- 67 个文件逐一与 `.skillhub/metadata.json` 中的 SHA-256 比对：**0 个不一致**（`hash_check.txt`）。安装目录文件哈希见 `installed_file_hashes.sha256`。
- 许可：MIT（`LICENSE.txt`）。

## 3. 安全审查（静态，不是完整安全审计）
- 7 个脚本全部只用 Python 标准库；没有 `subprocess`、`socket`、`requests`、`urllib.request`、`os.system`、`eval/exec`（`validate_package.py` 中出现这些字样，是它用来**检测**别人包的规则表）。
- 脚本写文件采用临时文件 + 原子替换，只写到用户指定的输出路径。
- 运行方式：`python3 -E -s`（不读环境变量、不加载用户 site-packages）。`-I` 会去掉脚本目录导致 `import validate_case` 失败，所以不用 `-I`。

## 4. 原生功能实测（在 `clean_copy/` 上运行，未改动安装目录）
| 功能 | 命令 | 结果 |
|---|---|---|
| 单元测试 | `python3 -m unittest discover -s tests` | 安装目录：70/72（2 个失败）；去掉安装器添加的 `.skillhub/metadata.json` 后：**72/72** |
| 内部评测 | `run_evals.py` | **94/94 通过** |
| 包校验 | `validate_package.py --strict` | 去掉 `.skillhub/` 后 errors=0 warnings=0 |
| validate_case | 3 个原生案例 | 均 `errors=0 warnings=0` |
| render_report | brief / full / full+share-copy | 均成功；分享版提示“自动脱敏需要人工复核” |
| compare_cases | incremental-repair before→after | 成功；与技能自带的 change-report.md 逐字一致（去掉时间戳后） |
| evidence_manifest | move-out-deposit/input | 4 个文件哈希，生成 csv/json/md |

两项测试失败的原因：安装器写入的 `.skillhub/metadata.json` 含 registry 域名，被技能自己的 `validate_package` 判为“外部引用”。这是 CLI 安装产物与技能自检规则之间的冲突，**不是技能功能问题**。会在投稿中如实说明。

> 注：第一次在安装目录内跑测试时生成了 `__pycache__`，已删除；删除后安装目录 67 个文件哈希与元数据一致。

## 5. 输入输出结构
- 输入：案件 JSON（`schemas/case.schema.json`，schema 1.1）：`sources[]`（id、kind、path、layer、provenance、sha256、derived_from）、`issues[]`（area、observation、fact_type、source_refs、status、evidence_gaps、next_actions、`evidence_coverage` 六维）、`communications[]`、`privacy` 等。
- 输出：Markdown 行动卡 / 完整报告 / 分享版、版本差异报告、原件清单（csv/json/md），全部经过 Markdown 注入防护。

## 6. 分工判断
| 功能 | 由谁提供 |
|---|---|
| 案件结构、六维覆盖、状态与关闭规则、校验、报告、分享版、版本差异、原件哈希清单 | **技能原生** |
| 把原始材料切成带编号的证据行，并登记为 source | 我们（确定性程序） |
| **判断一条新证据（例如“睡觉那间的纱网清洁款已收”）属于哪个扣款问题、是不是实付凭证** | **技能没有这一步**：技能要求 Agent 自己填 `source_refs` 和 `evidence_coverage`。这是本地 Spark 的工作 |
| 校验 Spark 引用的原文是否逐字存在、只改动被选中的问题、写出新版本 | 我们（确定性程序） |
| 最终接受 / 纠正 / 拒绝 | 人 |

技能单独使用时无法解决的语义任务：别称（“睡觉那间”=卧室=西屋）、否定（“没有收款”“估价单尚未付费”）、指代（“上一张收据”“它”）、同名物品（两间屋都有纱窗）的归项。这些正是 P1 的 Spark 任务。
