# SPDX-License-Identifier: BSD-2-Clause
# Parameterize Plasma's light and dark palettes using the Workstation catalog.
BEGIN {
    FS = OFS = "="
    surface["[Colors:Window]"] = surface["[Colors:Header]"] = window
    surface["[Colors:View]"] = view
    surface["[Colors:Button]"] = surface["[Colors:Tooltip]"] = button
}
/^\[/ { section = $0 }
$1 == "ColorScheme" { $2 = scheme }
$1 == "Name" { $2 = "Adamantium " scene }
section == "[WM]" && $1 ~ /^(in)?active(Background|Blend)$/ { $2 = window }
section in surface {
    if ($1 == "BackgroundNormal") $2 = surface[section]
    if ($1 ~ /^(DecorationFocus|DecorationHover|ForegroundActive|ForegroundLink)$/) $2 = accent
}
section == "[Colors:Selection]" {
    if ($1 ~ /^Background/) $2 = selection
    if ($1 ~ /^Foreground(Inactive|Link|Active)$/) $2 = "248,248,252"
}
{ print }
