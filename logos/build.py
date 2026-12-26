#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Build the Adamantium artwork and loader package from reviewable sources."""

import argparse
import hashlib
from html import escape
import io
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent
NAME = "Adamantium"
WORD = NAME.upper()
PALETTES = {
    "OnLight": ("#0D1219", "#FF4800"),
    "OnDark": ("#FFFFFF", "#FF4800"),
    "Black": ("#000000", "#000000"),
    "White": ("#FFFFFF", "#FFFFFF"),
}
# Original outlined letters, with a matching geometrical T.
GLYPHS = {
    "A": (136, "M0 100 55 0H81L136 100H106L96 82H40L30 100Z M51 61H85L68 30Z"),
    "D": (109, "M0 0H89L109 20V80L89 100H0Z M26 23V77H76L83 70V30L76 23Z"),
    "M": (128, "M0 100V0H25L64 49 103 0H128V100H102V43L64 90 26 43V100Z"),
    "N": (111, "M0 100V0H26L85 62V0H111V100H85L26 38V100Z"),
    "T": (112, "M0 0H112V23H69V100H43V23H0Z"),
    "I": (26, "M0 0H26V100H0Z"),
    "U": (107, "M0 0H26V72L31 77H76L81 72V0H107V84L93 100H14L0 84Z"),
}
# Retain the original letter spacing, with room for the inserted T.
POSITIONS = (0, 173, 312, 483, 646, 817, 965, 1124, 1200, 1354)
WORD_WIDTH = POSITIONS[-1] + GLYPHS[WORD[-1]][0]
CELLS = {
    "A": ("  ###  ", " ## ## ", "##   ##", "#######", "##   ##", "##   ##"),
    "D": ("###### ", "##   ##", "##   ##", "##   ##", "##   ##", "###### "),
    "M": ("##   ##", "### ###", "#######", "## # ##", "##   ##", "##   ##"),
    "N": ("##   ##", "###  ##", "#### ##", "## ####", "##  ###", "##   ##"),
    "T": ("#######", "  ###  ", "  ###  ", "  ###  ", "  ###  ", "  ###  "),
    "I": ("##",) * 6,
    "U": ("##   ##", "##   ##", "##   ##", "##   ##", "##   ##", " ##### "),
}
BANNER = [" ".join(CELLS[letter][row] for letter in WORD) for row in range(6)]


def svg(width, height, title, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="{width}" height="{height}" role="img" aria-label="{escape(title)}">\n'
            f'<title>{escape(title)}</title>\n{body}\n</svg>\n')


def symbol(ink, accent, x, y, scale=1):
    return (
        f'<g transform="translate({x} {y}) scale({scale})">\n'
        f'<path fill="{ink}" d="M0 432 229.5 0H338.5L568 432H476L284 70 92 432Z"/>\n'
        f'<path fill="{accent}" d="M238.34 196H329.66L376.07 283H191.93Z '
        'M169.66 325H398.34L455 432H113Z"/>\n</g>'
    )


def wordmark(ink, x, y, scale=1):
    paths = [
        f'<path transform="translate({position} 0)" d="{GLYPHS[letter][1]}"/>'
        for position, letter in zip(POSITIONS, WORD)
    ]
    return (f'<g transform="translate({x} {y}) scale({scale})" fill="{ink}" fill-rule="evenodd">\n'
            + "\n".join(paths) + "\n</g>")


def logo(kind, palette):
    ink, accent = PALETTES[palette]
    if kind == "Symbol":
        return svg(608, 608, f"{NAME} symbol", symbol(ink, accent, 20, 88))
    if kind == "Stacked":
        width = WORD_WIDTH + 120
        body = symbol(ink, accent, (width - 568) / 2, 60) + wordmark(ink, 60, 558)
        return svg(width, 718, NAME, body)
    body = symbol(ink, accent, 48, 42, 0.5) + wordmark(ink, 372, 100)
    return svg(WORD_WIDTH + 420, 300, NAME, body)


def png(vector, width=None):
    args = ["rsvg-convert", "--format=png"]
    if width:
        args += ["--width", str(width), "--keep-aspect-ratio"]
    return subprocess.run(args, input=vector.encode(), stdout=subprocess.PIPE, check=True).stdout


def boot_graphic(width=384):
    """Small RGBA lockup for the framebuffer loader and vt(4)."""
    metal = ('<defs><linearGradient id="titanium" x2="0.26" y2="1">'
             '<stop stop-color="#fafbfd"/><stop offset="1" stop-color="#92a5be"/>'
             '</linearGradient><linearGradient id="copper" x2="0.2" y2="1">'
             '<stop stop-color="#ffbb85"/><stop offset="1" stop-color="#ff551d"/>'
             '</linearGradient></defs>')
    body = metal + symbol("url(#titanium)", "url(#copper)", 106.8, 30, 0.3)
    body += wordmark("#e6edf6", (384 - WORD_WIDTH * 0.16) / 2, 193, 0.16)
    return png(svg(384, 240, NAME, body), width)


def text_file(lines):
    return ("\n".join(line.rstrip() for line in lines) + "\n").encode()


def colored_console(data):
    return (re.sub(r"=+", lambda m: "\x1b[38;2;255;72;0m" + m[0] + "\x1b[0m",
                   data.decode())).encode()


def console_art():
    # Use the same emblem as the loader. The text formats retain printable
    # ASCII and a six-row banner that fits columns 4 through 77.
    emblem = [" " * 14 + "______", " " * 13 + "/######\\", " " * 12 + "/########\\"]
    for row in range(12):
        space = " " * (11 - row)
        middle = " " * (row * 2)
        if row in (4, 5, 6, 8, 9, 10, 11):
            middle = " " + "=" * (row * 2 - 2) + " "
        emblem.append(space + "/####/" + middle + "\\####\\")
    compact = ["         ____", "        /####\\", "       /##/\\##\\", "      /##/  \\##\\",
               "     /##/    \\##\\", "    /##/ ==== \\##\\", "   /##/ ====== \\##\\",
               "  /##/          \\##\\", " /##/ ========== \\##\\", "/##/ ============ \\##\\"]
    spaced = " ".join(WORD)
    login = compact.copy()
    login[4] += "          " + spaced
    login[6] += "        Bare-metal hypervisor"
    return {
        "Boot": text_file([" " * 20 + row for row in emblem] + [""] + BANNER),
        "Symbol": text_file(emblem),
        "Compact": text_file(compact + ["", spaced.center(22)]),
        "Login": text_file(login),
    }


def zip_bytes(top, files):
    data = io.BytesIO()
    with ZipFile(data, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for name, content in sorted(files.items()):
            info = ZipInfo(f"{top}/{name}", (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            mode = 0o755 if name == "manage.sh" else 0o644
            info.external_attr = (stat.S_IFREG | mode) << 16
            archive.writestr(info, content, compress_type=ZIP_DEFLATED, compresslevel=9)
    return data.getvalue()


def checksums(files):
    return "".join(f"{hashlib.sha256(value).hexdigest()}  {name}\n"
                   for name, value in sorted(files.items())).encode()


KIT_README = """ADAMANTIUM
Logo and console artwork

Choose Stacked for splash screens and covers, Horizontal for headers,
and Symbol for application icons. OnDark and OnLight suit the matching
backgrounds. Black and White are single-ink versions. SVG wordmarks use
outlined letters, so no font is needed. All logo exports are transparent.

Palette
  Charcoal   #0D1219
  White      #FFFFFF
  Orange     #FF4800

Keep the two orange bars distinct, with at least one leg width of clear
space around the mark. Icons range from 16 to 512 pixels.

Console artwork uses a monospaced font. The ten-letter banner fits
74 columns and six rows. The .txt files use ASCII and LF line endings.
The .ans variants add 24-bit colour to the bars. Use plain text for
terminals without colour support. The boot loader is packaged separately.

The artwork is derived from the project's supplied logo. SHA256SUMS
covers the artwork files in this archive.
"""


def logo_kit():
    files = {}
    for kind in ("Stacked", "Horizontal", "Symbol"):
        for palette in PALETTES:
            vector = logo(kind, palette)
            base = f"{NAME}-{kind}-{palette}"
            files[f"SVG/{base}.svg"] = vector.encode()
            files[f"PNG/{base}.png"] = png(vector, 1024 if kind == "Symbol" else 2500)
            if kind == "Symbol" and palette in ("OnLight", "OnDark"):
                for size in (16, 32, 64, 128, 256, 512):
                    files[f"Icons/{base}-{size}.png"] = png(vector, size)
    for kind, data in console_art().items():
        files[f"Console/{NAME}-{kind}.txt"] = data
        files[f"Console/{NAME}-{kind}.ans"] = colored_console(data)
    files["README.txt"] = KIT_README.encode()
    files["SHA256SUMS"] = checksums(files)
    return zip_bytes(NAME, files)


def architectural_preview():
    ink, accent = PALETTES["OnDark"]
    scale = 1334 / WORD_WIDTH
    body = ('<rect width="1536" height="1024" fill="#070809"/>'
            + symbol(ink, accent, 484, 213)
            + wordmark(ink, 101, 760 - 50 * scale, scale))
    return png(svg(1536, 1024, NAME, body))


def terminal_cells(stream):
    """Decode the cursor, erase and colour commands emitted by the test harness."""
    width, height = 80, 25
    default_fg, default_bg = "#F7F9FC", "#090D12"
    fg, bg = default_fg, default_bg
    cells = [[(" ", fg, bg) for _ in range(width)] for _ in range(height)]
    x = y = 0
    ansi = re.compile(r"\x1b\[([0-9;]*)([HJm])")
    pos = 0
    while pos < len(stream):
        char = stream[pos]
        if char == "\x1b":
            match = ansi.match(stream, pos)
            if not match:
                raise ValueError("unsupported terminal escape in preview")
            values = [int(n) if n else 0 for n in match[1].split(";")]
            command = match[2]
            if command == "H":
                y = max(0, values[0] - 1)
                x = max(0, values[1] - 1) if len(values) > 1 else 0
            elif command == "J":
                if values not in ([0], [2]) or (values == [0] and (x, y) != (0, 0)):
                    raise ValueError("unsupported erase in preview")
                cells = [[(" ", fg, bg) for _ in range(width)] for _ in range(height)]
            elif values == [0]:
                fg, bg = default_fg, default_bg
            elif len(values) == 5 and values[:2] in ([38, 2], [48, 2]):
                color = "#" + "".join(f"{n:02x}" for n in values[2:])
                if values[0] == 38:
                    fg = color
                else:
                    bg = color
            elif values == [31]:
                fg = "#FF5F00"
            elif values == [32]:
                fg = "#5FD75F"
            elif values == [39]:
                fg = default_fg
            else:
                raise ValueError(f"unexpected preview colour {values}")
            pos = match.end()
            continue
        if not (0 <= x < width and 0 <= y < height and char.isprintable()):
            raise ValueError(f"preview exceeds 80x25 at {x+1},{y+1}")
        cells[y][x] = (char, fg, bg)
        x += 1
        pos += 1
    return cells


def terminal_preview(stream, title):
    cells = terminal_cells(stream)
    items = ['<rect width="1600" height="1000" fill="#090D12"/>']
    directions = {"─": "lr", "│": "ud", "┌": "rd", "┐": "ld", "└": "ru", "┘": "lu"}
    for y, row in enumerate(cells):
        for x, (char, ink, bg) in enumerate(row):
            if bg != "#090D12":
                items.append(f'<rect x="{x*20}" y="{y*40}" width="20" height="40" fill="{bg}"/>')
            if char in directions:
                cx, cy = x * 20 + 10, y * 40 + 20
                endpoints = {"l": (cx - 10, cy), "r": (cx + 10, cy),
                             "u": (cx, cy - 20), "d": (cx, cy + 20)}
                for side in directions[char]:
                    ex, ey = endpoints[side]
                    items.append(f'<path d="M{cx} {cy}L{ex} {ey}" stroke="{ink}" stroke-width="2.5"/>')
            elif char == "_":
                items.append(f'<path d="M{x*20} {y*40+36}h20" stroke="{ink}" stroke-width="2"/>')
            elif char != " ":
                items.append(f'<text x="{x*20+10}" y="{y*40+32}" text-anchor="middle" fill="{ink}">'
                             + escape(char) + "</text>")
    body = ('<g font-family="DejaVu Sans Mono, monospace" font-size="32" font-weight="bold">\n'
            + "\n".join(items) + "\n</g>")
    return png(svg(1600, 1000, title, body))


def loader_package(lua, lua_source, scratch):
    module = ROOT / "loader/boot/lua/adamantium.lua"
    banner = re.search(r"local banner = \{\n(.*?)\n\}", module.read_text(), re.S)
    if banner is None or re.findall(r'"([# ]+)"', banner[1]) != BANNER:
        raise ValueError("loader banner differs from the console wordmark")
    main = scratch / "welcome.ans"
    options = scratch / "options.ans"
    subprocess.run([lua, "tests/check.lua", str(lua_source), str(main), str(options)],
                   cwd=ROOT / "loader", check=True)
    stream = main.read_text()
    cells = terminal_cells(stream)
    if any("".join(c[0] for c in cells[i+1][3:77]) != row for i, row in enumerate(BANNER)):
        raise ValueError("loader wordmark does not fit the terminal")
    if "".join(c[0] for c in cells[8][3:40]) != "┌────── Welcome to Adamantium ──────┐":
        raise ValueError("loader title overflows its frame")
    preview = terminal_preview(stream, f"{NAME} welcome menu (simulation)")
    sources = ("README.md", "manage.sh", "boot/lua/adamantium.lua",
               "boot/lua/local.lua", "tests/check.lua")
    files = {name: (ROOT / "loader" / name).read_bytes() for name in sources}
    files["boot/images/adamantium.png"] = boot_graphic()
    files["boot/images/adamantium-hidpi.png"] = boot_graphic(768)
    files[f"{NAME}-UEFI.png"] = preview
    files["Boot-Options.png"] = terminal_preview(options.read_text(), f"{NAME} boot options (simulation)")
    files["SHA256SUMS"] = checksums(files)
    return zip_bytes(f"{NAME}-Loader", files), main.read_bytes(), preview


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lua-source", type=Path, default=ROOT.parent / "stand/lua")
    parser.add_argument("--lua", default="lua", help="host Lua interpreter")
    parser.add_argument("--output", type=Path, default=ROOT)
    args = parser.parse_args()
    lua_source = args.lua_source.resolve(strict=True)
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="adamantium-branding-") as directory:
        loader, ans, preview = loader_package(args.lua, lua_source, Path(directory))
        files = {
            f"{NAME}-Logo.svg": logo("Stacked", "OnLight").encode(),
            f"{NAME}-Architectural-A-Hypervisor-Logo.png": architectural_preview(),
            f"{NAME}-Logo-Kit.zip": logo_kit(),
            "adamantium.png": boot_graphic(),
            "adamantium-hidpi.png": boot_graphic(768),
            f"{NAME}-Boot.txt": console_art()["Boot"],
            f"{NAME}-Boot-Screen.ans": ans,
            f"{NAME}-Boot-Screen.png": preview,
            f"{NAME}-Loader.zip": loader,
        }
        files["SHA256SUMS"] = checksums(files)
        for name, content in files.items():
            (args.output / name).write_bytes(content)


if __name__ == "__main__":
    main()

