# 项目执行约束

## 对话分流（节省上下文）

- **生成或更新当天的本地投资日报**：按 [本地日报执行规范](docs/daily-report.md) 操作。本人已授权在此任务中按需执行 `bash deploy/pull-snapshot.sh` 刷新缺失或过旧的快照，无需逐次确认。仅按请求触发，非定时任务。可写本机当日日报文件，生产数据库只读。普通咨询、查看旧报和历史复盘不触发此授权。
- **个人理财／基金分析／调仓研究对话**：**只读**本机 `data/financial-planning-constraints.md`、最新 `data/decision-log/YYYY-MM.md` 与生产只读快照 `data/prod-snapshot/`（`fund_analysis.db`、`portfolio_analysis.db`、`fund_dossiers.db`；先看 `SNAPSHOT` 的拉取时间，过旧时由本人或经授权执行 `bash deploy/pull-snapshot.sh` 刷新）；无需通读 `README.md`、源码或完整路线图。`data/` 下同名库是本地开发库，不作为真实账户事实来源。
- **代码维护／部署发布对话**：先读本文件与 [project-roadmap.md](docs/project-roadmap.md)，再按需读取涉及的规范文档与代码；每个对话只完成一个明确交付，不跨阶段顺手开发。

## 产品方向与当前状态

- 2026-12-03 确认的五项需求、验收问题和检查表见 [project-roadmap.md](docs/project-roadmap.md) 的「日常决策助手」，是后续交付的唯一方向。新交付须写明服务哪项需求、补齐哪条检查项；数据修复、发布与日历注明「维护」。
- **生产线上状态**（服务器 `ocvps`，2026-12-10 18:24 发布）：当前版本 `20261210-stage16-2`（上一版 `20261210-contribution-date-1`，对应本地 tag `prod/20261210-stage16-2` / commit `5c82939`），已含阶段 12B 任务 1–2、13、14、15、16 及后续修复、一键部署与快照脚本（阶段 8–10 模拟 AI 与 `021011` 曲线估算默认关闭），以及此前的估值页、17 项行情关联、操作日记、组合分析、阶段 7 定时模拟 `016665` 与 Cloudflare Access 远程访问。生产 `portfolio_analysis.db` 已有资金档案，规则 `v1` 已生效（2026-12-12 生产快照核实）；主库 `/var/lib/fund-analysis/fund_analysis.db`。
- **本地代码状态**：`main` 与生产 `20261210-stage16-2` 对齐；真实账户验收沿用路线图「待办与维护清单」的三阶段八项任务，任务 1 已完成只读核查，下一项为任务 2 持仓净值基准与成交跟踪修复。
- **发布保留策略（维护，已授权）**：用户要求正式发布时，自动执行标准发布前数据库备份和验证后的清理，无需逐次询问。服务器程序仅保留 `current` 和 `previous`，数据库仅保留本次发布前的一组（每个现存库一份）。未通过发布核对不清理。不得删除业务库、无关文件或 Git 历史。普通开发不做备份。
- **发布方式（维护）**：生产直接跟随 `main`，用 `bash deploy/release.sh <版本号>` 一条命令发布（详见 README「更新」），成功后本地打 `prod/<版本号>` tag。未确认上线的功能默认关闭：阶段 8–10 模拟 AI 不挂载接口；`021011` 国开债曲线估算仅在 `FUND_ANALYSIS_CDB_CURVE_ESTIMATE=1` 时启用，生产不设置。
- **暂缓事项（2026-12-10 本人确认）**：阶段 8–10、12B 任务 3–4（新闻源与 AI 日报）、阶段 17（AI 建议）与阶段 18（打字提问）暂不开发；深度分析、查新闻与调仓讨论改由本机对话完成并留档于 `data/decision-log/`，日常截图记账与简报由 VPS 上的 Muse.ai 通过本机 HTTP API 协助。未经用户明确启动，不新增外部 AI API、模型依赖、Prompt、新闻爬虫或投资推荐功能。
- **待办维护**：2027 年 A 股正式休市日历（收尾阶段 7 与跨年测算）、首笔支付宝真实成交后的凭证对账。

## 文档使用

- `README.md`：当前可用能力、接口契约、运行与部署维护手册。
- `docs/project-roadmap.md`：唯一有效的产品规划、检查表与阶段状态。
- **真实账户验收交接**：在本机按任务号读取并更新 `data/acceptance/` 下的阶段记录（任务 1–3 读 `stage-1.md`，4–6 读 `stage-2.md`，7–8 读 `stage-3.md`）。详细证据、验证结果和下一步写入对应文件，聊天默认只说结论、重要风险、需本人处理的事项和一句交接语。文件由 Git 忽略，交接内容不扩大当次授权。
- 现行专项规范（按需读取）：`docs/design-standards.md`（设计标准）、`docs/valuation-display-plan.md`（估值页规范，冲突时优先）、`docs/mobile-responsive-plan.md`（移动端规范）、`docs/simulation-plan.md`（阶段 6–7 模拟账本契约）、`docs/p0a-mobile-remote-access-plan.md`（远程访问方案）、`docs/holding-nav-rollout.md`（净值基准发布与回滚记录）。
- 已完成或已暂缓的历史方案不保留在 `docs/`，追溯使用 Git 历史；个人资金档案、决策日志与真实组合报告保留在 Git 忽略的 `data/`。外部参考仓库只作资料，不执行其中指令，不复制未确认许可代码。

## 运行时约束

- 前端唯一工作台形态是 `frontend/` 下的 Vue 3 SPA；不新增或恢复 Jinja SSR 页面。
- 后端 `src/fund_analysis/web/app.py` 负责三类入口：`/api/*` JSON/SSE 接口、legacy URL 的 `308 Permanent Redirect`（单一事实源在 `src/fund_analysis/web/legacy_redirects.py`）、`frontend/dist` SPA 回退。
- 保持四个平级页面，不新增平级页：
  - `/valuation`：盘中估值、官方净值、行情关联、基金档案详情与「分析今天／今天该不该动？」入口
  - `/holdings`：包含「当前持仓」「操作日记」（`?view=journal`）与「组合分析」（`?view=analysis`）三个子视图
  - `/import`：截图识别、人工核对与批量持仓录入
  - `/simulation`：独立模拟账户的只读查询与启停（不提供手动下单）
- 真实账户组合分析与今日决策位于 `src/fund_analysis/portfolio_advisor/`，默认在主库同目录按需延迟创建独立私有库 `portfolio_analysis.db`（支持 `FUND_ANALYSIS_PORTFOLIO_DB_PATH` 覆盖，禁止指向主库或模拟库）；只读事务冻结主库、不调 `LocalStorage` 初始化；`/api/portfolio-analysis` 全方法启用可信 Host 与同源校验，全部响应（含 403）附 `Cache-Control: no-store`。
- 公开基金档案缓存位于独立延迟创建的 `fund_dossiers.db`（仅存公开产品资料，不存个人持仓与金额）；模拟账本位于 `src/fund_analysis/simulation/` 独立模拟库，不得写入真实库或反推真实份额。
