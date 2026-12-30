#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Build the offline Falkon pages from this installation and Settings help."""

from html import escape
from pathlib import Path
import re


STYLE = """
:root { color-scheme: dark light; font: 100%/1.55 system-ui,sans-serif; --ink:#f4f6fb; --sub:#bbc5d2;
  --card:#171d25ee; --edge:#ffffff26; --accent:#ffa874; --wash:#080c13b8; }
* { box-sizing:border-box }
body { margin:0; padding:2rem 1.25rem 4rem; color:var(--ink); background:linear-gradient(var(--wash),var(--wash)),
  url("../wallpapers/AdamantiumVeil/contents/images/1920x1080.jpg") center/cover fixed #0b1018 }
main { max-width:58rem; margin:auto }
header, nav, .button, .tile, form { display:flex; align-items:center; gap:.8rem }
header { justify-content:space-between; flex-wrap:wrap }
header a { font-weight:600; text-decoration:none; display:flex; align-items:center; gap:.55rem }
nav { flex-wrap:wrap; gap:.55rem }
h1 { font-size:clamp(1.9rem,5vw,3rem); line-height:1.1; letter-spacing:-.04em; margin:2.2rem 0 .7rem }
h2 { font-size:1.2rem; margin:0 0 .7rem }
p { margin:.3rem 0 1rem; color:var(--sub) }
b,strong { color:var(--ink) }
p:last-child { margin-bottom:0 }
a,code { color:var(--accent); text-underline-offset:.18em }
a:hover { text-decoration:underline }
a:focus-visible,button:focus-visible,input:focus-visible { outline:3px solid var(--accent); outline-offset:4px }
section,.tile,.button,nav a { background:var(--card); border:1px solid var(--edge); border-radius:1rem }
section { padding:1.55rem; margin:1rem auto; scroll-margin:1rem }
section:target { border-color:var(--accent) }
nav a,.button { display:inline-flex; padding:.55rem .95rem; text-decoration:none; color:var(--ink); font-weight:550 }
nav a:hover,.button:hover { color:var(--accent); border-color:var(--accent); text-decoration:none }
.grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,17rem),1fr)); gap:.75rem; margin:1.25rem 0 }
.tile { padding:1.1rem; text-decoration:none }
.tile:hover { border-color:var(--accent); text-decoration:none }
.tile:hover b { color:var(--accent) }
.tile span { color:var(--sub); font-size:.94rem }
.tile b { display:block; font-size:1rem }
.tile img { width:2.65rem; height:2.65rem }
footer { font-size:.9rem; color:var(--sub); margin-top:1.5rem }
.tor { --accent:#d7b2ff; --card:#221932eb; --wash:#140c23ce; display:grid; min-height:100vh; place-items:center }
.tor main { max-width:38rem }
.tor h1 { margin:.6rem 0 }
.tor header { color:var(--accent); font-weight:650; letter-spacing:.12em; text-transform:uppercase; font-size:.8rem }
form { margin:1.2rem 0; padding:.5rem; background:var(--card); border-radius:2rem; border:1px solid var(--edge) }
input { flex:1; min-width:0; background:transparent; color:var(--ink); border:none; font:inherit; padding:.4rem .75rem; border-radius:1.5rem }
button { border:0; background:var(--accent); color:var(--card); font:inherit; font-weight:650; padding:.6rem 1rem; border-radius:1.6rem; cursor:pointer }
@media(prefers-color-scheme:light) {
  :root { --ink:#172434; --sub:#415163; --card:#ffffffef; --edge:#243e6033; --accent:#a33d0a; --wash:#eff5fbe0 }
  .tor { --accent:#704391; --card:#fffcff; --wash:#f0e6fafa }
}
"""


def page(title, content, *, tor=False):
    header = "" if tor else """
<header><a href="start.html"><img alt="" width="36" height="36"
 src="../icons/hicolor/scalable/apps/adamantium.svg">Adamantium Start</a>
<nav><a href="apps.html">Apps</a><a href="handbook.html">Handbook</a></nav></header>"""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src 'self' file:; form-action https://duckduckgo.com; base-uri 'none'">
<title>{escape(title)}</title>
<link rel="icon" href="../icons/hicolor/scalable/apps/adamantium.svg"><style>{STYLE}</style></head>
<body class="{'tor' if tor else 'guide'}"><main>{header}{content}
<footer>Adamantium Workstation &nbsp;·&nbsp; Akita Labs Inc.</footer></main></body></html>
"""


def handbook(text):
    # HELP.md is also the source for the Settings topic list. Interpret only
    # its headings, paragraphs, bold and inline code. Never embed raw HTML.
    _, *topics = text.split("\n## ")
    sections = []
    links = []
    for topic in topics:
        title, body = topic.split("\n", 1)
        key = re.sub("[^a-z0-9]+", "-", title.lower()).strip("-")
        links.append(f'<a href="#{key}">{escape(title)}</a>')
        paragraphs = []
        for para in body.strip().split("\n\n"):
            item = escape(" ".join(para.splitlines()))
            item = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", item)
            item = re.sub(r"\x60([^\x60]+)\x60", r"<code>\1</code>", item)
            paragraphs.append(f"<p>{item}</p>")
        sections.append(f'<section id="{key}"><h2>{escape(title)}</h2>{"".join(paragraphs)}'
                        '<a href="#topics">All topics ↑</a></section>')
    return page("Adamantium Handbook", """
<h1>Adamantium Handbook</h1>
<p>Choose a topic or press <strong>Ctrl+F</strong> to find a word on this page.
Open Workstation Settings and press <strong>F1</strong> for help with the current screen.</p>
<nav id="topics">""" + "".join(links) + '<a href="#tor">Falkon over Tor</a></nav>' +
        "".join(sections) + """
<section id="tor"><h2>Falkon over Tor</h2>
<p>Click <strong>Tor</strong> on Adamantium Start. Falkon opens a separate private window
when Tor connects. Standard accounts need administrator authorization for the network jail.</p>
<p>If you see an external protocol prompt, cancel it and open <strong>Falkon over Tor</strong>
from the desktop menu. To enable the shortcut, select <strong>Adamantium Start</strong>
under <strong>Preferences → Extensions</strong> in Falkon.</p>
<p>Look for <strong>Tor</strong> and <strong>Private Browsing</strong> in the new window title.
Only this session uses the proxy. Other windows keep their existing route. Close the window to
discard the temporary profile. Save any downloads you want to keep outside the temporary folder.</p>
<p>Tor runs a separate client with persistent relay selection. A loopback-only FreeBSD jail
isolates the browser’s network. If Tor stops, close this window and start a new one.
Leave system-wide Tor off when using this shortcut.</p>
<p>Signing in, opening files in other apps, browser fingerprints and external links can reveal your identity.
For anonymity use Tor Browser. Read the <a href="https://support.torproject.org/tor-browser/security/using-tor-with-other-browsers/">Tor Project guidance</a>.</p>
<a href="#topics">All topics ↑</a></section>""")


PROGRAMS = (
    ("falkon", "Falkon", "Browse the web", "falkon"),
    ("dolphin", "Dolphin", "Manage files and folders", "org.kde.dolphin"),
    ("krusader", "Krusader", "Manage files side by side", "krusader_user"),
    ("konsole", "Konsole", "Open a terminal", "utilities-terminal"),
    ("desktop-settings", "Workstation Settings", "Configure this computer", "preferences-system"),
    ("plasma-systemmonitor", "System Monitor", "View live resource usage", "utilities-system-monitor"),
    ("vmcenter", "Virtual Machines", "Manage guests, jails and profiles", "adamantium-vm"),
    ("desktop-disks", "Disk Manager", "Inspect drives and partitions", "drive-removable-media-usb"),
    ("kamoso", "Kamoso", "Take pictures with a webcam", "camera-web"),
    ("adamantium-discover", "Adamantium Discover", "Browse available software", "plasmadiscover"),
)


def apps(prefix):
    tiles = []
    for binary, title, detail, icon in PROGRAMS:
        if not (prefix / "bin" / binary).is_file():
            continue
        category = "devices" if icon in ("camera-web", "drive-removable-media-usb") else "apps"
        image = f"icons/Adamantium/scalable/{category}/{icon}.svg"
        tiles.append(f'<a class="tile" href="adamantium-browser://{binary}/">'
                     f'<img src="../{image}" alt=""><span><b>{title}</b>{detail}</span></a>')
    return page("Adamantium Apps", """
<h1>Workstation apps</h1>
<p>Select a tool or press <strong>Meta + Space</strong> and type its name.
These tools were found when Workstation was set up.</p>
<div class="grid">""" + "".join(tiles) + """</div>
<section><h2>Find more software</h2>
<p>Open <strong>Adamantium Discover</strong> and select <strong>Refresh catalog</strong>.
Search for a name or a Ports origin such as <code>www/firefox</code>.
The catalog shows packages for this system. Check the installation plan before continuing.</p>
<a class="button" href="adamantium-browser://discover/">Open Discover ↗</a></section>
<section><h2>Optional from Akita Labs</h2>
<p>Workstation includes offline installers for WAIS, OspreyVR, SuperModem, Akita Decepticon and T150.
Open <strong>Workstation Settings → Akita Labs</strong> to check status, read the manuals or install an app.</p>
<a class="button" href="adamantium-browser://akita/">Open Akita Labs ↗</a></section>""")


def tor_page():
    return page("Falkon over Tor", """
<header>Adamantium &nbsp; / &nbsp; Private session</header>
<h1>Falkon over Tor</h1>
<p>Search here or enter an address above. Your other windows keep their usual connection.</p>
<form role="search" method="get" action="https://duckduckgo.com/">
<input type="search" name="q" aria-label="Search DuckDuckGo" placeholder="Search DuckDuckGo"
 required autofocus autocomplete="off" spellcheck="false"><button type="submit">Search</button></form>
<p><a href="https://check.torproject.org/">Check your connection with the Tor Project ↗</a></p>
<p>Closing this window clears its temporary profile. If Tor disconnects, close the window
and open a new session.</p>
<p>Falkon can reveal your fingerprint. Signing in or opening downloads elsewhere can identify you.
For anonymity, use Tor Browser.</p>""", tor=True)


def build(prefix, help_file):
    folder = prefix / "share/adamantium"
    pages = {"handbook": handbook(help_file.read_text(encoding="utf-8")),
             "apps": apps(prefix), "tor-session": tor_page()}
    for name, content in pages.items():
        path = folder / (name + ".html")
        path.write_text(content, encoding="utf-8")
        path.chmod(0o644)


if __name__ == "__main__":
    build(Path("/usr/local"), Path(__file__).with_name("HELP.md"))
