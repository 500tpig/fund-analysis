# Fund Valuation

本地优先的基金估值工具，包含四个页面：

- `估值`：查看第三方盘中估值、官方净值、估算收益和数据新鲜度；曲线支持手机轻触与横向拖动读点，
  读数条可在详情内滚动吸顶。
- `持仓`：管理持仓；内置「操作日记」（`/holdings?view=journal`）按基金查阅已确认交易及历史净值打点，
  内置「组合分析」（`/holdings?view=analysis`）结合个人资金底线与公开资料复算现金与行动方案。
- `录入`：从持仓截图识别候选，人工核对后批量写入。
- `模拟`：查看独立模拟账户的资金、持仓、订单、固定策略运行记录与费用后指标，
  并可暂停或恢复新增买入（不提供手动下单）。

工作台默认使用浅色。桌面侧栏和手机页头可切换深浅外观，浏览器会记住选择，并在同源标签页之间同步。

生产环境提供估值、持仓、操作日记、真实账户组合分析（本地规则替身）、截图录入与固定策略模拟。
模拟账户的 AI 解释、新闻候选和策略对照（阶段 8–10）仍在本地隔离验收，未发布生产。
实际申赎由本人在支付宝执行。
固定策略调度已部署服务器（2026-10-18）：模拟 timer 每 5 分钟运行 `simulation tick`，生产白名单
当前只有 016665（天弘全球高端制造混合(QDII)C），每周三 14:00 按 500.00 元模拟买入，首个周期
2026-10-21 已于 2026-10-28 复算通过（7.5 通过）；生产手机查看、暂停／恢复与 P0-A 核心验收均通过，
阶段 7 仅剩 2027 年日历（[11-05 收尾记录](docs/evidence/stage7-closeout-20261105/README.md)）。
后续产品阶段与待验项见 [项目路线](docs/project-roadmap.md)。

## 环境

- Python 3.11+
- Node.js 20+
- pnpm 10+

## 安装

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -e .

pnpm --dir frontend install
pnpm --dir frontend build
```

## 个人已确认操作日记

打开 `/holdings?view=journal`，选择「新增日记」，按渠道凭证填写基金代码、含份额类别的名称和买卖方向。
买入填写含费实付额，卖出款实际到账后可在「修正」中补记净到账额。确认份额按凭证抄录。
金额与份额使用十进制字符串，分别最多 2 位和 4 位小数。理由和标签可以事后补写，详情保留创建及更新时间。

申请日、净值归属日、确认日和卖出到账日均可留空。填写归属日时须同时填写脱敏凭证摘录。
在详情打开「历史单位净值」，轻触标记即可查看该笔操作，同日多笔可逐条选择。
图取该基金代码对应的官方历史单位净值，只在有凭证的归属日与行情日期相等时标记。缺少当日净值时可继续查看和编辑日记。

日记保存在主 SQLite 的 `personal_operations` 表，按基金代码和名称快照查找，清仓后仍可访问。
`GET /api/personal-operations` 可按 `code` 筛选，`POST` 新增。修正用 `PUT /api/personal-operations/{id}` 提交整笔事实及
`expected_updated_at`，删除用同路径的 `DELETE` 和同名查询参数。版本已过期返回 `409`，需重新打开最新记录。
`GET /api/funds/{code}/unit-nav-history` 接受 `start` 和 `end` 两个日期，只读取行情。增删改日记的写入范围限于日记表。

### 成交对账与建议跟踪

从「今日决策」的原建议点「按凭证记录成交」，日记会带入建议和基金。按凭证补记申请金额或赎回毛额、费用、确认净值、凭证号，以及「按建议／部分按建议／未按建议」和理由。同一条建议可登记多笔成交，每个凭证号只登记一次。日记详情的「查看对账与跟踪」和今日决策中的对应入口共用结果，可查原建议与实际金额、费用、确认及到账日期、预计现金最低点、操作次数和累计费用。

没有关联建议时，填写凭证号后选择「独立操作」并记录真实理由。日记沿用 `execution=different`，`decision_id` 与 `decision_action` 留空。只有已关联建议时，`different` 才显示为「未按建议」。更改建议编号后需重新选择执行情况。跟踪先列出缺少的依据，没有净值观测日时保留已知现金数据，隐藏收益表。

在「资金与条件」设置「操作日记接账日」。手填已用预算和已确认批次只填接账日前记录。接账日及以后确认的买入凭证按一次性新增、月度额外追加或正常定投记账，月度追加按申请扣款月归属。原先手填的在途事件，从日记选择对应的现金事件。同笔申购已计入渠道在途汇总时一并勾选。现金收付和起点核对在同一天时，按凭证实际情况确认起点余额是否已包含这笔收付。发生真实持仓变动后，仍通过原有持仓流程核对份额和金额。

跟踪按相同的官方净值观察期复算原建议、实际做法和「维持现状」的费用后收益及最大回撤。建议没有关联的成交也可查看单笔对照。旧建议可关联凭证，缺冻结期初数据时会注明无法完整复算。净值序列缺失、归属日无法核对或遇到分红、拆分时，结果止于可核对的部分。日记与跟踪接口采用同源校验及 `Cache-Control: no-store`，查看跟踪不会修改持仓、现金档案或模拟账户。

## 真实组合分析

打开 `/holdings?view=analysis`，先在「资金与条件」抽屉填写可用现金起点、现金底线、收付／在途事件（工资与生活费支持按月重复，保存时固定生效日与每月发生日，按已结清日期从下一期开始计算，仍未结清的旧款项按单次事件登记）、现有定投及支付宝核对条件，再手动点击「生成分析」或「重新分析」。页面首屏优先显示资金核对状态，报告过期后只保留可展开的原摘要和历史明细。下方展示「资金底账与压力测试」（即使不填买入候选，也直接输出当前最多可投、本月还能追加与共用余量联动、最早有安全余量交易日参考与 15:00 截点／确认日参考、36 个月逐日跑道、正常／仅工资晚到／仅赎回晚到／赎回未到／组合压力五情景对照与逐日余额明细）、行动核对、同一快照方案对照、市场与组合关系、逐只持仓建议、同类公开对比、缺口及冻结证据清单。

- **接口契约**：真实组合分析使用 `/api/portfolio-analysis` 下的 5 个端点：
  - `GET /api/portfolio-analysis/profile`、`PUT /api/portfolio-analysis/profile`（带 `expected_updated_at` 乐观锁；向后兼容旧版不含按月重复与 `redemption_delay_days` 的档案）
  - `GET /api/portfolio-analysis/reports`、`POST /api/portfolio-analysis/reports`（强制 `Idempotency-Key`，同键重试返回同一份冻结报告；交易日 15:00 前有效期截断至当日北京时间 15:00）、`GET /api/portfolio-analysis/reports/{report_id}`
  - 整个前缀的全方法启用可信 Host 与同源校验（浏览器同源 GET 凭 `Sec-Fetch-Site: same-origin` 通过，无需强制 `Origin`），全部响应（含 403）附 `Cache-Control: no-store`。
- **存储与隔离**：默认在配置主库同目录创建独立私有库 `portfolio_analysis.db`（本地 `data/portfolio_analysis.db`，生产 `/var/lib/fund-analysis/portfolio_analysis.db`），支持 `FUND_ANALYSIS_PORTFOLIO_DB_PATH` 覆盖，禁止与主库或模拟库同路径。启动和首次 `GET` 不创建文件，首次保存档案或生成报告时延迟建库。生成报告通过 SQLite 只读事务冻结主库快照，不执行 `LocalStorage` 初始化，不写入真实持仓与模拟库。
- **公开资料模式与本地替身**：模型输入仅包含独立公开候选池与公开市场／规则证据；真实持仓、金额、资金、操作日记及支付宝核对条件全部留在私有后端，由确定性 `Decimal` 引擎完成现金流、五情景压力硬上限、保留线、36 个月跑道与方案复算（2027 年正式休市日历取得前，跨年定投按频率保守估扣并标明假设，跨年交易日／确认日标为待核对）。当前运行零费用进程内本地规则替身，页面明确标明来源；模型超时、失败或校验未通过时仍完整保留后端现金测算与方案对照。
- **脱敏隔离预览**：运行 `PYTHONPATH=src:tests .venv/bin/python -m portfolio_analysis_fixture --port 8769`（可加 `--profile stage13` 预览无买入候选的五情景现金底账脱敏算例，或加 `--mode fail` 验证模型失败降级），在临时目录启动脱敏算例服务，不触碰 `data/` 下真实库。

## 今日决策

从估值页顶部或「持仓 → 组合分析」点击「今天该不该动？」。首次使用在「规则管理」核对纪律和策略，填写理由并确认首版规则。在「资金与条件」核对当日可用现金、未清流水、现有定投和支付宝交易条件。零费减仓只按已核对且满 7 天的零费可卖份额测算。未计入持仓的在途申购填写在渠道条件中，与已用预算分开核对。

结论给出今日首项、金额及复核条件，展开后可查看五情景现金、候选方案、净值日、行情和出处。超过交易截止、额度已用完或资金暂不足时显示复核日期。资金、渠道、份额或日历资料不全时显示待核对项。真实申赎仍由本人在支付宝确认。

现金核对日须与北京时间报告日一致。日期不符或有未核对的旧流水时，组合分析先列出核对事项，金额仅供参考，今日决策显示复核日期和原因。旧流水请到「持仓 → 组合分析 → 资金底账」逐笔核对。快捷核对须先读到资金档案，读取失败时不能提交空档案。

持仓合计只统计持仓表内的基金和现金。资金底账使用单独核对的可用余额。组合分析的一次性上限与本月追加上限共用五情景压力下的现金余量，不能直接相加。展开「五情景压力表与逐日资金流水」可查看合计上限以及用足其中一项后另一项的剩余额度。今日决策还受生效规则、策略预算与在途占用限制。

规则修改保留版本和理由。冷静期内提交的修改先待生效，期满后本人再次确认。旧答案保留当时的规则版本和证据。重新保存资金档案、生效规则版本变动或建议到期后，回看旧答案会显示已过期。整体基金亏损约 50% 的人工复评口径仍待本人确认。

今日决策与规则记录保存在按需创建的 `portfolio_analysis.db`。接口位于 `/api/portfolio-analysis/decision`，沿用可信 Host、同源校验及 `no-store`。生成决策需要 `Idempotency-Key`。计算只读主库与公开基金档案缓存。

## 分析今天

在 `/valuation` 点击「分析今天」生成全部基金持仓的日报。手机入口在汇总与行情之间，桌面入口在页头。抽屉内可通过「选择基金」重选范围，也可在单只基金详情用「分析这只」直达。报告显示北京时间快照、带交易日与报价时间的行情、已知的基金关联和净值披露清单。市场原因区明确标注新闻源尚未接入，汇率中间价仅使用生成时库内的最新记录。

「历史报告」保留原快照。「事后对照」读取后来披露的官方净值，单日核对要求目标净值日、前一净值日和交易日跨度吻合。基准待确认时用库内相邻净值观测推断日期，不计算已核对收益金额。跨多个交易日、日历与实际净值日不符或披露规则未知时，只列后续结果及可得的跨度。生成时已披露的结果直接留在原报告。

- `GET /api/portfolio-analysis/daily-brief/reports` 列出历史。带报告 ID 的同路径 `GET` 返回原报告与实时只读的 `post_hoc_check`。
- 同路径 `POST` 生成报告。省略 `fund_codes` 或传 `null` 时分析全部持仓，传非空代码列表时分析所选持仓。必须带 `Idempotency-Key`，同键同选项返回原报告，同键更换选项返回 409。
- 全方法沿用可信 Host 与同源校验，所有响应附 `Cache-Control: no-store`。日报存入独立私有库 `portfolio_analysis.db` 的 `daily_brief_reports`，首次生成时才需要写入。真实持仓主库只读，模拟库不参与，运行无需资金档案、新闻服务或模型。

## 公开日线缓存（维护，需求 1、2 / A6、A7）

市场历史趋势、基金历史业绩和组合相关性按需共用主库同目录的 `history_cache.db`。首次查日线时创建，仅保存公开日线及查询进度。盘中分时、持仓金额、个人收益和相关系数不写入该库。原有主库历史表与基金档案的分红再投资复权计算保持原样。

- 已覆盖请求区间及最近应有数据日时直接读库。扩大区间时前补，新交易日尾补并复核边界点。部分上游（如基金走势 JS）仍需下载完整文件。切换净值口径时重新查询整个窗口，禁止混拼累计与单位净值。
- 指数按所在市场收盘时间判断。基金参考主库官方净值日及披露规则。未追上目标日或有缓存但刷新失败时，同一范围 15 分钟内复用上次结果，新净值日或目标日变化可提前触发查询。没有后台轮询。
- 刷新失败时按实际覆盖日期返回区间内的已有点，曲线接口沿用 `warnings`，组合相关性在 `basis.note` 标记沿用缓存的只数。主序列完全无可用点时曲线接口返回 502，相关性仍按单只失败处理。停止服务后可移除日线缓存库，后续按需重新获取。

## 基金档案与查基金

在 `/valuation` 点击持仓基金，或输入至少 2 个字符按代码、名称查找全市场基金，即可进入全屏阅读模式。
宽度达到 960 px 且有匹配持仓时，左侧保留按当前条件筛选和排序的持仓列表，右侧可放大。窄屏只显示详情。
使用上一只、下一只或左右方向键切换基金。曲线获得焦点时，方向键移动读数。退出后回到原列表位置。

「走势概览」按实际点位日期标注分时估值和回放。已核实的境内股票、指数与混合基金在 A 股时段内按上午和下午分段，跨日及海外分时保留原时间轴。关联行情区分交易日和北京时间。
「收益核对」按收益归属日区分今日、最近核对和历史导入，截图日期只说明来源。下方另列净值基准与历史测算。
「基金档案」提供以下资料。

- **按基金类型区分的核心指标**：指数基金展示年化运作费、跟踪误差、最新规模、标的指数与目标 ETF；主动基金展示现任基金经理任职年限与回报、近 2–4 期季报行业风格稳定性及相对基准超额边界说明；债券基金展示基于基准与前五大重仓债的久期线索、利率债占比与债券杠杆率（明确标注公开接口未披露精确组合久期）；QDII 叠加展示汇率折算口径、申赎状态、公开单日限购与确认周期；黄金基金展示对 Au9999 现货的跟踪误差与目标黄金 ETF。
- **近 1 月至 3 年收益与最大回撤**：按官方单位净值及公告现金分红再投资复权口径复算，标明区间起止日、回撤高点／低点与是否修复，历史长度不足的区间如实标 `insufficient_history`。
- **费用与 A/C 类持有期选择**：展示管理费、托管费、销售服务费与可展开的申购／赎回分档费率；自动匹配同基金同币种 A/C 兄弟份额，用 `Decimal` 复算 7 天至 3 年的持有期总费，并可切换查看兄弟份额。A 类持续不高于 C 类时，接口提供测算范围内的起始天数。支付宝实际费率、折扣与单日限额以下单页为准。
- **季报重仓、资产配置、重叠检查与同方向比较**：展示标明报告期的资产配置、行业与地区配置口径、前十大重仓股（ETF 联接自动穿透目标 ETF 季报持仓）或前五大重仓债；实时只读核对与当前持仓的同指数、同基准及重仓重合情况，并列出同方向「加仓原基金 vs 换一只」对比表（支持在面板内搜索添加任意基金横向对比）。资料出处、已知资料日期与抓取时间可展开核对。费率页未提供资料日期时显示「未知」。
- **接口与独立缓存库**：
  - `GET /api/funds/{code}/dossier`（可选 `?compare=096001,019305`）返回完整基金档案、关联行情、持仓重叠检查与同方向比较；`GET /api/funds/compare?codes=008401,096001` 返回 2–5 只基金横向比较。两者均附 `Cache-Control: no-store`，只读读取主库持仓，不写入主库。
  - `POST /api/funds/{code}/dossier/refresh` 强制刷新单只公开档案。档案获取失败，或新结果缺少原有申购／赎回费率分档时，返回原缓存并标为 `stale_fallback`。`POST /api/funds/dossiers/sync` 批量补齐当前持仓与公开候选目录的档案缓存。写请求统一受可信 Host 与同源校验保护。
  - 公开档案缓存延迟创建于主库同目录 `fund_dossiers.db`（支持 `FUND_ANALYSIS_DOSSIER_DB_PATH` 覆盖，禁止指向主库、模拟库、组合分析库或其 SQLite 辅助文件），仅存公开产品资料，不存个人持仓、金额或现金。
  - 命令行预热：`fund-analysis sync-dossiers --db-path data/fund_analysis.db`（支持 `--dossier-db`、`--codes`、`--force`）。

## 截图录入

打开 <http://127.0.0.1:8765/import>，可从相册选择最多 5 张 JPG、PNG 或 WebP，
也可在手机端拍照或在桌面端粘贴图片。识别只生成页面内候选，修正代码、名称、金额和
可选份额后，需再次预览并确认才会写入 SQLite。

默认采用「合并更新」，未出现在截图中的持仓保持不变。切换为「替换全部」时，页面会列出
待删除持仓，并要求单独确认。批量写入使用一个 SQLite 事务，任一写入失败会整批回滚。

截图候选按代码匹配。默认仅在名称、金额或提交的可选字段有变化时更新。跳过只核对代码，
替换时也保留该代码的原持仓。跳过与删除候选不同，删除候选后该代码可能进入替换删除列表。
更新、明确重录和删除会作废已有自动净值基准。明确重录即使同额也会作废旧基准，须另凭证重建。
保留只维持原状态，不证明基准有效，不根据金额推算份额或净值日。

`POST /api/holdings/entry/preview` 与 `confirm` 使用 v2 响应。候选 `intent` 可选 `auto`（默认）、
`skip` 或 `rebuild`。预览返回原值、变更及 `preview_version`，确认须回传该版本和相同模式与候选。
持仓或基准变化、版本缺失或不匹配均返回 409，须重新预览。替换仍须确认完整删除集合。
`holdings_written` 只计新增与更新。仅保留或跳过时不触发刷新。

识图服务使用 OpenAI 兼容的 `/chat/completions` 接口，由启动进程提供以下环境变量：

```bash
export FUND_ANALYSIS_OCR_STRUCTURED_BASE_URL=https://example.invalid/v1
export FUND_ANALYSIS_OCR_STRUCTURED_API_KEY=replace-with-api-key
export FUND_ANALYSIS_OCR_STRUCTURED_MODEL=replace-with-vision-model
```

可选配置包括 `FUND_ANALYSIS_OCR_STRUCTURED_TIMEOUT`（默认 `180` 秒）和
`FUND_ANALYSIS_OCR_STRUCTURED_MAX_TOKENS`（默认 `4096`）。任一必需变量缺失时，
服务不会发送图片，并返回「未配置持仓识图服务」。截图只用于当次请求；服务端压缩为
最长边 1600 px 的 JPEG 后发送，不写入 SQLite，识别结束后关闭上传文件且不保留原图。

## 模拟账本

模拟账户使用独立 SQLite 文件，默认 `data/simulation.db`，可用 `--sim-db` 或
`FUND_ANALYSIS_SIMULATION_DB_PATH` 指定；路径指向真实库、其 WAL/SHM 文件、硬链接或符号链接时拒绝启动。
结算净值来自东财 lsjz 历史接口（单位净值 DWJZ，按基金代码与净值日精确查询，与是否持仓无关），
取不到时只读回退真实库官方净值；不读取持仓金额，也不修改真实持仓。

- 每个模拟库在创建时固定为 `fixture`（隔离样例）或 `production` 环境。生产库拒绝 fixture 规则、
  手工净值、指定时间和命令行下单；当前已导入一条已核验生产规则（016665），生产库只为它产生订单。
- 金额、份额、净值以十进制字符串存储和返回；余额由 `ledger_events` 重放得到，账本、规则和快照只追加。
- 规则按基金代码、渠道与份额类别建立不可变版本，有效区间为左闭右开。同一代码的版本必须共用渠道与份额类别，
  且不能同日生效或穿入已声明的结束日；修订须新增更晚的 `effective_from`，不修改已导入版本。
- 订单只由服务层受理（阶段 6 为 fixture 验收命令，阶段 7 为固定策略），没有 HTTP 下单接口。
  `/api/simulation` 提供账户、持仓、订单、运行记录、指标查询，以及撤单、暂停和恢复；写请求需要 `Idempotency-Key`。
- 固定策略首版只有一种：每周三北京时间 14:00、按基金代码升序、每只固定金额买入，执行窗口至 14:10（不含结束）。
  策略版本不可覆盖，修订须新增更晚的 `effective_from`。运行记录（`runs`/`run_items`）为账户 + 周期唯一，重启不重复下单。

```bash
# 隔离验收：在新的空目录里跑 C01–C16 与日期算例，逐项打印预期与实际
fund-analysis simulation acceptance --output-dir /tmp/sim-acceptance

# 在页面查看某个样例库（真实库可指向一个临时空库）
fund-analysis web --db-path /tmp/empty-main.db --simulation-db-path /tmp/sim-acceptance/C16.db

# 常用管理命令（均需 --sim-db；默认 --main-db 为 data/fund_analysis.db，仅用于防误配和只读净值）
fund-analysis simulation --sim-db data/simulation.db init            # 新库默认 production，幂等初始化 200,000 元
fund-analysis simulation --sim-db data/simulation.db show --account <id>
fund-analysis simulation --sim-db data/simulation.db settle --account <id>
fund-analysis simulation --sim-db data/simulation.db verify          # 账本重放核对
fund-analysis simulation --sim-db data/simulation.db backup --target data/backups/sim-<时间>.db
fund-analysis simulation --sim-db data/simulation.db restore --backup <备份> --target <新路径>
fund-analysis simulation --sim-db data/simulation.db archive --account <id> --confirm <id> --operator <名字> --reason <原因>
```

固定策略与调度命令（阶段 7 已实现并部署，模拟 timer 已启用）：

```bash
# 导入固定策略版本（fixture 库用 --fixture；生产库只接受已核验规则对应的 --file）
fund-analysis simulation --sim-db data/simulation.db strategy-import --account <id> --effective-from 2026-10-21 --fixture

# 手动处理到期周期：窗口内受理，窗口已过补记 missed；显式 --at 仅 fixture 库可用
fund-analysis simulation --sim-db data/simulation.db run-cycle --account <id> --at 2026-10-21T14:05:00+08:00

# 每日调度入口：结算检查与 23:30 日终快照；生产库不传 --at，取服务端时钟
fund-analysis simulation --sim-db data/simulation.db tick

fund-analysis simulation --sim-db data/simulation.db runs --account <id>       # 运行记录
fund-analysis simulation --sim-db data/simulation.db run --run <run_id>        # 单次运行详情
fund-analysis simulation --sim-db data/simulation.db metrics --account <id>    # 费用后指标
```

`deploy/systemd/fund-analysis-simulation.{service,timer}` 已安装并启用（2026-10-18），
渠道规则核验与 P0-B 采集与备份恢复证据已就绪；未导入规则的基金仍会记录 `rule_incomplete` 跳过。

备份通过 SQLite backup 生成并做完整性检查与账本重放，目标已存在时拒绝。恢复只写入尚不存在的新路径，
恢复后所有未归档账户保持暂停；替换正在使用的模拟库须先停服务并人工移走原文件。
「重置」即归档旧实验并新建账户：账户须先暂停，且没有待处理订单、冻结资金或应收款，旧记录全部保留。
规则、费用与到账日期的假设见 [`docs/simulation-plan.md`](docs/simulation-plan.md) 第 2.5 节；
fixture 结果不代表支付宝实际交易规则。

## CSV 迁移

```bash
fund-analysis import \
  --db-path data/fund_analysis.db \
  --portfolio examples/portfolio.csv
```

CSV 至少需要 `code`、`name`，以及完整的 `amount` 或 `weight_pct`。支持中文表头。常用可选字段包括 `cost`、`holding_profit_rate`、`daily_profit`、`cumulative_profit`、`year_profit`、`theme` 和 `amount_nav_date`。`amount_nav_date` 为空时保持未知，不按导入当天回填。

CSV 不再出现在 Web 主界面，只保留 CLI 迁移入口。导入会在完整解析成功后一次性替换持仓；
解析失败时不会修改现有持仓。

## 启动

```bash
fund-analysis web --db-path data/fund_analysis.db
```

打开 <http://127.0.0.1:8765/valuation>。

默认数据库是 `data/fund_analysis.db`。应用只会增量创建估值 MVP 所需的 SQLite 表，不会删除旧数据库里的其他表或历史数据。

## 持仓净值自动更新

已于 2026-11-04 发布 `20261103-nav-profit-1` 并导入 23 只新起点；11-05 补确认后 16 只自动更新、7 只继续阻断。
真实披露净值补算、重启幂等及 11-04 晚间 30 轮官方净值采集核验通过；017731 盘中估值有 7 轮源缺失，22:40 自动恢复。
017731、016702、018036 启用后的 11-05、11-06 晚间更新已于 11-07 只读回溯验收通过：9 条日记录金额、收益与 API 一致，未发现重复采集累加。
2026-12-01 已发布 `20261201-nav-status-1`（迁移两表 `return_pct` 为可空、拆分官方净值与持仓更新状态），恢复 `016702` 至 11-27（`12,423.37`，涨幅 `null`），并按独立授权应用 `027138` 11-30 新基准（`3,703.13` / `+84.81`）；现 16 只正常更新、7 只基准待确认、0 只受阻，311 条日记录复算一致，15:00 timer 实测成功未累加。手机真机仍待验收。
基准清单、验收与回滚见 [`docs/holding-nav-rollout.md`](docs/holding-nav-rollout.md)。

以确认金额 `A0`、其净值日期及官方单位净值 `NAV0` 建立固定基准；不反推或保存推算份额。
后续从东财 lsjz 完整读取基准日至今天的官方单位净值 `DWJZ`：

- 金额 `D = A0 × NAV_D / NAV0`。
- 日收益 `D = A0 × (NAV_D − NAV_前一净值日) / NAV0`，前值来自相邻官方记录，支持跨周末和延迟披露。
- 持有盈亏 `D = 同基准截图持有收益 + 金额_D − A0`；没有同基准收益时保持未知。
- 全程 Decimal，最终金额与收益以 `ROUND_HALF_UP` 取分。每天直接从固定基准重算，不连乘四舍五入涨幅。
  日收益分别取分，因此多日取分后之和可能与期间金额变化相差分位。

`holding_nav_baselines` 保存确认版本、来源及完整旧持仓；`holding_nav_daily` 保存新口径日记录和相邻净值证据；
`fund_unit_nav_observations` 保存逐日官方净值，供估值对账使用。旧 `fund_official_daily_profit` 不改成新口径，
详情中独立显示「历史首次金额测算」。新基准生效后，不再向旧表追加该基金的测算。

日记录与当前金额在同一 `BEGIN IMMEDIATE` 事务提交。重复刷新、重启、漏跑及基准之后的官方修订均重新计算；
旧日期响应不能倒退当前金额日期。金额、份额、代码、成本、金额日期的人工修改和 CSV 重录、截图更新或明确重录会使旧自动基准失效，
须重新确认基准后继续。分红／拆分标记、累计与单位净值差额突变、净值涨幅不一致或基准净值修订会阻断更新，
页面显示原因；不将其静默视为普通涨跌。源头尚未披露的 QDII 保持最近金额，不推算缺失净值。

基准文件由管理员准备；`expected_holdings_sha256` 绑定导入前全部原始持仓，防止覆盖并发人工修改。
每项包含代码、核实名称、金额、截图持有收益、截图日期、来源和证据；已确认项另含 `nav_date`、`nav`
及 `evidence.nav_rows` 的同日官方净值。未知日期可保存截图金额与收益，自动更新保持阻断。
截图日期不是金额净值日，日收益未知日期时保持为空。成本与真实份额保持原值，不从截图收益反推。

```bash
# 默认预览；不会写入持仓。空库首次打开会创建所需表。
fund-analysis holdings-baseline --db-path /path/to/main.db --file baselines.json
# 审阅后使用同一文件原子写入；持仓指纹不一致则整批拒绝。
fund-analysis holdings-baseline --db-path /path/to/main.db --file baselines.json --apply
```

生产写入和发布须集中确认。金额、日收益、持有盈亏的列表与汇总使用同一新记录；
`daily_profit`／`daily_profit_date` 对应行内 `session_profit`，旧导入值只通过 `imported_daily_profit` 返回。
`/api/funds/{code}/official-profit` 中 `confirmed_nav` 与旧 `items` 分开，禁止合并为同一条累计曲线。
历史误差核对的是保存的第三方盘中估值；仅前值滚到当日官方净值且原报价、时间、模式不变时排除滚动候选的否决，
真实报价修订与未知模式仍保留冲突。无原始证据的历史不重新认证，不凭误差编造投资涨跌原因。

## 数据口径

- 官方净值来自 Eastmoney 公共基金接口。
- 盘中估值优先使用 Eastmoney `FundCoreDiyNew` 批量接口；主源整体失败时使用
  `FundValuationLast`，缺失代码再由新浪基金估值逐只补充。第三方估值仅供参考，
  不是官方净值或成交价格。
- 估值页、行情日报和本地投资日报统一读取 `summary.today.change`。同一快照、展示时点和基金范围下，金额、收益率、覆盖只数、逐只贡献和排行一致。所选基金日报仅缩小范围，保留同一展示日。
- 今日变动逐只取已核对官方、待核对官方测算、有效境内或海外预估。有效东财 QDII 收盘估算直接计入，保留真实归属日。每只基金披露后只替换自身预估，多日已核对合计不配单日涨跌幅。零贡献计覆盖，不参与排名。详见[展示日契约](docs/valuation-display-plan.md)。
- 估值页回退到最近官方净值日时，只汇总该日持仓基准已确认且有对应日记录的基金，收益率分母为这些基金前一净值日金额之和。其余同日测算单列，较早净值日只显示上期信息。已核对为零与无可核对金额分别显示 `0.00` 和 `—`。
- 接口 `summary.today.display_session` 仍为展示日监控数据，可包含测算。今日新披露的已核对汇总使用 `summary.today.nav_updates`，不能把两者相加。
- 主指标不是实际结算收益。详情中的可核对收益继续按北京时间日期 `D` 选择，并区分三种口径：
  - `official_measurement`：已启用自动基准时取 `holding_nav_daily` 的同日记录，前值为官方前一净值日；
    未启用时沿用旧情景校验：官方净值日恰为 `D`，且金额基准日恰为 `D` 前一自然日时，按
    `amount × official_return_pct / 100` 纳入可核对小计，标「已披露净值测算」。
    该旧情景路径只有官方快照，跨周末、节假日或更早的金额保留为情景；确认基准路径使用完整官方历史。
  - `estimate`：当日尚无官方净值、盘中估值完整且归属 `D`、来源前值日期早于 `D`、
    净值比与涨跌幅校验通过，且金额日期与来源前值日期一致时，
    按 `amount × estimated_return_pct / 100` 纳入预估小计，标「未披露预估」。
  - `unknown`：日期、金额基准或来源基准无法确认时，可核对收益为空。
- 已披露 `D` 的官方净值但金额基准未知或不匹配时，不把旧估值当成已确认收益；
  仍可查看「按当前金额情景测算」，且官方情景与预估情景分栏，不把混合净额标成全账户实际收益。
- 汇总的官方情景仅含未纳入可核对的官方测算；未披露预估情景仅含未纳入可核对、且当日尚未披露
  官方净值的基金。详情仍保留官方和预估对照值，因此详情情景字段不能不加筛选地相加作为首页小计。
- 来源前值缺失、前值日期等于或晚于估值日、估值净值缺失或基准冲突时，预估不进入可核对合计。
- 无日期的导入 `daily_profit` 只作为「历史导入收益，日期未记录」，跨日也不进入今日值或今日合计。
- 部分覆盖只显示已覆盖部分的小计和覆盖范围；全部缺失显示「无法确认全账户当日收益」，不显示为 `0`。
  真正可用且基准确认的 `0%` 才显示 `0.00`。
- 可选 `amount_nav_date` 表示持仓金额对应的净值日期。旧数据保持为空，不猜测、不自动回填今天；
  修改金额时若未同时确认该日期，旧确认失效。日期存在也不等于已满足实际收益计算的全部条件。
- 海外估值不把 `pre_date` 当作收益归属日；净值比与来源涨跌幅不一致时保留源率并标记原因，不覆盖源字段。
- 新浪估值固定使用 `pre_nav` 与 `nav_pct` 同一组字段，按来源交易时段（含跨午夜）取最后一个分钟点。
  新浪 017731 估算仅供行内参考，收盘样本可用于误差核对。
- 披露进度按基金已核实的披露规则判断。披露规则未知时不推断披露日，不影响有效海外收盘估算的准入。
- 估值页的浏览器轮询只在页面可见时自动刷新（服务器部署另有独立采集 timer，见下文）：初次加载先读取本地数据，仅在有市场交易、进入净值披露窗口、基金需补采或行情缺失或过期且允许补采时自动刷新。全休且无缺口时不自动请求上游，手动刷新始终可用。首次补拉带 3 分钟冷却（跨标签页与重新进入页面不重复请求；后台加载时保留首次补拉待处理状态，首次切换为可见时先同步服务端最近运行时间，数据就绪后执行一次判断）；页面可见期间交易时段按 5 分钟、国内披露窗口 10 分钟轮询，其余时段仅对基金或行情的补采缺口做一次性补刷，不把首次补拉条件带入常规 30 秒轮询；海外收盘估值按最近已结束的美股交易时段判断有效性；连续失败退避，3 次后暂停直到手动刷新或重新可见。多个标签页同时刷新时后端合并为一次。状态行区分「已刷新」与来源是否真的有新数据，刷新失败保留原数据和阅读位置。
- 旧历史官方日收益保留首次观察金额，标「按首次观察金额测算」；累计是旧记录日期合计，不与新基准日记录相加。
- 当前持仓的「持有收益」使用 `holding_profit`，不含现金。缺项时显示已知基金数和小计，全部未知显示「—」，已知为零显示 0.00。截图收益按来源和日期展示，登记成本单列，不用金额与成本的差额改写截图收益。
- 持有收益在自动基准启用后采用截图原值加基准后金额变化；未启用时优先采用已确认的截图原值，并保存 `profit_snapshot_date` 与 `profit_source`；
  缺少截图原值时保留原成本测算。修改金额、份额或基金代码且未重新确认收益时，截图持有收益失效。
- 录入支持 `imported_holding_profit`、`profit_snapshot_date`、`profit_source` 与 `daily_profit_date`。
  截图日期不是净值日期，不反推成本、份额或金额基准日。日期明确的日收益按日期和来源分组展示，
  不与官方测算、盘中预估或无日期导入值相加；只保存当前持仓的最近一次导入记录，不代替交易账本。
- 市场行情共 17 项，不参与基金估值或收益计算，来源失败时保留旧快照并标明失败状态：
  - **指数与现货（10 项）**：A 股（中证全指、沪深 300、中证数字经济、中证红利低波、中证银行）、黄金（上金所 Au9999）、港股（港股通互联网、恒生指数）、美股（纳斯达克 100、标普 500）。主源使用东财 `ulist.np/get`（纳斯达克 100 对应 `100.NDX100`，标普 500 对应 `100.SPX`，沪深 300 对应 `1.000300`），失败时按标的回退至腾讯（指数）或新浪（Au9999、恒生指数），单行情接口 502 与是否开盘无关。黄金夜盘按上金所 20:00–02:30 计，周五夜盘持续到周六 02:30。港股与美股支持 2025–2026 年已核验半日市提前收盘时刻查询，未核实提前收市日显示「收盘时间待核实」。
  - **必要汇率（4 项）**：USD/CNY 与 HKD/CNY 的 09:15 中间价（东财主源 + 中国外汇交易中心备源）及离岸即期（东财主源 + 新浪备源）。汇率仅作参考，外币指数涨跌与汇率变动不可直接相加计算人民币收益。
  - **债券与利率（3 项）**：中证综合债日终收盘点位（中证指数官网，不进顶部盘中横滑条）；10 年期国债收益率与 10 年期国开债收益率（中国货币网官方实时收益率曲线 `RtimeYldCurv`，交易日 09:30–17:00 更新，前收取前一境内交易日 16:59，API `instrument_type="bond_yield"`）。页面在「全部关联」抽屉单列「债券与利率」分组，收益率显示 `%`、日变动以中性色按 `bp` 展示（不套用股票红绿涨跌色），不冒充债基业绩基准指数。
- 行情与持仓关联摘要中的 `snapshot_status` 标明上次报价的时效（`fresh`、`stale`、`missing`）。最新请求失败时 `status` 仍为 `failed`，`warning` 保留原因。历史报价只供参考，展示价格、涨跌幅和北京时间。过期或缺失的行情沿用补采冷却，未过期的休市行情不因失败单独补拉。日报与决策继续按原 `status` 和市场状态判断。
- 估值页顶部行情条在手机端默认单行横滑展示 5 项核心行情（纳指 100、港股互联网、黄金 9999、中证全指、USD/CNY）并支持轻触按市场筛选关联持仓；点击「全部关联」抽屉可查看全部 17 项行情（逐项标明交易日、报价时间与来源）、已核验基准集中度、汇率对比及保留未知的基金说明。基金详情内同步展示关联基准、日期对照与汇率参考；未核验或无免费公开行情源的基金（含等权美股 `008401`、全球主动 QDII 与中债指数债基）严格保留未知，不做代理替换。板块或指数涨跌不替代基金涨跌幅。
- `amount` 是持仓规模和估值计算的唯一主字段；金额解析使用十进制口径，不根据净值反推份额。
- `shares` 只保存截图识别或人工确认的真实份额，使用 SQLite `TEXT`；缺失时保持为空，
  不参与默认估值公式。
- 可在持仓页手工维护成本和金额基准日期；截图候选可以保留当日收益、累计收益等可选字段，
  截图流程不推断金额基准日期。

## 写请求来源校验

`POST`、`PUT`、`PATCH`、`DELETE` 在读取请求体和进入业务处理前统一校验来源，失败返回 `403`。
`Host` 的主机名必须在可信列表内：默认只有 `127.0.0.1`、`localhost` 和 `::1`；隧道子域与局域网主机名
用环境变量 `FUND_ANALYSIS_WRITE_HOSTS`（逗号分隔，可写 `主机名`、`主机名:端口` 或 `[IPv6]`；
按主机名匹配，端口只做校验不参与匹配；不支持通配符）显式加入，写法非法时启动即失败。
这一层挡住 Host 与 Origin 同为攻击者域名的 DNS rebinding 形态。

携带 `Origin` 时，只接受与请求协议及原始 `Host`（含端口）完全一致的来源；拒绝 `null` 与任何异源值，
重复出现完全相同的合法值不再误判。`Sec-Fetch-Site` 一旦存在，必须为 `same-origin`，`same-site` 也不放行。

无 `Origin` 时，存在 `Referer` 则校验其完整来源；无 `Referer` 则接受 `Sec-Fetch-Site: same-origin`。
三种来源头均缺失时，不携带 Cookie 的请求继续放行，保留现有 `collect` CLI；携带 Cookie 则拒绝。
这些检查不提供账户认证，也不限制能自行构造请求头的非浏览器客户端。

`fund-analysis web` 固定只信任来自 `127.0.0.1` 的 Uvicorn 转发头，不受 `FORWARDED_ALLOW_IPS` 扩大影响；
不采用 `X-Forwarded-Host` 或 `Forwarded`。Vite 保留原始 `Host`。Cloudflare Tunnel 接入时也须保留原始 `Host`，
外部 HTTPS 由可信本机代理传入的 `X-Forwarded-Proto` 还原；Cloudflare 会覆盖客户端伪造的该头，
见 [Cloudflare HTTP headers](https://developers.cloudflare.com/fundamentals/reference/http-request-headers/#x-forwarded-proto)。
隧道子域还要写进 `/etc/fund-analysis.env` 的 `FUND_ANALYSIS_WRITE_HOSTS`，否则经隧道的写请求会被拒绝。
本次没有新增 CORS 放行。

## 检查

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src .venv/bin/python -m unittest discover -s tests
PYTHONPATH=src .venv/bin/python -m compileall -q src tests
pnpm --dir frontend check:routes
node frontend/scripts/check-today-profit.mjs
node frontend/scripts/check-refresh-policy.mjs
pnpm --dir frontend typecheck
pnpm --dir frontend lint
pnpm --dir frontend build
```

## 服务器部署与后台采集

服务器 `ocvps` 使用 Python venv + systemd，监听 `127.0.0.1:8765`。不使用 Docker，
不修改现有 OpenResty 或其他服务。手机日常经 Cloudflare Tunnel + Access 访问；SSH 隧道作为维护回退。
应用自身无登录，仅监听 loopback，公网路由必须受 Access 保护。
本地 Web 默认端口也为 `8765`，Vite 开发代理使用该端口。

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18765:127.0.0.1:8765 ocvps
```

隧道运行期间打开 <http://127.0.0.1:18765/valuation>。关闭隧道、浏览器或本机休眠只会停止本机访问，
服务器采集继续运行。服务器数据库从部署日起独立维护；本地原库保留，后续更新代码不再覆盖服务器库。
没有支付宝账户同步；采集仅对有效净值基准的持仓更新金额与净值日期，不反推成本或份额，也不代表真实账户结算收益。

| 项目 | 位置或名称 |
| --- | --- |
| 代码与各版本独立 venv | `/opt/fund-analysis/releases/<release-id>` |
| 当前 / 上一个版本 | `/opt/fund-analysis/current`、`/opt/fund-analysis/previous` |
| 持久数据库 | `/var/lib/fund-analysis/fund_analysis.db` |
| 一致性备份 | `/var/lib/fund-analysis/backups/` |
| 常驻服务 | `fund-analysis.service` |
| 定时任务 | `fund-analysis-collect.timer` → `fund-analysis-collect.service` |
| 服务账户 | `fund-analysis`，无登录 shell，数据目录 `0700`、数据库 `0600` |
| 可选敏感配置 | `/etc/fund-analysis.env`，由 root 管理，权限 `0600`，不写 Git |
| 可信写来源主机名 | 同文件中的 `FUND_ANALYSIS_WRITE_HOSTS`（隧道子域用；loopback 已内置） |

Web 和 timer 进程设置 `TZ=Asia/Shanghai`，系统时区仍为 UTC。Web 保持单进程；采集命令向
localhost 的既有刷新 API 发请求，网页和后台共用一把锁。不要另起直接写库的采集进程或多个 Web worker。
`POST /api/funds/refresh?scheduled=true` 在锁内判断交易日和时间槽；已运行的槽依据数据库记录跳过，
重启仍能去重。默认 POST 与不带 `--scheduled` 的 CLI 都保留手动立即刷新行为。

### 手机远程访问与会话（P0-A）

访问 <https://fund.55770517.xyz/simulation>，按允许邮箱完成一次性验证码登录；四个页面与全部 API 共用 Access 保护。
应用会话沿用 24 小时，实际签发的 `CF_Authorization` 为 `SameSite=Lax`、`HttpOnly`、`Secure`，路径 `/`。
已打开页面遇到会话失效时，请求可显示 `Failed to fetch` 并保留原数据；重载页面进入登录流程。

管理员可在 Cloudflare「团队和资源 → 用户」中选择站点登录用户，执行「操作 → 吊销」。
此操作影响该用户在该账户下全部 Access 应用的会话；2026-11-05 验收时应用列表仅有 `fund-analysis`。
它撤销登录，不暂停模拟策略，也不阻止后台采集或既有订单结算。日常使用不需要主动吊销。
新 Cookie、同一标签吊销后的读取失败和重载登录已实测；默认 24 小时自然到期仍为非阻塞观察项。
证据见 [11-05 收尾记录](docs/evidence/stage7-closeout-20261105/README.md)。

### 采集安排（北京时间）

Timer 每 5 分钟检查一次，窗口外不访问行情上游。

| 窗口 | 采集频率与用途 |
| --- | --- |
| 国内交易日 09:30–11:30、13:00–15:30 | 每 5 分钟；含午间收盘点与 15:00、15:05…15:30 收盘重试 |
| 银行间债市开市日（含周末调休）午间与尾盘至 17:15 | 上述窗口外每 15 分钟；覆盖 12:30／16:30 实时收益率曲线及 17:15 尾盘收盘补采 |
| 国内交易日 16:00、17:00、18:00 | 每小时一次补刷，兼顾早披露与收盘源延迟 |
| 国内交易日 19:00–23:50 | 每 10 分钟刷新官方净值并对账 |
| 国内交易日 08:00 | 昨晚迟披露补刷 |
| 前一天为国内交易日的次日 00:10 | 跨日披露补刷，含周六及长假第一天 |
| 美股收盘后 10–20 分钟（含半日市） | 补采一次美股收盘价（常规日美东 16:10、半日市 13:10，含周六凌晨） |
| 香港交易时段 / 美股常规交易时段 | 上述窗口外每 30 分钟；美股复用现有日历与纽约时区，自动处理夏令时 |

定时采集参考包括网页刷新在内的运行记录去重；手动刷新仍立即执行。盘中最后一次刷新不会跳过新的收盘槽。失败保留原快照，
写入来源失败记录，CLI 以非零退出码报告部分失败；下一采集槽继续尝试。Timer 的 `Persistent=true`
在重启后补做当前窗口判断，不伪造停机期间漏掉的分钟行情或历史收盘样本。
本地代码已将估值改为按来源追加候选，保留原报价、基准及首次／最近采集时间，重复采集去重；
境内与海外收盘样本均按基金、来源、目标净值日去重，通过收盘归属和官方基准核对后统计误差。
2026-10-28 发布前验收完成，
原 3 项 P2 已修复且独立复审通过（据用户确认），`20261028-qdii-evidence-1` 经确认已发布：
448 条历史样本原值保留，189 条旧误差因缺少历史证据退出新统计；8 只 QDII 的 221 条记录未回填。
生产迁移逐值保留历史原字段，18 条新候选留证与连续刷新去重通过；Web 和两个 timer 已恢复，
真实持仓与模拟库未变，生产 UI 保留原版。主库备份为 `backups/pre-20261028-qdii-evidence-1.db`；
迁移后回滚必须连同数据库恢复。黄金行情来源失败在发布前已存在，未纳入本次修复；16:00 采集因此部分失败并返回退出码 1，timer 继续运行。
完整历史验收与回滚记录见 Git 历史（原 `docs/qdii-estimate-validation.md`）。
交易日历按市场独立启用。港股、美股已覆盖 2025–2027 年，含[港交所半日市](https://www.hkex.com.hk/-/media/HKEX-Market/Services/Circulars-and-Notices/Participant-and-Members-Circulars/SEHK/2026/cc_SEHK_CT_077_2026.pdf)和[纽交所提前收盘](https://www.nyse.com/trade/hours-calendars)。A 股及银行间市场目前覆盖 2025–2026 年，待各自正式公告后单独更新。未覆盖的市场不触发定时采集，全部未覆盖时报错。A 股日历未覆盖时保留最近官方展示，模拟申请的确认或到账日跨入未覆盖年份时按 `calendar_unknown` 拒绝。

### 检查与手动采集

以下命令在服务器执行（先 `ssh ocvps`）：

```bash
systemctl is-enabled fund-analysis.service fund-analysis-collect.timer
systemctl is-active fund-analysis.service fund-analysis-collect.timer
TZ=Asia/Shanghai systemctl list-timers --all fund-analysis-collect.timer
sudo journalctl -u fund-analysis.service -u fund-analysis-collect.service --since today --no-pager
curl --fail --silent --connect-timeout 2 --max-time 5 http://127.0.0.1:8765/api/funds > /dev/null

# 与 timer 完全相同的任务；窗口外或本槽已采集时跳过。
sudo systemctl start fund-analysis-collect.service
# 无浏览器立即采集；部分上游失败时退出码为 1，成功部分仍入库。
sudo -u fund-analysis env TZ=Asia/Shanghai \
  /opt/fund-analysis/current/.venv/bin/fund-analysis collect --port 8765
```

`journalctl` 中的来源错误与 API / SQLite 中的 `data_source_runs` 相对应。
确认时间更新可只读取运行记录，不需打开页面或修改持仓：

```bash
sudo -u fund-analysis python3 - <<'PY'
import sqlite3
with sqlite3.connect('file:/var/lib/fund-analysis/fund_analysis.db?mode=ro', uri=True) as db:
    for row in db.execute('SELECT job_type,status,started_at,completed_at,row_count,error_message FROM data_source_runs ORDER BY id DESC LIMIT 3'):
        print(row)
PY
```

### 更新

生产直接跟随 `main`：未确认上线的功能在代码里默认关闭，不再以生产源码为基线手工叠加改动。

- 阶段 8–10 模拟 AI：`fund-analysis web` 不挂载其接口，前端按 `/api/simulation/accounts` 的 `analysis_enabled` 隐藏面板，生产保持关闭。
- `021011` 国开债曲线估算与报零过滤：仅在环境变量 `FUND_ANALYSIS_CDB_CURVE_ESTIMATE=1` 时启用；生产 `/etc/fund-analysis.env` 不设置即为关闭，行为与接入前一致。

在本机干净的 `main` 上执行一条命令（`ocvps` 可用 `FUND_ANALYSIS_DEPLOY_HOST` 覆盖）：

```bash
bash deploy/release.sh 20261211-stage16-1 --dry-run   # 只做检查与打包，不连服务器
bash deploy/release.sh 20261211-stage16-1             # 正式发布
```

脚本依次完成：

1. 检查工作区干净、位于 `main`、`prod/<版本号>` tag 不存在。
2. 跑后端 `unittest`、`compileall` 与前端 `check:routes`、`check-today-profit.mjs`、`check-refresh-policy.mjs`、`typecheck`、`lint`。
3. 用 `git archive HEAD` 导出源码，写入 `RELEASE`（版本号、commit、构建时间），交给 `deploy/build-release.sh` 按锁文件构建前端并打包。
4. 预检服务器：版本号未占用、当前版本 `/api/funds` 健康。
5. 上传后解出**新包自带的** `install-release.sh` 执行，删除 `/tmp` 中的包。
6. 运行新版本的 `deploy/verify-release.sh`：`current` 版本、三个 systemd 单元、8 个只读接口（含组合分析、今日决策、日报与 SPA 回退）、四个库 `integrity_check`、持仓与操作日记行数是否与发布前备份一致；持仓指纹变化只提示（发布后跑过净值采集属正常）。
7. 全部通过后只保留服务器当前版、上一版和本次发布前的一组数据库备份，删除更早发布的程序和配套数据库备份。清理前复核两个版本链接和本次各库备份，核对失败不清理。随后在本地打 `prod/<版本号>` tag，下次即可用 `git diff prod/<上次版本>..main` 查看待发布内容。

终端只输出步骤与核对结果，命令完整输出写入 `$TMPDIR/fund-analysis-release/<版本号>.log`，失败时打印日志末尾。
版本号按 `YYYYMMDD-内容-序号` 命名，同一版本号只允许发布一次。

`install-release.sh` 先安装新版本 venv、检查依赖与 SPA 文件、预检 systemd 配置，再检查当前版本健康状态；
随后先停止本项目任务和服务（确保数据库静止），再用 SQLite backup 备份四个库：主库为 `backups/pre-<release-id>.db`，`portfolio_analysis.db`、`fund_dossiers.db`、`simulation.db`
分别加 `-portfolio`、`-dossiers`、`-simulation` 后缀，尚未创建的库跳过；最后切换版本链接、安装本项目 unit、启动 Web，HTTP 检查通过后才启用 timer。
更新期间有短暂停机。HTTP 检查的连接超时为 2 秒、单次总超时为 5 秒，启动检查最多尝试 30 次。
启动检查失败时 timer 保持停止，查日志后按下节回滚；当前版本不健康时再次发布会被拒绝，`previous` 保持不变。
初次真实库迁移已完成；后续更新不得重复上传本地旧库。

### 拉取生产只读快照

本机理财分析读取生产数据前，先刷新快照（约 1–2 分钟，主库经 xz 压缩传输）：

```bash
bash deploy/pull-snapshot.sh
```

脚本在服务器用 `backup.py` 为四个库生成一致性快照，压缩下载到 `data/prod-snapshot/`（目录 `0700`、库文件只读 `0400`，并改为 DELETE 日志模式），
本地 `integrity_check` 通过后才替换旧快照，最后删除服务器临时文件；`data/prod-snapshot/SNAPSHOT` 记录拉取时间与生产版本。
不修改生产库，也不覆盖 `data/` 下的本地开发库。

### 备份与回滚

运行中可执行一致性备份，不直接复制活跃的 `.db` 或 `.db-wal`：

```bash
ssh ocvps
backup_id=$(date +%Y%m%d-%H%M%S)
sudo -u fund-analysis python3 /opt/fund-analysis/current/deploy/backup.py \
  /var/lib/fund-analysis/fund_analysis.db \
  "/var/lib/fund-analysis/backups/manual-$backup_id.db"
```

备份脚本独占创建目标、通过 SQLite backup 包含 WAL 已提交数据，再做 `integrity_check`；
目标已存在时拒绝覆盖。发布清理只处理发布脚本生成的备份，不清理手动命名的独立文件。未配置定时备份或异机副本。

以下代码回滚命令仅适用于已验证 schema 兼容的历史版本。QDII 候选
`20261028-qdii-evidence-1` **不适用**：旧代码会误计旧误差并批量覆盖新候选，迁移后必须恢复
迁移前主库，顺序和数据损失边界见 Git 历史（原 `docs/qdii-estimate-validation.md` 第 7.7 节）。
不得直接使用本节命令回退 QDII 修复。兼容版本才可执行（只切换代码，互换 `current` 与 `previous`，再执行一次即切回；模拟 timer 原为启用时一并恢复）：

```bash
ssh ocvps 'bash /opt/fund-analysis/current/deploy/rollback.sh --yes'
```

`20261210-contribution-date-1` 及更早版本没有 `rollback.sh`，从这些版本回滚时在服务器执行：

```bash
set -e
rollback_release=$(readlink -f /opt/fund-analysis/previous)
test -x "$rollback_release/.venv/bin/fund-analysis"
sudo systemctl stop fund-analysis-collect.timer fund-analysis-collect.service fund-analysis.service
ln -s "$rollback_release" /opt/fund-analysis/current.rollback
mv -Tf /opt/fund-analysis/current.rollback /opt/fund-analysis/current
sudo install -m 644 "$rollback_release"/deploy/systemd/* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start fund-analysis.service
for attempt in $(seq 1 30); do
  if curl --fail --silent --connect-timeout 2 --max-time 5 http://127.0.0.1:8765/api/funds > /dev/null; then break; fi
  sleep 1
done
curl --fail --silent --connect-timeout 2 --max-time 5 http://127.0.0.1:8765/api/funds > /dev/null
sudo systemctl start fund-analysis-collect.timer
```

上述早期发布无 schema 变化；这不是后续版本只回滚代码的依据。恢复备份前必须先停服务、另做当前库的一致性快照，
核验选定备份后再替换；这会丢失备份之后的数据，属于需单独确认的操作，本次未执行。
若需离机备份，可通过 `ssh ocvps 'sudo cat <已核验快照路径>'` 保存到本机，权限设为 `0600`；
不将原库、快照或敏感配置写入 Git。

### 本次真实验证（2026-09-30）

当前版本为 `20260930-collection-6`，上一个可回滚版本为 `20260930-collection-5`。
本机与服务器 ARM Python 3.12 的后端 230 项测试均通过；前端构建、类型、lint、路由和两项策略回归通过。
服务与 timer 为 active / enabled；11:40、11:45、11:50 自动任务日志证明时间槽去重实际执行。
验收最后检查为北京时间 11:50:37：下一次 timer 检查是 11:55，下一新采集槽为 12:00（香港午间收盘点），
境内下午从 13:00 恢复，收盘 15:00–15:30 重试、官方披露 19:00–23:50 采集。
关闭浏览器后 11:44:51–11:45:01 手动采集官方净值和估值各 18 只成功，数据库写入真实运行时间；
当前持仓的官方日期为 09-28–09-29，估值来源时间为 09-30 04:00–11:43。
来源日期不会因今天采集而改成今天；当天 18 只样本已积累，收盘归属和后续对账尚未发生。

SQLite 完整性与持仓指纹核对通过，本地原库未变。更新前备份、手动在线备份、回滚到版本 5
并恢复版本 6 均实际执行且 HTTP 检查通过；没有恢复数据库或修改持仓。
SSH 隧道中的三个 SPA 页面均能加载，估值页渲染 18 行且无浏览器错误。

市场概览域名 DNS / TLS 可通，接口间歇出现 `502` 或关闭连接；11:29 曾成功 2 项，11:45 为 3 项失败，
失败状态与错误写入运行记录，最近成功行情仍保留。未换源、填默认价或伪装成全量成功。
截图识别凭据未迁移，服务器识图功能暂未配置；可在 `/etc/fund-analysis.env` 中配置既有 OCR 环境变量。
未开放公网或配置自动 / 异机备份。真实收盘自动采样、晚间披露和跨日对账尚未等到对应时段，
不能由模拟测试替代；QDII 收益归属仍未知，日历仍需补 2027 年。

### 阶段 7 模拟部署（2026-10-18）

版本 `20261018-025612` 已部署（上一版 `20260930-collection-6`）。本次新建
`/etc/fund-analysis.env`（root `0600`，`FUND_ANALYSIS_SIMULATION_DB_PATH=/var/lib/fund-analysis/simulation.db`），
补齐 web 单元读取模拟库的路径；真实库无 schema 变化，更新前备份 `backups/pre-20261018-025612.db`。

服务器已初始化生产模拟库并启用 timer（`fund-analysis-simulation.timer`，每 5 分钟判断一次）：
账户 `acct_57e3deb6871f420c9e98`（200,000.00 元）、规则 `prod_016665_alipay_20261018`
（支付宝交易规则截图与东财费率页交叉核对，截图存档于 `deploy/rules/evidence/`）、
策略 `strat_42f234003fbb83ba`（每周三 14:00、016665 每期 500.00 元，2026-10-21 生效）。
备份 `backups/sim-20261018-pre-timer.db` 与恢复演练 `backups/sim-restore-drill-20261018.db`
通过账本重放核对（P0-B 完成）；手动 settle 实测经 lsjz 取得 016665 官方净值 2.2806（10-15）
写入模拟库，timer 5 分钟触发与窗口跳过已在 journal 验证。

7.5 预计验收窗口为 2026-10-21 至 10-23：10-21 受理买入、10-22 晚间取得官方净值、10-23 确认后逐笔复算。
**结果（2026-10-28）：首期按此时序完成并复算通过，详见 `docs/simulation-plan.md` 第 13 节。**
完成时间以实际受理、对应官方净值取得和结算结果为准；净值延迟则继续待确认，跳过不算成交验收通过。
剩余风险：2027 年日历待 A 股正式公告后补齐，并验证跨年申请、确认与到账；手机远程为 P0-A，以 Cloudflare 隧道接入时须同时启用
Zero Trust 认证——当前 web 无认证，不得直接公开。P0-A 方案见
[`docs/p0a-mobile-remote-access-plan.md`](docs/p0a-mobile-remote-access-plan.md)，已于 2026-10-29 实施，核心验收已于 11-05 补齐，
24 小时自然到期保留为非阻塞观察项。

2026-10-23 线上复验补充：东财列表接口亦出现持续 502。三项行情在主源失败时分别使用腾讯（中证全指、纳指 100）和新浪（上金所 Au99.99），校验标的、价格、涨跌幅与报价时间；运行记录保留主源错误和实际来源。备用源也失败时继续保留旧快照并标失败。
