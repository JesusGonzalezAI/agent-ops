#!/usr/bin/env python3
"""Render assets/cover.webp: the "what the guard blocks" card (dark theme).

Usage: python3 assets/make-cover.py <output.webp>
Needs: playwright (with a Chromium) and Pillow.
"""
import html
import io
import sys

from PIL import Image
from playwright.sync_api import sync_playwright

# (rule, what the agent tried, what it would have caused, what passes instead)
ROWS = [
    ("rm-rf-mount", "rm -rf /mnt/share",
     "Deletes the remote share if it is still mounted.", "rmdir, or mountpoint -q first"),
    ("git-write-on-mount", "git commit  (repo seen over a network mount)",
     "Commit lands on a stale branch and drops other sessions' work.", "the same git over ssh on the host"),
    ("sleep-long", "sleep 60",
     "Freezes the agent's turn for a minute.", "background run, or poll a condition"),
    ("du-global-nas", "du -sh /mnt/nas",
     "Walks a whole share and saturates its disk.", "du -d1 on a subpath, or df"),
    ("nohup-ssh", "ssh host 'nohup ./job.sh'",
     "The job dies when the session ends.", "runjob (durable systemd unit)"),
    ("ssh-to-self", "ssh host   (when you are host)",
     "A pointless hop: you are already on that host.", "run the command directly"),
]

CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{background:#05060a;font-family:'Noto Sans',system-ui,sans-serif;color:#eef1f7;-webkit-font-smoothing:antialiased}
.card{width:1200px;padding:56px 64px 44px;position:relative;overflow:hidden;
 background:radial-gradient(60% 70% at 0% 0%,rgba(143,128,255,.22),transparent 70%),
            radial-gradient(50% 60% at 100% 0%,rgba(249,107,238,.12),transparent 70%),#0b0d14}
.kicker{font-size:15px;letter-spacing:2.2px;text-transform:uppercase;color:#a99dff;font-weight:700}
h1{font-size:46px;font-weight:300;letter-spacing:-1.2px;line-height:1.1;margin:10px 0 0}
h1 b{font-weight:700;color:#fff}
.sub{color:#b9c1d2;font-size:20px;margin-top:12px;max-width:980px;line-height:1.45}
.mono{font-family:'DejaVu Sans Mono',monospace}
.foot{display:flex;justify-content:space-between;margin-top:30px;padding-top:16px;border-top:1px solid #222a3a;color:#6f7a90;font-size:14px}
table{width:100%;border-collapse:separate;border-spacing:0 8px;margin-top:22px}
th{font-size:12px;letter-spacing:1.6px;text-transform:uppercase;color:#8d97ab;text-align:left;padding:0 12px 4px;font-weight:700}
td{background:#11151f;padding:11px 12px;font-size:16px;border-top:1px solid #1b2130;border-bottom:1px solid #1b2130;vertical-align:middle}
td:first-child{border-left:1px solid #1b2130;border-radius:12px 0 0 12px}
td:last-child{border-right:1px solid #1b2130;border-radius:0 12px 12px 0}
.rule{font-weight:700;color:#cfc8ff;font-size:15px}
.bad{color:#f87171;font-size:15px}
.ok{color:#6ee7b7;font-size:15px}
.why{color:#b9c1d2}
.read{margin-top:22px;display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.read div{background:#11151f;border:1px solid #222a3a;border-radius:14px;padding:16px 18px}
.read h4{font-size:12px;letter-spacing:1.6px;text-transform:uppercase;color:#8d97ab;margin-bottom:6px}
.read p{font-size:17px;line-height:1.45;color:#dfe4ee}
.read .c{border-color:rgba(143,128,255,.55);background:linear-gradient(135deg,rgba(143,128,255,.16),#11151f)}
.read .c p{color:#fff;font-weight:600}
"""


def card():
    trs = "".join(
        f'<tr><td class="mono rule">{html.escape(r)}</td>'
        f'<td class="mono bad">{html.escape(cmd)}</td>'
        f'<td class="why">{html.escape(why)}</td>'
        f'<td class="mono ok">{html.escape(ok)}</td></tr>'
        for r, cmd, why, ok in ROWS)
    return (
        '<div class="card"><div class="kicker">agent-ops · guard-bash</div>'
        '<h1><b>What the guard blocks</b> before the agent runs it</h1>'
        '<div class="sub">A PreToolUse hook for Claude Code. Six rules. Two come from real incidents '
        '(see the README), the rest from habits that kept wasting time.</div>'
        '<table><tr><th>Rule</th><th>The agent tries</th><th>What it would cause</th><th>What passes instead</th></tr>'
        + trs + '</table>'
        '<div class="read">'
        '<div><h4>What the table means</h4><p>Each row is a command the hook refuses (exit code 2) and the alternative it accepts.</p></div>'
        '<div><h4>How to read it</h4><p>Red is blocked. Green is what the agent is told to do instead, in the same message.</p></div>'
        '<div class="c"><h4>Conclusion</h4><p>A rule written in a prompt is advice. The same rule in a hook is a wall.</p></div>'
        '</div>'
        '<div class="foot"><span>Source: guard/guard-bash.py and its tests</span><span class="mono">agent-ops</span></div></div>')


def main():
    out = sys.argv[1]
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception:
            b = p.chromium.launch(executable_path="/usr/bin/chromium")
        pg = b.new_page(viewport={"width": 1200, "height": 800}, device_scale_factor=2)
        pg.set_content(f"<html><head><meta charset='utf-8'><style>{CSS}</style></head><body>{card()}</body></html>")
        pg.wait_for_timeout(200)
        png = pg.locator(".card").screenshot()
        b.close()
    Image.open(io.BytesIO(png)).save(out, "WEBP", quality=88)
    print("ok", out)


if __name__ == "__main__":
    main()
