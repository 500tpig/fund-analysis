# 阶段 7 收尾核对（2026-11-05）

状态：P0-A 核心验收通过，阶段 7 仅剩 2027 年日历。新 Cookie 与同一标签的会话撤销效果已实测；
A 股正式安排尚未取得，未启用 2027 年日历。默认 24 小时自然到期仍为原方案的非阻塞观察项。
本轮仅处理阶段 7，不启动 AI 或后续阶段，不修改运行时代码，不部署或改变模拟策略。

## 会话与 Cookie

- 17:54:35 北京时间，已登录浏览器同源读取 `/api/simulation/accounts` 返回 200、JSON、无重定向。
  旧 `CF_Authorization` 属性为 `SameSite=None`、`HttpOnly=false`、`Secure=true`、`Path=/`，页面脚本可见该 Cookie。
  [浏览器基线](browser-before.json)仅保存属性和令牌 SHA-256，不保存令牌值。
  独立 HTTP 客户端复用单个 Cookie 时未通过 200 前置断言，未作为会话失效判断；上述通过证据来自原浏览器同源请求。
- 用户已授权将 `fund-analysis` 应用改为 `SameSite=Lax`、启用 `HttpOnly`，并确认保存。
  [控制台截图](cookie-settings.png)显示这两项正确；绑定 Cookie、强制路径保持关闭，即时重定向保持开启。
  用户重新登录后，本方经授权读取其现有 Chrome 模拟页的 DevTools Cookie 表格，
  确认新值为 `SameSite=Lax`、`HttpOnly=true`、`Secure=true`，路径 `/`，到期时间为 11-06 10:37:56 UTC。
  该结论来自实际签发值，非控制台配置推断；见 [新 Cookie 核验](browser-after.json)。
- 当前应用列表共 1 项，行菜单只有编辑、复制、复制 JSON／cURL 与删除，没有应用级撤销入口。
  用户已同意使用「团队和资源 → 用户 → 操作 → 撤销」；其范围为所选用户在该账户下全部 Access 应用的会话。
  用户已在该用户的操作菜单点击「吊销」并确认完成；旧模拟标签已关闭，撤销后 API 拒绝与页面表现未实测。
  首次操作不作为 C3 通过证据，不把正常登出、保存 Cookie 配置或空浏览器的匿名跳转代替原页测试。
- 检查原独立浏览器时，工具返回新启动的空白会话，原登录上下文已丢失；未执行账户读取，随即关闭该空白会话。
  用户随后确认原模拟页已关闭。用户重登录后授权本方直接检查现有 Chrome 模拟标签，本方不再新开浏览器或标签。
- 第二轮保留同一模拟标签，用户再次在控制台吊销该用户会话，本方切回原标签并点击「重新读取模拟账户」。
  原页显示 `Failed to fetch`，保留原账户数据；重载同一标签后，窗口标题为 `Sign in ・ Cloudflare Access`，
  目标主机为 `500tpig.cloudflareaccess.com`。满足原方案 C3 的「请求失败，重载进入登录流程」，判定通过。
  本轮未捕获具体 HTTP 状态码，不按 UI 错误推断为 401 或 403；见 [撤销实测](revocation-check.json)。
  第一次吊销后的正常收码与重新登录也已由用户确认并提供模拟页截图；无需为 C3 再增加一轮登录操作。
  用户随后再次完成登录，本方只读确认同一模拟标签已恢复，显示「运行中」与账户数值，无 `Failed to fetch`。

官方依据：[Cookie 设置](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/#cookie-settings)、
[会话撤销](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/session-management/#revoke-user-sessions)。
文档给出的应用级 Edit → Revoke existing tokens 与本次截图不一致，不据此继续猜测菜单位置。

## 2027 年交易日历

| 市场 | 已读取的正式资料 | 本次结论 |
| --- | --- | --- |
| 美国 | [NYSE 2025–2027 日历公告](https://ir.theice.com/press/news-details/2024/NYSE-Group-Announces-2025-2026-and-2027-Holiday-and-Early-Closings-Calendar/default.aspx)，2024-11-08 | 2027 年 10 个整日休市日及 11-26 提前收市已核对 |
| 香港 | [HKEX CT/077/26](https://www.hkex.com.hk/Services/Circulars-and-Notices/Participant-and-Members-Circulars/SEHK/2026/SEHK_CT_077_2026Jun01162846?sc_lang=en)，2026-06-01 | 2027 年 13 个工作日休市日及 02-05、12-24、12-31 半日市已核对 |
| 中国 A 股 | [上交所休市公告列表](https://www.sse.com.cn/disclosure/dealinstruc/closed/list/)、[2026 年全年安排](https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20251222_10802510.shtml) | 本次取得的全年安排为 2026 年，列表最新为 2026-09-17 的中秋、国庆公告；尚未取得 2027 年正式安排 |

通过 SourceMux 检索并读取正文，休市日期与抓取正文 SHA-256 见 [日历来源记录](calendar-sources.json)。
深交所检索返回公司披露 PDF 等弱匹配，未据其标题推断 2027 年交易日。
「尚未取得」是本次证据边界，不声称已穷尽所有公告渠道。

`src/fund_analysis/trading_calendar.py` 的三个市场共用 `SUPPORTED_CALENDAR_YEARS`，仍保持 `{2025, 2026}`。
仅有美股、港股资料时不能把 2027 年整体标为可用；本轮未加部分日历、临时工作日推断或依赖。
未覆盖年份继续显式报错，确认或到账日跨年时按 `calendar_unknown` 拒绝新增申请。
上述半日市属于公告核对范围，本轮未扩展现有整日开闭市模型。

## 生产只读基线与本地验证

[生产基线](production-before.json)采于 17:53:46 北京时间：`current=20261103-nav-profit-1`，主库、模拟库完整性均为 `ok`、inode 不同。
Web、采集 timer、模拟 timer、cloudflared 均 active/enabled；真实持仓 23 行、交易 11 行，仅保存摘要指纹。
模拟账户 `active/version=3`，两笔已结算订单、11-04 订单待净值；现金 198500.00、冻结 500.00、份额 442.18。
[验收后摘要](production-after.json)采于 18:53:23；[前后对比](production-comparison.json)确认：

- 模拟库 11 张业务表逐表行数与指纹相同，账户仍为 `active/version=3`，没有因吊销而暂停策略。
  订单、批次、运行、账本、幂等记录、规则与策略均未变。
- 发布版本、隧道配置指纹与四项服务状态未变；真实交易表 11 行及指纹相同。
- 真实持仓仍为 23 行，全表指纹发生变化，不能记为「整个验收时段持仓不变」。
  [后台更新证据](holding-nav-background.json)显示，16 只有效基准持仓的 `updated_at` 集中于 18:00:02–18:00:26，
  与 18:00 自动采集记录一致，当前金额均匹配对应最新净值日记录。`apply_nav_history` 会更新该时间戳，
  这与已上线的持仓净值更新路径相符；验收前未单独留存排除时间戳的财务指纹，因此不声称已证明仅时间戳变化。

本轮本方只做模拟页读取、重载与生产只读查询；未触发持仓编辑、行情刷新、生产下单、结算、重启或日历发布。
后台 timer 正常运行，未为会话验收停止采集或模拟调度。

本地命令通过，共 98 项，见 [测试结果](tests-targeted.log)：

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:tests .venv/bin/python -m unittest \
  tests.test_trading_calendar tests.test_collection tests.test_nav_status \
  tests.test_write_origin tests.test_simulation_strategy -q
```

首次执行 `PYTHONPATH=src` 时，`test_collection` 因 `test_web_api` 无法导入而失败；
更正测试查找路径后通过，未因此修改代码。原输出保留为 [首次命令错误](tests-initial-import-error.log)。
## 尚未完成

1. 取得 A 股 2027 年正式安排后补齐日历，验证跨年与相关调用方，再按授权发布。
2. 全部满足后迁移稳定契约、移除阶段 6–7 一次性方案；当前仍保留方案，阶段 7 不标完成。

非阻塞观察：C4 的 24 小时自然到期未实测；本轮未重跑真机、全量测试、前端构建或备份恢复演练，
也未扩展会话错误处理或前端登录功能。
