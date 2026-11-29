"""Remove ONLY the idle waiting frames while Spark is running, and log every cut.

Reads demo/recording_log.json (wait_start / wait_end per Spark call, seconds since recording start)
and writes demo/DepositTrace_demo.mp4 plus demo/CUTS.md. Before each cut the page already shows
“交给本地 Spark……”, and after it a caption states the real waiting time.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "demo"
KEEP_BEFORE, KEEP_AFTER, OFFSET = 2.0, 1.0, float(sys.argv[1]) if len(sys.argv) > 1 else 0.0


def main():
    log = json.loads((DEMO / "recording_log.json").read_text(encoding="utf-8"))
    src = next((DEMO / "video").glob("*.webm"))
    dur = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(src)]).strip())
    cuts = []
    for e in log["events"]:
        if "wait_start" in e and e["wait_end"] - e["wait_start"] > KEEP_BEFORE + KEEP_AFTER + 2:
            cuts.append((e["wait_start"] + OFFSET + KEEP_BEFORE, e["wait_end"] + OFFSET - KEEP_AFTER, e))
    keep, t = [], 0.0
    for a, b, _ in cuts:
        keep.append((t, a))
        t = b
    keep.append((t, dur))
    sel = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in keep)
    out = DEMO / "DepositTrace_demo.mp4"
    subprocess.check_call(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vf", f"select='{sel}',setpts=N/FRAME_RATE/TB,crop=1440:808:0:0",
                           "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-r", "25", str(out)])
    newdur = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out)]).strip())
    lines = ["# 视频剪辑记录", "", f"原始录制：`video/{src.name}`，{dur:.1f} 秒。成片：`DepositTrace_demo.mp4`，{newdur:.1f} 秒。", "",
             "只剪去 Spark 推理期间超过 5 秒的静止等待画面；每段前后保留画面，并在页面上用字幕说明实际等待时间。另裁掉录制器在画面底部留下的约 90 像素灰色空白条。没有其他剪辑。等待不足 5 秒的调用未剪，但字幕模板相同。", "",
             "| 材料 | 等待开始 | 等待结束 | 剪去区间 | 页面显示 |", "|---|---|---|---|---|"]
    for a, b, e in cuts:
        lines.append(f"| {e['file']} | {e['wait_start']}s | {e['wait_end']}s | {a:.1f}–{b:.1f}s（{b - a:.1f} 秒） | {e.get('shown', '')} |")
    (DEMO / "CUTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(out, round(newdur, 1), "s; cuts:", len(cuts))


if __name__ == "__main__":
    main()
