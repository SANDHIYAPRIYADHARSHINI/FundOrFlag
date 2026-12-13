"""Shared, offline styling for the evaluation dashboard and evidence pages."""

from html import escape
from pathlib import Path

from .output import atomic_text

BASE_STYLES = """
:root{color-scheme:dark;--ink:#f3f0ff;--muted:#beb7d5;--paper:#151226d6;--raised:#1b1632ed;--canvas:#0e0b1a;--line:#c3a8ff30;--accent:#c2aeff;--soft:#2d2252;--good:#8ee1ba;--warn:#ffca82;--bad:#ff9aaf;--input:#100d20;font:16px/1.55 "Segoe UI",system-ui,sans-serif}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;isolation:isolate;background:radial-gradient(ellipse at 5% 10%,#302659,transparent 66%),radial-gradient(ellipse at 95% 18%,#35204f,transparent 64%),radial-gradient(ellipse at 85% 85%,#292047,transparent 65%),var(--canvas);color:var(--ink)}
[hidden]{display:none!important}
a{color:var(--accent);text-underline-offset:.2em}
:focus-visible{outline:3px solid #c2aeff;outline-offset:3px}
h1,h2,h3,p,dl{margin:0}
h1,h2,h3{line-height:1.12;letter-spacing:-.035em}
h1{font-size:clamp(2.2rem,5vw,3.65rem);font-weight:750}
h2{font-size:1.38rem}
button,input,select{font:inherit;color:inherit}
button,select,summary{cursor:pointer}
button:disabled{cursor:default;opacity:.45}
ul{padding-left:1.2rem}
.shell{width:min(74rem,calc(100% - 3rem));margin-inline:auto}
.top{background:#110e20e8;border-bottom:1px solid var(--line)}
.topbar{min-height:4.6rem;display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:.75rem;padding-block:.65rem}
.brand{display:inline-flex;align-items:center;gap:.7rem;text-decoration:none;color:var(--ink);font-size:1.12rem;font-weight:750;letter-spacing:-.035em}
.brand-mark{display:grid;place-items:center;width:2.2rem;aspect-ratio:1;background:#7355dc;color:#fff;border-radius:.65rem;font-weight:800}
.topnav,.actions{display:flex;align-items:center;gap:.55rem;flex-wrap:wrap}
.topnav a,.button{border:1px solid var(--line);background:var(--paper);padding:.48rem .83rem;border-radius:.55rem;color:var(--ink);text-decoration:none;font-size:.88rem;font-weight:650;white-space:nowrap}
.topnav a:hover,.button:not(:disabled):hover{border-color:#9b7df0;background:var(--soft)}
main.shell{padding-block:1.8rem 3.75rem}
.hero{position:relative;isolation:isolate;overflow:hidden;background:#171126a8;color:var(--ink);border:1px solid var(--line);border-radius:1.25rem;padding:clamp(1.35rem,4vw,2.65rem);box-shadow:0 18px 42px #08061566}
.hero::before{content:"";position:absolute;inset:0;z-index:-1;background:radial-gradient(ellipse at 92% 0%,#6b49b344,transparent 65%),linear-gradient(120deg,#1c15353b,#33245044)}
.hero p{color:#ded9f7;margin-top:.65rem}
.eyebrow{display:block;font-size:.72rem;font-weight:750;letter-spacing:.13em;text-transform:uppercase;color:#ac9dff;margin-bottom:.65rem}
.panel{background:var(--paper);border:1px solid var(--line);border-radius:1rem;box-shadow:0 12px 38px #09071555}
.panel-head{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:.75rem;padding:1.15rem 1.35rem}
.metric{border:1px solid var(--line);background:var(--paper);border-radius:.9rem;padding:1.1rem 1.25rem;min-width:0}
.metric dt{color:var(--muted);font-size:.82rem;font-weight:650}
.metric dd{margin:.3rem 0 0;font-size:clamp(1.2rem,2.4vw,1.85rem);font-weight:740;line-height:1.18;letter-spacing:-.04em;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.muted{color:var(--muted)}
.pill{display:inline-flex;align-items:center;gap:.4rem;border-radius:99px;padding:.22rem .63rem;background:var(--soft);color:#ded0ff;font-size:.76rem;font-weight:750;white-space:nowrap}
.pill::before{content:"";width:.44rem;height:.44rem;border-radius:50%;background:currentColor}
.pill.pass,.pill.funded{color:var(--good);background:#204035}
.pill.review{color:var(--warn);background:#45311e}
.pill.fail{color:var(--bad);background:#492436}
.skip{position:absolute;left:1rem;top:-4rem;background:var(--raised);z-index:2;padding:.55rem .8rem}
.skip:focus{top:.5rem}
@media(max-width:42rem){.shell{width:calc(100% - 1.25rem)}main.shell{padding-top:1.1rem}.topbar{min-height:4rem}.panel-head{padding:1rem}}
"""


def brand_bar(home: str, links: tuple[tuple[str, str], ...], *, backdrop: bool = False) -> str:
    menu = "".join(f'<a href="{escape(href)}">{escape(label)}</a>' for label, href in links)
    if backdrop:
        menu += '<span id="motion-control"></span>'
    return (
        '<a class="skip" href="#main">Skip to content</a><header class="top"><div class="shell topbar">'
        f'<a class="brand" href="{escape(home)}"><span class="brand-mark" aria-hidden="true">F</span>FundOrFlag</a>'
        f'<nav class="topnav" aria-label="Reports">{menu}</nav></div></header>'
    )


def stage_backdrop(directory: Path) -> bool:
    """Copy the optional local animation bundle once for the whole report."""
    dist = Path(__file__).resolve().parents[3] / "app" / "dist"
    assets = ("velaris.js", "velaris.css")
    if not all((dist / name).is_file() for name in assets):
        return False
    for name in assets:
        with atomic_text(directory / "_assets" / name) as stream:
            stream.write((dist / name).read_text(encoding="utf-8"))
    return True


def backdrop_markup(enabled: bool, prefix: str = "") -> tuple[str, str, str]:
    if not enabled:
        return "", "", ""
    return (
        f'<link rel="stylesheet" href="{prefix}_assets/velaris.css">',
        '<div id="velaris-background"></div>',
        f'<script defer src="{prefix}_assets/velaris.js"></script>',
    )
