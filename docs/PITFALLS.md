# 踩过的坑与设计取舍

这些不是理论上的注意事项，而是这套筛选在实际运行中真实踩过、并已固化进代码的教训。自己重写这套流程时，最容易在同样的地方翻车。

## 1. 所有 API 与检测流量必须强制直连

- 本机开着 Clash / V2Ray / 系统代理或 TUN 时，`requests` 会默认读取 `HTTP_PROXY` / `HTTPS_PROXY`，把 URnetwork API 与检测站点也送进代理——出口地区、ASN、风险分全部被污染，甚至出现"代理套代理"。
- 代码里的做法：每个 `requests.Session` 都设 `trust_env = False`，请求显式传 `proxies={"http": None, "https": None}`（`api.py`、`probes.py`、`cli.py doctor`）。
- 只有验证出口时才走刚建好的代理：`proxies={"http": proxy_url, "https": proxy_url}`，其中 `proxy_url = https://<auth_token>.<proxy_host>:<port>`。
- **不要**为了"省事"把全局 `proxies` 恢复成默认值。

## 2. 免费档每账号同时只有 1 条活跃会话

- `POST /network/auth-client` 新建一条，就会顶掉该账号旧的那条；旧凭据立刻失效，没有任何宽限。
- 因此"扫描"本身就会杀掉该账号的现役节点。工具用显式确认护栏：
  - 对已有现役节点的账号跑 `scan` 必须加 `--sacrifice`；`lock` / `swap` 必须加 `--yes`。
  - 看板里对应操作都有红色后果提示与二次确认。
- 扫到合格节点后**末次会话**会被保留；如果最后一个是淘汰候选，脚本会主动 `clear_all()`，不把账号留在"占着一条废会话"的状态。
- 换锁（swap）过程中每个备选都要重建会话。**不要在节点健康时反复试锁**：试一次就杀一次现役会话。

## 3. 配置凭据只认最后一次成功会话

- Clash 的 `server` 字段是 `<auth_token 小写>.<proxy_host>`，`port` 是 `https_proxy_port`。`auth_token` 属于某一次具体会话，不是账号固有属性。
- 锁定/换锁成功后必须**立即导出**，否则下一次对该账号建会话会让刚导出的配置作废。
- 工具在 `lock()` 里：先 `create_provider`（内部先 `clear_all`），再用 `GET /network/proxies` 读回活跃会话的真实凭据，复验通过后写入节点。导出永远读节点表，不读历史记录。

## 4. IPPure 的浏览器签名握手

- `api.ippure.com` 的反爬不是普通 UA 检查：
  1. 先发一次不带头部的 GET，响应带 `x-k` / `x-t`；
  2. 用 `x-k` 作密钥对 `GET-<完整URL>--<毫秒时间戳>`（注意是**双连字符**）做 HMAC-SHA256，下一次请求带 `x-k` 与 `x-t: <t>-<sig>`；
  3. 两次请求要复用同一 TLS 连接（`requests.Session` keep-alive），时间戳按服务端时钟校准。
- 已在 `probes.py` 实现。取不到数据时记 `ippure_unavailable_*`，按"宁缺毋滥"淘汰该候选，**不猜结果**。

## 5. unknown 的三种含义，别混为一谈

| 来源 | 失败时的处理 |
|---|---|
| IPPure 基础/风险分拿不到 | 记 `ippure_unavailable_*` → 淘汰候选（无法证明是干净住宅） |
| ipinfo 429 / 406 / 超时 | 记 `ipinfo_unavailable`，标 `retryable` → 不算地区不符，换时段或重试；不要当作假住宅 |
| 黑名单被 Cloudflare 拦 / 返回 HTML | 记 `unknown`：既不判命中，也不算干净；在证据与报告里原样展示 |
| 测速失败 / 次数不足 | 记 `speed_unknown` / `speed_insufficient_runs` → 淘汰 |

- `blocklist.de` 必须带 `?format=json`，否则返回 HTML。
- Spamhaus 的网页查询常年被 Cloudflare 拦；DNS ZEN 查询只把 SBL/CSS/XBL 视为命中，**PBL 是动态段策略标注，不算恶意命中**。
- FireHOL L1 与 IPSum 走本地缓存（`<home>/cache`，12 小时 TTL），支持多镜像回退；下载到 HTML 会被拒绝而不是解析出 0 条。

## 6. 测速必须在同一时段比较

- 实测某天：晚高峰美国节点同步掉到早间基线的 25%–31%，而同一时间香港节点逆势涨到 147%。这是国内出口拥堵与线路差异，不是节点全部坏了。
- 所以：
  - 测速串行执行（`speed.lock`），用 5 MB 下载 × 3 次取中位，单次不算数；
  - 每条测量都带时间戳；看板与 `status` 的结论横幅比较的是"当前 ÷ 该节点基线"，并检查**美国节点是否同步 + 幅度接近**；
  - 同步回落且幅度接近 → 判"拥堵，节点正常，不建议换锁"；个别掉线或显著异于同伴 → 才建议换锁。
- 想比较两个候选，必须在同一窗口内各自测速；不要拿晚上的数据和早上的数据直接比。

## 7. 节点体质：基础设施型 vs 个人电脑型

- 个人 PC 型节点随主人作息开关机：早晚在线、深夜/白天掉线很常见；某些转售/家宽段（如已知的 Glide 段）速度会在两天内腰斩再腰斩。
- 骨干/基础设施型 ISP 段通常全天在线、容量大，更适合做主力。
- `classify_isp()` 只是**排序启发式**：`Atlas / RCN / Charter / Versatel / HKBN / HGC …` 归为 `infra`，`Glide / Mediacom` 与两个已知不稳定网段归为 `personal`，其余 `unknown`。它从不作为淘汰门槛（`prefer.isp_class: infra_first` 只影响顺序与提示）。

## 8. 候选池发现与 API 小脾气

- Base 必须 HTTPS（`http://api.bringyour.com` 会 301）；请求头 `Authorization: Bearer <key>` + `Content-Type: application/json`。
- `find-providers2` 的 `rank_mode` 只认 `quality` 与 `speed`；`offset`、`page`、`cursor`、`price` 等其他参数无效。
- 单次调用只返回 12–20 条，重复调用会**饱和**；需要用多个 location、`quality/speed` 两种模式、多 location 组合切片来扩池。`build_pool()` 就是按这个思路写的。
- 城市级 location 才查得准；`find-provider-locations` 传州名/国名/精确城市名，模糊前缀经常直接返回 0 条。
- 不同地区池子差异大：美国/香港较容易出住宅候选，德国池实测几乎全是机房 ASN。找不到时如实汇报并附 ASN 分布证据，不要硬凑。

## 9. 进程、锁与后台运行

- Windows 没有 `fcntl`：本工具用 `O_CREAT|O_EXCL` 文件锁（`operation.lock` 单写者、`speed.lock` 测速串行），跨平台可用。
- 后台长任务不要挂在即将退出的 shell 里（没有 `nohup` 时可被连带杀掉）；用 Agent 的后台机制或独立窗口，并加 `-u` / `PYTHONUNBUFFERED=1`，日志要 `flush`。
- `operation.lock` 是单数据目录、一次只跑一个任务。异常中断留下锁文件时，确认本机没有 `urnet` 进程后再手动删除。
- SQLite 用 WAL、每次操作短连接；看板与 CLI 共用同一 `<home>` 时，写操作统一经过文件锁。

## 10. 密钥与仓库卫生

- 密钥只存 `<home>/keys.json`（权限 0600 尽力），**不进数据库**，导出/状态接口只返回掩码。
- 真实使用产生的 `urnet.db`、`keys.json`、`best_flclash.yaml`、`backups/` 都在数据目录，不要放进仓库；`.gitignore` 已覆盖常见文件名。
- 仓库里的演示数据是匿名化快照：**假密钥**（`urn_DEMO…`）、**假 cid**（`demo-cid-…`）、**假凭据**（`demo-*.edge.invalid`）；城市、运营商、评分与速度来自 2026-12-21 晚的实录，但**所有 IP 均替换为 RFC 5737 文档保留地址**（`198.51.100.x`、`203.0.113.x`、`192.0.2.x`），不暴露真实现役节点与备选清单；界面明确标注"演示数据"。
- 看板只绑定 `127.0.0.1`：一次性 token 换 HttpOnly `SameSite=Strict` Cookie，写请求校验 `Host` 与 `Origin`，响应带 CSP 且不引入外部资源。不要把端口转发/反代到公网。
- 不要把 `urn_xxx` 贴进云端对话；需要导入时用本地命令或本地看板。

## 11. 凭据在文件里，不在口头汇报里

- 看板总览、节点详情、报告、`--json` 输出全部不包含 `server`/`port`；只有 `<home>/best_flclash.yaml` 与 `<home>/urnet.db` 的 `nodes` 表有完整会话凭据。
- 因此：导出 YAML 不要外发；截图或剪贴日志时注意不要包含 YAML 文件内容。
