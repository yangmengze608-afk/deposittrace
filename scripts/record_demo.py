"""Record the demo video and illustrated-walkthrough screenshots from a REAL run of the workbench.

Prerequisite: the workbench server is running with live local Spark, e.g.
    PRELOAD=1 PORT=8772 ./start_mac.sh        (or <venv>/bin/python web/server.py --fresh --port 8772 --preload)
Then:  DT_URL=http://127.0.0.1:8772/ python3 scripts/record_demo.py
(needs `pip install playwright` in that python3; uses the locally installed Chrome, no browser download)
Nothing is mocked: every proposal shown is produced by local Spark during the recording, and the
captions are an overlay drawn on top of the page. Waiting time for Spark is logged and stated on screen.
Outputs: demo/video/*.webm, demo/screens/NN_*.png, demo/recording_log.json
"""
import json
import os
import shutil
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
URL = os.environ.get("DT_URL", "http://127.0.0.1:8770/")
SHOTS = ROOT / "demo" / "screens"
VID = ROOT / "demo" / "video"
LOG = []


def main():
    for d in (SHOTS, VID):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome")
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, record_video_dir=str(VID),
                            record_video_size={"width": 1440, "height": 900}, locale="zh-CN")
        pg = ctx.new_page()
        t0 = time.time()

        def cap(text, hold=4.0):
            pg.evaluate("t => window.caption(t)", text)
            LOG.append({"t": round(time.time() - t0, 1), "caption": text})
            pg.wait_for_timeout(int(hold * 1000))

        def shot(name):
            # screenshots for the illustrated walkthrough are taken without the caption overlay
            pg.evaluate("() => document.getElementById('caption').style.visibility = 'hidden'")
            pg.screenshot(path=str(SHOTS / f"{name}.png"))
            pg.evaluate("() => document.getElementById('caption').style.visibility = ''")

        def tab(name):
            pg.click(f"nav button[data-tab={name}]")
            pg.wait_for_timeout(700)

        def view(v):
            pg.click(f".seg button[data-view={v}]")
            pg.wait_for_timeout(700)

        def commit():
            pg.click("#commit")
            pg.wait_for_selector(".result", timeout=120000)
            pg.wait_for_timeout(800)

        def prop():
            return pg.evaluate("() => window.dtState().pending.proposals[0]")

        pg.request.post(URL + "api/reset", data="{}", headers={"Content-Type": "application/json"})
        start_iso = time.strftime("%Y-%m-%dT%H:%M:%S")
        assert pg.request.get(URL + "api/case").json()["audit"] == [], "reset did not clear the call records"
        pg.goto(URL + "?view=user")
        pg.wait_for_selector("#issues .card")
        pg.wait_for_timeout(800)
        cap("押金有争议？先从证据开始。房东拟从 3000 元押金中扣 670 元，共 4 项；租客对其中几项有异议。（本演示全部为原创合成材料）", 6)
        cap("DepositTrace 把每一项扣款和入住记录、退租记录、付款凭证并排对齐。最大的一项是客厅东墙整面重刷 400 元——入住交接单上早已记录了同位置的旧划痕。", 7.5)
        shot("01_user_view_dispute_overview")
        cap("目前 670 元一张付款凭证都没有。房东之后陆续发来材料，用户逐份加入、逐条确认。", 5)

        view("tech")
        cap("同一个页面切到“技术视角”：显示 SkillHub 技能「安居证环」的案件结构（争议状态、六维证据覆盖）、行号与来源编号。两个视角共用同一份案件数据。", 7)
        shot("02_tech_view_same_case")
        tab("prov")
        cap("技能由官方 CLI 在项目内安装：global/tenancy-evidence-loop v2.1.0，67 个文件哈希一致；模型是本机官方 BF16 权重的 Spark-X2.6-4B。", 6.5)
        shot("03_skill_and_model_provenance")
        tab("work")
        view("user")

        def add(file, wait_caption):
            pg.click(f"button[data-add='{file}']")
            cap(wait_caption, 2.5)
            ws = round(time.time() - t0, 1)
            pg.wait_for_selector("#commit", timeout=1200000)
            we = round(time.time() - t0, 1)
            lat = pg.evaluate("() => document.querySelector('#pending .flag.spark')?.innerText || document.querySelector('#pending .flag.rule')?.innerText || ''")
            LOG.append({"wait_start": ws, "wait_end": we, "file": file, "shown": lat})
            pg.wait_for_timeout(600)
            cap(f"本次推理实际等待 {we - ws + 2.5:.0f} 秒（{lat}）。视频中剪去了中间的静止等待画面，未做其他剪辑。", 3.5)

        # 1. receipt that names the room only by its use
        cap("第一份：“睡觉那间的纱网清洗费 60 元已收”。收据没写东屋还是西屋。", 4.5)
        add("incoming/01_receipt.txt", "交给本地 Spark-X2.6-4B，只做一个判断：这条证据属于哪一项扣款、是不是实际付款凭证。（实时推理，未加速）")
        p1 = prop()["proposal"]
        LOG.append({"spark_proposal_receipt": p1})
        basis = "依据是入住交接单“东屋是书房，西屋是卧室”。" if p1.get("context") == "M1-L2" else "它没有给出依据行；用户可以在左侧入住交接单“西屋是卧室”自行核对。"
        cap(f"Spark 建议：{'西屋纱窗清洗' if p1['issue'] == 'ISS-002' else p1['issue']}，已付款凭证。{basis}黄色框提醒：这是模型建议，可能出错。", 7)
        shot("04_user_view_spark_suggestion")
        view("tech")
        cap("技术视角下可以看到 Spark 的原始 JSON 输出与 token 数。程序会检查它引用的原文是否逐字存在、项目编号是否存在，不通过就改为不归项。", 7)
        shot("05_tech_view_spark_raw_output")
        view("user")
        cap("用户核对后点“确认”，程序才写入新版本。", 2.5)
        commit()
        cap("只更新了这一项：西屋纱窗 60 元，凭证已对上。其他 3 项没有被改动。", 5)
        shot("06_user_view_one_item_updated")
        view("tech")
        cap("技术视角：其余 3 项的规范化 JSON 哈希前后完全相同；安居证环 validate_case 0 错误，compare_cases 生成版本差异。", 6.5)
        shot("07_tech_view_hash_proof")
        view("user")

        # 2. forwarded duplicate
        cap("第二份：同一张收据被转发了一次。", 3)
        add("incoming/02_receipt_forwarded.txt", "再次交给本地 Spark……")
        p2 = prop()["proposal"]
        LOG.append({"spark_proposal_duplicate": p2})
        cap("程序独立判定它与已加入的第一张收据内容相同：无论归到哪一项，都不会重复计金额。", 5.5)
        shot("08_duplicate_flag")
        if p2["issue"] != "ISS-002":
            area = {"ISS-001": "东屋纱窗清洗", "ISS-003": "客厅东墙", "ISS-004": "油烟机", "NONE": "不归项"}.get(p2["issue"], p2["issue"])
            cap(f"而 Spark 这次建议的是“{area}”——这是错的，转发的是西屋那张收据。用户在这里改为“西屋纱窗清洗”。错误建议不会进入案件。", 7)
            pg.select_option("select[data-issue='0']", "ISS-002")
            pg.wait_for_timeout(1200)
        else:
            cap("Spark 这次建议西屋纱窗清洗，与第一张一致。", 4)
        commit()
        cap("案件记下“重复转发，不计金额”。Spark 的原始建议和人工改正都写进了操作记录。", 5)

        # 3. quote
        cap("第三份：装修师傅报价“客厅东墙整面重刷 400 元，尚未施工，未付款”。", 4.5)
        add("incoming/03_wall_quote.txt", "交给本地 Spark……")
        LOG.append({"spark_proposal_quote": prop()["proposal"]})
        cap("归到客厅东墙，但类型是“报价”，不是付款凭证。", 4.5)
        shot("09_quote_is_not_payment")
        commit()
        pg.evaluate("() => window.scrollTo(0, 0)")
        cap("于是分歧清楚了：400 元只有报价、没有付款凭证，而且入住时已有同位置划痕。这是协商时要逐项谈的点——工具不判断谁对谁错。", 7.5)
        shot("10_dispute_summary_after_quote")

        # 4. unrelated
        cap("第四份：物业费收据，和任何扣款都无关。", 3.5)
        add("incoming/04_property_fee.txt", "交给本地 Spark……")
        LOG.append({"spark_proposal_unrelated": prop()["proposal"]})
        pg.check("input[name=a0][value=reject]")
        cap("不归到任何一项。确认后只作为记录保存，不改动任何扣款。", 4.5)
        shot("11_unrelated_not_linked")
        commit()

        # reports and negotiation draft (skill-native)
        tab("reports")
        full = pg.evaluate("() => [...document.querySelectorAll('#reportList button.u-only')].find(b => b.dataset.r.startsWith('full_'))?.dataset.r")
        pg.click(f"button[data-r='{full}']")
        pg.wait_for_timeout(800)
        pg.evaluate("() => [...document.querySelectorAll('#reportBody h2')].find(h => /沟通/.test(h.textContent))?.scrollIntoView({block:'start'})")
        pg.evaluate("() => window.scrollBy(0, -130)")
        cap("安居证环原生生成的完整报告与沟通草稿：逐项请对方提供凭证，并写明入住交接单已记录同位置划痕。语气中性，不下责任结论，不会自动发送。", 8)
        shot("12_skill_negotiation_draft")
        view("tech")
        tab("audit")
        stale = [a for a in pg.request.get(URL + "api/case").json()["audit"] if a["at"][:19] < start_iso]
        assert not stale, f"call records from an earlier run: {stale[:2]}"
        cap("技术视角：Spark 与技能调用记录。每次 Spark 原始输出、每次人工决定、每次技能脚本运行，只追加不覆盖。", 5.5)
        shot("13_tech_audit_log")
        tab("prov")
        pg.mouse.wheel(0, 900)
        pg.wait_for_timeout(600)
        cap("归项评测（冻结后只运行一次，15 行）：完整系统 14/15，强规则 8/15；仍有 1 次错误归项，所以每条都要人确认。", 7)
        shot("14_tech_evaluation")
        pg.evaluate("() => window.caption('')")
        pg.wait_for_timeout(800)
        video = pg.video.path()
        (ROOT / "demo" / "recording_log.json").write_text(json.dumps({"video": str(Path(video).name), "events": LOG},
                                                                     ensure_ascii=False, indent=1), encoding="utf-8")
        ctx.close()
        b.close()
    print("video:", video)


if __name__ == "__main__":
    main()
