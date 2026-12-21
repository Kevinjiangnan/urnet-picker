# 场景手册（RUNBOOK）

面向使用者，也面向替使用者操作的 AI Agent。所有命令默认数据目录 `~/.urnet-picker`；需要别的目录时在 `urnet` 后加 `--home <DIR>`。

> 破坏性提醒：对**已有现役节点**的账号执行 `scan` / `lock` / `swap` 会顶掉原有会话并使旧凭据失效。
> CLI 需要 `--sacrifice` 或 `--yes`；`urnet web` 会弹出红色确认框。不确定时先 `urnet status --json`。

---

## 0. 首次使用

```bash
# 1) 安装（Python 3.9+）
pip install -e .

# 2) 先看演示（不联网、不需要密钥）：Ctrl+C 停止
urnet web --demo

# 3) 导入密钥：keys.txt 一行一个 urn_xxx，或 "账号名: urn_xxx"
urnet keys import keys.txt
urnet keys list            # 只显示掩码，确认账号名

# 4) 自检（诊断端点可达性，不消耗会话）
urnet doctor
```

密钥放哪：`<home>/keys.json`（本机文件，不会进数据库/日志/报告）。不要把密钥贴进云端对话；需要网页输入时用 `urnet web` 的「账号与密钥」页批量粘贴。

## 1. 第一次筛选（开荒）：美国务实档 1 条

**目标**：从候选池里筛出一条合格的美国真住宅出口，锁住并导出配置。

1. 查现状：`urnet status --json`（新装时 `nodes=[]`）。
2. 选择一个空闲账号（`accounts[]` 里没有 `node_name` 的），例如 `acct1`。
3. 运行扫描（首次会自动建池 + 逐候选建立会话，可能需要 20–60 分钟；建议后台并写日志）：

   ```bash
   urnet scan --account acct1 --preset pragmatic --target us --budget 50
   ```

   进度行会显示每个候选的结果：`[i/N] IP  stage · 原因 (累计合格 k)`。
   `PASS` 表示已过全部硬门槛；被淘汰的候选会写明卡在哪一关及中文原因。

4. 扫描结束时 `qualified > 0` 且 "末次会话已保留"：直接锁定那条 IP（它们会列在 `urnet candidates --target us --qualified`）。

   ```bash
   urnet lock --account acct1 --node <出口IP>
   ```

   锁定会重新建会话、重新跑全部验证（出口 IP ×3、IPPure、ipinfo、黑名单、测速），都通过才保留会话并写入节点。
5. 立即导出：

   ```bash
   urnet export --format clash
   # → <home>/best_flclash.yaml；旧文件自动备份到 <home>/backups/
   ```

   把 YAML 导入 Clash/FlClash（新配置文件，选择 `urnet-picker` 组）。**不要**把这个文件发给别人或提交到仓库。
6. 打开看板：`urnet web`，确认「现役节点」出现刚锁的节点并复测一次。

如果 50 个候选都没合格：
- 看 `urnet candidates --target us` 的原因列（多数是 `ippure_org_datacenter`？说明该地区你拿到的池子机房比例高）。
- 扩池：`urnet pool build --target us --max-pool 300`（可多次），或在条件里加 `pool_queries`（具体城市名）。
- 放宽门槛（谨慎）：例如 `ippure_score_max: 15`；仍须你自己认可，不要假造数据。

## 2. 日常复测（早/晚各一轮即可）

```bash
urnet retest            # 全部现役节点；只测速/延迟，不重建会话
urnet status            # 看结论与表格
```

- **看结论，不单看数字**：`verdict` 会判断"美国节点同步回落且彼此接近 → 出口拥堵，节点正常"；这种情况下**不建议换锁**。
- 同一时段比较才有意义。看板节点卡片显示 `当前 ÷ 基线` 百分比；卡片的"基线"说明写着它来自锁定时还是早间。
- 只复测某一条：`urnet retest --account acct1`，或在看板点开节点卡片 →「复测此节点」。

## 3. 节点掉线 / 显著劣化 → 换锁

判断依据（满足其一）：
- 看板节点状态变「掉线」，或 `urnet retest` 输出"存活"为否；
- 单个节点远低于同伴（例如别人 2.5 Mbps 它 0.3 Mbps）且连续两轮如此；
- 不是全网同步回落。

**换锁前必须确认将断开的节点**（`swap` 会顶掉现节点）：

```bash
urnet candidates --target us --qualified     # 看合格备选队列
urnet swap --account acct1 --yes             # 按速度降序尝试，最多 4 个；成功即保留并更新节点
urnet export --format clash                  # 更新配置
```

- 若所有备选都失败：命令会返回每个候选的失败原因并存留事件；该账号当前没有可用节点，需要重新 `scan`。
- 备选队列来自之前的合格扫描记录（质检时保留了 cid）。**备选在复验时可能因设备离线而失败**，所以 `swap` 会自动尝试下一个。
- 平时不要为了"试试能不能锁"去 `lock` 备选：锁一次就会杀掉现役会话。只有在确认当前节点已死/不可用时才换。

> 香港节点的小经验：港线在晚间往往不跟随美国节点回落（可能逆势上涨），可以单独保留一条 HK 节点做备份线路。适合在条件里单独跑 `--target hk`。

## 4. 手动指定候选锁定（从候选榜挑）

```bash
urnet candidates --target us --qualified
urnet lock --account acct1 --node <出口IP>            # 账号当前无节点时不需要 --yes
# 若账号已有在役节点，命令会提示并需要加 --yes
urnet export --format clash
```

在看板「候选榜」点任意备选行的「锁定」有同样的确认流程，并会列出将顶掉的节点。

## 5. 调整条件

- 临时改一次：写 YAML 后 `urnet scan --criteria my.yaml --budget 50`；`--criteria` 优先于 `--preset`。
- 长期默认：在 `urnet web` →「条件」保存（表单或 YAML 原文）。
- 例：严格档、香港、只看延迟：

```yaml
preset: strict
target: hk
count: 1
strategy: whole_pool
prefer: {isp_class: infra_first, rank_by: latency}
```

- 详情与全部字段见 [`CONDITIONS.md`](CONDITIONS.md)。未知字段/非法值会报错，不会静默忽略。
- 想扩池但找不到目标城市时，在条件里加：

```yaml
pool_queries: ["San Jose", "Fresno", "Stockton"]
```

## 6. 扩池（pool build）

```bash
urnet pool build --target us --account acct1 --max-locations 12 --max-pool 300 --rounds 2
```

- 只调用地点发现与 provider 列表接口，**不建立会话**，不占用账号槽位。
- 输出池内条目数；多次运行会累积（按 `target + provider_cid` 去重）。
- 注意：不同地区池子规模差异大；找不到住宅候选时，用 `candidates` 或报告里的 ASN 分布说明"该地区池内可见设备多为机房"，而不是硬编数据。

## 7. 多账号怎么排

当前版本同一数据目录一次只跑一个任务（`operation.lock` 单写者，`speed.lock` 保证测速串行）。多账号请排队执行：

```bash
urnet scan --account acct1 --preset pragmatic --target us --budget 50
urnet scan --account acct2 --preset pragmatic --target hk --budget 30
```

每个账号独立一个槽位：`status --json` 的 `accounts[]` 会列出各账号当前占用的节点与最近扫描时间。

## 8. 排障

| 现象 | 处理 |
|---|---|
| `已有一个任务在运行` | 另一个 CLI 或看板任务持有 `operation.lock`；等结束；确认没有进程后删除 `<home>/operation.lock` |
| 看板 403 / 需要访问令牌 | 用启动终端里打印的带 `?token=…` 的完整地址打开；每次重启 token 会变 |
| 看板 401 / 其它网页调不动接口 | 正常：接口要求同源 Cookie，跨源请求会被拒 |
| 扫描大量 `gate_ipinfo` 且原因 `ipinfo_unavailable` | 匿名 ipinfo 限流；换时段重试，不要当地区不符。可用 `--json` 看 `retryable` |
| 扫描全是 `gate_ippure`、原因是 `ippure_org_datacenter` | 目标城市池子里多为机房；换城市/扩池，或换地区 |
| 测速普遍低但延迟正常 | 先看是否全网同步回落（拥堵），不要急着换锁 |
| `doctor` 显示某检测站点 fail | 检查本机 DNS/网络/防火墙；该站点不可达时相关闸门会记 unknown，不要手工填结果 |
| 导出报"没有可导出的现役节点" | 全部节点被标记掉线或还没锁定；先 `swap` 或 `scan` + `lock` |

## 9. 备份与恢复

- 每次 `export` 覆盖旧配置前，会把旧文件复制到 `<home>/backups/<name>_<时间戳>.yaml`。
- 状态库在 `<home>/urnet.db`（含节点凭据）；要整机迁移就复制整个数据目录，**注意这是含密钥与凭据的目录，勿外发**。
- 密钥文件 `<home>/keys.json` 丢了不影响已锁节点继续跑（凭据在节点表里），但之后无法扫描或换锁——需要重新导入密钥。
- 事件与测量历史都在 `urnet.db`；删除它等于全新开始（先停掉 `urnet web`）。
