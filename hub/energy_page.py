"""Modern Apple/Linear-inspired Glass Energy Dashboard (`/energy`)."""

from __future__ import annotations

import json

from web_common import COMMON_CSS, COMMON_JS, HUD_HTML, render_footer, render_nav_tabs


def render_energy_page(token: str) -> str:
    tok_json = json.dumps(token or "")
    nav_html = render_nav_tabs("energy")
    footer_html = render_footer("StackChan Hub · Auto-Sync 5s")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Desk Command · 设备能耗</title>
  <style>
{COMMON_CSS}

    .kpi-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin-bottom: 14px; }}
    @media (max-width: 680px) {{ .kpi-grid {{ grid-template-columns: 1fr; }} }}
    .kpi {{
      background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius);
      padding: 18px 20px; backdrop-filter: blur(22px); -webkit-backdrop-filter: blur(22px);
      box-shadow: 0 12px 30px rgba(0, 0, 0, 0.25), inset 0 1px 0 rgba(255, 255, 255, 0.06);
      transition: border-color 0.2s ease;
    }}
    .kpi:hover {{ border-color: rgba(255, 255, 255, 0.13); }}
    .kpi .lbl {{ font-size: 12px; color: var(--text-3); margin-bottom: 8px; font-weight: 500; }}
    .kpi .val {{ font-size: 36px; font-weight: 600; letter-spacing: -1.3px; line-height: 1; font-variant-numeric: tabular-nums; }}
    .kpi .unit {{ font-size: 14px; color: var(--text-3); font-weight: 400; margin-left: 4px; }}
    .kpi .hint {{ font-size: 12px; color: var(--text-2); margin-top: 8px; font-variant-numeric: tabular-nums; }}

    .card-gap {{ margin-bottom: 14px; }}

    /* Interactive Chart Box */
    .chart-box {{
      position: relative;
      background: rgba(0, 0, 0, 0.26); border: 1px solid rgba(255, 255, 255, 0.05);
      border-radius: 14px; padding: 10px 10px 6px;
      touch-action: none;
    }}
    .chart-box svg {{ width: 100%; height: 195px; display: block; cursor: crosshair; }}
    .chart-tip {{
      position: absolute; top: 12px; left: 0;
      transform: translateX(-50%);
      padding: 5px 10px; border-radius: 9px;
      background: rgba(12, 16, 25, 0.92);
      border: 1px solid rgba(255, 255, 255, 0.16);
      box-shadow: 0 8px 20px rgba(0, 0, 0, 0.45);
      backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px);
      font-size: 12px; font-weight: 600; color: var(--text);
      font-variant-numeric: tabular-nums;
      pointer-events: none; opacity: 0; transition: opacity 0.12s ease;
      white-space: nowrap; z-index: 10;
    }}
    .chart-tip.show {{ opacity: 1; }}
    .chart-tip span {{ color: var(--text-3); font-weight: 500; margin-right: 4px; }}

    /* Two-column Middle Section: Devices + Daily History */
    .grid-energy {{ display: grid; grid-template-columns: 1.32fr 0.68fr; gap: 14px; margin-bottom: 14px; }}
    @media (max-width: 860px) {{ .grid-energy {{ grid-template-columns: 1fr; }} }}
    .grid-energy .card {{ margin-bottom: 0; }}

    .dev-row {{ padding: 11px 0; border-bottom: 1px solid rgba(255, 255, 255, 0.05); }}
    .dev-row:last-child {{ border-bottom: 0; padding-bottom: 0; }}
    .dev-head {{ display: flex; justify-content: space-between; align-items: center; font-size: 13.5px; margin-bottom: 7px; gap: 10px; }}
    .dev-name {{ display: flex; align-items: center; gap: 9px; font-weight: 600; }}
    .dot {{ width: 8px; height: 8px; border-radius: 50%; display: inline-block; flex-shrink: 0; }}
    .dev-meta {{ font-size: 12px; color: var(--text-3); font-weight: 400; }}
    .dev-watts {{ font-variant-numeric: tabular-nums; font-weight: 600; font-size: 13.5px; text-align: right; }}
    .bar-track {{ height: 6px; background: rgba(255, 255, 255, 0.06); border-radius: 999px; overflow: hidden; }}
    .bar-fill {{ height: 100%; border-radius: 999px; transition: width 0.35s ease; }}

    /* Daily History Bars */
    .day-row {{
      display: grid; grid-template-columns: 52px 1fr auto; gap: 10px; align-items: center;
      padding: 9px 0; border-bottom: 1px solid rgba(255, 255, 255, 0.05); font-size: 12.5px;
      font-variant-numeric: tabular-nums;
    }}
    .day-row:last-child {{ border-bottom: 0; padding-bottom: 0; }}
    .day-lbl {{ color: var(--text-2); font-weight: 500; }}
    .day-val {{ color: var(--text); font-weight: 600; text-align: right; white-space: nowrap; }}
    .day-val small {{ color: var(--text-3); font-weight: 400; margin-left: 4px; }}

    /* Config Accordion */
    details summary {{
      cursor: pointer; font-size: 14px; font-weight: 600; color: var(--text);
      list-style: none; display: flex; justify-content: space-between; align-items: center;
    }}
    details summary::-webkit-details-marker {{ display: none; }}
    details summary::after {{ content: "展开"; font-size: 12px; color: var(--text-3); font-weight: 500; }}
    details[open] summary::after {{ content: "收起"; }}
    .cfg-grid {{ display: grid; grid-template-columns: 1.5fr 1fr 1fr; gap: 10px; align-items: center; margin-bottom: 8px; font-size: 13px; }}
    .tou-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 10px; margin-bottom: 14px; }}
    @media (max-width: 600px) {{ .tou-grid {{ grid-template-columns: 1fr; }} }}
    .tou-field label {{ display: block; font-size: 11.5px; color: var(--text-3); margin-bottom: 5px; font-weight: 500; }}
    input[type=number] {{
      width: 100%; background: rgba(0, 0, 0, 0.32); color: var(--text); border: 1px solid var(--border);
      border-radius: 10px; padding: 8px 10px; font-size: 13px; font-variant-numeric: tabular-nums; outline: none;
      transition: border-color 0.15s ease;
    }}
    input[type=number]:focus {{ border-color: var(--accent); }}
    button.save-btn {{
      width: 100%; border: 0; border-radius: 11px; padding: 10px 14px; font-size: 13.5px; font-weight: 600;
      cursor: pointer; background: #f8fafc; color: #090d16; margin-top: 10px; transition: background 0.15s ease;
    }}
    button.save-btn:hover {{ background: #e2e8f0; }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="topbar">
      <div>
        <h1 class="page-title">设备能耗统计</h1>
        <div class="page-sub" id="subLine">Homelab 5 节点与桌面生态实时功率估算</div>
      </div>
      <div class="nav-group">
        <span class="status-chip"><i class="pulse-dot off" id="hdrTariffDot"></i><span id="hdrTariff">--</span></span>
        <span class="status-chip"><i class="pulse-dot"></i><span id="hdrPwr">-- W</span></span>
        {nav_html}
      </div>
    </header>

    <section class="kpi-grid">
      <div class="kpi">
        <div class="lbl">实时总功率</div>
        <div class="val" style="color:var(--accent)"><span id="kWatts">--</span><span class="unit">W</span></div>
        <div class="hint" id="kOnline">-- 台设备在线</div>
      </div>
      <div class="kpi">
        <div class="lbl">今日累计用电</div>
        <div class="val" style="color:var(--mint)"><span id="kTodayKwh">--</span><span class="unit">kWh</span></div>
        <div class="hint">今日电费约 ¥<span id="kTodayCost">--</span></div>
        <div class="hint" id="kTodaySplit" style="margin-top:3px;color:var(--text-3)"></div>
      </div>
      <div class="kpi">
        <div class="lbl">按当前负载预估月费</div>
        <div class="val" style="color:var(--amber)">¥<span id="kMonCost">--</span><span class="unit">/月</span></div>
        <div class="hint">约 <span id="kMonKwh">--</span> 度 · <span id="kPriceLabel">峰谷均价</span> ¥<span id="kPrice">0.451</span></div>
      </div>
    </section>

    <section class="card card-gap">
      <div class="card-hd">
        <div class="card-title">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
          功率趋势曲线
        </div>
        <button class="ghost-btn" onclick="loadEnergy(true)">刷新</button>
      </div>
      <div class="chart-box" id="chartBox">
        <div class="chart-tip" id="chartTip"></div>
        <svg id="chartSvg" viewBox="0 0 640 195" preserveAspectRatio="none"></svg>
      </div>
      <div class="page-sub" id="chartMeta" style="margin-top:8px">每 15 秒采样 · 每 2 分钟持久化曲线点（鼠标悬停查看历史数值）</div>
    </section>

    <section class="grid-energy">
      <div class="card">
        <div class="card-hd">
          <div class="card-title">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="2" y="3" width="20" height="7" rx="2"/><rect x="2" y="14" width="20" height="7" rx="2"/><line x1="6" y1="6.5" x2="6.01" y2="6.5"/><line x1="6" y1="17.5" x2="6.01" y2="17.5"/></svg>
            各设备功耗明细
          </div>
          <span id="updAt" style="font-size:12px;color:var(--text-3)"></span>
        </div>
        <div id="devList" style="color:var(--text-3);font-size:13px">加载中...</div>
      </div>

      <div class="card">
        <div class="card-hd">
          <div class="card-title">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>
            近期每日用电
          </div>
          <span id="monthRec" style="font-size:12px;color:var(--text-3)"></span>
        </div>
        <div id="dailyList" style="color:var(--text-3);font-size:13px">读取中...</div>
      </div>
    </section>

    <section class="card">
      <details>
        <summary>单机基准瓦数与电价校准</summary>
        <div style="margin-top:14px">
          <div class="sec-lbl" style="margin-top:0">计费模式</div>
          <div class="seg cols-2" id="pricingModeSeg" style="margin-bottom:12px">
            <button class="btn" data-val="tou" onclick="selectPricingMode('tou')">峰谷分时电价</button>
            <button class="btn" data-val="flat" onclick="selectPricingMode('flat')">单一固定电价</button>
          </div>

          <div id="touFields">
            <div class="sec-lbl" style="margin-top:0">宁波居民分时预设（峰 08–22 · 谷 22–08）</div>
            <div class="seg cols-3" id="touPresetSeg">
              <button class="btn" data-val="nb_t1" onclick="applyTouPreset('nb_t1')">宁波一档 (0.568 / 0.288)</button>
              <button class="btn" data-val="nb_t2" onclick="applyTouPreset('nb_t2')">宁波二档 (0.618 / 0.338)</button>
              <button class="btn" data-val="nb_t3" onclick="applyTouPreset('nb_t3')">宁波三档 (0.868 / 0.588)</button>
            </div>
            <div class="tou-grid">
              <div class="tou-field">
                <label for="cfgPeakPrice">高峰电价 (元/度)</label>
                <input type="number" step="0.001" id="cfgPeakPrice" value="0.568" oninput="markCustomPreset()" />
              </div>
              <div class="tou-field">
                <label for="cfgValleyPrice">低谷电价 (元/度)</label>
                <input type="number" step="0.001" id="cfgValleyPrice" value="0.288" oninput="markCustomPreset()" />
              </div>
              <div class="tou-field">
                <label for="cfgPeakStart">高峰起始 (0–23 时)</label>
                <input type="number" step="1" min="0" max="23" id="cfgPeakStart" value="8" oninput="markCustomPreset()" />
              </div>
              <div class="tou-field">
                <label for="cfgPeakEnd">高峰结束 (0–23 时)</label>
                <input type="number" step="1" min="0" max="23" id="cfgPeakEnd" value="22" oninput="markCustomPreset()" />
              </div>
            </div>
          </div>

          <div id="flatFields" style="display:none;margin-bottom:14px">
            <div class="cfg-grid">
              <span>固定电价（元 / kWh）</span>
              <input type="number" step="0.001" id="cfgPrice" value="0.538" />
              <span class="dev-meta">宁波一档平价 0.538</span>
            </div>
          </div>

          <div class="cfg-grid" style="color:var(--text-3);font-size:11.5px;margin-bottom:6px">
            <span>设备</span><span>空载瓦数 (W)</span><span>满载瓦数 (W)</span>
          </div>
          <div id="cfgRows"></div>
          <button class="save-btn" onclick="saveConfig()">保存参数并立即重算</button>
        </div>
      </details>
    </section>

    {footer_html}
  </div>

  {HUD_HTML}

  <script>
    const TOKEN = {tok_json};
    let lastData = null;
    let cfgRendered = false;
    let chartPts = [];
    let chartCoords = [];
    let selectedPricingMode = 'tou';
    let selectedTouPreset = 'nb_t1';

    const TOU_PRESETS = {{
      nb_t1: {{ peak: 0.568, valley: 0.288, start: 8, end: 22 }},
      nb_t2: {{ peak: 0.618, valley: 0.338, start: 8, end: 22 }},
      nb_t3: {{ peak: 0.868, valley: 0.588, start: 8, end: 22 }},
    }};

    function apiUrl(path) {{
      return TOKEN ? (path + (path.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(TOKEN)) : path;
    }}

{COMMON_JS}

    function renderChart(series, curW) {{
      const svg = document.getElementById('chartSvg');
      const pts = (series && series.length >= 2) ? series : [{{t:'now', w:curW}}, {{t:'now', w:curW}}];
      const vals = pts.map(p => p.w);
      const maxV = Math.max(20, Math.ceil(Math.max(...vals) * 1.18 / 10) * 10);
      const W = 640, H = 195, padL = 42, padR = 14, padT = 18, padB = 26;
      const plotW = W - padL - padR, plotH = H - padT - padB;

      const coords = pts.map((p, i) => [
        padL + (i / Math.max(1, pts.length - 1)) * plotW,
        padT + plotH - (p.w / maxV) * plotH
      ]);
      chartPts = pts;
      chartCoords = coords;

      const lineD = buildSmoothPath(coords, padT, padT + plotH);
      const last = coords[coords.length - 1];
      const first = coords[0];
      const areaD = `${{lineD}} L${{last[0].toFixed(1)}},${{padT + plotH}} L${{first[0].toFixed(1)}},${{padT + plotH}} Z`;

      const yTicks = [0, Math.round(maxV / 2), maxV];
      const grid = yTicks.map(v => {{
        const y = (padT + plotH - (v / maxV) * plotH).toFixed(1);
        return `<line x1="${{padL}}" y1="${{y}}" x2="${{W - padR}}" y2="${{y}}" stroke="rgba(255,255,255,0.06)" />
                <text x="${{padL - 8}}" y="${{Number(y) + 4}}" text-anchor="end" fill="#64748b" font-size="11">${{v}}W</text>`;
      }}).join('');

      svg.innerHTML = `
        <defs>
          <linearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.34" />
            <stop offset="100%" stop-color="#38bdf8" stop-opacity="0.0" />
          </linearGradient>
        </defs>
        ${{grid}}
        <path d="${{areaD}}" fill="url(#areaGrad)" />
        <path d="${{lineD}}" fill="none" stroke="#38bdf8" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
        <line id="hoverLine" x1="0" y1="${{padT}}" x2="0" y2="${{padT + plotH}}" stroke="rgba(255,255,255,0.28)" stroke-dasharray="3,3" stroke-width="1" style="opacity:0" />
        <circle id="hoverDot" cx="0" cy="0" r="4.5" fill="#f8fafc" stroke="#38bdf8" stroke-width="2.4" style="opacity:0" />
        <circle cx="${{last[0].toFixed(1)}}" cy="${{last[1].toFixed(1)}}" r="3.8" fill="#34d399" stroke="#090d16" stroke-width="1.5" />
        <text x="${{padL}}" y="${{H - 6}}" fill="#64748b" font-size="11">${{pts[0].t || ''}}</text>
        <text x="${{padL + plotW / 2}}" y="${{H - 6}}" text-anchor="middle" fill="#64748b" font-size="11">${{pts[Math.floor(pts.length / 2)].t || ''}}</text>
        <text x="${{W - padR}}" y="${{H - 6}}" text-anchor="end" fill="#64748b" font-size="11">${{pts[pts.length - 1].t || ''}}</text>
      `;

      document.getElementById('chartMeta').textContent = `采样点数 ${{pts.length}} · 峰值 ${{Math.max(...vals).toFixed(1)}} W · 谷值 ${{Math.min(...vals).toFixed(1)}} W`;
    }}

    function handleChartHover(clientX) {{
      if (!chartCoords.length) return;
      const svg = document.getElementById('chartSvg');
      const box = document.getElementById('chartBox');
      const tip = document.getElementById('chartTip');
      const hLine = document.getElementById('hoverLine');
      const hDot = document.getElementById('hoverDot');
      if (!hLine || !hDot) return;

      const rect = svg.getBoundingClientRect();
      if (rect.width <= 0) return;
      const svgX = ((clientX - rect.left) / rect.width) * 640;

      let bestIdx = 0;
      let bestDist = 1e9;
      for (let i = 0; i < chartCoords.length; i++) {{
        const dist = Math.abs(chartCoords[i][0] - svgX);
        if (dist < bestDist) {{
          bestDist = dist;
          bestIdx = i;
        }}
      }}

      const [cx, cy] = chartCoords[bestIdx];
      const pt = chartPts[bestIdx];
      hLine.setAttribute('x1', cx.toFixed(1));
      hLine.setAttribute('x2', cx.toFixed(1));
      hLine.style.opacity = '1';
      hDot.setAttribute('cx', cx.toFixed(1));
      hDot.setAttribute('cy', cy.toFixed(1));
      hDot.style.opacity = '1';

      tip.innerHTML = `<span>${{pt.t || '--:--'}}</span>${{Number(pt.w).toFixed(1)}} W`;
      const boxRect = box.getBoundingClientRect();
      const pxX = rect.left - boxRect.left + (cx / 640) * rect.width;
      const clampedX = Math.max(58, Math.min(boxRect.width - 58, pxX));
      tip.style.left = clampedX + 'px';
      tip.classList.add('show');
    }}

    function clearChartHover() {{
      const tip = document.getElementById('chartTip');
      const hLine = document.getElementById('hoverLine');
      const hDot = document.getElementById('hoverDot');
      if (tip) tip.classList.remove('show');
      if (hLine) hLine.style.opacity = '0';
      if (hDot) hDot.style.opacity = '0';
    }}

    function renderDailyHistory(history, monthKwh) {{
      const el = document.getElementById('dailyList');
      const mEl = document.getElementById('monthRec');
      if (mEl) mEl.textContent = `本月实录 ${{Number(monthKwh || 0).toFixed(2)}} kWh`;
      if (!history || history.length === 0) {{
        el.textContent = '暂无每日用电记录';
        return;
      }}
      const rows = [...history].reverse().slice(0, 7);
      const maxKwh = Math.max(0.05, ...rows.map(r => Number(r.kwh || 0)));
      el.innerHTML = rows.map((r, idx) => {{
        const dt = String(r.date || '').slice(5);
        const kwh = Number(r.kwh || 0);
        const cost = Number(r.cost || 0);
        const pct = Math.max(4, Math.min(100, Math.round((kwh / maxKwh) * 100)));
        const col = idx === 0 ? 'var(--mint)' : 'var(--accent)';
        return `
          <div class="day-row">
            <span class="day-lbl">${{idx === 0 ? '今日' : dt}}</span>
            <div class="bar-track"><div class="bar-fill" style="width:${{pct}}%;background:${{col}}"></div></div>
            <span class="day-val">${{kwh.toFixed(3)}}<small>kWh · ¥${{cost.toFixed(2)}}</small></span>
          </div>
        `;
      }}).join('');
    }}

    function selectPricingMode(mode) {{
      selectedPricingMode = (mode === 'flat') ? 'flat' : 'tou';
      setActiveInGroup('#pricingModeSeg .btn', selectedPricingMode);
      document.getElementById('touFields').style.display = (selectedPricingMode === 'tou') ? 'block' : 'none';
      document.getElementById('flatFields').style.display = (selectedPricingMode === 'flat') ? 'block' : 'none';
    }}

    function applyTouPreset(presetId) {{
      const p = TOU_PRESETS[presetId];
      if (!p) return;
      selectedTouPreset = presetId;
      setActiveInGroup('#touPresetSeg .btn', presetId);
      document.getElementById('cfgPeakPrice').value = p.peak;
      document.getElementById('cfgValleyPrice').value = p.valley;
      document.getElementById('cfgPeakStart').value = p.start;
      document.getElementById('cfgPeakEnd').value = p.end;
    }}

    function markCustomPreset() {{
      selectedTouPreset = 'custom';
      setActiveInGroup('#touPresetSeg .btn', '');
    }}

    function renderConfigForm(d) {{
      if (cfgRendered) return;
      cfgRendered = true;
      selectPricingMode(d.pricing_mode || 'tou');
      selectedTouPreset = d.tou_preset || 'nb_t1';
      setActiveInGroup('#touPresetSeg .btn', TOU_PRESETS[selectedTouPreset] ? selectedTouPreset : '');
      document.getElementById('cfgPeakPrice').value = d.peak_price ?? 0.568;
      document.getElementById('cfgValleyPrice').value = d.valley_price ?? 0.288;
      document.getElementById('cfgPeakStart').value = d.peak_start_hour ?? 8;
      document.getElementById('cfgPeakEnd').value = d.peak_end_hour ?? 22;
      document.getElementById('cfgPrice').value = d.price_per_kwh ?? 0.538;
      document.getElementById('cfgRows').innerHTML = d.devices.map(dev => `
        <div class="cfg-grid">
          <span><b>${{dev.id}}</b> <span class="dev-meta">${{dev.label}}</span></span>
          <input type="number" step="0.5" id="idle_${{dev.id}}" value="${{dev.idle_w}}" />
          <input type="number" step="1" id="max_${{dev.id}}" value="${{dev.max_w}}" />
        </div>
      `).join('');
    }}

    async function saveConfig() {{
      if (!lastData) return;
      showToast('正在保存能耗校准参数...', 'busy');
      const profiles = {{}};
      for (const dev of lastData.devices) {{
        const idleEl = document.getElementById('idle_' + dev.id);
        const maxEl = document.getElementById('max_' + dev.id);
        if (idleEl && maxEl) {{
          profiles[dev.id] = {{ idle_w: parseFloat(idleEl.value), max_w: parseFloat(maxEl.value) }};
        }}
      }}
      const body = {{
        pricing_mode: selectedPricingMode,
        tou_preset: selectedTouPreset,
        peak_price: parseFloat(document.getElementById('cfgPeakPrice').value),
        valley_price: parseFloat(document.getElementById('cfgValleyPrice').value),
        peak_start_hour: parseInt(document.getElementById('cfgPeakStart').value, 10),
        peak_end_hour: parseInt(document.getElementById('cfgPeakEnd').value, 10),
        price_per_kwh: parseFloat(document.getElementById('cfgPrice').value),
        profiles,
      }};
      try {{
        const r = await fetch(apiUrl('/api/energy/config'), {{
          method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify(body)
        }});
        const d = await r.json();
        if (d.ok) {{
          showToast('参数已保存，功耗与电费已实时重算', 'ok');
          renderData(d);
        }} else {{
          showToast('保存失败', 'err');
        }}
      }} catch (e) {{
        showToast('保存失败：' + e, 'err');
      }}
    }}

    function renderData(d) {{
      lastData = d;
      const online = d.devices.filter(x => x.up).length;
      const tDot = document.getElementById('hdrTariffDot');
      const tTxt = document.getElementById('hdrTariff');
      const curP = Number(d.current_price ?? d.price_per_kwh ?? 0.538).toFixed(3);
      if (d.current_period === 'valley') {{
        tDot.className = 'pulse-dot';
        tTxt.textContent = `低谷 ¥${{curP}}/度`;
      }} else if (d.current_period === 'peak') {{
        tDot.className = 'pulse-dot amber';
        tTxt.textContent = `高峰 ¥${{curP}}/度`;
      }} else {{
        tDot.className = 'pulse-dot off';
        tTxt.textContent = `单一 ¥${{curP}}/度`;
      }}

      document.getElementById('hdrPwr').textContent = `${{d.total_watts.toFixed(1)}} W`;
      document.getElementById('kWatts').textContent = d.total_watts.toFixed(1);
      document.getElementById('kOnline').textContent = `${{online}} / ${{d.devices.length}} 台设备在线 · 预估日耗 ${{d.est_daily_kwh}} 度`;
      document.getElementById('kTodayKwh').textContent = d.today_kwh.toFixed(3);
      document.getElementById('kTodayCost').textContent = d.today_cost.toFixed(2);
      const splitEl = document.getElementById('kTodaySplit');
      if (d.pricing_mode === 'tou') {{
        splitEl.textContent = `峰 ${{Number(d.today_peak_kwh || 0).toFixed(3)}} 度 · 谷 ${{Number(d.today_valley_kwh || 0).toFixed(3)}} 度`;
      }} else {{
        splitEl.textContent = '';
      }}
      document.getElementById('kMonCost').textContent = d.est_monthly_cost.toFixed(1);
      document.getElementById('kMonKwh').textContent = d.est_monthly_kwh.toFixed(1);
      document.getElementById('kPriceLabel').textContent = (d.pricing_mode === 'tou') ? '峰谷均价' : '单价';
      document.getElementById('kPrice').textContent = Number(d.weighted_avg_price ?? d.price_per_kwh ?? 0.538).toFixed(3);
      document.getElementById('updAt').textContent = '更新于 ' + d.updated_at;

      const total = Math.max(0.1, d.total_watts);
      const sorted = [...d.devices].sort((a, b) => b.watts - a.watts);
      document.getElementById('devList').innerHTML = sorted.map(dev => {{
        const pct = Math.round((dev.watts / total) * 100);
        const cpuTxt = dev.cpu >= 0 ? `负载 ${{dev.cpu}}%` : (dev.up ? '在线' : '离线');
        const taskTxt = dev.task && dev.task !== 'IDLE' ? ` · ${{dev.task}}` : '';
        return `
          <div class="dev-row">
            <div class="dev-head">
              <div class="dev-name">
                <span class="dot" style="background:${{dev.up ? dev.color : '#475569'}}"></span>
                <span>${{dev.id}}</span>
                <span class="dev-meta">${{dev.label}} · ${{cpuTxt}}${{taskTxt}}</span>
              </div>
              <div class="dev-watts" style="color:${{dev.up ? dev.color : '#64748b'}}">
                ${{dev.watts.toFixed(1)}} W <span class="dev-meta">(${{pct}}% · 今日 ${{dev.today_kwh.toFixed(3)}} 度)</span>
              </div>
            </div>
            <div class="bar-track">
              <div class="bar-fill" style="width:${{Math.max(dev.up ? 3 : 0, pct)}}%;background:${{dev.color}}"></div>
            </div>
          </div>
        `;
      }}).join('');

      renderChart(d.series, d.total_watts);
      renderDailyHistory(d.daily_history, d.month_recorded_kwh);
      renderConfigForm(d);
      updateFooterSync(d.updated_at);
    }}

    async function loadEnergy(manual = false) {{
      try {{
        if (manual) showToast('正在刷新能耗数据...', 'busy');
        const r = await fetch(apiUrl('/api/energy'));
        const d = await r.json();
        if (d.ok) {{
          renderData(d);
          if (manual) showToast('能耗数据已更新', 'ok');
        }}
      }} catch (e) {{
        document.getElementById('subLine').textContent = '连接失败：' + e;
        if (manual) showToast('刷新失败：' + e, 'err');
      }}
    }}

    const chartSvgEl = document.getElementById('chartSvg');
    chartSvgEl.addEventListener('mousemove', e => handleChartHover(e.clientX));
    chartSvgEl.addEventListener('mouseleave', clearChartHover);
    chartSvgEl.addEventListener('touchmove', e => {{
      if (e.touches && e.touches[0]) handleChartHover(e.touches[0].clientX);
    }}, {{ passive: true }});
    chartSvgEl.addEventListener('touchend', clearChartHover);

    loadEnergy(false);
    setInterval(() => loadEnergy(false), 5000);
  </script>
</body>
</html>"""
