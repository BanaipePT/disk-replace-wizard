<div align="center">
  <img src="docs/logo.svg" width="104" height="104" alt="Two disk bays with exchange arrows">
  <h1>Disk Replace Wizard</h1>
  <p>Inspect a failed ZFS member, confirm the replacement disk and follow recovery from the Proxmox VE web interface.</p>
  <a href="https://github.com/BanaipePT/disk-replace-wizard/actions/workflows/build.yml"><img alt="Build and test" src="https://github.com/BanaipePT/disk-replace-wizard/actions/workflows/build.yml/badge.svg?branch=main"></a>
  <p><a href="https://github.com/BanaipePT/disk-replace-wizard/releases/tag/v0.5.0-beta">Download v0.5.0-beta</a> · <a href="GUIDE.pt-PT.md">Guia em português</a> · <a href="#troubleshooting">Troubleshooting</a> · <a href="LICENSE">0BSD</a></p>
</div>

> [!WARNING]
> **Read-only by default. Experimental software for disposable lab nodes.** Confirming a replacement can irreversibly erase the destination disk. Verify backups, identify the physical bay and keep an independent management console available. Automated tests use simulated disks and services. Real disk replacement and physical boot remain unverified.

## Try it offline

Save [demo.html](demo.html) locally and open it in a browser. The demo has no network access. Select a language and theme, click each disk for its details and try a simulated replacement. Change the source to a GUID and select a destination without a serial number to test the fallback.

| Example role | Synthetic identifier | What to check |
| --- | --- | --- |
| Failed member | `DEMOOLD0001` | Selected leaf, pool, status and vdev GUID |
| Healthy member | `DEMOGOOD002` | Must remain in the mirror |
| Destination | `DEMONEW0003` | Physical bay, capacity, partitions and backup |

## How it works

The package runs on the node. It registers a protected API route, prepares a temporary JavaScript bundle and presents that bundle only to the web proxy through a read-only mount. The installer leaves the original web assets and Perl modules intact. It needs no browser extension or additional port.

* The modal follows the selected user interface language and theme. It offers 37 locale variants.
* The server rechecks the node, pool, topology, disk identity and confirmations before applying a one-use plan.
* A missing serial can fall back to a suitable WWN, an unavailable member's GUID or a verified device path. A path identifies a connection and can change. A bare `/dev/sdX` is insufficient.
* Supported root mirrors have a separate, explicit boot step after recovery. Firmware and boot tooling are checked together.

**Scope** — This independent integration relies on platform internals. It targets a ZFS-root host with one failed member, a supported two-disk root mirror or a simple data mirror or RAIDZ group. Shared storage, multipath, Ceph, ambiguous boot layouts and concurrent hardware changes are outside its scope. Read the [detailed limits](GUIDE.pt-PT.md#5-como-funciona-a-extensão-no-servidor) first.

## Install

### 1. Download and verify

Download the two assets from the [pre-release](https://github.com/BanaipePT/disk-replace-wizard/releases/tag/v0.5.0-beta) or run the following command with GitHub CLI. Transfer both files to an empty directory on the lab node.

```bash
gh release download v0.5.0-beta --repo BanaipePT/disk-replace-wizard \
  --pattern 'disk-replace-wizard_0.5.0-beta_all.deb' --pattern SHA256SUMS
```

On the node, review the checksum and package information. The checksum detects corruption. The local package is unsigned.

```bash
sha256sum -c SHA256SUMS &&
dpkg-deb --info ./disk-replace-wizard_0.5.0-beta_all.deb
```

### 2. Install and check compatibility

Finish any pending replacement or boot work first. Remove older editions with their own uninstallers. Use a root session over SSH or an independent management console. Run from the directory containing the verified assets.

```bash
sha256sum -c SHA256SUMS &&
apt install ./disk-replace-wizard_0.5.0-beta_all.deb &&
disk-replace-wizard-plugin check
```

### 3. Activate in a maintenance window

Activation restarts `pvedaemon` and `pveproxy`. Web sessions and consoles may disconnect. Avoid backups, migrations, upgrades and disk work during activation.

```bash
disk-replace-wizard-plugin enable &&
disk-replace-wizard-plugin status
```

Open the node directly at `https://<node>:8006`, sign in as `root@pam` and press **Ctrl+F5**. In a cluster, validate each node serving the web interface and each target node separately. The status command checks the configuration and the proxy's view of the bundle. Test the API by opening the wizard before attempting a replacement.

### 4. Lab write policy

Plain `enable` allows inspection, simulation and status. For a **disposable test node only**, an administrator may use `disk-replace-wizard-plugin enable --lab-writes` once per boot. This local policy expires on reboot. Return to inspection with `disk-replace-wizard-plugin read-only`. Mode changes invalidate temporary plans. All disk confirmations remain in the modal.

Existing partitions, partition tables and filesystem signatures block a new replacement, including GPT/UFS. The wizard has no override for reusing such media. The demo includes a separate protected example. Cooperative file locks and repeated kernel availability checks cannot exclude arbitrary third-party writes or hardware removal. Keep other administrators and storage tasks off the test node.

## Operate

1. Open **Node → Disks → ZFS → Pool details**. Select the failed leaf and choose **Replace disk**. The labels follow the active language.
2. Inspect both disks and the healthy member. Choose the destination, then simulate. An empty signature scan cannot prove that the disk contains no valuable data.
3. Enter both identifiers and the exact pool/GUID phrase. Verify the planned destination again in the final prompt. The plan lasts ten minutes and the short-lived authorization lasts at most two minutes.
4. Follow the task and pool state. If the browser disconnects, inspect the task before retrying. Closing the window cannot cancel a submitted operation.
5. For a supported root mirror, wait for **ONLINE** and zero errors, then open **Status and boot**. Review the new ESP and confirm separately. Boot tools may synchronize other registered ESPs. Check the firmware boot order and test recovery before relying on redundancy.

### Recover a disconnected operation

Open **Status and boot** or run `disk-replace-wizard status rpool` with the affected pool name. Review the operation ID, pool, task UPID when available, last transition time and raw ZFS state. Elapsed time measures the age of a phase. A running process does not prove progress. Refreshing status may record new observations, but never submits a disk write.

| Last known state | Next step |
| --- | --- |
| GPT_WRITING or GPT_VERIFIED | Verify partition identities and geometry. A fresh confirmation may submit the replacement only. |
| REPLACE_SUBMITTING or RESILVERING | Check the task and actual ZFS group. Never issue a second replacement on a timeout. |
| BOOT_PENDING | Confirm the new ESP only after the new member and all healthy peers are verified. |
| ESP_FORMATTING, ESP_FORMATTED or BOOT_INITIALIZING | An eligible existing FAT volume offers only `init` with a fresh confirmation. An uncertain or inconsistent result stays blocked. |
| NEEDS_REVIEW or LEGACY_REVIEW | Preserve all evidence. Resolve the cause with an independent console. Do not edit or remove the journal to unlock the wizard. |
| COMPLETE | Logical checks passed. Test independent boot on each disk before relying on redundancy. |

Root-only records live under `/var/lib/disk-replace-wizard`. Plans and short-lived proofs live under `/run/disk-replace-wizard`. Preserve the journal across upgrades. The journal includes hardware identifiers and survives package removal. If the root filesystem is lost, the local journal can be lost with it. Export diagnostic evidence securely. Read the [validation scope](docs/VALIDATION.md).

## Troubleshooting

### Collect diagnostics first

```bash
pveversion -v
disk-replace-wizard-plugin check
disk-replace-wizard-plugin status
systemctl is-active pvedaemon pveproxy
systemctl status disk-replace-wizard-render.service --no-pager -l
journalctl -b -u disk-replace-wizard-render -u pveproxy -u pvedaemon -n 100 --no-pager
systemctl cat pveproxy
ls -lah /run/disk-replace-wizard-ui/
ls -lah /usr/share/pve-manager/js/pvemanagerlib.js*
```

The renderer is a oneshot service. An inactive state after a successful run can be normal. Inspect the exit result, journal and generated file together. Remove sensitive values before sharing diagnostics. See [SECURITY.md](SECURITY.md).

### Missing UI bundle or an error under /run

Check the renderer logs first. During maintenance, with no pending disk tasks, use an independent console. The chain stops on the first failure.

```bash
systemctl daemon-reload &&
systemctl restart disk-replace-wizard-render.service &&
test -s /run/disk-replace-wizard-ui/pvemanagerlib.js &&
systemctl restart pveproxy &&
disk-replace-wizard-plugin status
```

If the error persists, inspect the journal. Do not copy the bundle over the vendor JavaScript or force an unsupported service configuration.

### Status succeeds but the button is missing

1. Connect directly to the intended node. Close and reopen the pool details window, wait two seconds and try **Ctrl+F5** or a private window.
2. In the browser console, inspect `window.diskReplaceWizardInstalled`. A value of `true` means the script started. If the toolbar is missing, collect the first console error and version numbers.
3. On the node, check that the running web proxy sees the generated script.

```bash
pid=$(systemctl show pveproxy --property=MainPID --value)
test "$pid" -gt 1 &&
grep -Fq 'diskReplaceWizardInstalled' "/proc/$pid/root/usr/share/pve-manager/js/pvemanagerlib.js" &&
echo 'Wizard marker found in the proxy view'
```

### Other symptoms

| Symptom | Action |
| --- | --- |
| Compatibility probe fails | Inspect the precise error, version and service overrides. Stop before activation. |
| API unavailable or access denied | Verify direct node access, `root@pam`, permissions and both service logs. |
| Selection changed or plan expired | Reopen the wizard and validate both identities again. |
| Partial write or pending boot step | Inspect tasks, `zpool status -P` and `proxmox-boot-tool status`. Stop before repeating destructive actions. Preserve pending state. |
| Web interface unavailable after activation | From an independent session, use the disable command below and check both services. |

## Disable, upgrade or remove

An unfinished operation or invalid journal blocks normal disable, upgrade and removal. If the UI itself needs emergency recovery, use `disk-replace-wizard-plugin detach-ui` from an independent console when no writer holds the lock. This revokes lab writes and removes only the integration. It preserves the engine and journal.

Complete outstanding tasks and boot work first. Disable the integration before a host upgrade. Repeat the checks against the new version before enabling it again.

```bash
disk-replace-wizard-plugin disable
systemctl is-active pvedaemon pveproxy
```

To remove the package, run `apt remove disk-replace-wizard`. Disable and removal can restart management services. Neither reverses storage writes.

## Build and test

On a Debian or Ubuntu development host, use Python 3.10+, Node.js 20+, Bash, Perl with `prove`, and `dpkg-deb`. Run as an ordinary user.

```bash
bash testar.sh &&
# Requires gdisk, mtools and dosfstools for regular-file checks
bash scripts/test-images.sh &&
bash scripts/package.sh &&
(cd dist && sha256sum -c SHA256SUMS)
```

The [workflow](.github/workflows/build.yml) tests the main branch and pull requests, then builds and inspects the package. The badge tracks the main branch. A push of the exact beta tag to the original public repository publishes the verified package and checksum as a pre-release. The internal Debian version `0.5.0~beta` sorts before the stable version.

## License and branding

[Zero-Clause BSD](LICENSE) permits modification and redistribution, including commercial forks. The [branding grant](BRANDING.md) lets forks keep, change or remove the original project name and artwork. Third-party marks remain with their respective owners. This independent project is unaffiliated with the platform vendor.
