#!/usr/bin/env bash
# Test only the selected source. Never install packages or edit the host's apt configuration.
set -euo pipefail
export LC_ALL=C
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
deb=disk-replace-wizard_1.1.0-beta_all.deb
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
args=(-o "Dir::Etc::sourcelist=$source_file" -o Dir::Etc::sourceparts=- -o "Dir::State::lists=$tmp/lists"
      -o "Dir::Cache=$tmp/cache" -o APT::Get::List-Cleanup=0 -o Acquire::Languages=none -o APT::Update::Error-Mode=any)
cd "$tmp"
apt-get "${args[@]}" update
apt-cache "${args[@]}" policy disk-replace-wizard | tee policy
grep -Fq 'Candidate: 1.1.0~beta' policy
grep -Fq '0.6.0~beta' policy
grep -Fq '0.7.0~beta' policy
grep -Fq '0.8.0~beta' policy
grep -Fq '1.0.0~beta' policy
grep -Fq '0.9.0~beta' policy
apt-get "${args[@]}" download 'disk-replace-wizard=1.1.0~beta'
shopt -s nullglob
downloaded=(disk-replace-wizard_*.deb)
[[ ${#downloaded[@]} == 1 ]]
cmp "${downloaded[0]}" "$root/dist/$deb"
mkdir old
(
    cd old
    apt-get "${args[@]}" download 'disk-replace-wizard=0.6.0~beta'
    printf '%s  %s\n' 1f793d2445f19df315f092838bb41f8910121a0c71b58d0f37e99cc64a55827a disk-replace-wizard_0.6.0~beta_all.deb | sha256sum -c -
    apt-get "${args[@]}" download 'disk-replace-wizard=0.7.0~beta'
    printf '%s  %s\n' 0d6f8e81a3c913bac05e588db23c0628a1ca65ed131cc06c2eae1089d8434903 disk-replace-wizard_0.7.0~beta_all.deb | sha256sum -c -
    apt-get "${args[@]}" download 'disk-replace-wizard=0.8.0~beta'
    printf '%s  %s\n' 2ab1e67d3e07120b5e5afeba3eaa51b4b5e6937746b8032c0ab6603cabe752b5 disk-replace-wizard_0.8.0~beta_all.deb | sha256sum -c -
    apt-get "${args[@]}" download 'disk-replace-wizard=1.0.0~beta'
    printf '%s  %s\n' a8887ce8f7fea83b0190bb9bc25c62f4a68dbb00c6bcfd3d7a1ffa6e0690d708 disk-replace-wizard_1.0.0~beta_all.deb | sha256sum -c -
    apt-get "${args[@]}" download 'disk-replace-wizard=0.9.0~beta'
    printf '%s  %s\n' 2e472301dfdf7049e0ab872db23032280fb13176db4ce50193075dd060d3933d disk-replace-wizard_0.9.0~beta_all.deb | sha256sum -c -
)
echo "APT authenticated and retrieved identical package from $url"
