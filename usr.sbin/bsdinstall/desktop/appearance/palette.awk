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
# Onyx also neutralizes secondary surfaces and chrome. Preserve the
# semantic success, warning and error colors for status indications.
scene == "Onyx" {
    if ($1 == "BackgroundAlternate" && section != "[Colors:Selection]") $2 = "21,21,23"
    if (section == "[Colors:Complementary]" && $1 == "BackgroundNormal") $2 = view
    if ($1 ~ /^(DecorationFocus|DecorationHover|ForegroundVisited)$/) $2 = accent
    if ($1 ~ /^(inactiveForeground|ForegroundInactive)$/ && section != "[Colors:Selection]") $2 = "169,169,174"
    if ($1 ~ /^(activeForeground|ForegroundNormal)$/) $2 = "242,242,244"
    if (section == "[Colors:Complementary]" && $1 ~ /^Foreground(Link|Active)$/) $2 = accent
}
{ print }
