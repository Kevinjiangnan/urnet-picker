# 筛选条件（criteria）

条件是一份显式 YAML，既是 CLI `--criteria` 的输入、状态库里的默认配置，也是看板「条件」页读写的数据。**未知字段会被拒绝**，不会被静默忽略。

## 最小示例

```yaml
target: us
preset: pragmatic
```

等价于：目标美国（不限州）、务实档（IPPure 住宅且 ≤10 分、测速中位 ≥2.0 Mbps）、需要 1 条、扫到合格即停。

## 完整字段

| 字段 | 取值 | 默认 | 说明 |
|---|---|---|---|
| `name` | 字符串 | 档位名 | 仅展示用 |
| `preset` | `pragmatic` \| `strict` | `pragmatic` | 先套用档位预设，再用下面的字段覆盖 |
| `target` | `{country: "US", state: null}` 或别名 | `us` | `country` 两位代码；`state` 为 `null` 表示不限州。别名：`us` `hk` `de` `ca`（= `us-california`）`uk` `jp` `sg`；也可直接写 `us-california` 形式给 `--target` |
| `count` | 1–20 | 1 | 需要合格的数量；`until_first` 策略下达到即停 |
| `strategy` | `until_first` \| `whole_pool` | `until_first` | 前者够一个就停（保留末次会话）；后者扫完预算再从候选榜择优锁定 |
| `hard.ip_checks` | 1–5 | 3 | 出口 IP 连续一致次数 |
| `hard.geo_sources` | `ippure`, `ipinfo` 的非空子集 | `[ippure, ipinfo]` | 地区双源复核；只留 `ippure` 会跳过 ipinfo |
| `hard.residential` | `true` \| `false` | `true` | 是否要求 IPPure `is_residential=true`（且非机房 ASN / 非 hosting 类型） |
| `hard.ippure_score_max` | 0–100 或 `null` | 10（严格档 5） | IPPure 风险分上限；`null` 表示不限分 |
| `hard.blocklists` | `blocklist_de` `firehol` `ipsum` `spamhaus` 的子集 | 四项全开 | 任一 `hit` 淘汰；`unknown` 只记录不淘汰 |
| `hard.speed_min_mbps` | 0–1000 | 2.0（严格档 4.0） | 测速中位下限 |
| `hard.speed_runs` | 1–10 | 3 | 下载测速次数，取中位 |
| `hard.speed_bytes` | 200000–50000000 | 5000000 | 每次下载字节数 |
| `hard.latency_runs` | 1–10 | 5 | 延迟取样次数（1 字节下载），仅作参考与 `rank_by: latency` 排序 |
| `prefer.isp_class` | `infra_first` \| `none` | `infra_first` | 排序偏好：基础设施型 ISP 优先；`none` 不区分。**不是门槛** |
| `prefer.rank_by` | `speed` \| `latency` | `speed` | 合格备选队列的排序依据 |
| `pool_queries` | 字符串列表 | `[]` | 额外的地点发现关键词（城市名等），帮助扩池；最多 20 个 |
| `note` | 字符串 | — | 备注，≤200 字符 |

## 预设

| 档位 | `ippure_score_max` | `speed_min_mbps` | 说明 |
|---|---|---|---|
| `pragmatic` 务实档 | 10 | 2.0 | 命中率与质量的折中，日常首选 |
| `strict` 严格档 | 5 | 4.0 | 宁可多扫、不降标准 |

预设只是上述字段的默认值；任何字段都可以被显式覆盖。例如：

```yaml
preset: strict
target: {country: US, state: California}
count: 1
hard:
  speed_min_mbps: 3.0
  blocklists: [blocklist_de, firehol, ipsum]   # 关掉常被 Cloudflare 拦的 Spamhaus
prefer:
  isp_class: infra_first
  rank_by: latency
pool_queries: ["Fresno", "Stockton", "Bakersfield"]
```

## 多地区示例

香港（晚间往往比美线更稳；可单独保留一条）：

```yaml
preset: pragmatic
target: hk
count: 1
prefer: {isp_class: infra_first, rank_by: speed}
```

德国（实测池内机房比例很高，建议同时扩池并接受"可能筛不到"）：

```yaml
preset: pragmatic
target: de
count: 1
pool_queries: ["Berlin", "Hamburg", "Munich", "Frankfurt", "Cologne"]
```

## 行为说明

- **硬门槛顺序**：出口 IP → IPPure → ipinfo → 黑名单 → 测速。前面不过就不做后面的昂贵检测（省时间与会话）。
- **`unknown` 语义**：
  - IPPure 取不到数据 → 淘汰（`retryable: true`）。
  - ipinfo 限流/不可达 → 本候选记 `gate_ipinfo`（`retryable: true`），**不算地区不符**，可在别的时段重试。
  - 黑名单被拦截/解析不了 → 记 `unknown`，既不判命中，也不算干净；`hit` 才淘汰。
  - 测速失败 → `speed_unknown`，淘汰。
- **清空字段**：不想设分数上限写 `ippure_score_max: null`（YAML 空值也可以）。看板表单里留空即 `null`。
- **保存位置**：看板「保存」写入 `<home>/urnet.db` 的 `criteria` 表（默认条件）；`--criteria` 文件仅对当次命令生效，不覆盖默认值。
- **候选池为空时**：`scan` 会先按目标自动建池（`urnet pool build`）。想先扩池再扫，单独跑 `pool build`。
- **校验失败**：CLI 退出码 2 并打印中文原因；看板会 toast 错误信息，不会保存半截条件。
