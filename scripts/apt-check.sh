#!/usr/bin/env bash
# Test only the selected source. Never install packages or edit the host's apt configuration.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
deb=disk-replace-wizard_0.6.0-beta_all.deb
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
case "${1:-}" in
    --local) url="file:$PWD/_site/apt"; cp _site/apt/archive.gpg "$tmp/archive.gpg" ;;
    --live) url=https://banaipept.github.io/disk-replace-wizard/apt
            curl --fail --silent --show-error --retry 3 "$url/archive.gpg" -o "$tmp/archive.gpg"
            cmp packaging/archive.gpg "$tmp/archive.gpg" ;;
    *) exit 2 ;;
esac
mkdir -p "$tmp/lists/partial" "$tmp/cache/archives/partial"
printf 'deb [arch=amd64 signed-by=%s/archive.gpg] %s beta main\n' "$tmp" "$url" > "$tmp/test.list"
args=(-o "Dir::Etc::sourcelist=$tmp/test.list" -o Dir::Etc::sourceparts=- -o "Dir::State::lists=$tmp/lists"
      -o "Dir::Cache=$tmp/cache" -o APT::Get::List-Cleanup=0 -o Acquire::Languages=none -o APT::Update::Error-Mode=any)
cd "$tmp"
apt-get "${args[@]}" update
apt-cache "${args[@]}" policy disk-replace-wizard
apt-get "${args[@]}" download 'disk-replace-wizard=0.6.0~beta'
cmp "$deb" "$root/dist/$deb"
echo "APT authenticated and retrieved identical package from $url"
