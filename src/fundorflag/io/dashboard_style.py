"""Shared, offline styling for the evaluation dashboard and evidence pages."""

from html import escape

BASE_STYLES = """
:root{color-scheme:light;--ink:#1b1b2f;--muted:#64677c;--paper:#fff;--canvas:#f6f6fb;--line:#e6e6f0;--accent:#5142d8;--soft:#efedff;--good:#116b52;--warn:#88530c;--bad:#a33245;font:16px/1.55 "Segoe UI",system-ui,sans-serif}
*{box-sizing:border-box}
body{margin:0;background:var(--canvas);color:var(--ink)}
[hidden]{display:none!important}
a{color:var(--accent);text-underline-offset:.2em}
:focus-visible{outline:3px solid #7666f0;outline-offset:3px}
h1,h2,h3,p,dl{margin:0}
h1,h2,h3{line-height:1.12;letter-spacing:-.035em}
h1{font-size:clamp(2.2rem,5vw,3.65rem);font-weight:750}
h2{font-size:1.38rem}
button,input,select{font:inherit;color:inherit}
button,select,summary{cursor:pointer}
button:disabled{cursor:default;opacity:.45}
ul{padding-left:1.2rem}
.shell{width:min(74rem,calc(100% - 3rem));margin-inline:auto}
.top{background:var(--paper);border-bottom:1px solid var(--line)}
.topbar{min-height:4.6rem;display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:.75rem;padding-block:.65rem}
.brand{display:inline-flex;align-items:center;gap:.7rem;text-decoration:none;color:var(--ink);font-size:1.12rem;font-weight:750;letter-spacing:-.035em}
.brand-mark{display:grid;place-items:center;width:2.2rem;aspect-ratio:1;background:var(--accent);color:white;border-radius:.65rem;font-weight:800}
.topnav,.actions{display:flex;align-items:center;gap:.55rem;flex-wrap:wrap}
.topnav a,.button{border:1px solid var(--line);background:var(--paper);padding:.48rem .83rem;border-radius:.55rem;color:var(--ink);text-decoration:none;font-size:.88rem;font-weight:650;white-space:nowrap}
.topnav a:hover,.button:not(:disabled):hover{border-color:#b9b2f0;background:var(--soft)}
main.shell{padding-block:1.8rem 3.75rem}
.hero{position:relative;isolation:isolate;overflow:hidden;background:#24204f;color:white;border-radius:1.25rem;padding:clamp(1.35rem,4vw,2.65rem);box-shadow:0 14px 32px #25204f18}
.hero::before{content:"";position:absolute;inset:0;z-index:-1;background:radial-gradient(ellipse at 95% 0%,#6052bd90,transparent 58%),linear-gradient(120deg,#171633,#32275f)}
.hero p{color:#ded9f7;margin-top:.65rem}
.eyebrow{display:block;font-size:.72rem;font-weight:750;letter-spacing:.13em;text-transform:uppercase;color:#ac9dff;margin-bottom:.65rem}
.panel{background:var(--paper);border:1px solid var(--line);border-radius:1rem;box-shadow:0 5px 20px #211a4810}
.panel-head{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:.75rem;padding:1.15rem 1.35rem}
.metric{border:1px solid var(--line);background:var(--paper);border-radius:.9rem;padding:1.1rem 1.25rem;min-width:0}
.metric dt{color:var(--muted);font-size:.82rem;font-weight:650}
.metric dd{margin:.3rem 0 0;font-size:clamp(1.2rem,2.4vw,1.85rem);font-weight:740;line-height:1.18;letter-spacing:-.04em;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.muted{color:var(--muted)}
.pill{display:inline-flex;align-items:center;gap:.4rem;border-radius:99px;padding:.22rem .63rem;background:var(--soft);color:#44369a;font-size:.76rem;font-weight:750;white-space:nowrap}
.pill::before{content:"";width:.44rem;height:.44rem;border-radius:50%;background:currentColor}
.pill.pass,.pill.funded{color:var(--good);background:#e3f7ef}
.pill.review{color:var(--warn);background:#fff1d8}
.pill.fail{color:var(--bad);background:#ffedf0}
.skip{position:absolute;left:1rem;top:-4rem;background:white;z-index:2;padding:.55rem .8rem}
.skip:focus{top:.5rem}
@media(max-width:42rem){.shell{width:calc(100% - 1.25rem)}main.shell{padding-top:1.1rem}.topbar{min-height:4rem}.panel-head{padding:1rem}}
"""


def brand_bar(home: str, links: tuple[tuple[str, str], ...]) -> str:
    menu = "".join(f'<a href="{escape(href)}">{escape(label)}</a>' for label, href in links)
    return (
        '<a class="skip" href="#main">Skip to content</a><header class="top"><div class="shell topbar">'
        f'<a class="brand" href="{escape(home)}"><span class="brand-mark" aria-hidden="true">F</span>FundOrFlag</a>'
        f'<nav class="topnav" aria-label="Reports">{menu}</nav></div></header>'
    )
