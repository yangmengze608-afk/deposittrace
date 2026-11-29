# 冻结后修改登记

| 时间（北京） | 文件 | 修改 | 是否影响推理 | 哈希（前 → 后） |
|---|---|---|---|---|
| 2026-11-29 00:20 | deposittrace/spark_local.py | 去掉写死的本机模型路径，改为默认 `<project>/models/Spark-X2.6-4B`，可用环境变量 SPARK_MODEL_DIR 覆盖。作者本机运行时设置 SPARK_MODEL_DIR 指向同一份权重。 | 否（同一权重、同一解码参数） | `dc2665d497be7626…` → `729ffd4307b8cd8e…` |
| 2026-11-29 11:30 | deposittrace/skill.py（不在冻结清单内，记录备查） | 调用技能脚本时加 `-B`，不在已安装技能目录里生成 `__pycache__`。 | 否（只影响技能脚本子进程；归项推理与评分不经过此文件） | — |

held-out 结果（eval/runs/heldout_final/）是在修改前的冻结版本上产生的。
