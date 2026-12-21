# urnet-picker

> 本地运行的 URnetwork 住宅出口筛选器：扫候选池 → 逐层验证真住宅出口 → 锁会话 → 导出 Clash / FlClash 配置。
> 附一份给 AI Agent 的说明书——把仓库丢给你的 Agent，它就知道怎么做。

![urnet-picker 本地看板](docs/screenshot.png)

## 这是什么

URnetwork 的免费账号**同一时间只允许 1 条活跃代理会话**，而池子里的出口设备大量是机房、共享主机或随时关机的个人电脑。`urnet-picker` 把"挑一条能长期用的真住宅出口"这件事，做成可重复、可审计、可交给 Agent 的本地工作流：

- **筛选**：出口 IP 连续多次一致 → IPPure 判真住宅且低风险分 → ipinfo 独立复核 → 四份黑名单 → 实测下载速度（5 MB × 3 次取中位）；
- **证据**：每个候选挂在哪一关、原因是什么、原始双源字段都留在本机 SQLite 里；**未知就是未知，不猜**；
- **锁定**：对合格候选重建会话、完整复验、保留会话，产出 `best_flclash.yaml`（`type: http` + `tls: true`）；
- **运维**：复测全部节点、较基线对比、"全网同步回落是出口拥堵还是节点坏了"的判定、按合格备选队列换锁；
- **给 Agent**：仓库根目录的 [`AGENTS.md`](AGENTS.md) 是入口，配套 [`docs/RUNBOOK.md`](docs/RUNBOOK.md) 与 [`docs/PITFALLS.md`](docs/PITFALLS.md)；
- **本地看板**：`urnet web` 只监听 `127.0.0.1`，一次性访问令牌 + 同源校验；无 CDN、无遥测、无云同步。

**它不做什么**：不注册账号、不绕过限流、不转发流量。密钥只在发起 URnetwork API 请求时作为 `Authorization` 头发往 `api.bringyour.com`。

## 30 秒上手

需要 Python 3.9+（开发与测试环境 3.13）。

```bash
git clone https://github.com/Kevinjiangnan/urnet-picker.git
cd urnet-picker

python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .

urnet web --demo          # 先看演示数据：无需密钥、不联网；Ctrl+C 停止
```

真实使用：

```bash
urnet keys import keys.txt     # 批量导入：一行一个 urn_xxx，或 "账号名: urn_xxx"
urnet doctor                   # 自检：数据目录、密钥、各端点可达性（直连）
urnet scan --account acct1 --preset pragmatic --target us --budget 50
# 扫描输出里出现 PASS 且末次会话保留后：
urnet lock --account acct1 --node <出口IP或cid>
urnet export --format clash    # 写出 ~/.urnet-picker/best_flclash.yaml，旧文件自动备份
urnet web                      # 日常看板：节点、候选榜、复测、换锁、导出
```

> 想换个数据目录：`urnet --home D:\urnet-home ...`，或设环境变量 `URNET_HOME`。默认 `~/.urnet-picker`。
> `pip install -e .` 之前也可以用 `python -m urnet_picker ...`（需 `PYTHONPATH=src` 或已安装）。

## 把仓库交给你的 Agent

1. 把仓库地址或本地目录发给你的 Agent（Claude Code、Codex、WorkBuddy 等都可以）。
2. 让它先读 `AGENTS.md`。它会按你给的条件与现役节点状态，调用 `urnet` 命令并汇报。
3. **密钥不要贴进云端对话**——贴进对话就等于交给了模型。让它在本地运行 `urnet keys import`，或者在 `urnet web` 的「账号与密钥」页粘贴。
4. 可直接复制 [`prompts/handoff.md`](prompts/handoff.md) 里的话术，例如：

   > 读 AGENTS.md 和 docs/RUNBOOK.md。我的 `keys.txt` 在 D:\keys.txt，先导入并运行 urnet doctor；
   > 我想筛 1 条美国真住宅出口，务实档，预算 50。开始前先告诉我用哪个账号、会不会顶掉现役节点；
   > 出结果后用表格给我证据（IP、城市、运营商、IPPure、测速、较基线），不要回显密钥。

Agent 会被要求遵守的硬规则（详见 `AGENTS.md`）：

- 任何会**顶掉现役会话**的操作（对有现役节点的账号 `scan`、`lock`、`swap`）必须先停下来向你确认，并写明将断开的节点名与 IP；
- 不编造数据，查不到写"未知"；测速跨时段不做直接比较；
- 导出配置后提醒你 YAML 含会话凭据；不把密钥、状态库、导出的 YAML 提交到仓库或发到外部。

## 筛选口径

| 关卡 | 判定 | 备注 |
|---|---|---|
| 出口 IP | 连续 `ip_checks`（默认 3）次一致 | 任何一次查不到或结果不同即淘汰 |
| IPPure | `is_residential=true`；风险分 ≤ `ippure_score_max`；ASN 机构不含机房关键词、ASN 类型非 hosting；国家/州与目标一致 | 取不到数据记未知并按宁缺毋滥淘汰 |
| ipinfo | 与 exit IP、国家、州一致；`org` 非机房 | 429/406 是限流，算检测失败（可重试），**不算地区不符** |
| 黑名单 | blocklist.de / FireHOL L1 / IPSum / Spamhaus 无 `hit` | 被 Cloudflare 拦或解析不了记 `unknown`：既不判命中，也不算干净；Spamhaus 的 PBL 不算恶意命中 |
| 测速 | 5 MB 下载 × 3 次取中位 ≥ `speed_min_mbps`（务实档 2.0，严格档 4.0） | 串行执行并用本机锁避免并发干扰；单次不算数 |

软偏好（只影响排序，不淘汰）：`prefer.isp_class: infra_first` 会优先考虑基础设施/骨干型 ISP，个人电脑型与已知不稳定的网段排在后面；Scamalytics 风险分只作参考，过高（≥75）会在证据里留一条 warning。

**候选池**：`urnet scan` 发现池子为空时会先按目标地区发现 location、累积 provider 候选（`urnet pool build` 可单独扩池）。`resfirst` 顺序优先 tier 3 与低标称带宽的设备——实测其中住宅比例更高。

**判定"拥堵还是坏了"**：看板与 `urnet status` 会比较各节点"当前速度 ÷ 基线"。
如果美国节点同步回落到基线的 25–31%（且彼此接近），结论是晚高峰出口拥堵、节点本身正常，**不建议换锁**；若某条单独掉线或明显异于同伴，才考虑 `urnet swap`。

## 本地看板

`urnet web`（真实数据）或 `urnet web --demo`（演示数据；无需密钥、不联网）：

| 视图 | 内容 |
|---|---|
| 总览 | 四项指标、复测结论横幅、六节点卡片（基线/当前速度对比条、较基线百分比、延迟、ISP 类型）、今日动态、条件摘要、操作栏 |
| 候选榜 | 全部合格候选，按测速降序；可筛选/搜索；每条可「锁定」（现役节点不可重复锁定） |
| 账号与密钥 | 批量导入密钥（仅显示掩码）、各账号槽位与现役节点状态、「换锁」「删除密钥」 |
| 筛选记录 | 每次建会话的留档：阶段、原因、双源信息、测速 |
| 条件 | 常用设置表单 + YAML 原文两种编辑方式 |

安全设计：只绑定 `127.0.0.1`；启动时生成一次性访问令牌，打开带 `?token=…` 的地址后换取 `HttpOnly; SameSite=Strict` Cookie；所有写请求校验 `Host` 与 `Origin`；CSP 禁止外部脚本/样式；密钥永不出现在任何 API 响应里。演示模式使用临时目录、假密钥、假 cid。

## 命令速查

```
urnet init [--demo]
urnet keys add <账号> <urn_xxx>
urnet keys import <文件|->          # 支持 "账号: urn_xxx" 或裸 key（自动命名 acct1…）
urnet keys list | keys remove <账号>
urnet pool build --target us [--account NAME] [--preset pragmatic] [--max-pool 300]
urnet scan --account NAME [--preset pragmatic|strict] [--target us|hk|de|us-california|…]
           [--criteria FILE] [--budget 50] [--stop-after N] [--order resfirst|rand|bpsasc|bpsdesc]
           [--sacrifice] [--no-build] [--json]
urnet candidates [--target T] [--account A] [--qualified] [--limit 100] [--json]
urnet lock --account NAME --node <IP|cid> [--target T] [--criteria FILE] [--yes] [--json]
urnet swap --account NAME [--target T] [--tries 4] [--yes] [--json]
urnet retest [--account NAME] [--json]
urnet status [--json]
urnet export --format clash|report|json [--output PATH]
urnet doctor [--json]
urnet web [--port 8765] [--demo] [--no-browser]
```

- `--sacrifice` / `--yes` 是对**破坏性操作**的明确确认：会顶掉该账号现役会话并使旧凭据立即失效。
- 同一数据目录同一时间只运行一个任务（`<home>/operation.lock`）；异常中断后可手动删除该锁文件。
- 默认目标：`us`、`hk`、`de`、`ca`（等于 `us-california`）、`uk`、`jp`、`sg`，可传 `--target us-california` 这种 `国家-州` 形式。

## 筛选条件（显式、可改）

条件不是写死在代码里的。默认档位在 `<home>/urnet.db` 的 `criteria` 表里，也可以每次用 `--criteria file.yaml` 覆盖：

```yaml
preset: pragmatic            # pragmatic（务实档）| strict（严格档）
target: {country: US, state: null}   # 加州写 state: California
count: 1
strategy: until_first        # until_first（扫到合格即停）| whole_pool（扫完预算再择优）
hard:
  ip_checks: 3
  geo_sources: [ippure, ipinfo]
  residential: true
  ippure_score_max: 10       # 严格档 5；null = 不限
  blocklists: [blocklist_de, firehol, ipsum, spamhaus]
  speed_min_mbps: 2.0        # 严格档 4.0
  speed_runs: 3
  speed_bytes: 5000000
  latency_runs: 5
prefer:
  isp_class: infra_first     # 或 none
  rank_by: speed             # 或 latency
```

完整字段、校验规则与多地区示例见 [`docs/CONDITIONS.md`](docs/CONDITIONS.md) 和 `examples/`。

## 文档地图

- [`AGENTS.md`](AGENTS.md) — **给 AI Agent 的操作总则**（先读这个）
- [`docs/RUNBOOK.md`](docs/RUNBOOK.md) — 场景手册：首筛 / 晨间换血 / 晚间复测 / 掉线换锁 / 调条件 / 排障
- [`docs/PITFALLS.md`](docs/PITFALLS.md) — 踩过的坑与设计取舍（为什么强制直连、为什么 unknown 不能算干净、为什么凭据只认最后一次会话……）
- [`docs/CONDITIONS.md`](docs/CONDITIONS.md) — 条件 schema 与示例
- [`prompts/handoff.md`](prompts/handoff.md) — 直接复制给 Agent 的话术模板
- [`SECURITY.md`](SECURITY.md) — 安全模型与密钥存放位置

## 目录结构

```
urnet-picker/
├── AGENTS.md / CLAUDE.md        # Agent 入口
├── src/urnet_picker/
│   ├── cli.py                   # argparse 子命令
│   ├── criteria.py              # 条件 schema、预设、校验
│   ├── keys.py                  # 本机密钥库 keys.json（不进数据库）
│   ├── store.py                 # SQLite：账号/池/筛选/节点/测量/事件/条件
│   ├── api.py                   # URnetwork API 客户端（强制直连）
│   ├── probes.py                # 出口 IP / IPPure / ipinfo / 黑名单 / 测速 / 延迟
│   ├── gates.py                 # 纯函数闸门判定（可离线单测）
│   ├── scanner.py               # 建池、扫描、锁定、换锁、复测
│   ├── exporter.py              # Clash YAML / 报告 / 结论判定
│   ├── demo.py                  # 演示数据与演示操作
│   └── web/                     # 本地看板（stdlib HTTP 服务 + 无构建前端）
├── docs/  prompts/  examples/  tests/
└── .github/workflows/tests.yml
```

## 开发与测试

```bash
python -m unittest discover -s tests -v     # 21 个离线测试，不访问网络
```

测试覆盖条件校验、密钥库、闸门判定（含 unknown 语义与可重试标记）、状态库、导出与备份、看板鉴权与跨源拦截。演示数据是 2026-12-21 晚实录的**匿名化快照**：城市、运营商、评分与速度来自当晚记录，**IP 全部替换为 RFC 5737 文档保留地址**，密钥、cid 与会话凭据均为假值，不包含任何真实节点或备选清单。

## English summary

`urnet-picker` is a **local-first** residential exit picker for URnetwork free accounts, built for people who hand repositories to their AI agents.

- **Pipeline**: discover provider pool → create one session per candidate → staged gates (exit-IP consistency ×3, IPPure residential & risk score, ipinfo cross-check, four blacklists, median speed of 3×5 MB) → lock the winner (re-verify, keep the single free-tier session) → export Clash/FlClash YAML.
- **State machine on SQLite**: accounts (1 session slot each), pools, sweeps with evidence, locked nodes, measurement history, events, criteria. Unknown probe results are stored as `unknown` — never guessed.
- **Agent-ready**: `AGENTS.md` + `docs/RUNBOOK.md` + `docs/PITFALLS.md` encode the operational rules (when to ask the human before replacing a live session, how to tell peak-hour congestion from a dead node, why speed comparisons must be same-window).
- **Local dashboard**: `urnet web` on `127.0.0.1` with a one-time token cookie, Host/Origin checks, CSP, no CDN or telemetry; `--demo` runs on seeded snapshot data without keys or network.
- **Keys stay local**: stored only in `<home>/keys.json`; only sent to `https://api.bringyour.com` as the Bearer token. No cloud, no server, no analytics.

See [`README.en.md`](README.en.md) for the English quickstart and command reference.

## 免责声明

- 本项目为非官方的个人自用工具，与 URnetwork / bringyour 官方无关；其 API 为未公开接口，可能随时变动或限流。
- 免费档的限制（如每账号同时 1 条会话）请自行遵守服务条款；请勿用于滥用、批量注册或违反当地法律的行为。
- 导出的 `best_flclash.yaml` 与会话凭据等同于临时账号，请勿公开分享；`<home>` 目录（含 `keys.json`、`urnet.db`）不要提交到任何仓库。
- 节点质量受时段、线路与设备在线状态影响，本项目只保证筛选过程可复核，不保证任何可用性。

## License

MIT — 见 [`LICENSE`](LICENSE)。
