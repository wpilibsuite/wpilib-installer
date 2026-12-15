#!/usr/bin/env bash
# Run on an Ubuntu builder with the accepted candidate downloaded into candidate/.
# Only public upstream sources are needed. Never load a signing or storage key.
set -euo pipefail
target=$1
dir="$PWD/build/manager-sources"
mkdir -p "$dir"
python -m tools.fetch_manager_sources "$dir/cache" --target "$target"
inputs=(--application candidate/manager-application.zip --assets candidate/assets)
ubuntu=()
if [[ "$target" == linux-x64 ]]; then
    python -m tools.manager_kit inventories "${inputs[@]}" --output "$dir/inventories"
    # Isolate Jammy source indexes from the runner's own packages and apt hooks.
    mkdir -p "$dir/empty" "$dir/lists/partial" "$dir/archives/partial"
    export APT_CONFIG="$dir/apt.conf"
    cat > "$APT_CONFIG" <<CONFIG
Dir::Etc::sourcelist "$dir/jammy.list";
Dir::Etc::sourceparts "$dir/empty";
Dir::Etc::parts "$dir/empty";
Dir::State::lists "$dir/lists";
Dir::Cache "$dir";
Dir::Log "$dir";
Acquire::Retries "3";
Acquire::Languages "none";
CONFIG
    for pocket in jammy jammy-updates jammy-security; do
        mirror=https://archive.ubuntu.com/ubuntu/
        if [[ "$pocket" == jammy-security ]]; then mirror=https://security.ubuntu.com/ubuntu/; fi
        if [[ -n "${UBUNTU_SNAPSHOT:-}" ]]; then
            [[ "$UBUNTU_SNAPSHOT" =~ ^[0-9]{8}T[0-9]{6}Z$ ]]
            mirror="https://snapshot.ubuntu.com/ubuntu/$UBUNTU_SNAPSHOT/"
        fi
        echo "deb-src [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] $mirror $pocket main universe"
    done > "$dir/jammy.list"
    apt-get update --error-on=any
    python tools/collect_debian_sources.py \
        --inventory "$dir/inventories/OpenSSL-source-packages.json" \
        --inventory "$dir/inventories/source-packages.json" --output "$dir/ubuntu"
    ubuntu=(--ubuntu-sources "$dir/ubuntu")
fi
python -m tools.manager_kit assemble "${inputs[@]}" --source-cache "$dir/cache" \
    "${ubuntu[@]}" --output "$dir/verified"
python -c 'import json,sys; sys.exit(json.load(open(sys.argv[1]))["target"] != sys.argv[2])' \
    "$dir/verified/verification.json" "$target"
mv "$dir/verified/manager-sources.zip" candidate/assets/
mv "$dir/verified/verification.json" candidate/source-verification.json
