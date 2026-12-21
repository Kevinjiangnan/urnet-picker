# 安全模型与密钥处理

## 设计原则

1. **本地优先**：没有后端服务、没有云同步、没有遥测。`urnet web` 只监听 `127.0.0.1`。
2. **密钥最小暴露**：
   - 密钥存放在 `<home>/keys.json`（Unix 上尽力设为 0600），**不写入 SQLite、日志、报告、看板总览**。
   - 看板/JSON 只返回掩码（如 `urn_DEM…0000`）。
   - 唯一发出密钥的地方：`Authorization: Bearer <key>` 请求 `https://api.bringyour.com`。
   - 演示模式使用假密钥（`urn_DEMO…`）、假 cid 与 `.invalid` 主机名；`--demo` 不会联网。
3. **会话凭据**：锁定节点的 `server`（包含 `auth_token`）与 `port` 存在 `<home>/urnet.db` 的 `nodes` 表与导出的 `best_flclash.yaml` 中。这两处属于敏感文件：
   - 不要提交到 git（`.gitignore` 已覆盖常见名字）；
   - 不要外发 YAML、数据库、数据目录；
   - 会话掉线后凭据自然失效，但不影响此前泄露的账号密钥——如怀疑泄露，请到 URnetwork 侧轮换 key。
4. **破坏性操作护栏**：免费档每账号仅 1 条活跃会话。`scan` / `lock` / `swap` 对已有节点的账号需要显式确认参数（`--sacrifice` / `--yes`），看板中有红色后果提示与二次确认。

## 本地看板的防护

- 仅绑定 IPv4 `127.0.0.1`，除非你改代码否则不可从局域网/公网访问。
- 启动时生成随机一次性访问令牌，打印到终端；访问 `http://127.0.0.1:<port>/?token=<token>` 后换取 `HttpOnly; SameSite=Strict; Path=/` Cookie。令牌每次启动都会变化。
- 所有接口要求有效 Cookie；写请求额外校验 `Host` 与 `Origin`（缺失 Origin 的非浏览器客户端仍需要 Cookie），防跨站请求伪造与 DNS rebinding。
- 响应头：`Content-Security-Policy: default-src 'self'`（无 CDN、无内联脚本）、`X-Frame-Options: DENY`、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`Cache-Control: no-store`。
- 请求体大小上限 128 KB。

## 威胁模型（诚实说明）

| 场景 | 防护 |
|---|---|
| 用户本机其它网页尝试读接口或发指令 | SameSite=Strict Cookie + Host/Origin 校验 + CSP |
| 局域网/公网访问 | 只绑定 127.0.0.1；不要把端口做端口转发或反向代理 |
| 恶意依赖包窃取密钥 | 只有 `requests` 与 `PyYAML` 两个常见依赖；建议用虚拟环境（`python -m venv .venv`） |
| 同机恶意进程读取 `keys.json` / `urnet.db` | 操作系统文件权限（0600 尽力）；无法防御拥有同用户权限的恶意程序 |
| 本机代理软件劫持 | 工具内所有 API 与检测请求强制直连；但系统级 TUN/防火墙仍可能影响连通性（用 `urnet doctor` 检查） |
| 浏览器扩展读取本地页面 | 页面不展示完整密钥；令牌不进入第三方来源 |

## 报告问题

如发现安全问题，请不要在公开 issue 里贴出密钥、数据库或完整 YAML。通过 GitHub 仓库的私人渠道或 issue 描述复现步骤即可。
