# 半日市与提前收市日历核验（2026-12-08）

状态：2025–2026 年港股与美股半日市／提前收市日已按交易所正式公告核验并留证；2027 年不录入代码（继续报年份未覆盖）。
本轮不修改 `is_trading_day()` 及既有全天休市日集合，不调整采集窗口 `collection_slot()`，不修改前端，不发布或登录生产。

## 公告来源与核验结果

所有原文于 `2026-12-08 18:18–18:19`（北京时间）通过 SourceMux（`Firecrawl Scrape`）读取并计算正文 SHA-256，结构化记录见 [half-day-sources.json](half-day-sources.json)。

| 市场 | 正式公告／规则来源 | 发布日期 | 读取时间（北京时间） | 核验结论（仅录入 2025–2026） |
| --- | --- | --- | --- | --- |
| 香港 (`HK_STOCK`) | [HKEX CT/063/24（2025 年休市安排）](https://www.hkex.com.hk/-/media/HKEX-Market/Services/Circulars-and-Notices/Participant-and-Members-Circulars/SEHK/2024/ce_SEHK_CT_063_2024.pdf) | 2024-05-17 | 2026-12-08 18:19 | 2025 年半日市：`2025-01-28`（农历新年前夕）、`2025-12-24`（圣诞节前夕）、`2025-12-31`（元旦前夕），仅上午盘且为非交收日 |
| 香港 (`HK_STOCK`) | [HKEX CT/075/25（2026 年休市安排）](https://www.hkex.com.hk/Services/Circulars-and-Notices/Participant-and-Members-Circulars/SEHK/2025/SEHK_CT_075_2025?sc_lang=en) | 2025-06-02 | 2026-12-08 18:19 | 2026 年半日市：`2026-02-16`（农历新年前夕）、`2026-12-24`（圣诞节前夕）、`2026-12-31`（元旦前夕），仅上午盘且为非交收日 |
| 香港 (`HK_STOCK`) | [HKEX 证券市场交易时间](https://www.hkex.com.hk/Services/Trading-hours-and-Severe-Weather-Arrangements/Trading-Hours/Securities-Market?sc_lang=en) | 2018-08-20（页面更新） | 2026-12-08 18:19 | 常规连续交易 `09:30–12:00`、`13:00–16:00`（收市竞价 `16:00–16:08/16:10`）；半日市连续交易 `09:30–12:00`，无延续早市和午市（收市竞价 `12:00–12:08/12:10`） |
| 美国 (`US_STOCK`) | [NYSE 2025–2027 休市与提前收市公告](https://ir.theice.com/press/news-details/2024/NYSE-Group-Announces-2025-2026-and-2027-Holiday-and-Early-Closings-Calendar/default.aspx) | 2024-11-08 | 2026-12-08 18:18 | 现金股票市场美东时间 `13:00`（1:00 p.m. ET）提前收市：2025 年为 `2025-07-03`、`2025-11-28`、`2025-12-24`；2026 年为 `2026-11-27`、`2026-12-24`（`2027-11-26` 暂不录入） |
| 中国 A 股 (`CN_STOCK`) | 沿用 2025–2026 常规规则（见 `docs/evidence/stage7-closeout-20261105/calendar-sources.json`） | — | — | 无常规半日市，交易日常规收盘 `15:00`（北京时间） |

## 关键口径与边界说明

1. **收盘时刻口径**：现有 `market_quotes.py` 对常规港股交易日采用连续交易结束时刻 `16:00`（未将 `16:00–16:10` 收市竞价计入「交易中」），半日市保持一致采用 `12:00`（无 `12:00–13:00` 午间休市）。美股常规 `16:00`、提前收市 `13:00`（美东时间 `America/New_York`）。
2. **`close_time_unverified` 机制**：2025–2026 年常规潜在半日市均已通过上述正式公告核验，当前未核实列表为空；`trading_calendar.py` 与 `market_quotes.py` 已内置 `close_time_unverified` 状态机，后续年份若存在尚未取得公告的潜在半日市，过了候选收盘时刻至常规收盘时刻前显示 `("unknown", "收盘时间待核实")`，不显示「交易中」，也不报陈旧。
3. **非本轮改动观察**：核对 `HKEX CT/075/25` 原文时发现，港交所 2026 年全天休市日包含 `2026-04-07`（复活节星期一翌日）与 `2026-06-19`（端午节），且未列 `2026-10-02` 与 `2026-12-28`，与现有 `HK_STOCK_HOLIDAYS` 存在差异。按本次维护边界不修改 `is_trading_day()` 及各全天休市集合，记录于此供后续单独核修。
