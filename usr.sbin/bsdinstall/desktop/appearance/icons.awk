# SPDX-License-Identifier: BSD-2-Clause
# Both catalogs use a 24-unit grid on a 64-unit tile.
# icon-library: context | names | highlight | shade | stroked path
# app-icons adds the display name and group and uses filled silhouettes.
# Optional final field: Studio tile;ink[@path];... (colors or gradient pairs).
BEGIN { FS = "|" }

function color(value) {
    return length(value) == 7 && value ~ /^#[a-fA-F0-9]+$/
}
function geometry(value) {
    return value ~ /^[Mm][MmLlHhVvQqTtCcSsAaZz0-9eE.,+ -]+$/
}
function gradient(id, a, b, x) {
    return "<linearGradient id=\"" id "\" x1=\"0\" y1=\"0\" x2=\"" x "\" y2=\"1\">" \
        "<stop stop-color=\"" a "\"/><stop offset=\"1\" stop-color=\"" b "\"/></linearGradient>"
}
function tile(r, fill, stroke, thick) {
    return "<rect x=\"3\" y=\"3\" width=\"58\" height=\"58\" rx=\"" r \
        "\" fill=\"" fill "\" stroke=\"" stroke "\" stroke-width=\"" thick "\"/>"
}
function mark(ink, weight, scale, shape,    path) {
    path = "<path transform=\"translate(32 32) scale(" scale ") translate(-12 -12)\" d=\"" \
        (shape ? shape : $5) "\""
    if (app) return path " fill=\"" ink "\"/>"
    return path " stroke=\"" ink "\" stroke-width=\"" weight \
        "\" stroke-linecap=\"round\" stroke-linejoin=\"round\" fill=\"none\"/>"
}
# Keep the layer format limited to local paths and colors. Each layer
# without an explicit path uses the same silhouette as the other styles.
function studio(    layers, fields, colors, count, i, n, paint, defs, body) {
    count = split($8 ? $8 : $3 "," $4 ";#ffffff", layers, ";")
    if (count < 2) exit 1
    for (i = 1; i <= count; i++) {
        n = split(layers[i], fields, "@")
        if (n != 1 && (n != 2 || i == 1 || !geometry(fields[2]))) exit 1
        n = split(fields[1], colors, ",")
        if (!color(colors[1])) exit 1
        paint = colors[1]
        if (n == 2 && color(colors[2])) {
            defs = defs gradient("layer" i, colors[1], colors[2], ".5")
            paint = "url(#layer" i ")"
        } else if (n != 1) exit 1
        if (i == 1) {
            body = tile(15, paint, colors[1], 1)
            body = body "<path d=\"M5 27V18Q5 5 18 5H46Q58 5 59 19Q34 12 5 27\" fill=\"#fff\" opacity=\".12\"/>"
        } else body = body mark(paint, 0, 1.78, fields[2])
    }
    return "<defs>" defs "</defs>" body
}
function draw(    ink, body, defs, face) {
    if (style == "Studio") {
        if (app) return studio()
        defs = gradient("finish", $3, $4, ".45")
        body = tile(15, "url(#finish)", $3, 1)
        body = body "<path d=\"M6 28V19Q6 6 19 6H45Q58 6 58 19Q35 14 6 28\" fill=\"#fff\" opacity=\".13\"/>"
        body = body mark("#fff", 2, 1.95)
    } else if (style == "Pulse") {
        defs = gradient("finish", "#202635", "#06080f", ".55") gradient("edge", $3, "#252839", "1")
        face = "M5 13L15 3H55L60 8V51L50 61H9L4 56Z"
        body = "<path d=\"" face "\" fill=\"url(#finish)\" stroke=\"url(#edge)\" stroke-width=\"2\"/>"
        body = body "<path d=\"M14 56H28M42 8H51\" stroke=\"" $3 "\" stroke-width=\"2\"/>"
        if (!app) body = body "<g opacity=\".16\">" mark($3, 3.8, 1.87) "</g>"
        body = body mark($3, 1.85, app ? 1.65 : 1.87)
    } else if (style == "Forma") {
        defs = gradient("finish", "#fff", $3, ".85")
        body = "<circle cx=\"32\" cy=\"32\" r=\"30\" fill=\"url(#finish)\"/>"
        body = body "<path d=\"M5 45Q32 34 61 27A29 29 0 0 1 5 45\" fill=\"" $3 "\" opacity=\".47\"/>"
        body = body mark($4, 2.5, app ? 1.7 : 1.85)
    } else if (style == "Line") {
        ink = light ? "#17191e" : "#f6f7f9"
        body = mark(ink, 1.65, app ? 2.18 : 2.45)
    } else if (style == "Alloy") {
        defs = gradient("finish", "#34363a", "#050506", ".3") \
            gradient("rim", "#d1d2d4", "#353537", ".5") gradient("ink", "#fff", "#acb0b6", ".25")
        body = tile(16, "url(#finish)", "url(#rim)", 1.6)
        body = body "<path d=\"M6 29V19Q6 6 19 6H45Q55 6 58 16Q23 13 6 29\" fill=\"#fff\" opacity=\".06\"/>"
        if (!app) body = body "<g transform=\"translate(0 1)\">" mark("#080809", 2.6, 1.94) "</g>"
        body = body mark("url(#ink)", 2, app ? 1.76 : 1.94)
    } else exit 1
    return "<defs>" defs "</defs>" body
}
{
    app = NF == 7 || NF == 8
    if (app) {
        if ($1 != "apps" || !$6 || !$7) exit 1
    } else if (NF != 5 || $1 !~ /^(apps|devices|places)$/) exit 1
    if (!color($3) || !color($4) || !geometry($5) || !$2) exit 1
    svg = "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"64\" height=\"64\" viewBox=\"0 0 64 64\">" draw() "</svg>"
    n = split($2, names, " ")
    for (i = 1; i <= n; i++) {
        if (names[i] !~ /^[A-Za-z0-9][A-Za-z0-9._-]*$/ || seen[names[i]]++) exit 1
        path = root "/" $1 "/" names[i] ".svg"
        print svg > path
        if (close(path) != 0) exit 1
    }
}
