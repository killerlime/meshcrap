#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
mkdir -p dist/vm
formats=${MESHCRAP_VM_FORMATS:-"qcow2 vhdx vmdk"}
for format in $formats; do case "$format" in qcow2|vhdx|vmdk) ;; *) echo 'Unsupported VM output format'; exit 2;; esac; done
python3 tests/privacy_check.py
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
origin=https://cloud.debian.org/images/cloud/bookworm/latest
base=debian-12-generic-amd64.qcow2
curl -fL "$origin/$base" -o "$work/$base"
curl -fL "$origin/SHA512SUMS" -o "$work/SHA512SUMS"
(cd "$work"; grep " $base$" SHA512SUMS | sha512sum -c -)
git -c safe.directory="$PWD" archive HEAD | gzip > "$work/meshcrap-source.tar.gz"
qemu-img create -f qcow2 "$work/appliance.qcow2" 32G
export LIBGUESTFS_BACKEND=direct
virt-resize --expand /dev/sda1 "$work/$base" "$work/appliance.qcow2"
virt-customize --network -a "$work/appliance.qcow2" --hostname meshcrap --upload "$work/meshcrap-source.tar.gz:/tmp/meshcrap-source.tar.gz" --run deploy/vm/customize.sh
python3 deploy/vm/audit_image.py "$work/appliance.qcow2" dist/vm/PRIVACY-AUDIT.json
virt-cat -a "$work/appliance.qcow2" /opt/meshcrap/third-party/inventory.json > dist/vm/PYTHON-DEPENDENCIES.json
virt-cat -a "$work/appliance.qcow2" /opt/meshcrap/BUILD-OS-PACKAGES.txt > dist/vm/OS-PACKAGES.txt
virt-sparsify --in-place "$work/appliance.qcow2"
for format in $formats; do
  case "$format" in
    qcow2) qemu-img convert -O qcow2 -c "$work/appliance.qcow2" dist/vm/meshcrap-amd64.qcow2 ;;
    vhdx) qemu-img convert -O vhdx -o subformat=dynamic "$work/appliance.qcow2" dist/vm/meshcrap-amd64.vhdx ;;
    vmdk) qemu-img convert -O vmdk -o subformat=streamOptimized "$work/appliance.qcow2" dist/vm/meshcrap-amd64.vmdk; python3 deploy/vm/ovf.py ;;
  esac
done
MESHCRAP_VM_FORMATS="$formats" bash deploy/vm/verify.sh "$work"
cp deploy/vm/README.md dist/vm/
printf 'Source commit: %s\nBase: %s/%s\nBase SHA512: %s\nFormats: %s\nVerified: QEMU BIOS boot and application checks for the listed formats; native hypervisor imports not verified\n' "$(git -c safe.directory="$PWD" rev-parse HEAD)" "$origin" "$base" "$(sha512sum "$work/$base" | cut -d' ' -f1)" "$formats" > dist/vm/BUILD.txt
(cd dist/vm; find . -maxdepth 1 -type f \( -name '*.qcow2' -o -name '*.vhdx' -o -name '*.vmdk' -o -name '*.ova' -o -name '*.ovf' -o -name '*AUDIT.json' -o -name '*DEPENDENCIES.json' -o -name 'OS-PACKAGES.txt' -o -name 'BUILD.txt' \) -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
