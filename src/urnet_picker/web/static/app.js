'use strict';

/* urnet-picker local dashboard — no framework, no CDN, no telemetry. */

const state = {
  overview: null,
  criteria: null,
  candidates: null,
  allSweeps: null,
  route: 'overview',
  candFilters: { target: '', account: '', q: '' },
  runStage: '',
  keyImportResult: null,
  criteriaMode: 'form',
  jobTimer: null,
  modalNode: null,
};

const COUNTRY_LABELS = { US: '美国', HK: '香港', DE: '德国', GB: '英国', JP: '日本', SG: '新加坡', CA: '加拿大', AU: '澳大利亚' };
const STAGE_LABELS = {
  qualified: '合格', gate_ip: '出口 IP 不一致', gate_ippure: 'IPPure 未过', gate_ipinfo: 'ipinfo 未过',
  gate_blacklist: '黑名单命中', gate_speed: '测速未过', create_failed: '建会话失败', exception: '探测异常',
};
const EVENT_LABELS = {
  swap: '换锁', lock: '锁定', retest: '复测', scan: '扫描', alert: '告警', backup: '备选',
  sacrifice: '牺牲会话', export: '导出', criteria: '条件', lock_failed: '换锁失败',
};

/* ---------------- small helpers ---------------- */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function esc(v) {
  return String(v == null ? '' : v)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
function isNum(v) { return typeof v === 'number' && isFinite(v); }
function fmtSpeed(v) { return isNum(v) ? v.toFixed(2) : '—'; }
function fmtInt(v) { return isNum(v) ? String(Math.round(v)) : '—'; }
function hhmm(ts) { return ts && ts.length >= 16 ? ts.slice(11, 16) : '—'; }
function shortDate(ts) { return ts && ts.length >= 16 ? ts.slice(5, 10) + ' ' + ts.slice(11, 16) : '—'; }
function regionText(n) {
  const parts = [COUNTRY_LABELS[n.country] || n.country_label || n.country || ''];
  for (const p of [n.region_label || n.region, n.city]) {
    if (!p) continue;
    if (n.country === 'HK' && /^(hong kong|hongkong)$/i.test(p)) continue;
    if (parts.some(x => x.toLowerCase() === String(p).toLowerCase())) continue;
    parts.push(p);
  }
  return parts.join(' · ');
}
function ispLabel(c) {
  return c === 'infra' ? '基础设施型' : c === 'personal' ? '个人机风险' : '类型未知';
}
function targetLabel(t) {
  const map = { us: '美国', hk: '香港', de: '德国', 'us-california': '美国 · 加州' };
  return map[t] || t || '—';
}
function statusPill(n) {
  if (n.status === 'active') return '<span class="pill pill-active"><span class="dot"></span>存活</span>';
  if (n.status === 'dead') return '<span class="pill pill-dead"><span class="dot"></span>掉线</span>';
  return '<span class="pill pill-unknown"><span class="dot"></span>待复测</span>';
}
function stagePill(stage) {
  const cls = stage === 'qualified' ? 'pill-qualified' : (stage === 'create_failed' || stage === 'exception' ? 'pill-dead' : 'pill-gate');
  return `<span class="pill ${cls}">${esc(STAGE_LABELS[stage] || stage || '—')}</span>`;
}
function verdictClass(level) {
  return { warning: 'banner-warn', danger: 'banner-danger', ok: 'banner-ok', info: 'banner-info' }[level] || 'banner-info';
}

const REASON_FIXED = {
  exit_ip_inconsistent: '出口 IP 多次不一致', exit_ip_lookup_failed: '出口 IP 查不到',
  ippure_unavailable_basic: 'IPPure 基础查询失败', ippure_unavailable_risk: 'IPPure 风险分查询失败',
  ippure_my_ip_mismatch: 'IPPure 出口 IP 对不上', ippure_not_residential: 'IPPure 判定非住宅',
  ippure_score_missing: 'IPPure 缺风险分', ippure_org_datacenter: '运营商是机房',
  ippure_asn_type_hosting: 'ASN 属机房/托管', ipinfo_unavailable: 'ipinfo 限流或不可达',
  ipinfo_ip_mismatch: 'ipinfo 出口 IP 对不上', ipinfo_org_datacenter: 'ipinfo 复核为机房',
  speed_unknown: '测速失败', speed_insufficient_runs: '测速次数不足',
};
function reasonText(code) {
  if (!code) return '';
  if (REASON_FIXED[code]) return REASON_FIXED[code];
  let m = /^ippure_score_(\d+)_gt_(\d+)$/.exec(code);
  if (m) return `IPPure 风险分 ${m[1]} 超过上限 ${m[2]}`;
  if (code.startsWith('ippure_country_')) return `IPPure 国家为 ${code.split('_').pop()}`;
  if (code.startsWith('ippure_state_')) return `IPPure 州/省为 ${code.slice(13) || '未知'}`;
  if (code.startsWith('ipinfo_country_')) return `ipinfo 国家为 ${code.split('_').pop()}`;
  if (code.startsWith('ipinfo_state_')) return `ipinfo 州/省为 ${code.slice(13) || '未知'}`;
  m = /^blacklist_(.+)_hit$/.exec(code);
  if (m) return `${({ blocklist_de: 'blocklist.de', firehol: 'FireHOL L1', ipsum: 'IPSum', spamhaus: 'Spamhaus' })[m[1]] || m[1]} 命中黑名单`;
  if (code.startsWith('speed_below_minimum_')) return `测速中位 ${code.split('_').pop()} Mbps 低于门槛`;
  if (code.startsWith('create_failed')) return '建立会话失败';
  if (code.startsWith('probe_exception')) return '探测过程异常';
  return code;
}
function reasonsText(list) {
  return (list || []).map(reasonText).join('；');
}

/* ---------------- API ---------------- */
async function api(path, options = {}) {
  const opts = Object.assign({ credentials: 'same-origin', headers: { 'Content-Type': 'application/json' } }, options);
  let res;
  try {
    res = await fetch(path, opts);
  } catch (err) {
    throw Object.assign(new Error('本地看板服务不可达，请确认终端里的 urnet web 仍在运行。'), { code: 'network' });
  }
  let data = null;
  const text = await res.text();
  try { data = text ? JSON.parse(text) : {}; } catch (e) { data = { raw: text }; }
  if (!res.ok) {
    const errObj = (data && data.error) || {};
    const err = new Error(errObj.message || `请求失败（HTTP ${res.status}）`);
    err.code = errObj.code || 'http_' + res.status;
    err.data = errObj.data;
    err.status = res.status;
    throw err;
  }
  return data;
}

async function loadOverview() { state.overview = await api('/api/overview'); }
async function loadCriteria() { state.criteria = await api('/api/criteria'); }
async function loadCandidates() { state.candidates = await api('/api/candidates?scope=qualified'); }
async function loadAllSweeps() { state.allSweeps = await api('/api/candidates?scope=all'); }
async function refreshAll() {
  await loadOverview();
  if (state.route === 'candidates') await loadCandidates();
  if (state.route === 'runs') await loadAllSweeps();
  render();
}

/* ---------------- toast / modal ---------------- */
function toast(message, type = '') {
  const root = $('#toast-root');
  const el = document.createElement('div');
  el.className = 'toast' + (type ? ' ' + type : '');
  el.textContent = message;
  root.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .3s'; setTimeout(() => el.remove(), 320); }, 4200);
}

function openModal(html, wide = false) {
  const root = $('#modal-root');
  root.innerHTML = `<div class="modal-backdrop" data-action="backdrop"><div class="modal${wide ? ' wide' : ''}" role="dialog" aria-modal="true">${html}</div></div>`;
  document.body.style.overflow = 'hidden';
}
function closeModal() {
  clearTimeout(state.jobTimer);
  state.jobTimer = null;
  state.modalNode = null;
  // Do not leave a running job orphaned visually: jobs continue server-side; modal just closes.
  $('#modal-root').innerHTML = '';
  document.body.style.overflow = '';
}
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeModal(); });

/* ---------------- rendering: shell ---------------- */
function tabsHtml() {
  const ov = state.overview || {};
  const st = ov.stats || {};
  const tabs = [
    ['overview', '总览', null],
    ['candidates', '候选榜', st.qualified_backups != null ? st.qualified_backups : null],
    ['accounts', '账号与密钥', ov.accounts ? ov.accounts.length : null],
    ['runs', '筛选记录', null],
    ['criteria', '条件', null],
  ];
  return tabs.map(([key, label, count]) => {
    const active = state.route === key ? ' active' : '';
    return `<a class="tab${active}" href="#/${key}" data-tab="${key}">${label}${count != null ? `<span class="count">${esc(count)}</span>` : ''}</a>`;
  }).join('');
}

function render() {
  const ov = state.overview;
  const app = $('#app');
  if (!ov) { app.innerHTML = '<div class="empty" style="margin-top:60px">正在载入本地数据…</div>'; return; }
  const busy = !!ov.busy;
  let view = '';
  if (state.route === 'overview') view = viewOverview(ov);
  else if (state.route === 'candidates') view = viewCandidates(ov);
  else if (state.route === 'accounts') view = viewAccounts(ov);
  else if (state.route === 'runs') view = viewRuns(ov);
  else if (state.route === 'criteria') view = viewCriteria(ov);
  else view = viewOverview(ov);

  app.innerHTML = `
    <header class="topbar">
      <div class="brand">
        <div class="logo" aria-hidden="true">u</div>
        <div>
          <div class="brand-name">urnet-picker</div>
          <div class="brand-sub">URnetwork 住宅出口筛选 · 数据只在本机</div>
        </div>
      </div>
      <div class="top-right">
        <span class="local-badge${busy ? ' busy' : ''}"><span class="dot"></span>${busy ? '任务运行中' : '本地运行'} · 127.0.0.1</span>
        <span class="clock">更新 ${esc(hhmm(ov.generated_at))}</span>
      </div>
    </header>
    <nav class="tabs" aria-label="视图">${tabsHtml()}</nav>
    ${ov.demo ? `<div class="banner banner-info"><span><strong>演示数据</strong>　2026-12-21 晚实录的匿名化快照（IP 用文档保留地址占位）；不联网、不消耗账号，操作只影响临时演示库。</span><span class="spacer"></span><span class="mono">urnet web --demo</span></div>` : ''}
    <main id="view">${view}</main>
    <footer class="footer">
      <span>urnet-picker v${esc(ov.version)} · 仅监听 127.0.0.1 · 密钥不会离开本机</span>
      <span>导出文件含会话凭据，请勿外传或提交到仓库</span>
    </footer>`;
}

/* ---------------- view: overview ---------------- */
function nodeCardHtml(n, maxScale) {
  const base = isNum(n.baseline_mbps) ? n.baseline_mbps : null;
  const cur = isNum(n.current_mbps) ? n.current_mbps : null;
  const baseW = base != null ? Math.min(100, base / maxScale * 100) : 0;
  const curW = cur != null ? Math.min(100, cur / maxScale * 100) : 0;
  let ratioCls = '';
  if (n.ratio_pct != null) {
    if (n.ratio_pct >= 110) ratioCls = ' ratio-high';
    else if (n.ratio_pct < 20) ratioCls = ' ratio-low';
  }
  const ratioText = n.ratio_pct != null ? `${n.ratio_pct}% 基线` : (isNum(n.ratio) ? '' : '—');
  return `
    <button type="button" class="node-card" data-action="node" data-id="${esc(n.id)}" title="点击查看测量历史">
      <div class="node-top">
        <span class="node-name">${esc(n.name || '未命名节点')}</span>
        ${statusPill(n)}
      </div>
      <div class="node-sub">${esc(n.org || '未知运营商')} · ${esc(ispLabel(n.isp_class))}${n.exit_ip ? ' · ' + esc(n.exit_ip) : ''}</div>
      <div class="node-mid">
        <span class="speed-big">${fmtSpeed(cur)}<span class="unit">Mbps</span></span>
        <span class="ratio${ratioCls}">${ratioText}</span>
      </div>
      <div class="bar" aria-hidden="true">
        <span class="fill base" style="width:${baseW.toFixed(1)}%"></span>
        <span class="fill cur" style="width:${curW.toFixed(1)}%"></span>
      </div>
      <div class="node-foot">
        <span>基线 ${fmtSpeed(base)}${n.baseline_note ? ' · ' + esc(n.baseline_note.replace('早间基线', '早间').replace('锁定时测速', '锁定时')) : ''}</span>
        <span class="mono">${isNum(n.latency_ms) ? '延迟 ' + Math.round(n.latency_ms) + ' ms' : '延迟 —'}</span>
      </div>
    </button>`;
}

function viewOverview(ov) {
  const st = ov.stats;
  const nodes = ov.nodes || [];
  const maxScale = Math.max(12, ...nodes.map(n => n.baseline_mbps || 0));
  const usCount = nodes.filter(n => n.country === 'US').length;
  const hkCount = nodes.filter(n => n.country === 'HK').length;
  const otherCount = nodes.length - usCount - hkCount;
  const geoBits = [usCount ? `${usCount} 美国` : '', hkCount ? `${hkCount} 香港` : '', otherCount ? `${otherCount} 其他` : ''].filter(Boolean).join(' · ') || '暂无节点';
  const v = ov.verdict || {};
  const c = ov.criteria.summary;
  const cr = ov.criteria;

  const nodeHtml = nodes.length
    ? `<div class="node-grid">${nodes.map(n => nodeCardHtml(n, maxScale)).join('')}</div>`
    : `<div class="empty"><strong>还没有现役节点</strong>先到「账号与密钥」导入密钥，然后扫描候选池并锁定一条节点；也可以运行 <span class="mono">urnet web --demo</span> 看演示。</div>`;

  const eventsHtml = (ov.events || []).slice(0, 7).map(ev => `
    <div class="ev">
      <span class="ev-time">${esc(hhmm(ev.ts))}</span>
      <span class="ev-dot ${esc(ev.kind)}"></span>
      <div class="ev-body">
        <div class="ev-title" title="${esc(ev.title)}">${esc(ev.title)}</div>
        ${ev.detail ? `<div class="ev-detail" title="${esc(ev.detail)}">${esc(ev.detail)}</div>` : ''}
      </div>
    </div>`).join('') || '<div class="hint">还没有事件记录。</div>';

  const checksHtml = (cr.checklist || []).slice(1).map(line => `<div class="item"><span class="tick">✓</span><span>${esc(line)}</span></div>`).join('');

  return `
    ${v.text ? `<div class="banner ${verdictClass(v.level)}"><span>${v.title ? `<strong>${esc(v.title)}</strong>　` : ''}${esc(v.text)}</span></div>` : ''}

    <section class="stats" aria-label="概览">
      <div class="stat"><div class="stat-label">现役节点</div><div class="stat-value">${st.nodes_total}<small>条</small></div><div class="stat-sub">${esc(geoBits)}</div></div>
      <div class="stat${st.nodes_alive === st.nodes_total && st.nodes_total > 0 ? ' ok' : ''}"><div class="stat-label">存活</div><div class="stat-value">${st.nodes_alive}<small>/ ${st.nodes_total}</small></div><div class="stat-sub">${st.nodes_dead ? st.nodes_dead + ' 条掉线待换锁' : (st.nodes_unknown ? st.nodes_unknown + ' 条待复测' : '最近复测全部在线')}</div></div>
      <div class="stat"><div class="stat-label">合格备选</div><div class="stat-value">${st.qualified_backups}<small>条</small></div><div class="stat-sub">含 cid，可随时换锁</div></div>
      <div class="stat"><div class="stat-label">今日换锁</div><div class="stat-value">${st.today_swaps}<small>次</small></div><div class="stat-sub">按事件记录统计</div></div>
    </section>

    <div class="section-head">
      <h2>现役节点</h2>
      <span class="right">
        <span><span class="legend-swatch swatch-baseline"></span>基线</span>
        <span><span class="legend-swatch swatch-current"></span>当前</span>
        <span>条形满格 ${esc(Math.ceil(maxScale))} Mbps · 百分比 = 当前 ÷ 基线</span>
      </span>
    </div>
    ${nodeHtml}

    <div class="cols-2">
      <div class="card">
        <div class="card-head"><span class="card-title">今日动态</span><span class="card-sub">最近 ${Math.min(7, (ov.events || []).length)} 条</span></div>
        <div class="timeline">${eventsHtml}</div>
      </div>
      <div class="card">
        <div class="card-head">
          <span class="card-title">筛选条件 <span class="badge-outline">${esc(c.preset_label)}</span></span>
          <a class="link-btn" href="#/criteria">编辑</a>
        </div>
        <div class="card-sub">目标：${esc(c.target_text)} · ${esc(c.count)} 条 · ${c.strategy === 'whole_pool' ? '扫完预算再择优' : '够条件即停'}</div>
        <div class="checklist" style="margin-top:9px">${checksHtml}</div>
        <div style="margin-top:9px"><a class="link-btn" href="#/criteria">高级模式（YAML）→</a></div>
      </div>
    </div>

    <div class="actionbar">
      <div class="btn-row">
        <button class="btn btn-primary" data-action="retest" ${ov.busy ? 'disabled' : ''}>复测全部节点</button>
        <button class="btn" data-action="scan" ${ov.busy ? 'disabled' : ''}>筛选新节点</button>
        <button class="btn" data-action="export-clash" ${nodes.length ? '' : 'disabled'}>导出 Clash</button>
        <button class="btn btn-ghost" data-action="export-report">导出报告</button>
      </div>
      <span class="hint">${ov.busy ? '有任务正在运行，完成前不能启动新任务。' : '换锁前会确认将断开的节点；导出文件含凭据。'}</span>
    </div>`;
}

/* ---------------- view: candidates ---------------- */
function qualifiedItems() {
  const items = (state.candidates && state.candidates.items) || [];
  const f = state.candFilters;
  return items.filter(it => {
    if (f.target && it.target !== f.target) return false;
    if (f.account && it.account !== f.account) return false;
    if (f.q) {
      const hay = [it.exit_ip, it.city, it.region, it.org, it.account].join(' ').toLowerCase();
      if (!hay.includes(f.q.toLowerCase())) return false;
    }
    return true;
  });
}

function candRowsHtml(items) {
  if (!items.length) return '<tr><td colspan="9"><div class="empty" style="border:none;padding:22px 10px">没有匹配的候选。换个筛选条件，或先扫描新节点。</div></td></tr>';
  return items.map(it => {
    const bl = it.blacklist || {};
    const vals = Object.values(bl);
    const unknown = vals.filter(v => v === 'unknown').length;
    const clean = vals.filter(v => v === 'clean').length;
    const blText = vals.length ? `${clean} 净${unknown ? ' · ' + unknown + ' 未知' : ''}` : '—';
    const blTitle = Object.keys(bl).map(k => `${k}: ${({ clean: '净', unknown: '未知', hit: '命中' })[bl[k]] || bl[k]}`).join(' · ');
    return `
    <tr class="${it.is_current ? 'row-current' : ''}">
      <td class="nowrap">${it.is_current ? '<span class="pill pill-active"><span class="dot"></span>现役</span>' : '<span class="pill pill-gate">备选</span>'}</td>
      <td class="mono nowrap">${esc(it.exit_ip || '—')}</td>
      <td>${esc([it.city, it.region].filter(Boolean).join(' · ') || '—')}</td>
      <td><div class="ellip" title="${esc(it.org || '')}">${esc(it.org || '—')}</div><div class="sub">${esc(ispLabel(it.isp_class))}${it.target ? ' · ' + esc(targetLabel(it.target)) : ''}</div></td>
      <td class="num">${it.ippure_score != null ? it.ippure_score : '—'}</td>
      <td class="num">${it.scamalytics != null ? it.scamalytics : '—'}</td>
      <td title="${esc(blTitle)}">${esc(blText)}</td>
      <td class="num">${isNum(it.speed_median) ? fmtSpeed(it.speed_median) : '—'}</td>
      <td class="nowrap">
        <button class="btn btn-sm${it.is_current ? '' : ''}" data-action="lock" data-account="${esc(it.account || '')}" data-cid="${esc(it.provider_cid || '')}" data-ip="${esc(it.exit_ip || '')}" data-target="${esc(it.target || '')}" data-city="${esc(it.city || '')}" data-region="${esc(it.region || '')}" data-org="${esc(it.org || '')}" data-score="${it.ippure_score != null ? it.ippure_score : ''}" data-speed="${isNum(it.speed_median) ? it.speed_median : ''}" data-latency="${isNum(it.latency_median) ? it.latency_median : ''}" ${it.is_current ? 'disabled title="该节点已在役"' : ''}>锁定</button>
      </td>
    </tr>`;
  }).join('');
}

function viewCandidates(ov) {
  if (!state.candidates) return '<div class="empty">正在载入候选榜…</div>';
  const all = state.candidates.items || [];
  const targets = Array.from(new Set(all.map(x => x.target).filter(Boolean))).sort();
  const accounts = Array.from(new Set(all.map(x => x.account).filter(Boolean))).sort();
  const shown = qualifiedItems();
  const f = state.candFilters;
  const stageCounts = state.candidates.stages || {};
  return `
    <div class="section-head" style="margin-top:4px">
      <div><h2>候选榜</h2><div class="card-sub" style="margin-top:2px">已通过全部硬门槛的候选，按测速中位降序；现役节点不可重复锁定。</div></div>
    </div>
    <div class="toolbar">
      <div class="filters">
        <select class="input" id="cand-target" aria-label="目标筛选">
          <option value="">全部目标</option>
          ${targets.map(t => `<option value="${esc(t)}" ${f.target === t ? 'selected' : ''}>${esc(targetLabel(t))}</option>`).join('')}
        </select>
        <select class="input" id="cand-account" aria-label="账号筛选">
          <option value="">全部账号</option>
          ${accounts.map(a => `<option value="${esc(a)}" ${f.account === a ? 'selected' : ''}>${esc(a)}</option>`).join('')}
        </select>
        <input class="input" id="cand-q" type="search" placeholder="搜索 IP / 城市 / 运营商" value="${esc(f.q)}" aria-label="搜索候选">
      </div>
      <span class="hint" id="cand-count">${shown.length} / ${all.length} 条 · 合格 ${stageCounts.qualified || 0} 条记录</span>
    </div>
    <div class="table-wrap"><table class="tbl">
      <thead><tr><th>状态</th><th>出口 IP</th><th>城市 · 州</th><th>运营商 / 类型</th><th style="text-align:right">IPPure</th><th style="text-align:right">Scamalytics</th><th>黑名单</th><th style="text-align:right">测速 M</th><th>操作</th></tr></thead>
      <tbody id="cand-tbody">${candRowsHtml(shown)}</tbody>
    </table></div>
    <div class="help" style="margin-top:8px">锁定会为选中账号重建会话并完整复验；若该账号已有现役节点会被顶掉（旧会话立即失效）。测速为当时中位值，跨时段不可直接比较。</div>`;
}

function applyCandFilters() {
  const f = state.candFilters;
  const t = $('#cand-target'), a = $('#cand-account');
  if (t) f.target = t.value;
  if (a) f.account = a.value;
  const shown = qualifiedItems();
  const tb = $('#cand-tbody');
  if (tb) tb.innerHTML = candRowsHtml(shown);
  const cnt = $('#cand-count');
  const all = (state.candidates && state.candidates.items) || [];
  if (cnt) cnt.textContent = `${shown.length} / ${all.length} 条 · 合格 ${((state.candidates.stages || {}).qualified) || 0} 条记录`;
}

/* ---------------- view: runs ---------------- */
function runsRowsHtml(items) {
  if (!items.length) return '<tr><td colspan="9"><div class="empty" style="border:none;padding:22px 10px">该阶段暂无记录。</div></td></tr>';
  return items.map(it => {
    const stage = it.stage || '';
    const reasons = stage === 'qualified' ? '—' : reasonsText(it.reasons);
    return `<tr>
      <td class="mono nowrap">${esc(shortDate(it.measured_at))}</td>
      <td class="nowrap">${esc(it.account || '—')}</td>
      <td class="mono nowrap">${esc(it.exit_ip || '—')}</td>
      <td>${esc(it.city || '—')}</td>
      <td><div class="ellip" title="${esc(it.org || '')}">${esc(it.org || '—')}</div></td>
      <td class="num">${it.ippure_score != null ? it.ippure_score : '—'}</td>
      <td class="num">${isNum(it.speed_median) ? fmtSpeed(it.speed_median) : '—'}</td>
      <td>${stagePill(stage)}</td>
      <td><div class="reasons" title="${esc(reasons)}">${esc(reasons || '—')}</div></td>
    </tr>`;
  }).join('');
}

function runsFiltered() {
  const items = (state.allSweeps && state.allSweeps.items) || [];
  if (!state.runStage) return items;
  return items.filter(it => it.stage === state.runStage);
}

function viewRuns(ov) {
  if (!state.allSweeps) return '<div class="empty">正在载入筛选记录…</div>';
  const all = state.allSweeps.items || [];
  const counts = state.allSweeps.stages || {};
  const shown = runsFiltered();
  const order = ['qualified', 'gate_ip', 'gate_ippure', 'gate_ipinfo', 'gate_blacklist', 'gate_speed', 'create_failed', 'exception'];
  const chips = [`<button class="chip${state.runStage === '' ? ' active' : ''}" data-action="run-stage" data-stage="">全部<span class="n">${all.length}</span></button>`]
    .concat(order.filter(s => counts[s]).map(s => `<button class="chip${state.runStage === s ? ' active' : ''}" data-action="run-stage" data-stage="${esc(s)}">${esc(STAGE_LABELS[s] || s)}<span class="n">${counts[s]}</span></button>`))
    .join('');
  return `
    <div class="section-head" style="margin-top:4px">
      <div><h2>筛选记录</h2><div class="card-sub" style="margin-top:2px">每次建会话都留档：阶段、原因、双源信息与测速；未知就是未知，不猜。</div></div>
    </div>
    <div class="chips" style="margin-bottom:12px">${chips}</div>
    <div class="table-wrap"><table class="tbl">
      <thead><tr><th>时间</th><th>账号</th><th>出口 IP</th><th>城市</th><th>运营商</th><th style="text-align:right">IPPure</th><th style="text-align:right">测速 M</th><th>阶段</th><th>原因</th></tr></thead>
      <tbody>${runsRowsHtml(shown.slice(0, 300))}</tbody>
    </table></div>
    <div class="help" style="margin-top:8px">显示最近 ${Math.min(300, shown.length)} 条${shown.length > 300 ? '（共 ' + shown.length + ' 条）' : ''}。完整证据保存在本机 SQLite 状态库中。</div>`;
}

/* ---------------- view: accounts ---------------- */
function viewAccounts(ov) {
  const accounts = ov.accounts || [];
  const slots = accounts.map(a => `
    <tr>
      <td><div style="font-weight:600">${esc(a.name)}</div><div class="sub">${esc(a.label && a.label !== a.name ? a.label : '')}</div></td>
      <td>${a.has_key ? `<span class="key-row-mask">${esc(a.masked_key)}</span>` : '<span class="hint">未导入</span>'}</td>
      <td>${a.node_name ? `<div class="ellip" title="${esc(a.node_name)}">${esc(a.node_name)}</div><div class="sub mono">${esc(a.node_ip || '')}</div>` : '<span class="hint">空闲</span>'}</td>
      <td class="nowrap">${a.node_status ? (a.node_status === 'dead' ? '<span class="pill pill-dead"><span class="dot"></span>掉线</span>' : (a.node_status === 'active' ? '<span class="pill pill-active"><span class="dot"></span>在役</span>' : '<span class="pill pill-unknown"><span class="dot"></span>待测</span>')) : '—'}</td>
      <td class="mono nowrap">${esc(a.last_scan_at ? shortDate(a.last_scan_at) : '—')}</td>
      <td class="nowrap">
        ${a.node_name ? `<button class="btn btn-sm" data-action="swap" data-account="${esc(a.name)}" data-node="${esc(a.node_name)}" data-ip="${esc(a.node_ip || '')}">换锁</button>` : ''}
        ${a.has_key ? `<button class="btn btn-sm btn-ghost" data-action="delete-key" data-name="${esc(a.name)}">删除密钥</button>` : ''}
      </td>
    </tr>`).join('') || '<tr><td colspan="6"><div class="empty" style="border:none;padding:22px 10px">还没有账号。把密钥粘贴到左侧批量导入。</div></td></tr>';

  const imp = state.keyImportResult;
  const impHtml = imp ? `<div class="info-box" style="margin-top:10px">
      新增 ${imp.added.length} · 更新 ${imp.updated.length} · 跳过 ${imp.skipped.length} · 错误 ${imp.errors.length}
      ${imp.added.length ? `<div class="sub mono">${imp.added.map(esc).join(', ')}</div>` : ''}
      ${imp.errors.length ? `<div style="color:var(--danger);margin-top:4px">${imp.errors.map(esc).join('<br>')}</div>` : ''}
      ${imp.skipped.length ? `<div class="sub">${imp.skipped.map(s => esc(s.name + '：' + s.reason)).join('<br>')}</div>` : ''}
    </div>` : '';

  return `
    <div class="section-head" style="margin-top:4px">
      <div><h2>账号与密钥</h2><div class="card-sub" style="margin-top:2px">每把密钥对应一个 URnetwork 免费账号，同时只允许 1 条活跃会话；扫描或锁定会顶掉旧会话。</div></div>
    </div>
    <div class="card" style="margin-bottom:12px">
      <div class="card-head"><span class="card-title">账号槽位</span><span class="card-sub">${accounts.length} 个账号 · 每账号 1 个槽位 · 同一时间只允许 1 条活跃会话</span></div>
      <div class="table-wrap" style="border:none">
        <table class="tbl">
          <thead><tr><th>账号</th><th>密钥（掩码）</th><th>现役节点</th><th>状态</th><th>最近扫描</th><th>操作</th></tr></thead>
          <tbody>${slots}</tbody>
        </table>
      </div>
      <div class="help" style="margin-top:8px">「换锁」会按合格备选队列（按速度降序）依次尝试，命中即保留会话；所有换锁操作都会先确认。</div>
    </div>
    <div class="two-col">
      <div class="card">
        <div class="card-head"><span class="card-title">批量导入密钥</span><span class="card-sub">仅保存在本机</span></div>
        <label class="field-label" for="keys-text">每行一条，支持 <span class="mono">账号名: urn_xxx</span> 或单独一行 <span class="mono">urn_xxx</span>（自动命名 acct1、acct2…）</label>
        <textarea class="input code" id="keys-text" rows="6" placeholder="acctA: urn_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx&#10;acctB: urn_yyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyy&#10;# 以 # 开头的行会被忽略" spellcheck="false"></textarea>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:10px;flex-wrap:wrap">
          <span class="help">导入后完整密钥不再显示，只留掩码。</span>
          <button class="btn btn-primary" data-action="import-keys">导入到本机</button>
        </div>
        ${impHtml}
      </div>
      <div class="card">
        <div class="card-head"><span class="card-title">密钥安全</span></div>
        <div class="checklist">
          <div class="item"><span class="tick">✓</span><span>密钥只写入本机数据目录的 <span class="mono">keys.json</span>（权限尽量收紧），不进数据库、不进报告与日志。</span></div>
          <div class="item"><span class="tick">✓</span><span>看板只监听 127.0.0.1，并使用一次性访问令牌 + 同源校验，其它网页无法调用。</span></div>
          <div class="item"><span class="tick">✓</span><span>不要把密钥贴进云端对话或公开发布；导出 YAML 含会话凭据，等同于临时账号。</span></div>
          <div class="item"><span class="tick">✓</span><span>每把密钥只发往 <span class="mono">api.bringyour.com</span>；本工具无遥测、无云同步。</span></div>
        </div>
      </div>
    </div>`;
}

/* ---------------- view: criteria ---------------- */
function checkbox(name, value, checked, label) {
  return `<label style="display:inline-flex;align-items:center;gap:5px;margin-right:12px;font-size:12.5px">
    <input type="checkbox" name="${esc(name)}" value="${esc(value)}" ${checked ? 'checked' : ''}> ${esc(label)}
  </label>`;
}

function viewCriteria(ov) {
  if (!state.criteria) return '<div class="empty">正在载入条件…</div>';
  const c = state.criteria.data || (state.criteria.summary || {});
  const h = c.hard || {};
  const p = c.prefer || {};
  const presets = state.criteria.presets || {};
  const presetOpts = Object.keys(presets).map(k => `<option value="${esc(k)}" ${c.preset === k ? 'selected' : ''}>${esc(presets[k].label)}（${esc(k)}）</option>`).join('');
  const countries = ['US', 'HK', 'DE', 'GB', 'JP', 'SG', 'CA', 'AU', 'FR', 'NL'];
  if (!countries.includes(c.target.country)) countries.unshift(c.target.country);
  const countryOpts = countries.map(cc => `<option value="${esc(cc)}" ${c.target.country === cc ? 'selected' : ''}>${esc((COUNTRY_LABELS[cc] || cc) + '（' + cc + '）')}</option>`).join('');
  const geo = h.geo_sources || [];
  const bl = h.blocklists || [];
  const presetDesc = (presets[c.preset] || {}).description || '';

  if (state.criteriaMode === 'yaml') {
    return `
    <div class="section-head" style="margin-top:4px">
      <div><h2>筛选条件</h2><div class="card-sub" style="margin-top:2px">条件是一份显式 YAML：用户或 Agent 都能直接改它；保存后用于下一次扫描与复测口径。</div></div>
      <div class="seg"><button class="${state.criteriaMode === 'form' ? 'active' : ''}" data-action="criteria-mode" data-mode="form">常用设置</button><button class="${state.criteriaMode === 'yaml' ? 'active' : ''}" data-action="criteria-mode" data-mode="yaml">YAML 原文</button></div>
    </div>
    <div class="card">
      <label class="field-label" for="criteria-yaml">criteria.yaml</label>
      <textarea class="input code" id="criteria-yaml" rows="22" spellcheck="false">${esc(state.criteria.yaml)}</textarea>
      <div class="help">字段说明见仓库 <span class="mono">docs/CONDITIONS.md</span>；未知字段会被拒绝而不是静默忽略。</div>
      <div class="btn-row" style="margin-top:12px">
        <button class="btn btn-primary" data-action="criteria-save-yaml">保存 YAML</button>
        <button class="btn" data-action="criteria-reload">放弃修改</button>
      </div>
    </div>`;
  }

  return `
    <div class="section-head" style="margin-top:4px">
      <div><h2>筛选条件</h2><div class="card-sub" style="margin-top:2px">条件是一份显式配置：用户或 Agent 都能改；保存后用于下一次扫描与复测口径。</div></div>
      <div class="seg"><button class="${state.criteriaMode === 'form' ? 'active' : ''}" data-action="criteria-mode" data-mode="form">常用设置</button><button class="${state.criteriaMode === 'yaml' ? 'active' : ''}" data-action="criteria-mode" data-mode="yaml">YAML 原文</button></div>
    </div>
    <form id="criteria-form" class="card" autocomplete="off" onsubmit="return false">
      <div class="card-head"><span class="card-title">目标</span><span class="card-sub">${esc(presetDesc)}</span></div>
      <div class="form-grid three">
        <div><label class="field-label" for="cr-preset">档位预设</label><select class="input" id="cr-preset" name="preset">${presetOpts}</select></div>
        <div><label class="field-label" for="cr-country">目标国家 / 地区</label><select class="input" id="cr-country" name="country">${countryOpts}</select></div>
        <div><label class="field-label" for="cr-state">州 / 省（可选）</label><input class="input" id="cr-state" name="state" value="${esc(c.target.state || '')}" placeholder="如 California；留空表示不限"></div>
        <div><label class="field-label" for="cr-count">需要条数</label><input class="input" id="cr-count" name="count" type="number" min="1" max="20" value="${esc(c.count)}"></div>
        <div><label class="field-label" for="cr-strategy">扫描策略</label><select class="input" id="cr-strategy" name="strategy">
          <option value="until_first" ${c.strategy === 'until_first' ? 'selected' : ''}>扫到合格即停（省会话）</option>
          <option value="whole_pool" ${c.strategy === 'whole_pool' ? 'selected' : ''}>扫完预算再择优</option>
        </select></div>
        <div><label class="field-label" for="cr-rank">择优排序</label><select class="input" id="cr-rank" name="rank_by">
          <option value="speed" ${p.rank_by === 'speed' ? 'selected' : ''}>测速优先</option>
          <option value="latency" ${p.rank_by === 'latency' ? 'selected' : ''}>延迟优先</option>
        </select></div>
      </div>

      <div class="card-head" style="margin-top:18px"><span class="card-title">硬门槛</span><span class="card-sub">任一不过即淘汰，原因写入筛选记录</span></div>
      <div class="form-grid three">
        <div><label class="field-label" for="cr-ipchecks">出口 IP 连续一致次数</label><input class="input" id="cr-ipchecks" name="ip_checks" type="number" min="1" max="5" value="${esc(h.ip_checks)}"></div>
        <div><label class="field-label" for="cr-score">IPPure 风险分上限（空=不限）</label><input class="input" id="cr-score" name="score_max" type="number" min="0" max="100" value="${h.ippure_score_max == null ? '' : esc(h.ippure_score_max)}" placeholder="不限"></div>
        <div><label class="field-label" for="cr-speedmin">测速中位下限（Mbps）</label><input class="input" id="cr-speedmin" name="speed_min" type="number" min="0" max="1000" step="0.1" value="${esc(h.speed_min_mbps)}"></div>
        <div><label class="field-label" for="cr-speedruns">测速次数（取中位）</label><input class="input" id="cr-speedruns" name="speed_runs" type="number" min="1" max="10" value="${esc(h.speed_runs)}"></div>
        <div><label class="field-label" for="cr-isp">运营商类型偏好</label><select class="input" id="cr-isp" name="isp_class">
          <option value="infra_first" ${p.isp_class === 'infra_first' ? 'selected' : ''}>基础设施型优先</option>
          <option value="none" ${p.isp_class === 'none' ? 'selected' : ''}>不区分</option>
        </select></div>
        <div><label class="field-label">每次下载体积</label><input class="input" value="${esc(Math.round((h.speed_bytes || 5000000) / 1000000))} MB × 3 次（固定）" disabled></div>
      </div>

      <div class="form-grid" style="margin-top:14px">
        <div>
          <label class="field-label">地区双源复核</label>
          <div>${checkbox('geo_sources', 'ippure', geo.includes('ippure'), 'IPPure')}${checkbox('geo_sources', 'ipinfo', geo.includes('ipinfo'), 'ipinfo 独立复核')}</div>
          <div class="help">双源都要与目标地区一致；ipinfo 限流算检测失败，不算地区不符。</div>
        </div>
        <div>
          <label class="field-label">黑名单来源（命中才淘汰，被拦截记“未知”）</label>
          <div>${checkbox('blocklists', 'blocklist_de', bl.includes('blocklist_de'), 'blocklist.de')}${checkbox('blocklists', 'firehol', bl.includes('firehol'), 'FireHOL L1')}${checkbox('blocklists', 'ipsum', bl.includes('ipsum'), 'IPSum')}${checkbox('blocklists', 'spamhaus', bl.includes('spamhaus'), 'Spamhaus')}</div>
        </div>
      </div>

      <div class="btn-row" style="margin-top:16px">
        <button class="btn btn-primary" data-action="criteria-save-form">保存修改</button>
        <button class="btn" data-action="criteria-reload">恢复为已保存值</button>
        <span class="hint">保存后下一次扫描生效；不改动已有节点。</span>
      </div>
    </form>`;
}

/* ---------------- actions ---------------- */
function findAccount(name) {
  return ((state.overview && state.overview.accounts) || []).find(a => a.name === name) || null;
}

function openRetestModal(account) {
  const ov = state.overview;
  const nodes = account ? (ov.nodes || []).filter(n => n.account === account) : (ov.nodes || []);
  if (!nodes.length) { toast('没有可复测的节点', 'error'); return; }
  openModal(`
    <div class="modal-head"><h3>复测${account ? '节点' : '全部节点'}</h3><button class="x" data-action="close-modal" aria-label="关闭">×</button></div>
    <p>用已保存的凭据对 <strong>${nodes.length}</strong> 条现役节点测速（5 MB × 3 次取中位）与延迟，<strong>不会重建或顶掉任何会话</strong>。</p>
    <div class="info-box">${nodes.map(n => `<div>${esc(n.name)} · <span class="mono">${esc(n.exit_ip || '')}</span></div>`).join('')}</div>
    <div class="help">测速串行执行，预计 1–3 分钟；结果写入测量历史，并刷新“较基线”百分比。</div>
    <div class="modal-actions"><button class="btn" data-action="close-modal">取消</button><button class="btn btn-primary" data-action="confirm-retest" data-account="${esc(account || '')}">开始复测</button></div>`);
}

function openScanModal() {
  const ov = state.overview;
  const withKeys = (ov.accounts || []).filter(a => a.has_key);
  if (!withKeys.length) {
    openModal(`<div class="modal-head"><h3>筛选新节点</h3><button class="x" data-action="close-modal">×</button></div><p>还没有导入密钥。请先到「账号与密钥」批量导入。</p><div class="modal-actions"><button class="btn" data-action="close-modal">知道了</button><a class="btn btn-primary" href="#/accounts" data-action="nav">去导入</a></div>`);
    return;
  }
  const opts = withKeys.map(a => `<option value="${esc(a.name)}" data-node="${esc(a.node_name || '')}" data-ip="${esc(a.node_ip || '')}" data-status="${esc(a.node_status || '')}">${esc(a.name)}${a.label && a.label !== a.name ? '（' + esc(a.label) + '）' : ''}${a.node_name ? ' · 现役 ' + esc(a.node_name) : ' · 空闲'}</option>`).join('');
  openModal(`
    <div class="modal-head"><h3>筛选新节点</h3><button class="x" data-action="close-modal">×</button></div>
    <p>按当前条件在候选池中逐个建立会话并分级筛选（出口 IP → IPPure → ipinfo → 黑名单 → 测速）。</p>
    <div class="form-grid">
      <div><label class="field-label" for="scan-account">使用账号</label><select class="input" id="scan-account">${opts}</select></div>
      <div><label class="field-label" for="scan-target">目标地区</label><select class="input" id="scan-target">
        <option value="us">美国（不限州）</option><option value="us-california">美国 · 加州</option><option value="hk">香港</option><option value="de">德国</option><option value="jp">日本</option><option value="sg">新加坡</option>
      </select></div>
      <div><label class="field-label" for="scan-budget">最多试几个候选</label><input class="input" id="scan-budget" type="number" min="1" max="500" value="50"></div>
    </div>
    <div id="scan-warning" style="margin-top:10px"></div>
    <div class="help" style="margin-top:8px">免费账号同一时间只允许 1 条会话：选中账号若有现役节点会被顶掉，旧凭据立即失效。未扫到合格节点时会清理末次会话，不占账号。</div>
    <div class="modal-actions"><button class="btn" data-action="close-modal">取消</button><button class="btn btn-primary" data-action="confirm-scan" ${state.overview.demo ? 'disabled' : ''}>开始扫描</button></div>`);
  updateScanWarning();
}

function updateScanWarning() {
  const sel = $('#scan-account'); const box = $('#scan-warning');
  if (!sel || !box) return;
  const opt = sel.options[sel.selectedIndex];
  const node = opt ? opt.dataset.node : ''; const ip = opt ? opt.dataset.ip : '';
  if (state.overview.demo) {
    box.innerHTML = '<div class="info-box">演示模式不执行真实扫描（避免误用演示密钥联网）。真实使用时用 <span class="mono">urnet scan</span> 或在自己的数据目录打开本页。</div>';
  } else if (node) {
    box.innerHTML = `<div class="danger-box">该账号现役节点 <strong>${esc(node)}</strong>（${esc(ip || '—')}）将被顶掉，旧会话立即失效。</div>`;
  } else {
    box.innerHTML = '<div class="info-box">该账号当前空闲，无现役节点可被顶掉。</div>';
  }
}

function openLockModal(d) {
  const ov = state.overview;
  const withKeys = (ov.accounts || []).filter(a => a.has_key);
  const opts = withKeys.map(a => `<option value="${esc(a.name)}" ${a.name === d.account ? 'selected' : ''}>${esc(a.name)}${a.node_name ? ' · 现役 ' + esc(a.node_name) : ' · 空闲'}</option>`).join('');
  openModal(`
    <div class="modal-head"><h3>锁定候选节点</h3><button class="x" data-action="close-modal">×</button></div>
    <div class="info-box"><div class="kv">
      <span class="k">出口 IP</span><span class="mono">${esc(d.ip)}</span>
      <span class="k">地区</span><span>${esc(Array.from(new Set([d.city, d.region].filter(Boolean))).join(' · ') || '—')}${d.target ? ' · ' + esc(targetLabel(d.target)) : ''}</span>
      <span class="k">运营商</span><span>${esc(d.org || '—')}</span>
      <span class="k">IPPure 分</span><span class="mono">${esc(d.score !== undefined && d.score !== '' ? d.score : '—')}</span>
      <span class="k">测速中位</span><span class="mono">${d.speed ? esc(Number(d.speed).toFixed(2)) + ' Mbps' : '—'}</span>
    </div></div>
    <div class="form-row" style="margin-top:10px"><label class="field-label" for="lock-account">使用账号</label><select class="input" id="lock-account">${opts}</select></div>
    <div id="lock-warning"></div>
    <div class="help">锁定会为该账号新建会话并完整复验（出口 IP、IPPure、ipinfo、黑名单、测速）；通过后保留会话并写入节点与测量记录。需要重新导出 Clash 配置才会生效。</div>
    <div class="modal-actions"><button class="btn" data-action="close-modal">取消</button><button class="btn btn-primary" data-action="confirm-lock" data-cid="${esc(d.cid)}" data-target="${esc(d.target)}">确认锁定</button></div>`);
  updateLockWarning();
}

function updateLockWarning() {
  const sel = $('#lock-account'); const box = $('#lock-warning');
  if (!sel || !box) return;
  const a = findAccount(sel.value);
  if (a && a.node_name) {
    box.innerHTML = `<div class="danger-box">将顶掉账号 <strong>${esc(a.name)}</strong> 的现役节点 <strong>${esc(a.node_name)}</strong>（${esc(a.node_ip || '—')}）；旧会话立即失效，需重新导出配置。</div>`;
  } else {
    box.innerHTML = '<div class="info-box">该账号当前空闲，锁定后会话会被保留，直到你下次为它建会话。</div>';
  }
}

function openSwapModal(d) {
  openModal(`
    <div class="modal-head"><h3>按备选队列换锁</h3><button class="x" data-action="close-modal">×</button></div>
    <p>将为账号 <strong>${esc(d.account)}</strong> 按合格备选队列（按速度降序）依次尝试，首个复验通过即保留。</p>
    <div class="danger-box">将顶掉现役节点 <strong>${esc(d.node || '—')}</strong>（${esc(d.ip || '—')}）。换锁期间如果所有备选都失败，该账号会暂时没有可用节点。</div>
    <div class="help">每个备选会重建会话并完整复验；单次失败不会停，最多尝试 4 个。建议在节点确认掉线或明显劣化时使用。</div>
    <div class="modal-actions"><button class="btn" data-action="close-modal">取消</button><button class="btn btn-danger" data-action="confirm-swap" data-account="${esc(d.account)}">确认换锁</button></div>`);
}

function openDeleteKeyModal(name) {
  openModal(`
    <div class="modal-head"><h3>删除本机密钥</h3><button class="x" data-action="close-modal">×</button></div>
    <p>从本机 <span class="mono">keys.json</span> 删除账号 <strong>${esc(name)}</strong> 的密钥。</p>
    <div class="danger-box">删除后无法再为该账号扫描或换锁；已锁定的节点在会话存活期间仍可使用，但掉线后无法恢复。</div>
    <div class="modal-actions"><button class="btn" data-action="close-modal">取消</button><button class="btn btn-danger" data-action="confirm-delete-key" data-name="${esc(name)}">删除密钥</button></div>`);
}

/* ---------------- node detail ---------------- */
function sparkSvg(history, baseline) {
  const pts = (history || []).filter(m => isNum(m.speed_mbps)).slice().reverse();
  if (pts.length < 2) return '<div class="help">测速点不足两个；多复测几次即可看到曲线。</div>';
  const W = 620, H = 84, px = 8, py = 10;
  const vals = pts.map(p => p.speed_mbps);
  const max = Math.max(...vals, baseline || 0, 0.1) * 1.15;
  const x = i => px + i * (W - 2 * px) / (pts.length - 1);
  const y = v => H - py - (v / max) * (H - 2 * py);
  const line = pts.map((p, i) => `${x(i).toFixed(1)},${y(p.speed_mbps).toFixed(1)}`).join(' ');
  const area = `${px},${H - py} ${line} ${(W - px).toFixed(1)},${H - py}`;
  const last = pts[pts.length - 1];
  const baseLine = isNum(baseline) && baseline <= max ? `<line x1="${px}" x2="${W - px}" y1="${y(baseline).toFixed(1)}" y2="${y(baseline).toFixed(1)}" stroke="var(--bar-baseline)" stroke-width="1" stroke-dasharray="4 4"/>` : '';
  return `<svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="测速历史曲线">
    <polygon points="${area}" fill="var(--accent-soft)"/>
    <polyline points="${line}" fill="none" stroke="var(--accent)" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>
    ${baseLine}
    <circle cx="${x(pts.length - 1).toFixed(1)}" cy="${y(last.speed_mbps).toFixed(1)}" r="3.2" fill="var(--accent)"/>
  </svg>`;
}

async function openNodeModal(id) {
  let data;
  try { data = await api('/api/measurements?node_id=' + encodeURIComponent(id)); }
  catch (err) { toast(err.message, 'error'); return; }
  state.modalNode = data.node;
  const n = data.node;
  const latest = n.latest || {};
  const hist = data.measurements || [];
  const rows = hist.slice(0, 12).map(m => `
    <tr>
      <td class="mono nowrap">${esc(shortDate(m.taken_at))}</td>
      <td>${esc(({ lock: '锁定复验', retest: '复测', manual: '手动' })[m.kind] || m.kind || '—')}</td>
      <td class="num">${isNum(m.speed_mbps) ? fmtSpeed(m.speed_mbps) + ' M' : '—'}</td>
      <td class="num">${isNum(m.latency_ms) ? Math.round(m.latency_ms) + ' ms' : '—'}</td>
      <td>${m.alive === true ? '<span class="pill pill-active"><span class="dot"></span>存活</span>' : (m.alive === false ? '<span class="pill pill-dead"><span class="dot"></span>掉线</span>' : '<span class="pill pill-unknown">未知</span>')}</td>
      <td class="sub">${esc(m.note || '')}</td>
    </tr>`).join('') || '<tr><td colspan="6" class="hint">暂无测量记录</td></tr>';
  openModal(`
    <div class="modal-head">
      <div><h3>${esc(n.name)}</h3><div class="card-sub" style="margin-top:2px">${esc(n.org || '—')} · ${esc(ispLabel(n.isp_class))} · ${esc(n.exit_ip || '—')}</div></div>
      <button class="x" data-action="close-modal" aria-label="关闭">×</button>
    </div>
    <div class="detail-stats">
      <div class="detail-stat"><div class="label">当前速度</div><div class="value">${fmtSpeed(n.current_mbps)} <span class="sub">Mbps</span></div></div>
      <div class="detail-stat"><div class="label">基线</div><div class="value">${fmtSpeed(n.baseline_mbps)} <span class="sub">Mbps</span></div></div>
      <div class="detail-stat"><div class="label">较基线</div><div class="value">${n.ratio_pct != null ? n.ratio_pct + '%' : '—'}</div></div>
      <div class="detail-stat"><div class="label">延迟</div><div class="value">${isNum(n.latency_ms) ? Math.round(n.latency_ms) + ' ms' : '—'}</div></div>
    </div>
    <div class="info-box"><div class="kv">
      <span class="k">地区</span><span>${esc(regionText(n))}</span>
      <span class="k">账号</span><span>${esc(n.account)}${n.account_label && n.account_label !== n.account ? '（' + esc(n.account_label) + '）' : ''}</span>
      <span class="k">锁定时间</span><span class="mono">${esc(shortDate(n.locked_at))}</span>
      <span class="k">基线说明</span><span>${esc(n.baseline_note || '—')} ${n.baseline_at ? '· ' + esc(shortDate(n.baseline_at)) : ''}</span>
    </div></div>
    <div class="card-head" style="margin-top:12px"><span class="card-title">测速历史</span><span class="card-sub">虚线 = 基线</span></div>
    ${sparkSvg(hist, n.baseline_mbps)}
    <div class="table-wrap" style="border:none"><table class="tbl">
      <thead><tr><th>时间</th><th>类型</th><th style="text-align:right">速度</th><th style="text-align:right">延迟</th><th>状态</th><th>备注</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
    <div class="secret-note">会话 server/port 只保存在本机状态库与导出的 YAML 中，这里不回显。</div>
    <div class="modal-actions">
      <button class="btn" data-action="close-modal">关闭</button>
      <button class="btn btn-primary" data-action="confirm-retest" data-account="${esc(n.account)}" ${state.overview.busy ? 'disabled' : ''}>复测此节点</button>
    </div>`, true);
}

/* ---------------- jobs ---------------- */
function openJobModal(title) {
  openModal(`
    <div class="modal-head"><h3 id="job-title"><span class="spinner"></span> ${esc(title)}</h3></div>
    <div id="job-body">
      <div class="log-box" id="job-log">正在准备…</div>
      <div class="hint" id="job-status" style="margin-top:8px">任务运行中，请勿关闭看板服务。</div>
    </div>
    <div class="modal-actions" id="job-actions"></div>`, true);
}

function renderJob(job) {
  const log = $('#job-log'); const status = $('#job-status'); const title = $('#job-title'); const actions = $('#job-actions');
  if (!log) return;
  if (job.logs && job.logs.length) log.textContent = job.logs.join('\n');
  log.scrollTop = log.scrollHeight;
  if (job.status === 'running') {
    if (title) title.innerHTML = `<span class="spinner"></span> 任务运行中…`;
    if (status) status.textContent = '正在执行；可以继续等待，完成后会自动刷新数据。';
  } else if (job.status === 'done') {
    if (title) title.textContent = '任务完成';
    if (status) status.textContent = '数据已更新。';
    if (actions) actions.innerHTML = '<button class="btn btn-primary" data-action="close-modal">完成</button>';
  } else {
    if (title) title.textContent = '任务失败';
    const e = job.error || {};
    const details = e.data && Array.isArray(e.data.reasons) ? e.data.reasons.map(reasonText).join('；') : '';
    if (status) status.innerHTML = `<span style="color:var(--danger)">${esc(e.message || '未知错误')}${details ? '<br>' + esc(details) : ''}</span>`;
    if (actions) actions.innerHTML = '<button class="btn" data-action="close-modal">关闭</button>';
  }
}

async function startJob(action, params, title) {
  closeModal();
  openJobModal(title);
  let job;
  try {
    const res = await api('/api/jobs', { method: 'POST', body: JSON.stringify({ action, params }) });
    job = res.job;
  } catch (err) {
    renderJob({ status: 'error', logs: [], error: { message: err.message, data: err.data } });
    return;
  }
  const poll = async () => {
    let snap;
    try { snap = await api('/api/jobs/' + encodeURIComponent(job.id)); }
    catch (err) { renderJob({ status: 'error', logs: [], error: { message: err.message } }); return; }
    renderJob(snap);
    if (snap.status === 'running') {
      state.jobTimer = setTimeout(poll, 650);
      return;
    }
    try { await refreshAll(); } catch (e) { /* keep modal error if refresh fails */ }
    if (snap.status === 'done') {
      toast('任务完成，数据已更新', 'success');
      setTimeout(() => { if ($('#modal-root').innerHTML.includes('任务完成')) closeModal(); }, 900);
    }
  };
  state.jobTimer = setTimeout(poll, 250);
}

/* ---------------- criteria save ---------------- */
function collectCriteriaForm() {
  const f = $('#criteria-form');
  if (!f) return null;
  const val = name => f.elements[name] ? f.elements[name].value : '';
  const checked = name => Array.from(f.querySelectorAll(`input[name="${name}"]:checked`)).map(x => x.value);
  const scoreRaw = String(val('score_max')).trim();
  return {
    name: (state.criteria.data && state.criteria.data.name) || 'custom',
    preset: val('preset'),
    target: { country: val('country'), state: String(val('state') || '').trim() || null },
    count: Number(val('count') || 1),
    strategy: val('strategy'),
    hard: {
      ip_checks: Number(val('ip_checks') || 3),
      geo_sources: checked('geo_sources'),
      residential: true,
      ippure_score_max: scoreRaw === '' ? null : Number(scoreRaw),
      blocklists: checked('blocklists'),
      speed_min_mbps: Number(val('speed_min') || 2),
      speed_runs: Number(val('speed_runs') || 3),
      speed_bytes: 5000000,
      latency_runs: 5,
    },
    prefer: { isp_class: val('isp_class'), rank_by: val('rank_by') },
    pool_queries: (state.criteria.data && state.criteria.data.pool_queries) || [],
  };
}

function applyPresetToForm() {
  const f = $('#criteria-form'); if (!f) return;
  const preset = f.elements.preset.value;
  const p = (state.criteria.presets || {})[preset];
  if (!p || !p.defaults) return;
  const d = p.defaults;
  f.elements.score_max.value = d.hard.ippure_score_max == null ? '' : d.hard.ippure_score_max;
  f.elements.speed_min.value = d.hard.speed_min_mbps;
  f.elements.ip_checks.value = d.hard.ip_checks;
  f.elements.speed_runs.value = d.hard.speed_runs;
  f.elements.strategy.value = d.strategy;
  f.elements.isp_class.value = d.prefer.isp_class;
  f.elements.rank_by.value = d.prefer.rank_by;
}

async function handleAction(action, d) {
  const ov = state.overview;
  switch (action) {
    case 'backdrop': closeModal(); return;
    case 'close-modal': closeModal(); return;
    case 'node': openNodeModal(d.id); return;
    case 'retest': openRetestModal(''); return;
    case 'scan': openScanModal(); return;
    case 'lock': openLockModal(d); return;
    case 'export-clash': {
      const a = document.createElement('a');
      a.href = '/api/export/clash'; a.download = 'urnet-clash.yaml';
      document.body.appendChild(a); a.click(); a.remove();
      toast('已生成并下载 urnet-clash.yaml（含凭据，勿外传）', 'success');
      setTimeout(() => { loadOverview().then(render).catch(() => {}); }, 500);
      return;
    }
    case 'export-report': {
      const a = document.createElement('a');
      a.href = '/api/export/report'; a.download = 'urnet-report.md';
      document.body.appendChild(a); a.click(); a.remove();
      return;
    }
    case 'confirm-retest': {
      const account = d.account || '';
      startJob('retest', account ? { account } : {}, account ? '正在复测该节点…' : '正在复测全部节点…');
      return;
    }
    case 'confirm-scan': {
      if (state.overview.demo) return;
      const account = ($('#scan-account') || {}).value || '';
      const target = ($('#scan-target') || {}).value || 'us';
      const budget = Number(($('#scan-budget') || {}).value || 50);
      const a = findAccount(account);
      const force = !!(a && a.node_name);
      startJob('scan', { account, target, budget, force }, '正在扫描新候选…');
      return;
    }
    case 'confirm-lock': {
      const sel = $('#lock-account'); const account = sel ? sel.value : '';
      const a = findAccount(account);
      const force = !!(a && a.node_name);
      startJob('lock', { account, ref: d.cid, target: d.target, force }, force ? '正在换锁（锁定候选）…' : '正在锁定候选节点…');
      return;
    }
    case 'swap': openSwapModal(d); return;
    case 'confirm-swap': startJob('swap', { account: d.account, force: true }, '正在按备选队列换锁…'); return;
    case 'delete-key': openDeleteKeyModal(d.name); return;
    case 'confirm-delete-key': {
      closeModal();
      try {
        await api('/api/keys/delete', { method: 'POST', body: JSON.stringify({ name: d.name }) });
        toast('已删除密钥 ' + d.name);
        await refreshAll();
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    case 'import-keys': {
      const ta = $('#keys-text'); const text = ta ? ta.value : '';
      if (!text.trim()) { toast('请先粘贴密钥', 'error'); return; }
      try {
        const res = await api('/api/keys/import', { method: 'POST', body: JSON.stringify({ text }) });
        state.keyImportResult = res;
        if (ta) ta.value = '';
        toast(`导入完成：新增 ${res.added.length} · 更新 ${res.updated.length}`, 'success');
        await refreshAll();
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    case 'run-stage': state.runStage = d.stage || ''; render(); return;
    case 'criteria-mode': state.criteriaMode = d.mode; await loadCriteria(); render(); return;
    case 'criteria-reload': await loadCriteria(); render(); toast('已恢复为已保存的条件'); return;
    case 'criteria-save-form': {
      const data = collectCriteriaForm();
      if (!data) return;
      try {
        await api('/api/criteria', { method: 'PUT', body: JSON.stringify({ data }) });
        await Promise.all([loadCriteria(), loadOverview()]);
        render();
        toast('条件已保存', 'success');
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    case 'criteria-save-yaml': {
      const ta = $('#criteria-yaml'); const yaml = ta ? ta.value : '';
      try {
        await api('/api/criteria', { method: 'PUT', body: JSON.stringify({ yaml }) });
        await Promise.all([loadCriteria(), loadOverview()]);
        render();
        toast('YAML 已保存', 'success');
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    default: return;
  }
}

document.addEventListener('click', (e) => {
  const el = e.target.closest('[data-action]');
  if (!el) return;
  if (el.disabled) return;
  const action = el.dataset.action;
  if (action === 'backdrop') { if (e.target.closest('.modal')) return; closeModal(); return; }
  if (action === 'nav') { closeModal(); return; }
  e.preventDefault();
  handleAction(action, el.dataset).catch(err => toast(err.message || String(err), 'error'));
});

document.addEventListener('change', (e) => {
  const t = e.target;
  if (t.id === 'cand-target' || t.id === 'cand-account') { applyCandFilters(); return; }
  if (t.id === 'lock-account') { updateLockWarning(); return; }
  if (t.id === 'scan-account') { updateScanWarning(); return; }
  if (t.id === 'cr-preset') { applyPresetToForm(); return; }
});

document.addEventListener('input', (e) => {
  if (e.target.id === 'cand-q') { state.candFilters.q = e.target.value; applyCandFilters(); }
});

/* ---------------- boot / routing ---------------- */
async function ensureRouteData(route) {
  try {
    if (route === 'candidates') await loadCandidates();
    if (route === 'runs') await loadAllSweeps();
    if (route === 'criteria') await loadCriteria();
  } catch (err) { toast(err.message, 'error'); }
}

async function onRouteChange() {
  const h = (location.hash || '').replace(/^#\/?/, '').split('?')[0];
  state.route = ['overview', 'candidates', 'accounts', 'runs', 'criteria'].includes(h) ? h : 'overview';
  await ensureRouteData(state.route);
  render();
  if (state.route === 'overview') window.scrollTo({ top: 0 });
}

async function boot() {
  try {
    await Promise.all([loadOverview(), loadCriteria()]);
  } catch (err) {
    $('#app').innerHTML = `<div class="empty" style="margin-top:60px"><strong>无法加载数据</strong>${esc(err.message)}</div>`;
    return;
  }
  window.addEventListener('hashchange', () => { onRouteChange(); });
  await onRouteChange();
}

boot();
