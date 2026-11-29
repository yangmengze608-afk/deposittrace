# demo-move-in-damp-wall 版本差异报告

> 旧版本：before.json  
> 新版本：after.json  
> 本报告只描述结构化差异，不自动判断责任、真实性或法律效力。

## 先看这一页

- 顶层字段变化：1
- 来源：新增 1，移除 0，修改 0
- 问题：新增 0，移除 0，修改 1
- 沟通：新增 1，移除 0，修改 0
- 高风险复核项：0
- 新版校验：错误 0，警告 0

## 顶层字段变化

| 字段 | 旧值 | 新值 |
|---|---|---|
| last\_updated\_at | 2026-07-12T11:10:00\+08:00 | 2026-07-14T16:00:00\+08:00 |

## 来源变化

| 变化 | ID | 字段 | 旧值 | 新值 |
|---|---|---|---|---|
| 新增 | SRC-005 | — | — | \{"captured\_or\_received\_at": "2026-07-14T15:30:00\+08:00", "derived\_from": null, "id": "SRC-005", "kind": "inspection", "layer": "original", … |

## 问题变化

| 变化 | ID | 字段 | 旧值 | 新值 |
|---|---|---|---|---|
| 修改 | ISS-001 | status | notified | resolved |
| 修改 | ISS-001 | evidence\_gaps | 缺少同墙面全景与尺度照片；缺少专业检查结果；入住清单补充项尚未由双方确认 | — |
| 修改 | ISS-001 | next\_actions | 在安全前提下补拍房间全景、窗框位置关系和带尺度细节；保存对方书面回复和检查预约信息；检查后以同角度复拍并更新问题状态 | 保留维修完成记录、旧版案件和复查材料；若状态再次变化则重新打开问题 |
| 修改 | ISS-001 | evidence\_coverage | \{"baseline": "partial", "closure": "missing", "current\_state": "confirmed", "itemization": "not-applicable", "notice": "confirmed", "time\_a… | \{"baseline": "partial", "closure": "confirmed", "current\_state": "confirmed", "itemization": "not-applicable", "notice": "confirmed", "time… |
| 修改 | ISS-001 | closure\_evidence\_refs | — | SRC-005 |
| 修改 | ISS-001 | closed\_at | — | 2026-07-14T16:00:00\+08:00 |

## 沟通变化

| 变化 | ID | 字段 | 旧值 | 新值 |
|---|---|---|---|---|
| 新增 | COM-002 | — | — | \{"channel": "onsite-record", "date": "2026-07-14T15:30:00\+08:00", "direction": "meeting", "id": "COM-002", "source\_ref": "SRC-005", "summar… |

## 复核提醒

- 未发现需要额外人工复核的高风险变化；仍应核对新增材料原件和最终报告。

## 校验变化

| 版本 | 错误 | 警告 | 总计 |
|---|---:|---:|---:|
| 旧版 | 0 | 0 | 0 |
| 新版 | 0 | 0 | 0 |

---

更新原则：保留旧版；新材料使用新来源 ID；只更新受影响条目；关闭问题需要依据；分享权限变化需重新确认。
