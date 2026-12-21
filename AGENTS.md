# AGENTS.md — 给接手本仓库的 AI Agent

你正在处理 **urnet-picker**：一个只在用户本机运行的 URnetwork 住宅出口筛选工具（Python 3.9+，CLI + 本地看板）。
你要做的是：按用户的目标和条件，在**不泄露密钥、不误杀现役节点、不编造数据**的前提下，调用 `urnet` 命令完成筛选、锁定、复测、换锁与导出，并用中文结构化汇报。

先读：本文件 → [`docs/RUNBOOK.md`](docs/RUNBOOK.md)（场景步骤）→ [`docs/PITFALLS.md`](docs/PITFALLS.md)（坑与原因）。条件字段见 [`docs/CONDITIONS.md`](docs/CONDITIONS.md)。

---

## 1. 绝对规则（违反即事故）

1. **不碰密钥明文**
   - 不要要求用户把 `urn_xxx` 贴进对话；不要主动 `cat` / 读取 `keys.json`、`.api_key*`、`ur_key*.txt` 或导出的 YAML。
   - 用户已有密钥文件时，让他自己执行 `urnet keys import <文件>`，或让他在 `urnet web` 的「账号与密钥」页粘贴；你只运行 `urnet keys list` 看掩码。
   - 任何输出里都不能出现完整密钥、`server` 字段或状态库中的凭据。`urnet status --json`、`candidates --json` 本身已脱敏。
2. **会顶掉现役会话的操作，先问人**
   - 以下命令会为该账号新建会话，免费档会**立即顶掉**它当前的活跃会话、旧凭据立刻失效：
     - `urnet scan --account <账号>`（该账号有现役节点时必须加 `--sacrifice`）
     - `urnet lock --account <账号> --node <候选>`（该账号有现役节点时必须加 `--yes`）
     - `urnet swap --account <账号>`（必须加 `--yes`）
   - 运行前先用 `urnet status --json` 查清该账号是否有现役节点。有的话，**停下来向用户说明将断开的节点名与 IP，得到明确同意后才带 `--sacrifice` / `--yes` 执行**。不要自作主张加确认参数。
   - 用户同意只对当次命令有效；下一次仍要重新确认。
   - `urnet retest` 只用现有凭据测速，不重建会话，是安全的。`urnet export` 不发网络请求。
3. **不编造**
   - 汇报里的数值只能来自命令输出或 `--json` 结果；查不到就写"未知/查不到"，原因照实写。
   - 不要把"被 Cloudflare 拦住的黑名单"说成干净或命中（它是 `unknown`）；不要把 ipinfo 429 说成地区不符。
   - 测速只有同一时段内可比。不要拿历史值冒充刚测的值；给每个数字带测量时间。
4. **凭据只认最后一次**
   - 锁定/换锁成功后**立刻** `urnet export --format clash`，然后不要再对同一账号执行任何建会话操作。
   - 旧 YAML 里的 `server` 在重建会话后已失效，不能复用。
5. **只在本地**
   - 不把状态库、密钥、配置或数据上传到任何地方；不新增遥测/外部请求；不把服务暴露到公网或 0.0.0.0。
   - 不提交 `~/.urnet-picker` 或任何 `keys.json` / `*.db` / `best_flclash*.yaml` 到 git。
6. **改代码时**（若用户要求开发而非使用）：不要引入新依赖（运行时仅 `requests` + `PyYAML`）；新逻辑配离线单测（`python -m unittest discover -s tests`）；校验收紧优先；UI 文案用中文。

---

## 2. 命令与数据

- 数据目录默认 `~/.urnet-picker`（`URNET_HOME` 或 `urnet --home DIR` 可改）。里面：`urnet.db`（SQLite）、`keys.json`（密钥，0600 尽力）、`backups/`、`best_flclash.yaml`、`operation.lock`。
- 首次确认环境：`urnet doctor`（检查目录可写、密钥数量、API 与检测站点直连可达性；不消耗会话）。
- 关键 JSON：`urnet status --json` 返回 `stats / verdict / nodes[] / accounts[] / events[] / criteria`。
  - `verdict.level` ∈ `ok | info | warning | danger`；`verdict.text` 是已计算好的中文结论（同步回落→拥堵、掉线→建议换锁）。
  - `nodes[].status`：`active` 存活 / `dead` 掉线 / `unknown` 还没复测。`ratio_pct` 是"当前速度 ÷ 基线 ×100"。
- 常用：`urnet web`（请用户在自己的浏览器打开终端打印的带 token 地址；你不要把 token 发到外部）。

## 3. 标准工作流

### A. 用户要给某目标新增/更换节点

1. `urnet status --json`：看现有节点、账号槽位、现役占用、`criteria` 摘要。
2. 选一个**没有现役节点**的账号（`accounts[].node_name` 为空）；若所有账号都在役，向用户说明"要扫描就得牺牲 X 节点（IP）"，等确认。
3. 确认条件：`preset pragmatic|strict`、`target us|hk|de|ca|us-california|jp|sg`、`count`、预算候选数（默认建议 50）。
4. 运行扫描（可能 10–60 分钟，用可靠后台方式并把日志写到文件，不要挂在会退出的 shell 上）：
   `urnet scan --account <NAME> --preset pragmatic --target us --budget 50`
   或使用自定义条件文件：`urnet scan --account <NAME> --criteria my.yaml --budget 50`
5. 扫描结束看输出：`qualified > 0` 且 `session_kept=true` 表示**末次会话仍存活且合格**，可立即锁定；否则到候选榜选：
   `urnet candidates --target <target> --qualified`（或 `urnet status --json` 里 `qualified_backups`）。
6. 锁定时若该账号已有新节点则需确认；锁定成功后运行 `urnet export --format clash`（旧配置自动备份在 `<home>/backups/`，新文件 `<home>/best_flclash.yaml`）。
7. 汇报：节点名、出口 IP、城市/州、运营商与类型、IPPure 分、测速中位与时间、基线、延迟、配置路径与备份；提醒 YAML 含凭据。

### B. 用户问"节点现在怎么样 / 速度如何"

1. `urnet retest`（全部）或 `urnet retest --account <NAME>`；也可在 `urnet web` 点「复测全部节点」。
2. 不要只看数字——读 `urnet status --json` 的 `verdict`：
   - **warning + 同步回落**：多条节点一起降到基线的 20–40% 且彼此接近 → 出口拥堵，节点没坏，建议观察，**不要换锁**。
   - **danger + 个别掉线**：某条 `status=dead` 或速度远低于同伴 → 才考虑 `urnet swap`。
3. 汇报用表格：节点 / 出口 IP / 状态 / 当前（测量时间）/ 基线 / 较基线 / 延迟。数字保留两位小数 Mbps、整数 ms。
4. 提醒：跨时段不可比。若距离基线测量已久，不要下"衰退"结论，说明这是同时段对比。

### C. 用户要换掉某条掉线/变差的节点

1. 先看 `candidates --qualified --target <该节点所属 target>` 是否有备选（`qualified_backups`）。
2. 向用户确认：换锁会顶掉现节点 X（IP），并从合格备选按速度降序逐个尝试（最多 4 个）。
3. 得到确认后：`urnet swap --account <NAME> --yes`，随后 `urnet export --format clash`。
4. 失败时：命令会说明尝试了哪些候选及原因；告知用户"当前该账号暂无可用节点，需要重新扫描"，并征得同意后扫描。

### D. 用户想改条件 / 换地区

- 优先改 `urnet web` 的「条件」页，或写一份 YAML 用 `--criteria FILE` 仅对当次生效；要改默认值用看板保存（会写入状态库）。
- 条件字段含义见 `docs/CONDITIONS.md`；未知字段会被明确拒绝。改完用一句话复述"现在的目标/分数上限/速度门槛/策略"。
- 新地区/扩池：`urnet pool build --target <t> --max-pool 300`；必要时在条件里加 `pool_queries`（城市名），并说明池子小时可能找不到真住宅。

### E. Agent 自己排查问题

| 现象 | 先做什么 |
|---|---|
| 所有请求超时 / 状态奇怪 | `urnet doctor`；确认没有本机代理干扰（工具内部已强制直连，但系统级 TUN/防火墙仍可能影响） |
| 扫描一直 `gate_ippure` / `gate_ipinfo` | 看 `urnet candidates --target T` 的原因列；`ipinfo_unavailable` 是限流可换时候重试，`ippure_org_datacenter` 说明池里该 city 多为机房，换城市/扩池 |
| 测速普遍低 | 是否晚高峰？与基线比是否整体同步下降？是则拥堵，不换锁；否则检查本机网络 |
| 命令报"已有一个任务在运行" | 另一个 CLI 或看板任务持有 `operation.lock`；等它结束或让用户确认无进程后删除 `<home>/operation.lock` |
| 看板打不开 | token 已变：每次 `urnet web` 启动都会打印新地址；403 是没有带 token Cookie；端口冲突换 `--port` |

更多见 `docs/RUNBOOK.md` 与 `docs/PITFALLS.md`。

## 4. 汇报格式（给用户）

- 中文、先结论后细节、结构化编号；不空话。
- 数字 4 位以上连写不空格（如 4000 而不是 4 000）。
- 表格列建议：`节点 | 出口 IP | 地区 | 运营商 | IPPure | 测速中位 | 基线 | 较基线 | 延迟 | 状态`。
- 必须包含：测量时间；"未知"项照实列出；对拥堵/掉线/换锁的明确建议；配置与备份文件路径。
- **绝不回显**：完整密钥、`server`、`auth_token`、`port`+凭据组合、状态库里的凭据字段。
- 结尾给出可执行的下一步（例如"要不要我把账号 X 的节点换成备选第一名？"），涉及破坏性操作必须等确认。

## 5. 代码地图（开发时）

- `api.py`：URnetwork REST 客户端（强制 `proxies=None` / `trust_env=False`；`create_provider` 先清活跃再建）。
- `probes.py`：出口 IP、IPPure（x-k/x-t HMAC 握手）、ipinfo（429 退避）、黑名单四源（`unknown` 语义）、测速/延迟。
- `gates.py`：纯函数判定 `evaluate_gates(evidence, criteria)` → `{passed, stage, reasons, warnings, retryable}`，不联网、可单测。
- `criteria.py`：预设、YAML 解析、未知字段/非法值抛出 `CriteriaError`。
- `store.py`：SQLite schema 与全部查询；`nodes` 每账号唯一；`measurements` 全带时间戳；`events` 供看板时间线。
- `scanner.py`：`build_pool` / `scan` / `lock` / `swap` / `retest_nodes`；`OperationLock` 串行化写操作；`NumberedLock("speed")` 串行测速。
- `exporter.py`：`build_overview` / `analyze_nodes`（拥堵 vs 掉线判定）/ `clash_yaml` / `export_clash`（自动备份 + 回读自检）/ `markdown_report`。
- `demo.py`：演示快照与 `simulate_retest` / `demo_lock`（假密钥、假 cid，不联网）。
- `web/server.py`：stdlib `ThreadingHTTPServer`，`127.0.0.1`，token→Cookie，Host/Origin 校验，后台 job 线程；`web/static/` 无构建前端。
- 测试：`python -m unittest discover -s tests -v`，必须全绿且不依赖网络。
