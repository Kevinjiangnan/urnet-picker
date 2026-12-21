"""Command-line interface for urnet-picker."""
from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from . import __version__, exporter, gates, scanner
from .api import URClient
from .criteria import (
    CriteriaError, PRESETS, criteria_for_target, default_criteria, dump_criteria,
    load_criteria, normalize_criteria, summarize,
)
from .keys import KeyVault
from .paths import BusyError, OperationLock, ensure_home, log
from .store import Store

PUBLIC_NODE_FIELDS = [
    "id", "account", "account_label", "name", "target", "provider_cid", "exit_ip", "city", "region",
    "country", "country_label", "org", "asn", "isp_class", "locked_at", "baseline_mbps", "baseline_note",
    "baseline_at", "status", "alive", "current_mbps", "ratio", "ratio_pct", "latency_ms", "latest",
]


# ---------------------------------------------------------------------------
# tiny table printer (handles CJK width)
# ---------------------------------------------------------------------------
def _dw(s: Any) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in str(s))


def _pad(s: Any, width: int, right: bool = False) -> str:
    s = str(s)
    gap = max(0, width - _dw(s))
    return (" " * gap + s) if right else (s + " " * gap)


def print_table(headers: List[str], rows: List[List[Any]], right_cols: Optional[List[int]] = None) -> None:
    right_cols = right_cols or []
    widths = [_dw(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], _dw(cell))
    line = "  ".join(_pad(h, widths[i]) for i, h in enumerate(headers))
    print(line)
    print("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in rows:
        print("  ".join(_pad(cell, widths[i], i in right_cols) for i, cell in enumerate(row)))


def _out_json(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def public_node(n: Dict[str, Any]) -> Dict[str, Any]:
    return {k: n.get(k) for k in PUBLIC_NODE_FIELDS if k in n}


def _load_ctx(args: argparse.Namespace):
    home = ensure_home(Path(args.home) if getattr(args, "home", None) else None)
    store = Store(home)
    vault = KeyVault(home)
    return home, store, vault


def _ensure_default_criteria(store: Store) -> None:
    if not store.get_criteria("default"):
        store.save_criteria("default", dump_criteria(default_criteria("pragmatic", "us")))


def _resolve_criteria(store: Store, args: argparse.Namespace) -> Dict[str, Any]:
    _ensure_default_criteria(store)
    if getattr(args, "criteria", None):
        c = load_criteria(Path(args.criteria))
        if getattr(args, "target", None):
            c = criteria_for_target(c, args.target)
        return c
    preset = getattr(args, "preset", None)
    target = getattr(args, "target", None)
    if preset:
        return default_criteria(preset, target or "us")
    row = store.get_criteria("default")
    c = normalize_criteria(yaml.safe_load(row["content"]) if row else {})
    if target:
        c = criteria_for_target(c, target)
    return c


def _confirm_or_fail(args: argparse.Namespace, exc: scanner.ScanError) -> int:
    print(f"需要确认：{exc}", file=sys.stderr)
    print("确认后重新执行并加 --yes（scan 用 --sacrifice）。", file=sys.stderr)
    return 2


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------
def cmd_init(args: argparse.Namespace) -> int:
    home, store, vault = _load_ctx(args)
    _ensure_default_criteria(store)
    if args.demo:
        from .demo import seed_demo

        seed_demo(store, vault)
        print(f"演示数据已就绪：{home}")
        print(f"启动看板：urnet web --demo   （或直接：urnet web --port 8765）")
        return 0
    print(f"urnet-picker 已初始化：{home}")
    print("下一步：")
    print("  1) urnet keys import keys.txt        # 批量导入密钥（一行一个 urn_xxx，或 名称: urn_xxx）")
    print("  2) urnet scan --account acct1 --preset pragmatic --target us --budget 50")
    print("  3) urnet web                          # 打开本地看板")
    return 0


def cmd_keys(args: argparse.Namespace) -> int:
    home, store, vault = _load_ctx(args)
    if args.keys_cmd == "add":
        r = vault.add(args.name, args.key)
        store.upsert_account(args.name)
        print(f"已{'更新' if r == 'updated' else '添加'}账号 {args.name}（{args.key[:7]}…）")
        return 0
    if args.keys_cmd == "import":
        if args.file == "-":
            text = sys.stdin.read()
        else:
            p = Path(args.file)
            if not p.exists():
                print(f"找不到密钥文件：{p}", file=sys.stderr)
                return 1
            text = p.read_text(encoding="utf-8-sig")
        res = vault.import_text(text)
        for n in res["added"] + res["updated"]:
            store.upsert_account(n)
        if args.json:
            _out_json(res)
        else:
            print(f"导入完成：新增 {len(res['added'])}，更新 {len(res['updated'])}，跳过 {len(res['skipped'])}，错误 {len(res['errors'])}")
            for n in res["added"]:
                print(f"  + {n}")
            for n in res["updated"]:
                print(f"  ~ {n}")
            for s in res["skipped"]:
                print(f"  - 跳过 {s['name']}: {s['reason']}")
            for e in res["errors"]:
                print(f"  ! {e}", file=sys.stderr)
        return 0 if not res["errors"] else 1
    if args.keys_cmd == "list":
        rows = []
        acct = {a["name"]: a for a in store.list_accounts()}
        for k in vault.masked():
            a = acct.get(k["name"], {})
            rows.append([k["name"], k["masked"], a.get("node_name") or "—", "有" if a.get("node_ip") else "—"])
        if args.json:
            _out_json(rows)
        else:
            if not rows:
                print("还没有导入密钥。用 `urnet keys import keys.txt` 批量加入。")
            else:
                print_table(["账号", "密钥（掩码）", "现役节点", "槽位"], rows)
        return 0
    if args.keys_cmd == "remove":
        ok = vault.remove(args.name)
        print(f"已删除账号 {args.name} 的密钥" if ok else f"没有账号 {args.name}")
        return 0 if ok else 1
    return 1


def cmd_pool(args: argparse.Namespace) -> int:
    home, store, vault = _load_ctx(args)
    criteria = _resolve_criteria(store, args)
    account = args.account
    if not account:
        names = vault.names()
        if not names:
            print("尚无密钥，先 `urnet keys import`。", file=sys.stderr)
            return 1
        account = names[0]
    key = vault.get(account)
    if not key:
        print(f"账号 {account} 没有密钥。", file=sys.stderr)
        return 1
    client = URClient(key, account)
    with OperationLock(home, "operation"):
        res = scanner.build_pool(store, client, criteria, max_locations=args.max_locations, max_pool=args.max_pool, rounds=args.rounds)
    if args.json:
        _out_json(res)
    else:
        print(f"目标 {res['target']}：地点 {res['locations']} 个，池内共 {res['pool_total']} 条（本次 +{res['pool_added']}）")
    return 0


def _print_progress(p: Dict[str, Any]) -> None:
    rec = p["record"]
    st = rec.get("stage")
    if st == "qualified":
        desc = f"合格 · {rec.get('speed_median')} Mbps · IPP {rec.get('ippure_score')}"
    else:
        rs = rec.get("reasons") or []
        desc = st + (" · " + "; ".join(gates.describe_reason(r) for r in rs[:2]) if rs else "")
    print(f"[{p['idx']}/{p['total']}] {rec.get('exit_ip') or rec.get('provider_cid')}  {desc}  (累计合格 {p['qualified_found']})", flush=True)


def cmd_scan(args: argparse.Namespace) -> int:
    home, store, vault = _load_ctx(args)
    criteria = _resolve_criteria(store, args)
    try:
        with OperationLock(home, "operation"):
            res = scanner.scan(store, vault, criteria, args.account, budget=args.budget,
                               stop_after=args.stop_after, order=args.order, force=args.sacrifice,
                               build_if_empty=not args.no_build, on_progress=None if args.json else _print_progress)
    except scanner.AccountLockedError as exc:
        return _confirm_or_fail(args, exc)
    except (scanner.ScanError, BusyError, CriteriaError) as exc:
        print(f"失败：{exc}", file=sys.stderr)
        return 1
    if args.json:
        _out_json(res)
    else:
        print(f"\n扫描结束：试 {res['tested']} 个，合格 {res['qualified']} 个，停止原因 {res['stop_reason']}。")
        if res["qualified"]:
            print("末次会话已保留，可直接 `urnet lock --account %s --node <出口IP或cid> %s` 锁定。" % (args.account, args.target or ""))
        else:
            print("未找到合格节点（末次会话已清理，未占用账号）。可扩大 --budget 或先 `urnet pool build`。")
    return 0


def _criteria_target_arg(args: argparse.Namespace, store: Store) -> str:
    c = _resolve_criteria(store, args)
    return scanner.target_id(c)


def cmd_candidates(args: argparse.Namespace) -> int:
    home, store, vault = _load_ctx(args)
    target = args.target
    if not target:
        row = store.get_criteria("default")
        base = normalize_criteria(yaml.safe_load(row["content"])) if row else default_criteria()
        target = scanner.target_id(base)
    rows = store.list_sweeps(target=target, account=args.account, qualified=True if args.qualified else None, limit=args.limit)
    if args.json:
        _out_json(rows)
        return 0
    if not rows:
        print(f"目标 {target} 暂无{'合格' if args.qualified else ''}记录。")
        return 0
    table = []
    for r in rows:
        reasons = "; ".join(gates.describe_reason(x) for x in (r.get("reasons") or [])[:2]) if r.get("stage") != "qualified" else "—"
        table.append([
            r.get("account") or "—", r.get("exit_ip") or "—", r.get("city") or "—", r.get("org") or "—",
            r.get("ippure_score") if r.get("ippure_score") is not None else "—",
            f"{r['speed_median']:.2f}" if isinstance(r.get("speed_median"), (int, float)) else "—",
            r.get("stage") or "", reasons, (r.get("measured_at") or "")[5:16].replace("T", " "),
        ])
    print_table(["账号", "出口 IP", "城市", "运营商", "IPP", "速度M", "阶段", "原因", "时间"], table, right_cols=[4, 5])
    return 0


def cmd_lock(args: argparse.Namespace) -> int:
    home, store, vault = _load_ctx(args)
    criteria = _resolve_criteria(store, args)
    try:
        with OperationLock(home, "operation"):
            res = scanner.lock(store, vault, criteria, args.account, args.node, force=args.yes)
    except scanner.NeedConfirmError as exc:
        return _confirm_or_fail(args, exc)
    except scanner.LockFailedError as exc:
        print(f"锁定失败：{exc}", file=sys.stderr)
        if getattr(exc, "data", None):
            print(json.dumps(exc.data, ensure_ascii=False), file=sys.stderr)
        return 1
    except (scanner.ScanError, BusyError, CriteriaError) as exc:
        print(f"失败：{exc}", file=sys.stderr)
        return 1
    node = res["node"]
    if args.json:
        _out_json({"node": public_node(node), "old": res.get("old")})
    else:
        old = res.get("old")
        if old and old.get("exit_ip"):
            print(f"换锁完成：{old.get('name')} → {node['name']}（{node['exit_ip']}）")
        else:
            print(f"锁定完成：{node['name']}（{node['exit_ip']}）")
        print(f"基线 {node.get('baseline_mbps')} Mbps · 运营商 {node.get('org')} · 会话已保留（不要对该账号再建会话）")
        print(f"导出配置：urnet export --format clash")
    return 0


def cmd_swap(args: argparse.Namespace) -> int:
    home, store, vault = _load_ctx(args)
    criteria = _resolve_criteria(store, args)
    try:
        with OperationLock(home, "operation"):
            res = scanner.swap(store, vault, criteria, args.account, force=args.yes, max_tries=args.tries)
    except scanner.NeedConfirmError as exc:
        return _confirm_or_fail(args, exc)
    except (scanner.SwapError, scanner.ScanError, BusyError, CriteriaError) as exc:
        print(f"换锁失败：{exc}", file=sys.stderr)
        data = getattr(exc, "data", None)
        if data:
            print(json.dumps(data, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    node = res["node"]
    if args.json:
        _out_json({"node": public_node(node), "old": res.get("old"), "attempts": res.get("attempts")})
    else:
        print(f"换锁完成：{res.get('old', {}).get('name') if res.get('old') else '—'} → {node['name']}（{node['exit_ip']}）")
        print(f"基线 {node.get('baseline_mbps')} Mbps · 会话已保留 · 试了 {len(res.get('attempts') or [])} 个备选")
    return 0


def cmd_retest(args: argparse.Namespace) -> int:
    home, store, vault = _load_ctx(args)
    criteria = _resolve_criteria(store, args)
    node_ids = None
    if args.account:
        n = store.get_node(args.account)
        if not n:
            print(f"账号 {args.account} 没有现役节点。", file=sys.stderr)
            return 1
        node_ids = [n["id"]]
    try:
        with OperationLock(home, "operation"):
            results = scanner.retest_nodes(store, criteria, node_ids=node_ids)
    except BusyError as exc:
        print(f"忙：{exc}", file=sys.stderr)
        return 1
    if args.json:
        _out_json([{k: v for k, v in r.items() if k != "node"} for r in results])
        return 0
    if not results:
        print("没有现役节点可复测。")
        return 0
    rows = []
    for r in results:
        rp = r.get("ratio")
        rows.append([
            r.get("name") or "—", r.get("exit_ip") or "—",
            "存活" if r.get("alive") else ("掉线" if r.get("alive") is False else "未知"),
            f"{r['speed_mbps']:.2f}" if isinstance(r.get("speed_mbps"), (int, float)) else "—",
            f"{r['baseline_mbps']:.2f}" if isinstance(r.get("baseline_mbps"), (int, float)) else "—",
            f"{int(round(rp * 100))}%" if isinstance(rp, (int, float)) else "—",
            f"{r['latency_ms']:.0f} ms" if isinstance(r.get("latency_ms"), (int, float)) else "—",
        ])
    print_table(["节点", "出口 IP", "状态", "当前M", "基线M", "较基线", "延迟"], rows, right_cols=[3, 4, 5, 6])
    ov = exporter.build_overview(store, vault)
    print(f"\n{ov['verdict']['title']}：{ov['verdict']['text']}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    home, store, vault = _load_ctx(args)
    ov = exporter.build_overview(store, vault)
    if args.json:
        _out_json(ov)
        return 0
    st = ov["stats"]
    print(f"urnet-picker · 数据目录 {home}")
    print(f"节点 {st['nodes_total']} 条（存活 {st['nodes_alive']} / 掉线 {st['nodes_dead']} / 待复测 {st['nodes_unknown']}）· 合格备选 {st['qualified_backups']} 条 · 今日换锁 {st['today_swaps']} 次")
    print(f"{ov['verdict']['title']}：{ov['verdict']['text']}")
    if ov["nodes"]:
        rows = []
        for n in ov["nodes"]:
            rows.append([
                n["name"] or "—", n["exit_ip"] or "—", n.get("org") or "—",
                f"{n['current_mbps']:.2f}" if isinstance(n.get("current_mbps"), (int, float)) else "—",
                f"{n['baseline_mbps']:.2f}" if isinstance(n.get("baseline_mbps"), (int, float)) else "—",
                f"{n['ratio_pct']}%" if n.get("ratio_pct") is not None else "—",
                {"active": "存活", "dead": "掉线"}.get(n["status"], "待复测"),
            ])
        print()
        print_table(["节点", "出口 IP", "运营商", "当前M", "基线M", "较基线", "状态"], rows, right_cols=[3, 4, 5])
        print("\n详情与操作：urnet web")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    home, store, vault = _load_ctx(args)
    fmt = args.format
    if fmt == "clash":
        try:
            res = exporter.export_clash(store, Path(args.output) if args.output else None)
        except Exception as exc:
            print(f"导出失败：{exc}", file=sys.stderr)
            return 1
        if args.json:
            _out_json(res)
        else:
            print(f"已导出 {res['count']} 条节点 → {res['path']}")
            if res.get("backup"):
                print(f"旧配置已备份 → {res['backup']}")
            print("提醒：YAML 内含会话凭据，请勿外发或提交到仓库。")
        return 0
    if fmt in ("report", "md"):
        text = exporter.markdown_report(store)
        if args.output:
            Path(args.output).write_text(text, encoding="utf-8")
            print(f"已写入 {args.output}")
        else:
            print(text)
        return 0
    if fmt == "json":
        ov = exporter.build_overview(store, vault)
        if args.output:
            Path(args.output).write_text(json.dumps(ov, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"已写入 {args.output}")
        else:
            _out_json(ov)
        return 0
    return 1


def cmd_doctor(args: argparse.Namespace) -> int:
    import time

    import requests

    home, store, vault = _load_ctx(args)
    checks = []
    # local checks
    try:
        test = home / ".write-test"
        test.write_text("ok", encoding="utf-8")
        test.unlink()
        checks.append(("数据目录可写", "ok", str(home)))
    except Exception as exc:
        checks.append(("数据目录可写", "fail", str(exc)))
    checks.append(("已导入密钥", "ok" if vault.names() else "warn", f"{len(vault.names())} 个账号"))
    lock = home / "operation.lock"
    checks.append(("操作锁", "warn" if lock.exists() else "ok", "有任务正在运行" if lock.exists() else "空闲"))
    # endpoint reachability (direct, no proxy)
    s = requests.Session()
    s.trust_env = False
    endpoints = [
        ("URnetwork API", "https://api.bringyour.com/"),
        ("api.ipify.org", "https://api.ipify.org"),
        ("api.ippure.com", "https://api.ippure.com/"),
        ("ipinfo.io", "https://ipinfo.io/json"),
        ("speed.cloudflare.com", "https://speed.cloudflare.com/"),
        ("blocklist.de", "https://api.blocklist.de/"),
    ]
    for name, url in endpoints:
        t0 = time.time()
        try:
            r = s.get(url, proxies={"http": None, "https": None}, timeout=12, headers={"User-Agent": "urnet-picker-doctor"})
            checks.append((name, "ok", f"HTTP {r.status_code} · {int((time.time() - t0) * 1000)} ms"))
        except Exception as exc:
            checks.append((name, "fail", f"{type(exc).__name__}: {str(exc)[:80]}"))
    env_proxy = {k: v for k, v in os.environ.items() if k.lower() in ("http_proxy", "https_proxy", "all_proxy")}
    checks.append(("本机代理环境变量", "warn" if env_proxy else "ok", "已强制直连，不受影响" if env_proxy else "无"))
    if args.json:
        _out_json([{"check": c[0], "status": c[1], "detail": c[2]} for c in checks])
    else:
        icon = {"ok": "OK", "warn": "WARN", "fail": "FAIL"}
        print_table(["检查项", "结果", "详情"], [[c[0], icon.get(c[1], c[1]), c[2]] for c in checks])
        print("\n提示：检测站点若被 Cloudflare 拦截，会记为「未知」，不会当作命中或失败。")
    return 0 if all(c[1] != "fail" for c in checks) else 1


def cmd_web(args: argparse.Namespace) -> int:
    from .web.server import run_server

    home = Path(args.home).expanduser() if args.home else None
    run_server(home=home, port=args.port, demo=args.demo, open_browser=not args.no_browser)
    return 0


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="urnet",
        description="urnet-picker — 本地运行的 URnetwork 住宅出口筛选与 Clash 配置工具。数据只在本机。",
    )
    p.add_argument("--version", action="version", version=f"urnet-picker {__version__}")
    p.add_argument("--home", help="数据目录（默认 ~/.urnet-picker，或环境变量 URNET_HOME）")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_criteria_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--preset", choices=list(PRESETS), help="档位：pragmatic / strict")
        sp.add_argument("--target", help="目标：us / hk / de / ca / us-california …")
        sp.add_argument("--criteria", help="条件 YAML 文件路径")

    sp = sub.add_parser("init", help="初始化数据目录（--demo 生成演示数据）")
    sp.add_argument("--demo", action="store_true", help="写入演示快照（不联网、无真实密钥）")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("keys", help="密钥管理（本地保存，永不回显完整密钥）")
    ksub = sp.add_subparsers(dest="keys_cmd", required=True)
    k = ksub.add_parser("add", help="添加单个密钥：urnet keys add 账号名 urn_xxx")
    k.add_argument("name")
    k.add_argument("key")
    k.add_argument("--json", action="store_true")
    k = ksub.add_parser("import", help="批量导入密钥文件（一行一个；支持 名称: urn_xxx）")
    k.add_argument("file")
    k.add_argument("--json", action="store_true")
    k = ksub.add_parser("list", help="列出账号与掩码密钥")
    k.add_argument("--json", action="store_true")
    k = ksub.add_parser("remove", help="删除账号密钥")
    k.add_argument("name")
    sp.set_defaults(func=cmd_keys)

    sp = sub.add_parser("pool", help="候选池：urnet pool build")
    psub = sp.add_subparsers(dest="pool_cmd", required=True)
    b = psub.add_parser("build", help="发现地点并累积候选池")
    b.add_argument("--account", help="用哪个账号的密钥调用 API（默认第一个）")
    add_criteria_args(b)
    b.add_argument("--max-locations", type=int, default=10)
    b.add_argument("--max-pool", type=int, default=300)
    b.add_argument("--rounds", type=int, default=2)
    b.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_pool)

    sp = sub.add_parser("scan", help="逐候选建立会话并分级筛选（会顶掉该账号现役会话）")
    sp.add_argument("--account", required=True)
    add_criteria_args(sp)
    sp.add_argument("--budget", type=int, default=50, help="最多试几个候选（默认 50）")
    sp.add_argument("--stop-after", type=int, help="够 N 个合格就停（默认按条件 count）")
    sp.add_argument("--order", choices=["resfirst", "rand", "bpsasc", "bpsdesc"], default="resfirst")
    sp.add_argument("--sacrifice", action="store_true", help="确认牺牲该账号现役节点")
    sp.add_argument("--no-build", action="store_true", help="池子为空时不自动建池")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_scan)

    sp = sub.add_parser("candidates", help="查看扫描记录 / 合格候选")
    sp.add_argument("--target", help="目标代号（默认取条件文件的目标）")
    sp.add_argument("--account")
    sp.add_argument("--qualified", action="store_true", help="只看合格候选")
    sp.add_argument("--limit", type=int, default=100)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_candidates)

    sp = sub.add_parser("lock", help="锁定一个合格候选（重建会话 → 复验 → 保留会话 → 写入记录）")
    sp.add_argument("--account", required=True)
    sp.add_argument("--node", required=True, help="候选出口 IP 或 provider cid")
    add_criteria_args(sp)
    sp.add_argument("--yes", action="store_true", help="确认顶掉该账号现役节点")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_lock)

    sp = sub.add_parser("swap", help="用合格备选队列换掉该账号现役节点")
    sp.add_argument("--account", required=True)
    add_criteria_args(sp)
    sp.add_argument("--tries", type=int, default=4)
    sp.add_argument("--yes", action="store_true")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_swap)

    sp = sub.add_parser("retest", help="用当前凭据复测现役节点（不重建会话）")
    add_criteria_args(sp)
    sp.add_argument("--account", help="只测某个账号的节点（默认全部）")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_retest)

    sp = sub.add_parser("status", help="总览：节点、结论、统计")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("export", help="导出 Clash 配置 / 报告")
    sp.add_argument("--format", choices=["clash", "report", "md", "json"], default="clash")
    sp.add_argument("--output", "-o", help="输出路径")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("doctor", help="自检：目录、密钥、端点可达性")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("web", help="启动本地看板（只绑定 127.0.0.1，带一次性访问 token）")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--demo", action="store_true", help="使用演示数据（不联网、无真实密钥）")
    sp.add_argument("--no-browser", action="store_true")
    sp.set_defaults(func=cmd_web)

    sp = sub.add_parser("demo", help="等同 urnet web --demo")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--no-browser", action="store_true")
    sp.set_defaults(func=lambda a: cmd_web(argparse.Namespace(home=None, port=a.port, demo=True, no_browser=a.no_browser)))

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except CriteriaError as exc:
        print(f"条件有误：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n已中断。", file=sys.stderr)
        return 130
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
