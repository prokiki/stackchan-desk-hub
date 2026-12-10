"""Modern Apple/Linear-inspired Glass Bento Dashboard (`/dashboard`)."""

from __future__ import annotations

import json

from web_common import COMMON_CSS, COMMON_JS, HUD_HTML, render_footer, render_nav_tabs


def render_dashboard_page(token: str) -> str:
    tok_json = json.dumps(token or "")
    nav_html = render_nav_tabs("dashboard")
    footer_html = render_footer("StackChan Hub · Auto-Sync 5s")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Desk Command · 总控台</title>
  <style>
{COMMON_CSS}

    /* Scene Strip */
    .scenes {{
      display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 14px;
    }}
    @media (max-width: 820px) {{ .scenes {{ grid-template-columns: repeat(2, 1fr); }} }}
    .scene-card {{
      position: relative; display: flex; align-items: center; gap: 14px;
      padding: 15px 16px; border-radius: 18px; text-align: left; cursor: pointer;
      background: var(--surface); border: 1px solid var(--border);
      box-shadow: 0 10px 26px rgba(0, 0, 0, 0.22), inset 0 1px 0 rgba(255, 255, 255, 0.05);
      backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px); color: var(--text);
      transition: transform 0.16s ease, border-color 0.2s ease, background 0.2s ease, box-shadow 0.2s ease;
    }}
    .scene-card:hover {{
      transform: translateY(-2px); background: rgba(25, 31, 44, 0.86);
      border-color: var(--border-strong);
    }}
    .scene-card:active {{ transform: scale(0.985); }}
    .scene-card.active {{
      border-color: rgba(56, 189, 248, 0.55);
      background: linear-gradient(145deg, rgba(56, 189, 248, 0.14), rgba(18, 22, 31, 0.88));
      box-shadow: 0 12px 30px rgba(0, 0, 0, 0.36), inset 0 1px 0 rgba(255, 255, 255, 0.14);
    }}
    .scene-ico {{
      width: 40px; height: 40px; border-radius: 12px; flex-shrink: 0;
      display: grid; place-items: center;
      background: rgba(255, 255, 255, 0.05); border: 1px solid rgba(255, 255, 255, 0.07);
    }}
    .scene-ico svg {{ width: 19px; height: 19px; stroke-width: 1.8; }}
    .scene-name {{ font-size: 14px; font-weight: 600; letter-spacing: -0.1px; }}
    .scene-desc {{ font-size: 11.5px; color: var(--text-3); margin-top: 2px; }}

    /* Bento Grid */
    .grid-top {{ display: grid; grid-template-columns: 1.2fr 0.8fr; gap: 14px; margin-bottom: 14px; }}
    .grid-bot {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }}
    @media (max-width: 900px) {{ .grid-top, .grid-bot {{ grid-template-columns: 1fr; }} }}

    /* Cluster Rows */
    .node-row {{
      display: grid; grid-template-columns: 1.45fr 1fr 1fr 74px; gap: 12px; align-items: center;
      padding: 10px 0; border-bottom: 1px solid rgba(255, 255, 255, 0.05);
    }}
    .node-row:last-child {{ border-bottom: 0; padding-bottom: 0; }}
    .node-id {{ display: flex; align-items: center; gap: 9px; }}
    .node-name {{ font-size: 13.5px; font-weight: 600; }}
    .node-label {{ font-size: 11.5px; color: var(--text-3); display: block; }}
    .metric-top {{ display: flex; justify-content: space-between; font-size: 11px; color: var(--text-3); margin-bottom: 5px; font-variant-numeric: tabular-nums; }}
    .metric-top b {{ color: var(--text-2); font-weight: 500; }}
    .track {{ height: 5px; border-radius: 999px; background: rgba(255, 255, 255, 0.06); overflow: hidden; }}
    .fill {{ height: 100%; border-radius: 999px; transition: width 0.35s ease; }}
    .badge {{
      display: inline-block; width: 100%; text-align: center; padding: 4px 6px; border-radius: 7px;
      font-size: 10.5px; font-weight: 600; letter-spacing: 0.4px;
      font-family: ui-monospace, "SF Mono", Menlo, monospace;
      background: rgba(255, 255, 255, 0.04); color: var(--text-3); border: 1px solid rgba(255, 255, 255, 0.05);
    }}
    .badge.busy {{ background: rgba(251, 191, 36, 0.12); color: var(--amber); border-color: rgba(251, 191, 36, 0.25); }}

    /* Energy Card */
    .energy-hero {{ display: flex; justify-content: space-between; align-items: flex-end; margin-bottom: 14px; }}
    .energy-num {{
      font-size: 40px; font-weight: 600; letter-spacing: -1.5px; line-height: 1;
      font-variant-numeric: tabular-nums;
    }}
    .energy-unit {{ font-size: 16px; color: var(--text-3); font-weight: 400; margin-left: 4px; }}
    .energy-stats {{ text-align: right; font-size: 12px; color: var(--text-2); line-height: 1.6; }}
    .energy-stats b {{ color: var(--text); font-weight: 600; font-variant-numeric: tabular-nums; }}
    .chart-wrap {{
      background: rgba(0, 0, 0, 0.26); border: 1px solid rgba(255, 255, 255, 0.05);
      border-radius: 14px; padding: 6px; margin-bottom: 12px;
    }}
    .e-svg {{ width: 100%; height: 96px; display: block; }}
    .top3 {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }}
    .top-pill {{
      background: var(--surface-2); border: 1px solid rgba(255, 255, 255, 0.05);
      border-radius: 11px; padding: 8px 10px; display: flex; justify-content: space-between; align-items: center;
      font-size: 12px;
    }}
    .top-pill span {{ color: var(--text-3); font-weight: 500; }}
    .top-pill b {{ font-variant-numeric: tabular-nums; font-weight: 600; }}

    /* ROG Info Panel + Mini 3-Band EQ */
    .info-panel {{
      background: rgba(0, 0, 0, 0.26); border: 1px solid rgba(255, 255, 255, 0.06);
      border-radius: 14px; padding: 12px 14px; margin-bottom: 14px;
    }}
    .info-row {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; font-size: 12.5px; }}
    .eq-wrap {{
      display: inline-flex; align-items: flex-end; gap: 3px; height: 18px;
      padding: 2px 6px; border-radius: 7px;
      background: rgba(167, 139, 250, 0.1); border: 1px solid rgba(167, 139, 250, 0.22);
    }}
    .eq-bar {{
      width: 4px; border-radius: 2px; transition: height 0.22s ease; min-height: 3px;
    }}
    .eq-b {{ background: var(--rose); }}
    .eq-m {{ background: var(--accent); }}
    .eq-h {{ background: var(--amber); }}

    /* Collapsible Snapshot Frame */
    .snap-frame {{
      display: none; margin-top: 14px; border-radius: 14px; overflow: hidden;
      background: rgba(0, 0, 0, 0.34); border: 1px solid var(--border);
    }}
    .snap-frame.open {{ display: block; }}
    .snap-bar {{
      display: flex; justify-content: space-between; align-items: center; gap: 8px;
      padding: 8px 12px; font-size: 11.5px; color: var(--text-2);
      border-bottom: 1px solid rgba(255, 255, 255, 0.06);
    }}
    .snap-actions {{ display: inline-flex; gap: 6px; }}
    .snap-frame img {{ display: block; width: 100%; height: auto; }}

    /* Quick Say Box */
    .say-box {{
      display: flex; gap: 8px; margin-top: 14px; padding: 4px; border-radius: 13px;
      background: rgba(0, 0, 0, 0.28); border: 1px solid var(--border);
    }}
    .say-box input {{
      flex: 1; background: transparent; border: 0; outline: none; color: var(--text);
      padding: 8px 10px; font-size: 13px;
    }}
    .say-box input::placeholder {{ color: var(--text-3); }}
    .say-box button {{ padding: 8px 16px; border-radius: 9px; }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="topbar">
      <div class="brand">
        <div class="clock" id="hdrClock">--:--</div>
        <div class="meta-col">
          <div class="meta-primary" id="hdrDate">Desk Command</div>
          <div class="meta-sub" id="hdrWx">同步环境状态中...</div>
        </div>
      </div>
      <div class="nav-group">
        <span class="status-chip"><i class="pulse-dot off" id="scDot"></i><span id="hdrSc">StackChan</span></span>
        <span class="status-chip" id="hdrPwr">-- W</span>
        {nav_html}
      </div>
    </header>

    <section class="scenes">
      <button class="scene-card" id="sc_focus" onclick="runScene('focus')">
        <div class="scene-ico" style="color:var(--accent)">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="3"/></svg>
        </div>
        <div>
          <div class="scene-name">专注工作</div>
          <div class="scene-desc">追踪护眼开 · 麦克风关</div>
        </div>
      </button>

      <button class="scene-card" id="sc_music" onclick="runScene('music')">
        <div class="scene-ico" style="color:var(--violet)">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>
        </div>
        <div>
          <div class="scene-name">听歌氛围</div>
          <div class="scene-desc">12 灯赛博频谱律动</div>
        </div>
      </button>

      <button class="scene-card" id="sc_meeting" onclick="runScene('meeting')">
        <div class="scene-ico" style="color:var(--rose)">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="22"/></svg>
        </div>
        <div>
          <div class="scene-name">开会勿扰</div>
          <div class="scene-desc">释放镜头与麦 · 红灯提示</div>
        </div>
      </button>

      <button class="scene-card" id="sc_goodnight" onclick="runScene('goodnight')">
        <div class="scene-ico" style="color:var(--amber)">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>
        </div>
        <div>
          <div class="scene-name">晚安离席</div>
          <div class="scene-desc">摄麦灯全关 · 低头休眠</div>
        </div>
      </button>
    </section>

    <section class="grid-top">
      <div class="card">
        <div class="card-hd">
          <div class="card-title">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="2" y="3" width="20" height="7" rx="2"/><rect x="2" y="14" width="20" height="7" rx="2"/><line x1="6" y1="6.5" x2="6.01" y2="6.5"/><line x1="6" y1="17.5" x2="6.01" y2="17.5"/></svg>
            Homelab 集群节点
          </div>
          <button class="ghost-btn" onclick="refreshAll(true)">刷新</button>
        </div>
        <div id="clusterList" style="color:var(--text-3);font-size:13px">同步中...</div>
      </div>

      <div class="card">
        <div class="card-hd">
          <div class="card-title">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>
            整桌实时能耗
          </div>
          <a class="ghost-btn" href="/energy">详细统计 →</a>
        </div>
        <div class="energy-hero">
          <div class="energy-num"><span id="eWatts">--</span><span class="energy-unit">W</span></div>
          <div class="energy-stats">
            <div>今日 <b id="eDayKwh">--</b> kWh · ¥<span id="eDayCost">--</span></div>
            <div>预估月费 <b style="color:var(--amber)">¥<span id="eMonCost">--</span></b></div>
            <div id="eTariff" style="font-size:11.5px;color:var(--text-3)"></div>
          </div>
        </div>
        <div class="chart-wrap">
          <svg class="e-svg" id="eSvg" viewBox="0 0 420 96" preserveAspectRatio="none"></svg>
        </div>
        <div class="top3" id="eTop3"></div>
      </div>
    </section>

    <section class="grid-bot">
      <div class="card">
        <div class="card-hd">
          <div class="card-title">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>
            ROG Eye 视觉 · 健康 · 声控灯
          </div>
          <button class="ghost-btn" onclick="rogPhoto()">1080p 快照</button>
        </div>
        <div class="info-panel" id="rogBox">读取中...</div>

        <div class="seg cols-3" id="visSeg">
          <button class="btn" data-val="start" onclick="rogVision('start')">开启追踪</button>
          <button class="btn" data-val="stop" onclick="rogVision('stop')">关闭追踪</button>
          <button class="btn" data-val="cal" onclick="rogCalibrate()">校准坐姿</button>
        </div>

        <div class="sec-lbl">音乐声控氛围灯（点击「关麦」即释放 M5 麦克风）</div>
        <div class="seg cols-5" id="musSeg">
          <button class="btn" data-val="neon" onclick="rogMusic('neon')">霓虹</button>
          <button class="btn" data-val="cyber" onclick="rogMusic('cyber')">赛博</button>
          <button class="btn" data-val="vu" onclick="rogMusic('vu')">频谱</button>
          <button class="btn" data-val="warm" onclick="rogMusic('warm')">暖光</button>
          <button class="btn danger" data-val="off" onclick="rogMusic('off')">关麦</button>
        </div>

        <div class="snap-frame" id="snapFrame">
          <div class="snap-bar">
            <span id="snapMeta">ROG Eye 1080p</span>
            <div class="snap-actions">
              <a class="ghost-btn" id="snapDownload" download="rog_1080p.jpg" href="#">下载</a>
              <button class="ghost-btn" onclick="closeSnap()">关闭</button>
            </div>
          </div>
          <img id="rogImg" alt="ROG Eye 1080p" />
        </div>
      </div>

      <div class="card">
        <div class="card-hd">
          <div class="card-title">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>
            StackChan &amp; HomePod
          </div>
          <span id="scMeta" style="font-size:11.5px;color:var(--text-3)"></span>
        </div>

        <div class="sec-lbl" style="margin-top:0">发声 HomePod 切换</div>
        <div class="seg cols-4" id="targetSeg">
          <button class="btn" data-val="living" onclick="setAudio('hybrid','living')">客厅 1</button>
          <button class="btn" data-val="living2" onclick="setAudio('hybrid','living2')">客厅 2</button>
          <button class="btn" data-val="bedroom" onclick="setAudio('hybrid','bedroom')">主卧 1</button>
          <button class="btn" data-val="bedroom2" onclick="setAudio('hybrid','bedroom2')">主卧 2</button>
        </div>

        <div class="sec-lbl">语音模式</div>
        <div class="seg cols-2" id="modeSeg">
          <button class="btn" data-val="normal" onclick="setMode('normal')">中文日常</button>
          <button class="btn" data-val="english" onclick="setMode('english')">英语陪练</button>
        </div>

        <div class="sec-lbl">头像主题</div>
        <div class="seg cols-5" id="themeSeg">
          <button class="btn" data-val="neon" onclick="setTheme('neon')">霓虹</button>
          <button class="btn" data-val="cat" onclick="setTheme('cat')">小猫</button>
          <button class="btn" data-val="cyber" onclick="setTheme('cyber')">赛博</button>
          <button class="btn" data-val="pixel" onclick="setTheme('pixel')">像素</button>
          <button class="btn" data-val="cream" onclick="setTheme('cream')">奶油</button>
        </div>

        <div class="say-box">
          <input id="sayInput" type="text" placeholder="让 StackChan 播报一句..." onkeydown="if(event.key==='Enter')quickSay()" />
          <button class="btn primary" onclick="quickSay()">播报</button>
        </div>
      </div>
    </section>

    {footer_html}
  </div>

  {HUD_HTML}

  <script>
    const TOKEN = {tok_json};
    let lastManualScene = '';
    let snapObjUrl = null;

    function api(path) {{
      return TOKEN ? (path + (path.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(TOKEN)) : path;
    }}

{COMMON_JS}

    function updateClock() {{
      const d = new Date();
      const pad = n => String(n).padStart(2, '0');
      document.getElementById('hdrClock').textContent = `${{pad(d.getHours())}}:${{pad(d.getMinutes())}}`;
    }}

    function syncSceneHighlight(visRunning, musRunning) {{
      let activeScene = '';
      if (musRunning) activeScene = 'music';
      else if (visRunning) activeScene = 'focus';
      else if (lastManualScene === 'meeting' || lastManualScene === 'goodnight') activeScene = lastManualScene;
      document.querySelectorAll('.scene-card').forEach(c => {{
        c.classList.toggle('active', activeScene !== '' && c.id === 'sc_' + activeScene);
      }});
    }}

    async function runScene(name) {{
      lastManualScene = name;
      document.querySelectorAll('.scene-card').forEach(b => b.classList.toggle('active', b.id === 'sc_' + name));
      showToast('正在切换全桌场景...', 'busy');
      try {{
        const r = await fetch(api('/api/scene/' + name), {{
          method: 'POST', headers: {{ 'Content-Type': 'application/json' }}, body: '{{}}'
        }});
        const d = await r.json();
        if (d.ok) showToast(`已切换「${{d.label}}」 · ${{d.summary}}`, 'ok');
        else showToast('切换失败：' + (d.error || ''), 'err');
        refreshAll(false);
      }} catch (e) {{
        showToast('请求失败：' + e, 'err');
      }}
    }}

    function renderMiniChart(series, curW) {{
      const svg = document.getElementById('eSvg');
      const pts = (series && series.length >= 2) ? series : [{{w:curW}}, {{w:curW}}];
      const vals = pts.map(p => p.w);
      const maxV = Math.max(20, Math.ceil(Math.max(...vals) * 1.2 / 10) * 10);
      const W = 420, H = 96, pad = 10;
      const coords = pts.map((p, i) => [
        pad + (i / Math.max(1, pts.length - 1)) * (W - pad * 2),
        H - pad - (p.w / maxV) * (H - pad * 2)
      ]);
      const lineD = buildSmoothPath(coords, pad, H - pad);
      const last = coords[coords.length - 1];
      const first = coords[0];
      const areaD = `${{lineD}} L${{last[0].toFixed(1)}},${{H - pad}} L${{first[0].toFixed(1)}},${{H - pad}} Z`;
      svg.innerHTML = `
        <defs>
          <linearGradient id="gArea" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.34" />
            <stop offset="100%" stop-color="#38bdf8" stop-opacity="0.0" />
          </linearGradient>
        </defs>
        <path d="${{areaD}}" fill="url(#gArea)" />
        <path d="${{lineD}}" fill="none" stroke="#38bdf8" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" />
        <circle cx="${{last[0].toFixed(1)}}" cy="${{last[1].toFixed(1)}}" r="3.5" fill="#f8fafc" stroke="#38bdf8" stroke-width="2" />
      `;
    }}

    async function refreshAll(forceCluster) {{
      try {{
        if (forceCluster) showToast('正在刷新集群实时状态...', 'busy');
        const [stickR, clR, enR, visR, musR] = await Promise.all([
          fetch(api('/api/stick/status')),
          fetch(api('/api/cluster' + (forceCluster ? '?refresh=1' : ''))),
          fetch(api('/api/energy')),
          fetch(api('/api/vision/status')),
          fetch(api('/api/music/status')),
        ]);
        const [stick, cl, en, vis, mus] = await Promise.all([
          stickR.json(), clR.json(), enR.json(), visR.json(), musR.json()
        ]);

        document.getElementById('hdrDate').textContent = `${{stick.date || 'Today'}} · 宁波 ${{stick.temp ?? '--'}}°C`;
        document.getElementById('hdrWx').textContent = `${{stick.cond || ''}} · 湿度 ${{stick.hum ?? '--'}}%`;
        const dot = document.getElementById('scDot');
        dot.classList.toggle('off', !stick.sc_ok);
        document.getElementById('hdrSc').textContent = stick.sc_ok
          ? `StackChan ${{stick.sc_batt >= 0 ? stick.sc_batt + '%' : '在线'}}`
          : 'StackChan 离线';
        document.getElementById('scMeta').textContent = `${{stick.mode === 'en' ? 'EN' : 'CN'}} · ${{String(stick.theme || '').toUpperCase()}} · ${{stick.target || stick.audio}}`;

        // Sync active segmented controls
        setActiveInGroup('#visSeg .btn', vis.running ? 'start' : 'stop');
        setActiveInGroup('#musSeg .btn', mus.running ? ((mus.config && mus.config.mode) || 'neon') : 'off');
        setActiveInGroup('#targetSeg .btn', stick.target || '');
        setActiveInGroup('#modeSeg .btn', stick.mode === 'en' ? 'english' : 'normal');
        setActiveInGroup('#themeSeg .btn', stick.theme || '');
        syncSceneHighlight(Boolean(vis.running), Boolean(mus.running));

        if (cl.ok && cl.nodes) {{
          document.getElementById('clusterList').innerHTML = cl.nodes.map(n => {{
            const cpu = n.c >= 0 ? n.c : 0;
            const ram = n.r >= 0 ? n.r : 0;
            const cCol = cpu >= 80 ? '#fb7185' : (cpu >= 45 ? '#fbbf24' : '#34d399');
            const rCol = ram >= 85 ? '#fb7185' : (ram >= 70 ? '#fbbf24' : '#38bdf8');
            const busy = n.t && n.t !== 'IDLE' && n.t !== 'OFF';
            return `
              <div class="node-row">
                <div class="node-id">
                  <i class="pulse-dot ${{n.up ? '' : 'off'}}"></i>
                  <div><span class="node-name">${{n.n}}</span><span class="node-label">${{n.label}}</span></div>
                </div>
                <div>
                  <div class="metric-top"><span>CPU</span><b>${{n.c >= 0 ? cpu + '%' : '--'}}</b></div>
                  <div class="track"><div class="fill" style="width:${{cpu}}%;background:${{cCol}}"></div></div>
                </div>
                <div>
                  <div class="metric-top"><span>RAM</span><b>${{n.r >= 0 ? ram + '%' : '--'}}</b></div>
                  <div class="track"><div class="fill" style="width:${{ram}}%;background:${{rCol}}"></div></div>
                </div>
                <div><span class="badge ${{busy ? 'busy' : ''}}">${{n.t || '--'}}</span></div>
              </div>
            `;
          }}).join('');
        }}

        if (en.ok) {{
          document.getElementById('hdrPwr').textContent = `${{en.total_watts.toFixed(1)}} W`;
          document.getElementById('eWatts').textContent = en.total_watts.toFixed(1);
          document.getElementById('eDayKwh').textContent = en.today_kwh.toFixed(3);
          document.getElementById('eDayCost').textContent = en.today_cost.toFixed(2);
          document.getElementById('eMonCost').textContent = en.est_monthly_cost.toFixed(1);
          const tEl = document.getElementById('eTariff');
          if (tEl) {{
            const curP = Number(en.current_price ?? en.price_per_kwh ?? 0.538).toFixed(3);
            if (en.current_period === 'valley') {{
              tEl.innerHTML = `<span style="color:var(--mint)">低谷 ¥${{curP}}/度</span>`;
            }} else if (en.current_period === 'peak') {{
              tEl.innerHTML = `<span style="color:var(--amber)">高峰 ¥${{curP}}/度</span>`;
            }} else {{
              tEl.textContent = `单价 ¥${{curP}}/度`;
            }}
          }}
          renderMiniChart(en.series, en.total_watts);
          const top3 = [...en.devices].sort((a, b) => b.watts - a.watts).slice(0, 3);
          document.getElementById('eTop3').innerHTML = top3.map(d =>
            `<div class="top-pill"><span>${{d.id}}</span><b style="color:${{d.color}}">${{d.watts.toFixed(1)}}W</b></div>`
          ).join('');
        }}

        const h = vis.health || {{}};
        const camCls = vis.running ? (vis.faces > 0 ? '' : 'amber') : 'off';
        const camTxt = vis.running ? (vis.faces > 0 ? '追踪已锁定' : '追踪待人') : '摄像头关闭';
        const micCls = mus.running ? '' : 'off';
        const micTxt = mus.running ? `声控 ${{(mus.config.mode || 'neon').toUpperCase()}}` : '麦克风关闭';

        let eqHtml = '';
        if (mus.running && stick.rog) {{
          const bh = Math.max(3, Math.min(14, Math.round((stick.rog.b || 0) * 0.14)));
          const mh = Math.max(3, Math.min(14, Math.round((stick.rog.md || 0) * 0.14)));
          const hh = Math.max(3, Math.min(14, Math.round((stick.rog.hi || 0) * 0.14)));
          eqHtml = `<span class="eq-wrap" title="实时 B / M / H 频谱"><i class="eq-bar eq-b" style="height:${{bh}}px"></i><i class="eq-bar eq-m" style="height:${{mh}}px"></i><i class="eq-bar eq-h" style="height:${{hh}}px"></i></span>`;
        }}

        const pct = Math.min(100, Math.round(((h.seated_minutes || 0) / Math.max(1, h.limit_minutes || 30)) * 100));
        const sitCol = pct >= 100 ? '#fb7185' : (pct >= 75 ? '#fbbf24' : '#34d399');
        const distTxt = h.is_too_close ? '<span style="color:var(--rose)">贴屏预警</span>' : '<span style="color:var(--mint)">距离正常</span>';
        document.getElementById('rogBox').innerHTML = `
          <div class="info-row" style="margin-bottom:10px">
            <span style="display:inline-flex;align-items:center;gap:7px"><i class="pulse-dot ${{camCls}}"></i>${{camTxt}}</span>
            <span style="display:inline-flex;align-items:center;gap:8px"><i class="pulse-dot ${{micCls}}" style="${{mus.running ? 'background:var(--violet);box-shadow:0 0 8px var(--violet);animation:none' : ''}}"></i>${{micTxt}}${{eqHtml}}</span>
          </div>
          <div class="info-row" style="font-size:12px;color:var(--text-2);margin-bottom:7px">
            <span>连续在座 <b style="color:var(--text)">${{h.seated_minutes ?? 0}} / ${{h.limit_minutes ?? 30}}m</b> · 今日 ${{h.today_seated_minutes ?? 0}}m</span>
            <span>${{distTxt}}</span>
          </div>
          <div class="track"><div class="fill" style="width:${{pct}}%;background:${{sitCol}}"></div></div>
        `;

        updateFooterSync();
        if (forceCluster) showToast('集群与硬件状态已刷新', 'ok');
      }} catch (e) {{
        console.error(e);
        if (forceCluster) showToast('刷新失败：' + e, 'err');
      }}
    }}

    async function rogVision(act) {{
      setActiveInGroup('#visSeg .btn', act);
      showToast(act === 'start' ? '正在开启人脸追踪...' : '正在关闭追踪并熄灭摄像头...', 'busy');
      const r = await fetch(api('/api/vision/' + act), {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: '{{}}' }});
      const d = await r.json();
      if (d.ok) showToast(act === 'start' ? '人脸追踪与久坐护眼已开启' : '已关闭追踪，摄像头已释放', 'ok');
      else showToast('失败：' + (d.error || ''), 'err');
      refreshAll(false);
    }}

    async function rogCalibrate() {{
      showToast('正在按当前坐姿校准阈值...', 'busy');
      const r = await fetch(api('/api/vision/health/calibrate'), {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: '{{}}' }});
      const d = await r.json();
      if (d.ok) showToast(`坐姿已校准 · 基准 ${{d.baseline_face_h}} → 阈值 ${{d.too_close_threshold}}`, 'ok');
      else showToast('失败：' + (d.error || ''), 'err');
    }}

    async function rogPhoto() {{
      showToast('正在拍摄 ROG Eye 1080p 快照...', 'busy');
      try {{
        const r = await fetch(api('/api/vision/photo?raw=1&t=' + Date.now()));
        if (!r.ok) {{ showToast('拍照失败（HTTP ' + r.status + '）', 'err'); return; }}
        const blob = await r.blob();
        if (snapObjUrl) URL.revokeObjectURL(snapObjUrl);
        snapObjUrl = URL.createObjectURL(blob);
        document.getElementById('rogImg').src = snapObjUrl;
        document.getElementById('snapDownload').href = snapObjUrl;
        const d = new Date();
        const pad = n => String(n).padStart(2, '0');
        document.getElementById('snapMeta').textContent = `ROG Eye 1080p · ${{pad(d.getHours())}}:${{pad(d.getMinutes())}}:${{pad(d.getSeconds())}} · ${{Math.round(blob.size / 1024)}} KB`;
        document.getElementById('snapFrame').classList.add('open');
        showToast(`1080p 快照已更新（${{Math.round(blob.size / 1024)}} KB）`, 'ok');
      }} catch (e) {{
        showToast('拍照失败：' + e, 'err');
      }}
    }}

    function closeSnap() {{
      document.getElementById('snapFrame').classList.remove('open');
      if (snapObjUrl) {{
        URL.revokeObjectURL(snapObjUrl);
        snapObjUrl = null;
      }}
    }}

    async function rogMusic(mode) {{
      setActiveInGroup('#musSeg .btn', mode);
      if (mode === 'off') {{
        showToast('正在关闭音乐灯并释放麦克风...', 'busy');
        await fetch(api('/api/music/stop'), {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: '{{}}' }});
        showToast('音乐灯已关闭，M5 麦克风已释放', 'ok');
      }} else {{
        showToast(`正在开启 ${{mode.toUpperCase()}} 声控灯...`, 'busy');
        await fetch(api('/api/music/start'), {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: JSON.stringify({{ mode }}) }});
        await fetch(api('/api/music/config'), {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: JSON.stringify({{ mode }}) }});
        showToast(`音乐声控灯已切换至 ${{mode.toUpperCase()}}`, 'ok');
      }}
      refreshAll(false);
    }}

    async function setAudio(output, target) {{
      setActiveInGroup('#targetSeg .btn', target);
      showToast('正在切换发声 HomePod...', 'busy');
      const r = await fetch(api('/api/audio_output'), {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: JSON.stringify({{ output, target }}) }});
      const d = await r.json();
      if (d.ok) showToast(`发声设备已切换：${{d.homepod_name || d.label}}`, 'ok');
      else showToast('切换失败', 'err');
      refreshAll(false);
    }}

    async function setMode(mode) {{
      setActiveInGroup('#modeSeg .btn', mode);
      showToast('正在切换对话模式...', 'busy');
      const r = await fetch(api('/api/mode'), {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: JSON.stringify({{ mode, announce: true }}) }});
      const d = await r.json();
      if (d.ok) showToast(`对话模式已切换：${{d.label}}`, 'ok');
      else showToast('切换失败', 'err');
      refreshAll(false);
    }}

    async function setTheme(theme) {{
      setActiveInGroup('#themeSeg .btn', theme);
      showToast('正在推送头像主题到 StackChan...', 'busy');
      const r = await fetch(api('/api/theme'), {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: JSON.stringify({{ theme }}) }});
      const d = await r.json();
      if (d.ok) showToast(`头像已切换：${{d.name}}`, 'ok');
      else showToast('切换失败', 'err');
      refreshAll(false);
    }}

    async function quickSay() {{
      const inp = document.getElementById('sayInput');
      const text = inp.value.trim();
      if (!text) return;
      inp.value = '';
      showToast(`正在播报：${{text}}`, 'busy');
      await fetch(api('/api/say'), {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: JSON.stringify({{ text }}) }});
      showToast(`播报完成：${{text}}`, 'ok');
    }}

    updateClock();
    setInterval(updateClock, 1000);
    refreshAll(false);
    setInterval(() => refreshAll(false), 5000);
  </script>
</body>
</html>"""
