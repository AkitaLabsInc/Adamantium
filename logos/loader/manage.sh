#!/bin/sh
# Usage: sh manage.sh check|install|remove absolute-staging-root
set -eu
umask 022
die() { printf '%s\n' "$*" >&2; exit 1; }
[ "$#" -eq 2 ] || die "Specify check, install or remove and an absolute staging root."
action=$1
root=$2
case "$root" in /*) ;; *) die "Root must be an absolute path.";; esac
src=$(CDPATH= cd -P "$(dirname "$0")" && pwd)/boot/lua
dir=${root%/}/boot/lua
[ -d "$dir" ] && [ ! -L "$dir" ] && [ ! -L "${root%/}/boot" ] || die "Expected a real boot/lua directory in that root."
[ "$(cd -P "$dir" && pwd)" != "$(cd -P "$src" && pwd)" ] || die "Keep the source package outside the target."
hook=$dir/local.lua
theme=$dir/adamantium.lua
for file in "$hook" "$theme"; do
    [ ! -L "$file" ] || die "Refusing a symbolic link at $file"
    if [ -e "$file" ]; then [ -f "$file" ] || die "Not a file: $file"; fi
done

# Recognize only the exact packaged predecessor hook. Merged hooks belong
# to the operator and can be migrated manually without losing custom code.
legacy_hook()
{
    [ -f "$hook" ] && [ ! -L "$hook" ] || return 1
    cmp -s - "$hook" <<'OLD_HOOK'
-- Adamanium loader hook. Keep this block before any top-level return.
do
    local ok, err = pcall(try_include, "adamanium")
    if not ok then
        print("Adamanium theme skipped: " .. tostring(err))
    end
end
OLD_HOOK
}

case "$action" in
remove)
    if [ -e "$hook" ]; then
        cmp -s "$src/local.lua" "$hook" || die "Custom local.lua. Remove only the Adamantium block manually. See README.md."
    fi
    if [ -e "$theme" ]; then
        cmp -s "$src/adamantium.lua" "$theme" || die "Modified theme. Review it before removing manually."
    fi
    [ ! -e "$hook" ] || rm "$hook"
    [ ! -e "$theme" ] || rm "$theme"
    echo "Removed the packaged hook and theme from $dir"
    exit 0 ;;
check|install) ;;
*) die "Use check, install or remove." ;;
esac
for name in loader core color drawer cli config hook screen menu; do
    [ -r "$dir/$name.lua" ] || die "Missing $dir/$name.lua"
done
grep -Eq 'try_include\([[:space:]]*"local"' "$dir/loader.lua" || die "Missing local.lua extension point."
grep -q 'drawer.drawscreen(' "$dir/menu.lua" || die "Missing drawscreen call."
grep -q 'function menu.autoboot(' "$dir/menu.lua" || die "Unknown menu timer."
grep -q 'function core.loaderTooOld(' "$dir/core.lua" || die "Unknown core interface."
if [ -e "$theme" ]; then
    cmp -s "$src/adamantium.lua" "$theme" || die "Modified theme. Review it before replacing."
fi
if [ -e "$hook" ] && ! cmp -s "$src/local.lua" "$hook" && ! legacy_hook; then
    die "Existing custom local.lua left intact. Follow manual integration in README.md."
fi
echo "Lua file checks passed for $dir"
[ "$action" = install ] || exit 0
# A hard link publishes each fully written file only if the target is absent.
# Publish the hook last. A partial install without a hook remains inactive.
tmp=$(mktemp -d "$dir/.adamantium.XXXXXXXX")
trap 'rm -f "$tmp/adamantium.lua" "$tmp/local.lua"; rmdir "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
if [ ! -e "$theme" ]; then
    install -m 0644 "$src/adamantium.lua" "$tmp/adamantium.lua"
    ln "$tmp/adamantium.lua" "$theme"
fi
if [ ! -e "$hook" ]; then
    install -m 0644 "$src/local.lua" "$tmp/local.lua"
    ln "$tmp/local.lua" "$hook"
elif legacy_hook; then
    install -m 0644 "$src/local.lua" "$tmp/local.lua"
    legacy_hook || die "Existing local.lua changed. Leave it intact."
    mv -f "$tmp/local.lua" "$hook"
elif ! cmp -s "$src/local.lua" "$hook"; then
    die "Existing local.lua changed. Leave it intact."
fi
echo "Installed Adamantium under $dir. No loader settings changed."
