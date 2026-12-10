"""Modern Apple/Linear-inspired Siri & HomePod Setup Page (`/` & `/siri-setup`)."""

from __future__ import annotations

import html
import json

from web_common import COMMON_CSS, COMMON_JS, HUD_HTML, render_footer, render_nav_tabs


def render_siri_page(siri_url: str, token: str) -> str:
    esc_url = html.escape(siri_url)
    url_json = json.dumps(siri_url)
    tok_json = json.dumps(token or "")
    nav_html = render_nav_tabs("siri")
    footer_html = render_footer("StackChan Hub · Siri & HomePod Bridge")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Desk Command · Siri &amp; Setup</title>
  <style>
{COMMON_CSS}

    .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-bottom: 14px; }}
    @media (max-width: 860px) {{ .grid-2 {{ grid-template-columns: 1fr; }} }}
    .grid-2 .card {{ margin-bottom: 0; display: flex; flex-direction: column; }}

    .ask-box {{
      display: flex; gap: 8px; padding: 4px; border-radius: 13px;
      background: rgba(0, 0, 0, 0.3); border: 1px solid var(--border);
    }}
    .ask-box input {{
      flex: 1; background: transparent; border: 0; outline: none; color: var(--text);
      padding: 9px 11px; font-size: 13.5px;
    }}
    .ask-box input::placeholder {{ color: var(--text-3); }}
    .ask-box button {{ width: auto; padding: 9px 18px; border-radius: 9px; }}

    #ans {{
      margin-top: 12px; background: rgba(0, 0, 0, 0.28); border: 1px solid rgba(255, 255, 255, 0.06);
      border-radius: 12px; padding: 12px 14px; font-size: 13.5px; color: var(--text);
      display: none; white-space: pre-wrap; line-height: 1.6;
    }}

    /* Inline URL Row for tight Bento balance */
    .url-inline {{
      display: flex; align-items: stretch; gap: 8px;
      background: rgba(0, 0, 0, 0.32); border: 1px solid var(--border); border-radius: 13px;
      padding: 6px 6px 6px 12px;
    }}
    .url-text {{
      flex: 1; font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 12px;
      word-break: break-all; color: var(--mint); line-height: 1.5;
      display: flex; align-items: center;
    }}
    .url-copy-btn {{
      flex-shrink: 0; padding: 8px 14px !important; border-radius: 9px !important;
      white-space: nowrap;
    }}

    .right-spacer {{ margin-top: auto; padding-top: 16px; }}

    /* Polished Numbered Guide Grid */
    .steps-list {{
      list-style: none; padding: 0; margin: 0;
      display: grid; grid-template-columns: 1fr 1fr; gap: 12px;
    }}
    @media (max-width: 780px) {{ .steps-list {{ grid-template-columns: 1fr; }} }}
    .step-item {{
      display: flex; align-items: flex-start; gap: 12px;
      padding: 13px 14px; border-radius: 14px;
      background: rgba(0, 0, 0, 0.24); border: 1px solid rgba(255, 255, 255, 0.06);
      font-size: 13px; color: var(--text-2); line-height: 1.55;
    }}
    .step-num {{
      width: 24px; height: 24px; border-radius: 50%; flex-shrink: 0;
      display: grid; place-items: center; font-size: 12px; font-weight: 700;
      background: rgba(56, 189, 248, 0.16); border: 1px solid rgba(56, 189, 248, 0.35);
      color: var(--accent); margin-top: 1px;
    }}
    .step-item b {{ color: var(--text); font-weight: 600; }}
    code {{
      background: rgba(255, 255, 255, 0.06); border: 1px solid rgba(255, 255, 255, 0.08);
      padding: 1px 6px; border-radius: 6px; color: var(--amber); font-size: 12px;
      font-family: ui-monospace, "SF Mono", Menlo, monospace;
    }}
    .tip {{
      margin-top: 14px; padding: 11px 14px; border-radius: 13px; font-size: 12.5px;
      background: rgba(56, 189, 248, 0.08); border: 1px solid rgba(56, 189, 248, 0.18);
      color: var(--text-2); line-height: 1.55;
    }}
    .tip b {{ color: var(--text); }}

    /* One-Tap Signed Shortcuts Grid */
    .sc-grid {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 11px; margin-top: 2px;
    }}
    .sc-item {{
      display: flex; flex-direction: column; justify-content: space-between; gap: 10px;
      padding: 13px 14px; border-radius: 14px;
      background: rgba(0, 0, 0, 0.28); border: 1px solid rgba(255, 255, 255, 0.08);
      transition: border-color 0.15s, transform 0.15s;
    }}
    .sc-item:hover {{ border-color: rgba(56, 189, 248, 0.4); transform: translateY(-1px); }}
    .sc-top {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; }}
    .sc-name {{ font-size: 14px; font-weight: 650; color: var(--text); }}
    .sc-tag {{
      font-size: 10.5px; padding: 2px 7px; border-radius: 999px;
      background: rgba(56, 189, 248, 0.14); color: var(--accent); border: 1px solid rgba(56, 189, 248, 0.25);
      white-space: nowrap;
    }}
    .sc-tag.fast {{ background: rgba(52, 211, 153, 0.14); color: var(--mint); border-color: rgba(52, 211, 153, 0.28); }}
    .sc-desc {{ font-size: 12px; color: var(--text-2); line-height: 1.5; }}
    .sc-say {{ font-size: 11.5px; color: var(--amber); font-family: ui-monospace, "SF Mono", Menlo, monospace; }}
    .sc-btn {{
      display: inline-flex; align-items: center; justify-content: center; gap: 6px;
      text-decoration: none; text-align: center; width: 100%;
      padding: 8px 12px; border-radius: 10px; font-size: 12.5px; font-weight: 600;
      background: rgba(56, 189, 248, 0.16); color: #e0f2fe; border: 1px solid rgba(56, 189, 248, 0.35);
    }}
    .sc-btn:hover {{ background: rgba(56, 189, 248, 0.28); }}
    .sc-btn.primary-sc {{
      background: linear-gradient(135deg, #0ea5e9, #38bdf8); color: #04131c; border: none;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="topbar">
      <div>
        <h1 class="page-title">Siri &amp; HomePod 配置</h1>
        <div class="page-sub">客厅 / 主卧 HomePod 远场收音直连 Hermes，StackChan 同步表情与口型</div>
      </div>
      <div class="nav-group">
        <span class="status-chip"><i class="pulse-dot off" id="scDot"></i><span id="hdrSc">同步状态中</span></span>
        {nav_html}
      </div>
    </header>

    <section class="grid-2">
      <div class="card">
        <div class="card-hd">
          <div class="card-title">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>
            发声设备与播放策略
          </div>
          <span id="audMeta" style="font-size:11.5px;color:var(--text-3)"></span>
        </div>

        <div class="sec-lbl" style="margin-top:0">选择发声 HomePod（免配对秒切）</div>
        <div class="seg cols-2" id="targetSeg" style="margin-bottom:8px">
          <button class="btn" data-val="living" onclick="setAudio('','living')">客厅 HomePod 1</button>
          <button class="btn" data-val="living2" onclick="setAudio('','living2')">客厅 HomePod 2</button>
          <button class="btn" data-val="bedroom" onclick="setAudio('','bedroom')">主卧 HomePod 1</button>
          <button class="btn" data-val="bedroom2" onclick="setAudio('','bedroom2')">主卧 HomePod 2</button>
        </div>

        <div class="sec-lbl">播报输出策略</div>
        <div class="seg cols-3" id="audioSeg">
          <button class="btn" data-val="hybrid" onclick="setAudio('hybrid','')">混合模式</button>
          <button class="btn" data-val="homepod" onclick="setAudio('homepod','')">全 HomePod</button>
          <button class="btn" data-val="builtin" onclick="setAudio('builtin','')">自带喇叭</button>
        </div>

        <div class="sec-lbl">模式与头像主题</div>
        <div class="seg cols-2" id="modeSeg" style="margin-bottom:8px">
          <button class="btn" data-val="normal" onclick="setMode('normal')">中文日常</button>
          <button class="btn" data-val="english" onclick="setMode('english')">四年级英语</button>
        </div>
        <div class="seg cols-5" id="themeSeg">
          <button class="btn" data-val="neon" onclick="setTheme('neon')">霓虹</button>
          <button class="btn" data-val="cat" onclick="setTheme('cat')">小猫</button>
          <button class="btn" data-val="cyber" onclick="setTheme('cyber')">赛博</button>
          <button class="btn" data-val="pixel" onclick="setTheme('pixel')">像素</button>
          <button class="btn" data-val="cream" onclick="setTheme('cream')">奶油</button>
        </div>
      </div>

      <div class="card">
        <div class="card-hd">
          <div class="card-title">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
            在线试问小智
          </div>
          <span style="font-size:11.5px;color:var(--text-3)">Enter 快速发送</span>
        </div>

        <div class="ask-box">
          <input type="text" id="qInput" placeholder="试试问：今天宁波天气怎么样 / 换个小猫头像" onkeydown="if(event.key==='Enter')testAsk()" />
          <button class="btn primary" onclick="testAsk()" id="askBtn">发送</button>
        </div>
        <div id="ans"></div>

        <div class="right-spacer">
          <div class="sec-lbl" style="margin-top:0">专属局域网 Siri 接口地址</div>
          <div class="url-inline">
            <div class="url-text" id="siriUrl">{esc_url}</div>
            <button class="btn primary url-copy-btn" onclick="copyUrl()" id="copyBtn">复制</button>
          </div>
          <div class="tip">
            在 iPhone 快捷指令中将此地址设为 <code>POST JSON</code> 请求目标，即可在房间内直接喊 <b>“嘿 Siri，问小智”</b>。
          </div>
        </div>
      </div>
    </section>

    <section class="card">
      <div class="card-hd">
        <div class="card-title">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 2L2 7l10 5 10-5-10-5z"/><path d="M2 17l10 5 10-5"/><path d="M2 12l10 5 10-5"/></svg>
          一键导入 Siri 快捷指令（免手动配置）
        </div>
        <span style="font-size:11.5px;color:var(--mint)">Apple 官方签名 · 手机点一下直接添加</span>
      </div>
      <div class="sc-grid">
        <div class="sc-item">
          <div>
            <div class="sc-top"><span class="sc-name">💬 找小智</span><span class="sc-tag">多轮连续追问</span></div>
            <div class="sc-desc" style="margin-top:6px">说完自动开麦等追问，22 秒防超时兜底，说“好了 / 拜拜”自然退出。</div>
            <div class="sc-say" style="margin-top:6px">「嘿 Siri，找小智」</div>
          </div>
          <a class="sc-btn primary-sc" id="dlChat" href="#">一键导入到快捷指令</a>
        </div>
        <div class="sc-item">
          <div>
            <div class="sc-top"><span class="sc-name">🖥️ 巡检主机</span><span class="sc-tag fast">0.1s 零追问</span></div>
            <div class="sc-desc" style="margin-top:6px">无需二次提问，一句话直报 M4 / M5 / M2 / Ubuntu / 群晖健康状态。</div>
            <div class="sc-say" style="margin-top:6px">「嘿 Siri，巡检主机」</div>
          </div>
          <a class="sc-btn" id="dlCluster" href="#">一键导入</a>
        </div>
        <div class="sc-item">
          <div>
            <div class="sc-top"><span class="sc-name">🌙 晚安小智</span><span class="sc-tag fast">0.1s 零追问</span></div>
            <div class="sc-desc" style="margin-top:6px">关闭桌面灯光与摄像头、StackChan 低头陪睡，顺手播报集群健康。</div>
            <div class="sc-say" style="margin-top:6px">「嘿 Siri，晚安小智」</div>
          </div>
          <a class="sc-btn" id="dlGoodnight" href="#">一键导入</a>
        </div>
        <div class="sc-item">
          <div>
            <div class="sc-top"><span class="sc-name">🇬🇧 切换英语</span><span class="sc-tag fast">0.1s 零追问</span></div>
            <div class="sc-desc" style="margin-top:6px">一键在四年级英语陪练模式和中文日常模式之间秒切。</div>
            <div class="sc-say" style="margin-top:6px">「嘿 Siri，切换英语」</div>
          </div>
          <a class="sc-btn" id="dlEnglish" href="#">一键导入</a>
        </div>
        <div class="sc-item">
          <div>
            <div class="sc-top"><span class="sc-name">🎯 专注模式</span><span class="sc-tag fast">0.1s 零追问</span></div>
            <div class="sc-desc" style="margin-top:6px">开启桌面久坐与坐姿护眼提醒，蓝灯轻闪进入专注状态。</div>
            <div class="sc-say" style="margin-top:6px">「嘿 Siri，专注模式」</div>
          </div>
          <a class="sc-btn" id="dlFocus" href="#">一键导入</a>
        </div>
      </div>
      <div class="tip">
        <b>体验升级说明：</b>现在 Siri 回复默认直接由你说话的那台 iPhone / HomePod 原声念出（<b>不再抢客厅音箱、零延迟</b>），同时 StackChan 静音同步表情与口型；若问题特别复杂超过 22 秒，Siri 会先优雅收尾绝不报错，答案算好后自动从音箱补播。手机导入后会自动通过 iCloud 同步到 4 台 HomePod（确保在「家庭」App 开启了个人请求）。
      </div>
    </section>

    {footer_html}
  </div>

  {HUD_HTML}

  <script>
    const SIRI_URL = {url_json};
    const TOKEN = {tok_json};

    function api(path) {{
      return TOKEN ? (path + (path.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(TOKEN)) : path;
    }}

{COMMON_JS}

    async function syncState() {{
      try {{
        const r = await fetch(api('/api/stick/status'));
        const s = await r.json();
        if (!s.ok) return;
        const dot = document.getElementById('scDot');
        dot.classList.toggle('off', !s.sc_ok);
        document.getElementById('hdrSc').textContent = s.sc_ok
          ? `StackChan ${{s.sc_batt >= 0 ? s.sc_batt + '%' : '在线'}}`
          : 'StackChan 离线';
        document.getElementById('audMeta').textContent = `${{s.audio || ''}} · ${{s.target || ''}}`;

        setActiveInGroup('#targetSeg .btn', s.target || '');
        setActiveInGroup('#audioSeg .btn', s.audio || '');
        setActiveInGroup('#modeSeg .btn', s.mode === 'en' ? 'english' : 'normal');
        setActiveInGroup('#themeSeg .btn', s.theme || '');
        updateFooterSync();
      }} catch (e) {{
        console.error(e);
      }}
    }}

    async function setAudio(output, target) {{
      if (target) setActiveInGroup('#targetSeg .btn', target);
      if (output) setActiveInGroup('#audioSeg .btn', output);
      showToast('正在切换发声设备...', 'busy');
      try {{
        const r = await fetch(api('/api/audio_output'), {{
          method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ output, target }})
        }});
        const d = await r.json();
        if (d.ok) {{
          showToast(`已切换：${{d.label}} · ${{d.homepod_name}}`, 'ok');
          document.getElementById('dlChat').href = api('/siri/download/' + encodeURIComponent('找小智.shortcut'));
    document.getElementById('dlCluster').href = api('/siri/download/' + encodeURIComponent('巡检主机.shortcut'));
    document.getElementById('dlGoodnight').href = api('/siri/download/' + encodeURIComponent('晚安小智.shortcut'));
    document.getElementById('dlEnglish').href = api('/siri/download/' + encodeURIComponent('切换英语.shortcut'));
    document.getElementById('dlFocus').href = api('/siri/download/' + encodeURIComponent('专注模式.shortcut'));

    syncState();
        }} else {{
          showToast('切换失败：' + (d.error || ''), 'err');
        }}
      }} catch (e) {{
        showToast('请求失败：' + e, 'err');
      }}
    }}

    async function setMode(mode) {{
      setActiveInGroup('#modeSeg .btn', mode);
      showToast('正在切换对话模式...', 'busy');
      try {{
        const r = await fetch(api('/api/mode'), {{
          method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ mode, announce: true }})
        }});
        const d = await r.json();
        if (d.ok) showToast(`当前模式：${{d.label}}`, 'ok');
        else showToast('切换失败', 'err');
        document.getElementById('dlChat').href = api('/siri/download/' + encodeURIComponent('找小智.shortcut'));
    document.getElementById('dlCluster').href = api('/siri/download/' + encodeURIComponent('巡检主机.shortcut'));
    document.getElementById('dlGoodnight').href = api('/siri/download/' + encodeURIComponent('晚安小智.shortcut'));
    document.getElementById('dlEnglish').href = api('/siri/download/' + encodeURIComponent('切换英语.shortcut'));
    document.getElementById('dlFocus').href = api('/siri/download/' + encodeURIComponent('专注模式.shortcut'));

    syncState();
      }} catch (e) {{
        showToast('请求失败：' + e, 'err');
      }}
    }}

    async function setTheme(theme) {{
      setActiveInGroup('#themeSeg .btn', theme);
      showToast('正在推送头像主题到 StackChan...', 'busy');
      try {{
        const r = await fetch(api('/api/theme'), {{
          method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ theme }})
        }});
        const d = await r.json();
        if (d.ok) showToast(`已切换头像：${{d.name}}`, 'ok');
        else showToast('切换失败', 'err');
        document.getElementById('dlChat').href = api('/siri/download/' + encodeURIComponent('找小智.shortcut'));
    document.getElementById('dlCluster').href = api('/siri/download/' + encodeURIComponent('巡检主机.shortcut'));
    document.getElementById('dlGoodnight').href = api('/siri/download/' + encodeURIComponent('晚安小智.shortcut'));
    document.getElementById('dlEnglish').href = api('/siri/download/' + encodeURIComponent('切换英语.shortcut'));
    document.getElementById('dlFocus').href = api('/siri/download/' + encodeURIComponent('专注模式.shortcut'));

    syncState();
      }} catch (e) {{
        showToast('请求失败：' + e, 'err');
      }}
    }}

    async function copyUrl() {{
      try {{
        await navigator.clipboard.writeText(SIRI_URL);
        document.getElementById('copyBtn').textContent = '已复制';
        showToast('Siri 接口地址已复制到剪贴板', 'ok');
        setTimeout(() => document.getElementById('copyBtn').textContent = '复制', 2200);
      }} catch (e) {{
        prompt('请手动复制：', SIRI_URL);
      }}
    }}

    async function testAsk() {{
      const q = document.getElementById('qInput').value.trim();
      if (!q) return;
      const btn = document.getElementById('askBtn');
      const ans = document.getElementById('ans');
      btn.disabled = true; btn.textContent = '思考中...';
      ans.style.display = 'block'; ans.textContent = '正在向小智发送请求...';
      showToast('小智正在思考...', 'busy');
      try {{
        const r = await fetch(api('/api/siri?format=json'), {{
          method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ q, speak_on: 'homepod' }})
        }});
        const d = await r.json();
        ans.textContent = (d.reply || JSON.stringify(d)) + (d.elapsed_ms ? `\\n\\n耗时 ${{d.elapsed_ms}} ms · StackChan 已同步做出表情` : '');
        showToast(d.ok === false ? '回复异常' : `回复完成（${{d.elapsed_ms || 0}} ms）`, d.ok === false ? 'err' : 'ok');
      }} catch (e) {{
        ans.textContent = '请求失败：' + e;
        showToast('请求失败：' + e, 'err');
      }} finally {{
        btn.disabled = false; btn.textContent = '发送';
      }}
    }}

    document.getElementById('dlChat').href = api('/siri/download/' + encodeURIComponent('找小智.shortcut'));
    document.getElementById('dlCluster').href = api('/siri/download/' + encodeURIComponent('巡检主机.shortcut'));
    document.getElementById('dlGoodnight').href = api('/siri/download/' + encodeURIComponent('晚安小智.shortcut'));
    document.getElementById('dlEnglish').href = api('/siri/download/' + encodeURIComponent('切换英语.shortcut'));
    document.getElementById('dlFocus').href = api('/siri/download/' + encodeURIComponent('专注模式.shortcut'));

    syncState();
    setInterval(syncState, 10000);
  </script>
</body>
</html>"""
