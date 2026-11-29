#!/usr/bin/env bash
# DepositTrace one-click start (macOS, Apple Silicon). Nothing is downloaded or installed.
#   ./start_mac.sh             check the environment, start the local workbench (keeps the current case), open the browser
#   ./start_mac.sh --check     only check the environment
#   ./start_mac.sh --fresh     reset the demo case to version 1 before starting (asks first)
#   ./start_mac.sh --restart   stop an older DepositTrace workbench on the same port, then start
# Settings (environment variables, or KEY=VALUE lines in a git-ignored ./local.env):
#   SPARK_PYTHON     Python with torch + transformers 4.57.1
#   SPARK_MODEL_DIR  Spark-X2.6-4B weights (default: ./models/Spark-X2.6-4B)
#   PORT             default 8770
#   PRELOAD=1        load Spark before serving
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
FRESH=0; RESTART=0; CHECK=0
for a in "$@"; do
  case "$a" in
    --fresh) FRESH=1 ;; --restart) RESTART=1 ;; --check) CHECK=1 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "未知参数：$a（可用 --check / --fresh / --restart）"; exit 2 ;;
  esac
done

# local.env: only these keys are read; values already set in the environment win
if [ -f local.env ]; then
  while IFS='=' read -r k v; do
    case "$k" in SPARK_PYTHON|SPARK_MODEL_DIR|PORT|PRELOAD) [ -z "${!k:-}" ] && export "$k=$v" ;; esac
  done < <(grep -E '^(SPARK_PYTHON|SPARK_MODEL_DIR|PORT|PRELOAD)=' local.env)
fi
PORT="${PORT:-8770}"
export SPARK_MODEL_DIR="${SPARK_MODEL_DIR:-$ROOT/models/Spark-X2.6-4B}"
URL="http://127.0.0.1:$PORT/"
ok(){ printf '  \033[32m✓\033[0m %s\n' "$1"; }
bad(){ printf '  \033[31m✗\033[0m %s\n' "$1"; }
note(){ printf '  · %s\n' "$1"; }
fail=0

echo "DepositTrace 环境检查"
if command -v python3 >/dev/null; then ok "系统 python3（运行技能脚本与测试）：$(python3 --version 2>&1)"; else bad "找不到 python3"; fail=1; fi

# Model Python: first candidate that has torch + transformers
PY=""; PY_FROM=""
try_py(){ # $1 = path or command, $2 = where it came from
  local p="$1"; [ -n "$p" ] || return 1
  command -v "$p" >/dev/null 2>&1 || [ -x "$p" ] || return 1
  "$p" -c 'import torch, transformers' >/dev/null 2>&1 || return 1
  PY="$p"; PY_FROM="$2"
}
if [ -n "${SPARK_PYTHON:-}" ]; then
  try_py "$SPARK_PYTHON" "SPARK_PYTHON（环境变量或 local.env）" || true   # explicitly chosen: no silent fallback
else
  try_py "$ROOT/.venv/bin/python" "项目内 .venv" \
  || try_py python3.12 "PATH 中的 python3.12" \
  || try_py python3 "PATH 中的 python3" || true
fi
if [ -n "$PY" ]; then
  read -r pyv tv trv mps < <("$PY" -c 'import sys,torch,transformers;print(sys.version.split()[0],torch.__version__,transformers.__version__,torch.backends.mps.is_available())')
  ok "模型环境：$PY_FROM · Python $pyv · torch $tv · transformers $trv · MPS=$mps"
  [ "$trv" = "4.57.1" ] || note "transformers 不是 4.57.1（作者实测版本），结果可能不同"
else
  [ -n "${SPARK_PYTHON:-}" ] && bad "SPARK_PYTHON=$SPARK_PYTHON 不可用（缺少 torch 或 transformers）"
  bad "没有找到装有 torch + transformers 的 Python"
  echo "    已有环境：在 local.env 写一行 SPARK_PYTHON=/path/to/python，或 SPARK_PYTHON=/path/to/python ./start_mac.sh"
  echo "    新建环境：python3.12 -m venv .venv && .venv/bin/pip install -r requirements-model.txt"
  fail=1
fi

if [ -f "$SPARK_MODEL_DIR/config.json" ] && ls "$SPARK_MODEL_DIR"/*.safetensors >/dev/null 2>&1; then
  ok "模型权重：$(basename "$SPARK_MODEL_DIR")（$(ls "$SPARK_MODEL_DIR"/*.safetensors | wc -l | tr -d ' ') 个分片）"
else
  bad "没有找到 Spark-X2.6-4B 权重：$SPARK_MODEL_DIR"
  echo "    约 7.7 GB，确认磁盘空间后自行下载（本脚本不会下载）："
  echo "    hf download XHToken/Spark-X2.6-4B --revision d1b5f26071101c27fcd07728e7a7770e428281f4 --local-dir models/Spark-X2.6-4B --exclude \"images/*\""
  echo "    已有权重：在 local.env 写一行 SPARK_MODEL_DIR=/path/to/Spark-X2.6-4B"
  fail=1
fi

if [ -f .claude/skills/tenancy-evidence-loop/SKILL.md ]; then ok "SkillHub 技能：global/tenancy-evidence-loop 2.1.0（项目级）"; else bad "技能未安装，见 REPRODUCE.md 第 2 步"; fail=1; fi

# Port: free / our current workbench / an older DepositTrace / something else
port_state="free"; pid=""
if pid=$(lsof -tnP -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -1) && [ -n "$pid" ]; then
  body=$(curl -fs --max-time 3 "${URL}api/case" 2>/dev/null || true)
  if [[ "$body" == *'"compare"'* ]]; then port_state="current"
  elif [[ "$body" == *'"skill_commands"'* || "$body" == *'"amounts"'* ]]; then port_state="old"
  else port_state="other"; fi
fi
case "$port_state" in
  free) ok "端口 $PORT 可用" ;;
  current) note "端口 $PORT 上已经在运行 DepositTrace 工作台（PID $pid）" ;;
  old) bad "端口 $PORT 上是旧版 DepositTrace 工作台（PID $pid，界面会显示不完整）"; echo "    用 ./start_mac.sh --restart 停掉它并启动新版"; [ "$RESTART" = 1 ] || fail=1 ;;
  other) bad "端口 $PORT 被其他程序占用（PID $pid）；换一个端口：PORT=8771 ./start_mac.sh"; fail=1 ;;
esac

WORK="$ROOT/runs/workbench_case"
if [ -d "$WORK" ] && ! cmp -s "$WORK/dossier.json" cases/demo/dossier.json; then
  note "当前案件工作副本来自旧版演示数据；如需与新版一致，用 ./start_mac.sh --fresh（会清空当前进度）"
fi

[ "$fail" = 0 ] || { echo "环境未就绪，未启动。"; exit 1; }
[ "$CHECK" = 1 ] && { echo "检查通过。"; exit 0; }

if [ "$port_state" = "current" ] && [ "$RESTART" = 0 ] && [ "$FRESH" = 0 ]; then
  echo "直接打开已在运行的工作台：$URL"; open "$URL" || true; exit 0
fi
if [ "$port_state" != "free" ] && [ "$RESTART" = 1 -o "$FRESH" = 1 ]; then
  cwd=$(printf '%b' "$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')")   # lsof escapes non-ASCII as \xNN
  if [ "$cwd" = "$ROOT" ] && ps -o args= -p "$pid" | grep -q "web/server.py"; then
    echo "停止本项目的旧工作台（PID $pid）…"; kill "$pid"; sleep 1
  else
    echo "端口 $PORT 上的进程不属于本项目，不会停止它。请换端口：PORT=8771 ./start_mac.sh"; exit 1
  fi
fi

args=(-I web/server.py --port "$PORT")
if [ "$FRESH" = 1 ]; then
  read -r -p "重置演示案件到第 1 版？当前所有确认记录会被清空 [y/N] " yn || yn=""
  [[ "$yn" =~ ^[Yy]$ ]] && args+=(--fresh) || echo "保留当前案件。"
fi
[ "${PRELOAD:-0}" = "1" ] && args+=(--preload)
echo "启动工作台（只监听 127.0.0.1）…"
"$PY" "${args[@]}" &
spid=$!
trap 'kill $spid 2>/dev/null || true' INT TERM
for _ in $(seq 1 180); do
  curl -fs "${URL}api/case" >/dev/null 2>&1 && break
  kill -0 $spid 2>/dev/null || { echo "工作台启动失败"; exit 1; }
  sleep 1
done
echo "已就绪：$URL  （第一次请求 Spark 时加载模型，约 1 分钟；Ctrl+C 退出）"
open "$URL" || true
wait $spid || true
