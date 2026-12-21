# urnet-picker

> **Local-first** residential exit picker for URnetwork free accounts — built to be handed to your AI agent.

![urnet-picker dashboard](docs/screenshot.png)

## What it is

URnetwork lets each free account hold **one active proxy session at a time**, and most providers in the pool are datacenter hosts or home PCs that go offline. `urnet-picker` turns "find me one genuinely residential exit that stays usable" into a repeatable, auditable, agent-operable workflow that runs entirely on your machine:

- **Screening gates**: exit IP consistency ×3 → IPPure residential & risk score → ipinfo independent cross-check → four blacklists → real download speed (5 MB × 3, median).
- **Evidence**: every candidate is stored in local SQLite with the gate it failed, the reasons, and raw probe fields. **Unknown is stored as unknown — never guessed.**
- **Locking**: rebuilds the session for the winner, re-verifies everything, keeps that single session, and exports a Clash/FlClash-ready `best_flclash.yaml` (`type: http`, `tls: true`).
- **Operations**: retest all nodes, compare to baseline, tell peak-hour congestion from a dead node, and swap via the qualified backup queue (by provider cid) with explicit confirmation.
- **For agents**: [`AGENTS.md`](AGENTS.md) at the repo root is the entry point, backed by [`docs/RUNBOOK.md`](docs/RUNBOOK.md) and [`docs/PITFALLS.md`](docs/PITFALLS.md).
- **Local dashboard**: `urnet web` binds `127.0.0.1` only, uses a one-time token cookie + Host/Origin checks, ships no CDN assets, and has zero telemetry.

What it does **not** do: register accounts, bypass rate limits, or relay traffic. Keys are only sent to `https://api.bringyour.com` as the Bearer token.

## Quickstart

Requirements: Python 3.9+.

```bash
git clone https://github.com/Kevinjiangnan/urnet-picker.git
cd urnet-picker

python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .

urnet web --demo        # explore the dashboard with seeded snapshot data (no keys, no network)
```

Real use:

```bash
urnet keys import keys.txt      # batch import: one urn_xxx per line, or "name: urn_xxx"
urnet doctor                    # check data dir, keys, direct reachability of endpoints
urnet scan --account acct1 --preset pragmatic --target us --budget 50
urnet lock --account acct1 --node <exit-ip-or-cid>
urnet export --format clash     # writes <home>/best_flclash.yaml, backs up the previous one
urnet web                       # dashboard: nodes, candidates, retest, swap, export
```

Data lives in `~/.urnet-picker` by default (`URNET_HOME` or `urnet --home DIR`).

## Hand it to your agent

1. Give your agent the repo URL or local path (Claude Code, Codex, WorkBuddy, …).
2. Ask it to read `AGENTS.md` first, then follow the runbook.
3. **Never paste API keys into a cloud chat** — put them in a local file and let the agent run `urnet keys import`, or paste them in the dashboard's local form.
4. Copy the prompt from [`prompts/handoff.md`](prompts/handoff.md). The agent is instructed to:

   - stop and ask for explicit confirmation, quoting the node name and IP, before any action that replaces a live session (`scan` on a locked account, `lock`, `swap`);
   - report only measured data and mark missing values as unknown;
   - never echo keys or credentials; remind you that the exported YAML contains session credentials.

## Screening criteria

| Gate | Rule | Notes |
|---|---|---|
| Exit IP | `ip_checks` (default 3) consecutive lookups agree | any failure or mismatch rejects |
| IPPure | `is_residential=true`, risk score ≤ `ippure_score_max`, org not a datacenter keyword, ASN type not hosting, country/state match target | missing data ⇒ reject (retryable) |
| ipinfo | IP, country, state match; `org` not datacenter | 429/406 is throttling (fail/retry), not a geo mismatch |
| Blacklists | blocklist.de, FireHOL L1, IPSum, Spamhaus: no `hit` | blocked/unparseable ⇒ `unknown` (neither hit nor clean); Spamhaus PBL is not a malicious hit |
| Speed | 5 MB download × 3, median ≥ `speed_min_mbps` (2.0 pragmatic / 4.0 strict) | serialized with a local lock; a single run never counts |

Soft preference: `prefer.isp_class: infra_first` ranks infrastructure/backbone ISPs ahead of home-PC-style peers and known unstable ranges; it never rejects. A Scamalytics score ≥ 75 adds a warning but does not reject.

**Congestion vs. dead node**: the dashboard and `urnet status` compare `current ÷ baseline` per node. If all US nodes drop to 25–31% of their morning baseline together, the verdict is peak-hour egress congestion — nodes are fine, do **not** swap. Only a single dead or outlier node warrants a swap.

## Dashboard views

- **Overview** — four stats, verdict banner, node cards with baseline/current bars and latency, activity timeline, criteria summary, action bar.
- **Candidates** — all qualified candidates ranked by speed; filter/search; lock a backup (current nodes cannot be re-locked).
- **Accounts & keys** — batch key import (masked after import), per-account session slot, swap/delete.
- **Sweep log** — every session attempt with gate, reasons, geo sources and speed.
- **Criteria** — plain-language form plus raw YAML editor.

Security: loopback only; one-time token printed at startup exchanged for an `HttpOnly; SameSite=Strict` cookie; Host/Origin validation on writes; strict CSP with no external resources; keys never returned by any API. Demo mode uses a temp directory, fake keys, fake cids and `.invalid` hosts.

## Commands

```
urnet init [--demo]
urnet keys add <name> <urn_xxx> | keys import <file> | keys list | keys remove <name>
urnet pool build --target us [--account NAME] [--preset pragmatic] [--max-pool 300]
urnet scan --account NAME [--preset pragmatic|strict] [--target us|hk|de|ca|...] [--criteria FILE]
           [--budget 50] [--stop-after N] [--order resfirst|rand|bpsasc|bpsdesc] [--sacrifice] [--json]
urnet candidates [--target T] [--account A] [--qualified] [--json]
urnet lock --account NAME --node <IP|cid> [--target T] [--yes]
urnet swap --account NAME [--tries 4] [--yes]
urnet retest [--account NAME]
urnet status [--json]
urnet export --format clash|report|json [--output PATH]
urnet doctor
urnet web [--port 8765] [--demo] [--no-browser]
```

`--sacrifice` / `--yes` confirm destructive session replacement. One mutating operation per data directory at a time (`operation.lock`). Full criteria schema: [`docs/CONDITIONS.md`](docs/CONDITIONS.md).

## Development

```bash
python -m unittest discover -s tests -v     # 21 offline tests, no network
```

Runtime dependencies are only `requests` and `PyYAML`. The dashboard is a single static HTML/CSS/JS bundle served by Python's standard library; no build step.

## Disclaimer

Unofficial personal-use tool, not affiliated with URnetwork. The upstream API is undocumented and may change or throttle at any time. Respect the service's terms and local laws; do not use for abuse or bulk account creation. Exported YAML files and the data directory contain session credentials — never commit or share them. Node quality depends on time of day, network path and device availability; this project makes the screening auditable, not the nodes guaranteed.

## License

MIT — see [`LICENSE`](LICENSE).
