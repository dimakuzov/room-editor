#!/bin/bash
# Installs Blender from blender.org into Applications, without Homebrew and without a password. Never replaces a Blender that is there.
# Usage:  bash install_blender.sh        Then the scripts and the viewer find it by themselves.
set -uo pipefail
say() { echo "install_blender: $*"; }
fail() { say "FAILED: $*" >&2; exit 1; }

for app in /Applications/Blender.app "$HOME/Applications/Blender.app"; do
  if [ -x "$app/Contents/MacOS/Blender" ]; then
    say "already there: $app, $("$app/Contents/MacOS/Blender" --version 2>/dev/null | head -1)"
    exit 0
  fi
done
[ "$(uname -s)" = Darwin ] || fail "this script is only for a Mac"

# Both are long-term versions. Blender 4.5 is the last one for Macs with an Intel processor.
if [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ]; then
  series=5.2 kind=arm64 pattern='blender-5\.2\.[0-9]+-macos-arm64\.dmg'
else
  series=4.5 kind=x64 pattern='blender-4\.5\.[0-9]+-macos-x64\.dmg'
fi
site="https://download.blender.org/release/Blender$series"
get() { curl --fail --silent --show-error --location --proto '=https' --retry 3 --connect-timeout 20 "$@"; }

work="$(mktemp -d)" || fail "no temporary folder"
clean() { [ -d "$work/mount" ] && hdiutil detach "$work/mount" -quiet 2>/dev/null; rm -rf "$work"; }
trap clean EXIT

list="$(get "$site/")" || fail "$site/ cannot be read. Is this computer online?"
file="$(grep -oE "$pattern" <<< "$list" | sort -t. -k3 -n | tail -1)"
[ -n "$file" ] || fail "no Blender $series for $kind on $site/"
version="${file%-macos-*}"
say "downloading $site/$file"
if [ -t 2 ]; then get --no-silent --progress-bar -o "$work/$file" "$site/$file"; else get -o "$work/$file" "$site/$file"; fi || fail "the download broke off"

expected="$(get "$site/$version.sha256" | awk -v f="$file" '$2 == f || $2 == "*" f { print $1 }')"
found="$(shasum -a 256 "$work/$file" | awk '{ print $1 }')"
[ -n "$expected" ] || fail "no checksum for $file in $site/$version.sha256"
[ "$found" = "$expected" ] || fail "wrong checksum $found, expected $expected. The file was deleted"
say "checksum is right: $found"

mkdir "$work/mount"
hdiutil attach "$work/$file" -nobrowse -readonly -quiet -mountpoint "$work/mount" || fail "the disk image cannot be opened"
[ -d "$work/mount/Blender.app" ] || fail "no Blender.app in the disk image"
target=/Applications
[ -w "$target" ] || { target="$HOME/Applications"; mkdir -p "$target"; }
# Under another name until it is complete
rm -rf "$target/Blender.app.unfinished"
ditto "$work/mount/Blender.app" "$target/Blender.app.unfinished" && mv "$target/Blender.app.unfinished" "$target/Blender.app" || fail "copying to $target did not work"
say "installed: $target/Blender.app, $("$target/Blender.app/Contents/MacOS/Blender" --version 2>/dev/null | head -1)"
