#!/bin/sh
# Build without root, a network connection, pip, or a Python virtualenv.
set -eu
umask 022

project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
version=${VERSION:-1.5.0}
output_dir=${1:-"$project_dir/dist"}

case "$version" in
    ''|*[!0-9A-Za-z.+:~_-]*) printf '%s\n' 'Invalid Debian version' >&2; exit 2 ;;
esac
case "$version" in
    [0-9]*) ;;
    *) printf '%s\n' 'Debian version must begin with a digit' >&2; exit 2 ;;
esac

command -v dpkg-deb >/dev/null
test -f "$project_dir/linux/xiaoxin_tools/cli.py"
test -f "$project_dir/linux/xiaoxin_tools/backend.py"
test -f "$project_dir/linux/xiaoxin_tools/gui.py"

mkdir -p "$output_dir"
output_dir=$(CDPATH= cd -- "$output_dir" && pwd)
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT HUP INT TERM
chmod 0755 "$stage"

export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(git -C "$project_dir" log -1 --format=%ct)}
case "$SOURCE_DATE_EPOCH" in
    ''|*[!0-9]*) printf '%s\n' 'Invalid SOURCE_DATE_EPOCH' >&2; exit 2 ;;
esac

install -d "$stage/DEBIAN" "$stage/usr/bin" "$stage/usr/lib/xiaoxin-tools/xiaoxin_tools" \
    "$stage/usr/libexec" "$stage/usr/share/applications" \
    "$stage/usr/share/icons/hicolor/scalable/apps" \
    "$stage/usr/share/polkit-1/actions" "$stage/usr/share/doc/xiaoxin-tools"
sed "s/@VERSION@/$version/" "$project_dir/packaging/debian/control" > "$stage/DEBIAN/control"
chmod 0644 "$stage/DEBIAN/control"
for source in "$project_dir"/linux/xiaoxin_tools/*.py; do
    install -m 0644 "$source" "$stage/usr/lib/xiaoxin-tools/xiaoxin_tools/"
done
install -m 0755 "$project_dir/packaging/debian/xiaoxin-tools" "$stage/usr/bin/xiaoxin-tools"
install -m 0644 "$project_dir/packaging/debian/launcher.py" "$stage/usr/lib/xiaoxin-tools/launcher.py"
install -m 0755 "$project_dir/packaging/debian/xiaoxin-tools-helper" "$stage/usr/libexec/xiaoxin-tools-helper"
install -m 0644 "$project_dir/packaging/debian/xiaoxin-tools.desktop" "$stage/usr/share/applications/"
install -m 0644 "$project_dir/packaging/debian/xiaoxin-tools.svg" "$stage/usr/share/icons/hicolor/scalable/apps/"
install -m 0644 "$project_dir/packaging/debian/org.xiaoxintools.control.policy" "$stage/usr/share/polkit-1/actions/"
install -m 0644 "$project_dir/packaging/debian/copyright" "$stage/usr/share/doc/xiaoxin-tools/"
install -m 0644 "$project_dir/README.md" "$stage/usr/share/doc/xiaoxin-tools/README.md"
gzip -n -9 -c "$project_dir/packaging/debian/changelog" > "$stage/usr/share/doc/xiaoxin-tools/changelog.gz"
printf 'Installed-Size: %s\n' "$(du --apparent-size -sk "$stage/usr" | cut -f 1)" >> "$stage/DEBIAN/control"
(cd "$stage" && find usr -type f -print0 | LC_ALL=C sort -z | xargs -0 md5sum > DEBIAN/md5sums)

# Root ownership and normalized mtimes make identical sources reproducible.
find "$stage" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
package="$output_dir/xiaoxin-tools_${version}_all.deb"
dpkg-deb --root-owner-group -Zxz --build "$stage" "$package"
(cd "$output_dir" && sha256sum "xiaoxin-tools_${version}_all.deb" > SHA256SUMS)
printf 'Built %s\n' "$package"
