# FundPilot 本地投资日报

服务需求 1、4。A4、A6、A7 由快照、逐笔收益和行情关联支持。A1、A3 的结论和复核时间由本机对话补充。命令只在本机读取快照，无需启动后端。

## 本机 AI 执行流程

收到「生成今天的投资日报」或「更新今天的投资日报」时，默认生成含研究解读的可视化日报。指定「纯事实日报」时跳过联网研究。只查看已有报告时不刷新、不重建。

1. **核对快照**。按下节判断是否需要刷新。读本机 `data/daily-investment-analysis.md`、`data/financial-planning-constraints.md` 和 `data/decision-log/` 最新月份的最近两条记录，区分本人决定与实际成交。
2. **生成事实**。运行 `fund-analysis daily-report facts`，读取当日目录的 `facts.json`。按统一展示结果检查覆盖范围和逐只归属日期、仓位偏离、规则有效期和在途事项。金额、行情和规则只用本次事实。单基波动不能代替组合冷静期判定。
3. **补充研究**。按 V2 规范覆盖全部持仓方向，重点核查公告、显著分化和未来 7 天的重要日程。只用公开标的和事件检索，优先引用原始公告，不上传账户文件、金额或交易记录。按下方契约写入同目录的 `research.json`。只解释有证据的变化，未核实的范围写入 `eventBasis`。从决策记录补充仍未核销且程序未列出的 `manualTasks`。
4. **合并与核对**。执行 `fund-analysis daily-report build`。纯事实模式用 `build --facts-only`。联网研究无法完成时，明确说明原因，可交付纯事实版，不把未检索写成无异常。核对输出的日期、快照、今日变动和待办。命令失败时说明卡在哪一步，不能把旧文件当成本次成果。
5. **交付**。优先复用运行中的本地预览，未启动时按下节启动。确认预览指向本次报告，已打开旧页面时点「重新读取」。聊天用不超过 5 句概括结论、收益归属日及覆盖率、主要变化、待核事项和下次复查条件，附实际可用的预览地址和本地报告路径。若无法预览，只交付已验证的文件并说明原因。

## 快照刷新授权

授权限于本人请求生成或更新**当天**本地投资日报时，由本机对话按需运行现有脚本。若本人指定离线、固定快照或不刷新，遵从当次要求。授权不包括定时运行、改写生产库、发布、交易或其他远程操作。

- 先读 `data/prod-snapshot/SNAPSHOT`，以北京时间核对 `pulled_at`、`source_release` 和 `databases`。同日且已覆盖所需时点时直接复用。不同市场的交易日和净值披露时间可以不同。
- 清单缺失、所需库不全、拉取日期早于今天，或同日快照早于要求的时点（如收盘、已知成交入账或晚间净值更新）时，直接在仓库根目录执行 `bash deploy/pull-snapshot.sh`，无需再次确认。脚本会生成并清理服务器临时备份，替换本机快照副本。
- 刷新后重读清单，核实拉取时间、版本以及本次实际拉取的 `fund_analysis`、`portfolio_analysis`、`fund_dossiers` 和对应文件。脚本可能跳过个别库，不能凭旧文件存在判定拉取成功。模拟库不参与日报。
- 刷新失败、日期不符或仍缺必要库时停止生成，告知最后可核实的快照时间及缺口。若快照有效但部分市场尚未披露净值，保留缺口和实际覆盖范围，不循环刷新。

## 生成与查看

在仓库根目录使用已有 Python 3.11+ 项目环境及支持 `--experimental-strip-types` 的 Node.js（已验证 v22.22.3）。先按上节检查快照。生成器本身只读本地文件，不自动连接服务器。

```bash
source .venv/bin/activate
cat data/prod-snapshot/SNAPSHOT
fund-analysis daily-report facts
```

默认按北京时间当天写入 `data/reports/YYYY-MM-DD-daily/facts.json`。快照北京日期必须与报告日一致。两个命令均可指定 `--date YYYY-MM-DD`、`--snapshot-dir` 和 `--output-dir`。后者直接指定文件所在目录。

**已有同日日报要保留时，两个命令都使用同一独立目录。** 以下命令可直接生成纯事实日报。

```bash
out=$(mktemp -d)
fund-analysis daily-report facts --output-dir "$out"
fund-analysis daily-report build --output-dir "$out" --facts-only
echo "$out/report.json"
```

日常使用默认目录时，生成事实后任选一条命令。

```bash
# 忽略 research.json，明确标注本次未做研究
fund-analysis daily-report build --facts-only

# 已完成研究，读取同目录 research.json
fund-analysis daily-report build
```

运行 `pnpm --dir frontend dev --host 127.0.0.1`，在终端显示的本机地址打开 `/daily-prototype.html`。点击「载入 JSON」选择生成的 `report.json`，核对顶部数据源、日期和快照时间。临时目录不会出现在默认日报列表中。

## 本机对话与文件契约

- `daily-facts.v1` 包含 `version`、`reportDate`、`snapshotAt`、`sourceRelease`、`factsId`、`account` 和 `market.quotes`。后两项沿用 [日报类型](../frontend/src/prototype/daily/types.ts)。`factsId` 是其余字段按键排序、两空格缩进、末尾换行的 UTF-8 JSON 的 SHA-256。由程序生成，禁止手改。
- `daily-research.v1` 的最小示例如下。将日期、时间和摘要替换为本次事实中的原值，研究文字据实填写。无新增事件和解读时允许空数组。

```json
{
  "version": "daily-research.v1",
  "reportDate": "2026-09-08",
  "snapshotAt": "2026-09-08T16:00:00+08:00",
  "factsId": "<复制 facts.json 中的 factsId>",
  "events": [],
  "eventBasis": "已核查当日相关基金公告，未核实其他新闻。",
  "analysis": {
    "verdict": "当前只有部分持仓可复算，待下一批官方净值公布后再核对。",
    "changes": []
  }
}
```

| 字段 | 约束 |
| --- | --- |
| `events[]` | 新闻和未来日程合计最多 3 条，每条一个事件。`date` 为 YYYY-MM-DD，`kind` 取 effective、published 或 scheduled，另填 `title`、`codes` 和完整 HTTP(S) 来源链接 `source` |
| `analysis` | `verdict` 最多 100 字。每条 `changes[]` 填 `codes`、`reason` 和最多 120 字的 `text`。原因取 divergence、movement、announcement 或 thesis |
| `codes` | 非空数组，只引用本次持仓的六位代码，同一数组内不重复 |
| `manualTasks[]` | 可选。每项填稳定的 `id`、`text`、`source`，如来源「本人决策记录及日期」。相同 ID 优先保留程序待办。仅补充仍待核实的事项，不能据此认定成交 |

`build` 从同一快照重新生成事实并核对文件，逐项检查研究版本、日期、时间和摘要。最终 `daily-report.v1` 只接收研究事件、事件依据、解读和人工待核文字。通过 Vue 的 `validateDailyReport()` 后原子替换输出。失败时旧日报仍在，不能当作新结果。

## 晚间更新与核对

官方净值更新并取得新快照后，重新检查 `SNAPSHOT`，在同一目录重跑 `facts`。旧研究不会自动更新。若提示不匹配，按新事实重新核查研究、更新三个绑定字段再执行 `build`，或直接生成纯事实版。不要只替换摘要复用旧判断。

- 估值页、行情日报和本地日报共用[展示日契约](valuation-display-plan.md)。直接使用快照 `summary.today.change` 的金额、收益率、覆盖只数和逐只贡献。`account.contributions` 最多一组，展示日模式为 `today` 或 `latest_official`。无可用金额时为空数组，不能写成零。
- 有效海外收盘估算和境内估算计入同一合计。保留各基金来源、归属日和已核对／官方测算／预估状态。金额按分汇总，零变动计入覆盖但不参与排行。账面覆盖率按计入的持仓金额占基金账面总额计算，与收益率分母分开。已核对收益只作明细，不重复相加。
- 渠道在途申购经对账后仍有余额时，待核事项按基金列出金额。日报账面仓位不含在途申购，生产决策将其计入风险敞口。余额归零后重新生成，相关待核事项自动消失。
- 行情沿用实际交易日和报价时区。仅有日期时 `quotedAt` 为 null。SPX、沪深 300、中证全指及两项债券收益率可作方向参考。关联不等于跟踪基准。收益率水平为百分数，变动为 bp。
- 纪律读取生效规则和对应计算记录。过期或覆盖不足时冷静期待核。资料不足以确认实际扣款、分红到账、未录订单或最新余额时，需另核凭证。缺少必要数据库、生效规则、决策时间或可用分类时先补齐来源。
