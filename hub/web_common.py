"""Shared Apple/Linear Glass Design System for StackChan Hub Web Pages."""

from __future__ import annotations

COMMON_CSS = """
    :root {
      --bg: #05070b;
      --surface: rgba(18, 22, 31, 0.72);
      --surface-solid: #11151f;
      --surface-2: rgba(255, 255, 255, 0.035);
      --surface-hover: rgba(255, 255, 255, 0.07);
      --border: rgba(255, 255, 255, 0.08);
      --border-strong: rgba(255, 255, 255, 0.16);
      --text: #f3f6fc;
      --text-2: #94a3b8;
      --text-3: #64748b;
      --accent: #38bdf8;
      --mint: #34d399;
      --amber: #fbbf24;
      --rose: #fb7185;
      --violet: #a78bfa;
      --radius: 22px;
    }
    * { box-sizing: border-box; -webkit-font-smoothing: antialiased; }
    body {
      margin: 0;
      min-height: 100vh;
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Inter", "PingFang SC", sans-serif;
      background-color: var(--bg);
      background-image:
        radial-gradient(60% 45% at 18% -10%, rgba(56, 189, 248, 0.14), transparent 70%),
        radial-gradient(50% 40% at 88% 0%, rgba(167, 139, 250, 0.11), transparent 70%);
      color: var(--text);
      padding: 20px 20px 68px;
    }
    .wrap { max-width: 1120px; margin: 0 auto; }

    /* Unified Top Bar */
    .topbar {
      display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 14px;
      min-height: 56px; margin-bottom: 20px;
    }
    .brand { display: flex; align-items: center; gap: 14px; }
    .clock {
      font-size: 34px; font-weight: 600; letter-spacing: -1.2px;
      font-variant-numeric: tabular-nums; line-height: 1;
    }
    .meta-col { display: flex; flex-direction: column; gap: 2px; }
    .meta-primary { font-size: 13px; color: var(--text); font-weight: 500; }
    .meta-sub { font-size: 12px; color: var(--text-3); }
    .page-title { font-size: 22px; font-weight: 600; letter-spacing: -0.4px; margin: 0; line-height: 1.2; }
    .page-sub { font-size: 12.5px; color: var(--text-3); margin-top: 3px; }

    .nav-group { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    .nav-tabs {
      display: inline-flex; padding: 3px; border-radius: 999px;
      background: rgba(255, 255, 255, 0.04); border: 1px solid var(--border);
      backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px);
    }
    .nav-tab {
      text-decoration: none; color: var(--text-2); font-size: 12.5px; font-weight: 500;
      padding: 6px 14px; border-radius: 999px; transition: all 0.18s ease;
    }
    .nav-tab:hover { color: var(--text); }
    .nav-tab.active {
      background: #f8fafc; color: #090d16; font-weight: 600;
      box-shadow: 0 2px 10px rgba(0, 0, 0, 0.25);
    }

    .status-chip {
      display: inline-flex; align-items: center; gap: 7px;
      padding: 6px 12px; border-radius: 999px; font-size: 12px; font-weight: 500;
      background: var(--surface); border: 1px solid var(--border); color: var(--text-2);
      backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px);
      font-variant-numeric: tabular-nums;
    }

    @keyframes pulseRing {
      0% { box-shadow: 0 0 0 0 rgba(52, 211, 153, 0.55); }
      70% { box-shadow: 0 0 0 6px rgba(52, 211, 153, 0); }
      100% { box-shadow: 0 0 0 0 rgba(52, 211, 153, 0); }
    }
    .pulse-dot {
      width: 7px; height: 7px; border-radius: 50%; background: var(--mint);
      box-shadow: 0 0 8px rgba(52, 211, 153, 0.8);
      animation: pulseRing 2.4s cubic-bezier(0.22, 1, 0.36, 1) infinite;
      flex-shrink: 0;
    }
    .pulse-dot.amber {
      background: var(--amber);
      box-shadow: 0 0 8px rgba(251, 191, 36, 0.7);
      animation: none;
    }
    .pulse-dot.off {
      background: var(--text-3);
      box-shadow: none;
      animation: none;
    }

    /* Glass Cards */
    .card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 20px;
      backdrop-filter: blur(22px);
      -webkit-backdrop-filter: blur(22px);
      box-shadow: 0 14px 36px rgba(0, 0, 0, 0.28), inset 0 1px 0 rgba(255, 255, 255, 0.06);
      transition: border-color 0.2s ease, box-shadow 0.2s ease;
    }
    .card:hover {
      border-color: rgba(255, 255, 255, 0.13);
    }
    .card-hd {
      display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; gap: 10px;
    }
    .card-title {
      display: flex; align-items: center; gap: 8px;
      font-size: 14px; font-weight: 600; color: var(--text); letter-spacing: 0.1px;
    }
    .card-title svg { width: 16px; height: 16px; color: var(--text-2); flex-shrink: 0; }
    .ghost-btn {
      background: var(--surface-2); border: 1px solid var(--border); color: var(--text-2);
      border-radius: 9px; padding: 5px 11px; font-size: 12px; font-weight: 500;
      cursor: pointer; text-decoration: none; transition: all 0.15s ease; display: inline-flex; align-items: center; gap: 5px;
    }
    .ghost-btn:hover { color: var(--text); background: var(--surface-hover); border-color: var(--border-strong); }

    /* Segmented Controls & Buttons */
    .sec-lbl { font-size: 11.5px; color: var(--text-3); margin: 12px 0 7px; font-weight: 500; letter-spacing: 0.2px; }
    .seg {
      display: grid; gap: 5px; padding: 4px; border-radius: 13px;
      background: rgba(0, 0, 0, 0.28); border: 1px solid rgba(255, 255, 255, 0.06);
    }
    .cols-2 { grid-template-columns: repeat(2, 1fr); }
    .cols-3 { grid-template-columns: repeat(3, 1fr); }
    .cols-4 { grid-template-columns: repeat(4, 1fr); }
    .cols-5 { grid-template-columns: repeat(5, 1fr); }

    button.btn {
      border: 1px solid transparent; border-radius: 9px; padding: 8px 6px;
      font-size: 12.5px; font-weight: 500; cursor: pointer;
      background: transparent; color: var(--text-2); transition: all 0.16s ease;
    }
    button.btn:hover { background: rgba(255, 255, 255, 0.06); color: var(--text); }
    button.btn:active { transform: scale(0.97); }
    button.btn.primary {
      background: #f8fafc; color: #090d16; font-weight: 600;
      box-shadow: 0 2px 10px rgba(0, 0, 0, 0.22);
    }
    button.btn.primary:hover { background: #e2e8f0; color: #090d16; }
    button.btn.primary:disabled { opacity: 0.6; cursor: wait; }
    button.btn.is-active {
      background: rgba(248, 250, 252, 0.95);
      color: #090d16;
      font-weight: 600;
      box-shadow: 0 2px 10px rgba(0, 0, 0, 0.28);
    }
    button.btn.is-active:hover { background: #ffffff; color: #090d16; }
    button.btn.is-active-soft {
      background: rgba(56, 189, 248, 0.16);
      border-color: rgba(56, 189, 248, 0.38);
      color: #e0f2fe;
      font-weight: 600;
    }
    button.btn.danger { color: var(--rose); }
    button.btn.danger:hover { background: rgba(251, 113, 133, 0.12); }
    button.btn.danger.is-active {
      background: rgba(251, 113, 133, 0.18);
      border-color: rgba(251, 113, 133, 0.45);
      color: #fecdd3;
      font-weight: 600;
    }

    /* Floating Bottom-Center HUD Toast */
    .hud-toast {
      position: fixed;
      bottom: 24px;
      left: 50%;
      transform: translate(-50%, 16px);
      opacity: 0;
      pointer-events: none;
      transition: all 0.22s cubic-bezier(.22, 1, .36, 1);
      z-index: 999;
      display: inline-flex;
      align-items: center;
      gap: 9px;
      padding: 10px 16px;
      border-radius: 999px;
      background: rgba(15, 20, 30, 0.88);
      border: 1px solid rgba(255, 255, 255, 0.14);
      box-shadow: 0 16px 40px rgba(0, 0, 0, 0.52), inset 0 1px 0 rgba(255, 255, 255, 0.08);
      backdrop-filter: blur(20px);
      -webkit-backdrop-filter: blur(20px);
      font-size: 13px;
      font-weight: 500;
      color: var(--text);
      max-width: calc(100vw - 32px);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .hud-toast.show {
      opacity: 1;
      transform: translate(-50%, 0);
    }
    .hud-dot {
      width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; background: var(--mint);
    }
    .hud-dot.ok { background: var(--mint); box-shadow: 0 0 8px var(--mint); }
    .hud-dot.err { background: var(--rose); box-shadow: 0 0 8px var(--rose); }
    .hud-dot.busy {
      background: var(--accent);
      box-shadow: 0 0 8px var(--accent);
      animation: pulseRing 1.4s infinite;
    }

    /* Subtle Page Footer */
    .page-footer {
      display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;
      margin-top: 22px; padding-top: 14px;
      border-top: 1px solid rgba(255, 255, 255, 0.06);
      font-size: 11.5px; color: var(--text-3);
      font-variant-numeric: tabular-nums;
    }
"""

HUD_HTML = """
  <div class="hud-toast" id="hudToast" role="status" aria-live="polite">
    <span class="hud-dot ok" id="hudDot"></span>
    <span id="hudMsg"></span>
  </div>
"""


def render_nav_tabs(active: str) -> str:
    tabs = [
        ("dashboard", "/dashboard", "Overview"),
        ("energy", "/energy", "Energy"),
        ("siri", "/", "Siri &amp; Setup"),
    ]
    links = "\n          ".join(
        f'<a class="nav-tab{" active" if key == active else ""}" href="{href}">{label}</a>'
        for key, href, label in tabs
    )
    return f"""<nav class="nav-tabs">
          {links}
        </nav>"""


def render_footer(left_label: str = "StackChan Hub · Auto-Sync 5s") -> str:
    return f"""<footer class="page-footer">
      <span>{left_label}</span>
      <span id="syncLabel">Last sync <span id="syncTime">--:--:--</span></span>
    </footer>"""


COMMON_JS = """
    let _hudTimer = null;
    function showToast(msg, type = 'ok') {
      const el = document.getElementById('hudToast');
      const dot = document.getElementById('hudDot');
      const txt = document.getElementById('hudMsg');
      if (!el || !dot || !txt) return;
      txt.textContent = msg;
      dot.className = 'hud-dot ' + (type === 'err' ? 'err' : (type === 'busy' ? 'busy' : 'ok'));
      el.classList.add('show');
      if (_hudTimer) clearTimeout(_hudTimer);
      if (type !== 'busy') {
        _hudTimer = setTimeout(() => el.classList.remove('show'), 3200);
      }
    }

    function buildSmoothPath(coords, minY, maxY) {
      if (!coords || coords.length === 0) return '';
      if (coords.length === 1) return `M${coords[0][0].toFixed(1)},${coords[0][1].toFixed(1)}`;
      if (coords.length === 2) {
        return `M${coords[0][0].toFixed(1)},${coords[0][1].toFixed(1)} L${coords[1][0].toFixed(1)},${coords[1][1].toFixed(1)}`;
      }
      const lo = (typeof minY === 'number') ? minY : -1e9;
      const hi = (typeof maxY === 'number') ? maxY : 1e9;
      const clampY = y => Math.max(lo, Math.min(hi, y));
      const t = 0.22;
      let d = `M${coords[0][0].toFixed(1)},${coords[0][1].toFixed(1)}`;
      for (let i = 0; i < coords.length - 1; i++) {
        const p0 = coords[i === 0 ? 0 : i - 1];
        const p1 = coords[i];
        const p2 = coords[i + 1];
        const p3 = coords[i + 2 < coords.length ? i + 2 : coords.length - 1];
        const c1x = p1[0] + (p2[0] - p0[0]) * t;
        const c1y = clampY(p1[1] + (p2[1] - p0[1]) * t);
        const c2x = p2[0] - (p3[0] - p1[0]) * t;
        const c2y = clampY(p2[1] - (p3[1] - p1[1]) * t);
        d += ` C${c1x.toFixed(1)},${c1y.toFixed(1)} ${c2x.toFixed(1)},${c2y.toFixed(1)} ${p2[0].toFixed(1)},${p2[1].toFixed(1)}`;
      }
      return d;
    }

    function setActiveInGroup(selector, activeVal) {
      const target = (activeVal === undefined || activeVal === null) ? '' : String(activeVal);
      document.querySelectorAll(selector).forEach(btn => {
        btn.classList.toggle('is-active', target !== '' && btn.dataset.val === target);
      });
    }

    function updateFooterSync(timeStr) {
      const el = document.getElementById('syncTime');
      if (!el) return;
      if (timeStr) {
        el.textContent = timeStr;
      } else {
        const d = new Date();
        const pad = n => String(n).padStart(2, '0');
        el.textContent = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
      }
    }
"""
