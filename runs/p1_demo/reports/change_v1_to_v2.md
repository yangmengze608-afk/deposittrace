# demo-deposittrace 版本差异报告

> 旧版本：case\_v1.json  
> 新版本：case\_v2.json  
> 本报告只描述结构化差异，不自动判断责任、真实性或法律效力。

## 先看这一页

- 顶层字段变化：1
- 来源：新增 1，移除 0，修改 0
- 问题：新增 0，移除 0，修改 1
- 沟通：新增 0，移除 0，修改 0
- 高风险复核项：0
- 新版校验：错误 0，警告 0

## 顶层字段变化

| 字段 | 旧值 | 新值 |
|---|---|---|
| last\_updated\_at | 2026-03-01T21:00:00\+08:00 | 2026-11-29T11:14:13\+08:00 |

## 来源变化

| 变化 | ID | 字段 | 旧值 | 新值 |
|---|---|---|---|---|
| 新增 | SRC-105 | — | — | \{"captured\_or\_received\_at": "2026-11-29T11:14:13\+08:00", "derived\_from": null, "id": "SRC-105", "kind": "receipt", "layer": "original", "no… |

## 问题变化

| 变化 | ID | 字段 | 旧值 | 新值 |
|---|---|---|---|---|
| 修改 | ISS-002 | source\_refs | SRC-001；SRC-002；SRC-003 | SRC-001；SRC-002；SRC-003；SRC-105 |
| 修改 | ISS-002 | evidence\_gaps | 缺少实际付款凭证（收据或发票） | — |
| 修改 | ISS-002 | evidence\_coverage | \{"baseline": "confirmed", "closure": "missing", "current\_state": "confirmed", "itemization": "missing", "notice": "partial", "time\_anchor":… | \{"baseline": "confirmed", "closure": "missing", "current\_state": "confirmed", "itemization": "confirmed", "notice": "partial", "time\_anchor… |

## 沟通变化

| 变化 | ID | 字段 | 旧值 | 新值 |
|---|---|---|---|---|
| — | — | — | 无变化 | 无变化 |

## 复核提醒

- 未发现需要额外人工复核的高风险变化；仍应核对新增材料原件和最终报告。

## 校验变化

| 版本 | 错误 | 警告 | 总计 |
|---|---:|---:|---:|
| 旧版 | 0 | 0 | 0 |
| 新版 | 0 | 0 | 0 |

---

更新原则：保留旧版；新材料使用新来源 ID；只更新受影响条目；关闭问题需要依据；分享权限变化需重新确认。
