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
source_file="$tmp/drw.sources"
if [[ $1 == --live ]]; then
        curl --fail --silent --show-error --retry 3 "$url/disk-replace-wizard.sources" -o "$source_file"
        cmp packaging/disk-replace-wizard.sources "$source_file"
    else
        sed "s|^URIs: .*|URIs: $url/|" _site/apt/disk-replace-wizard.sources > "$source_file"
fi
args=(-o "Dir::Etc::sourcelist=$source_file"  -o Dir::Etc::sourceparts=- -o "Dir::State::lists=$tmp/lists"
      -o "Dir::Cache=$tmp/cache" -o APT::Get::List-Cleanup=0 -o Acquire::Languages=none -o APT::Update::Error-Mode=any)
cd "$tmp"
apt-get "${args[@]}" update
apt-cache "${args[@]}" policy disk-replace-wizard
apt-get "${args[@]}" download 'disk-replace-wizard=0.6.0~beta'
shopt -s nullglob
downloaded=(disk-replace-wizard_*.deb)
[[ ${#downloaded[@]} == 1 ]]
cmp "${downloaded[0]}" "$root/dist/$deb"
echo "APT authenticated and retrieved identical package from $url"
