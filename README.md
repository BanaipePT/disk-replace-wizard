<div align="center">
  <img src="docs/logo.svg" width="104" height="104" alt="Two disk bays with exchange arrows">
  <h1>Disk Replace Wizard</h1>
  <p>Inspect a failed ZFS member, confirm the replacement disk and follow recovery from the Proxmox VE web interface.</p>
  <a href="https://github.com/BanaipePT/disk-replace-wizard/actions/workflows/build.yml"><img alt="Build and test" src="https://github.com/BanaipePT/disk-replace-wizard/actions/workflows/build.yml/badge.svg?branch=main"></a>
  <p><a href="https://github.com/BanaipePT/disk-replace-wizard/releases/tag/v1.1.0-beta">Download v1.1.0-beta</a> · <a href="GUIDE.pt-PT.md">Guia em português</a> · <a href="#troubleshooting">Troubleshooting</a> · <a href="LICENSE">0BSD</a></p>
</div>

> [!WARNING]
> **Read-only by default. Experimental software for disposable lab nodes.** Confirming a replacement can irreversibly erase the destination disk. Verify backups, identify the physical bay and keep an independent management console available. Tests use simulations, temporary images and an isolated file-backed OpenZFS mirror. Real disk replacement and physical boot remain unverified.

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
* A missing target serial requires a unique WWN for writing. An unavailable source can be confirmed by its ZFS GUID. A path identifies a connection and can change. A bare `/dev/sdX` is insufficient.
* Supported root mirrors have a separate, explicit boot step after recovery. Firmware and boot tooling are checked together.

**Scope** — This independent integration relies on platform internals. It targets a ZFS-root host with one failed member, a supported two-disk root mirror or a simple data mirror or RAIDZ group. Shared storage, multipath, Ceph, ambiguous boot layouts and concurrent hardware changes are outside its scope. Read the [detailed limits](GUIDE.pt-PT.md#5-como-funciona-a-extensão-no-servidor) first.

## Install

### 1. Configure the signed beta channel

The [APT archive](https://banaipept.github.io/disk-replace-wizard/) is a third-party repository for amd64 lab nodes with APT 2.4 or newer. The deb822 source embeds a public key restricted to this repository. Compare the source file digest or key fingerprint with a copy received separately. Run as root on the intended test node.

APT signing fingerprint · `95F8 94A1 FDBB 5F99 E57C 7C7E 193D 1E4D 39B5 B36D`

```bash
(
  set -eu
  src=$(mktemp)
  trap 'rm -f -- "$src"' EXIT
  curl -fsSL https://banaipept.github.io/disk-replace-wizard/apt/disk-replace-wizard.sources -o "$src"
  echo "f11d7b93ba01a1323d914afd18e8931780a3d077065ccb7ad93d6b8c9e9a7fb0  $src" | sha256sum -c -
  install -m 0644 "$src" /etc/apt/sources.list.d/disk-replace-wizard.sources
  apt update
  apt-cache policy disk-replace-wizard
)
```

### 2. Install or upgrade

Install once with `apt-get install disk-replace-wizard`. On compatible nodes the package enables the UI in read-only mode. After refreshing the package index, the normal upgrade command is sufficient.

```bash
apt-get upgrade
```

This updates other eligible packages too. Schedule maintenance and keep an independent console available. The old package automatically removes its overlay before unpacking. The new package checks compatibility, rebuilds the overlay and verifies the proxy view. Both management services can restart. A pending disk operation, busy writer or invalid journal can stop the APT transaction. Resolve pending work through the wizard before retrying. Never interrupt a storage task to force an upgrade.

**First migration from 0.6 or 0.7.** Those packages remove their activation settings before handing over to the installer. Compatible installations will activate read-only even if previously disabled. To keep the extension disabled during that one migration, create an empty root-owned `/etc/disk-replace-wizard.disabled` file before upgrading. From 0.8 onward the disable command records this preference automatically. Lab-write permission and pending confirmation tokens never carry over.

The APT channel retains the original 0.6.0~beta, 0.7.0~beta, 0.8.0~beta, 0.9.0~beta and 1.0.0~beta packages. Older versions remain on GitHub. Removing `/etc/apt/sources.list.d/disk-replace-wizard.sources` and refreshing the index stops following this repository.

#### Manual installation from a signed release

The [pre-release](https://github.com/BanaipePT/disk-replace-wizard/releases/tag/v1.1.0-beta) provides the signed Debian archive, detached signatures, manifest, and two public keys. The APT key is persistent. A separate one-time signing key authenticates the release. Use an independently verified release fingerprint and a trusted copy of the verification script. Alternatively verify the GitHub build attestation with a recent GitHub CLI before transferring the verified binary. Local builds from `scripts/package.sh` are unsigned.

```bash
gh release download v1.1.0-beta -R BanaipePT/disk-replace-wizard -D verified
cd verified
gh attestation verify disk-replace-wizard_1.1.0-beta_all.deb -R BanaipePT/disk-replace-wizard --source-ref refs/tags/v1.1.0-beta
bash ../scripts/verify-release.sh "$TRUSTED_RELEASE_FINGERPRINT"
```

On the node, review `dpkg-deb --info ./disk-replace-wizard_1.1.0-beta_all.deb` and install the verified file with `apt install ./disk-replace-wizard_1.1.0-beta_all.deb`.

### 3. Check the interface

An optional `disk-replace-wizard-plugin status` reports the integration state. If activation fails, the installer attempts to restore the native UI and reports a warning. Check compatibility with `disk-replace-wizard-plugin check` before retrying `disk-replace-wizard-plugin enable`.

Open the node directly at `https://<node>:8006`, sign in as `root@pam` and press **Ctrl+F5**. In a cluster, validate each node serving the web interface and each target node separately. The status command checks the configuration and the proxy's view of the bundle. Test the API by opening the wizard before attempting a replacement.

### 4. Lab write policy

Plain `enable` allows inspection, simulation and status. For a **disposable test node only**, an administrator may use `disk-replace-wizard-plugin enable --lab-writes` once per boot. This local policy expires on reboot. Return to inspection with `disk-replace-wizard-plugin read-only`. Mode changes invalidate temporary plans. All disk confirmations remain in the modal.

Existing partitions, partition tables and filesystem signatures block a new replacement, including GPT/UFS. The wizard has no override for reusing such media. The demo includes a separate protected example. Cooperative file locks and repeated kernel availability checks cannot exclude arbitrary third-party writes or hardware removal. Keep other administrators and storage tasks off the test node.

### Safety changes in v1.1

The [audit register](docs/VALIDATION.md#v11-audit-disposition) records all 33 findings and outstanding integration gates. This beta requires a unique serial or WWN and a stable link for the destination and healthy members. A port alone supports inspection. For root mirrors install the matching initramfs tools before planning. Unsupported configurations fail closed.

A transient systemd service rechecks disk sequence and device numbers under a kernel device policy. This does not control firmware, external administrators, kernel-internal ZFS opens or physical hot swaps. Use an exclusive maintenance window. I/O from the launcher can differ from service I/O. Inspect the recorded service unit in the system journal if progress is unclear.

Before a boot refresh, the wizard saves private raw images of the registered peer ESPs under `/var/lib/disk-replace-wizard-esp/`. Allow space for every image plus 1 GiB of headroom. Restrict access, retain independent backups and manage retention. No automatic restore is attempted. Signed APT metadata expires after 90 days.

## Operate

A reused port can identify a current occupant without proving it is the failed member. Confirm the original ZFS GUID in that case. The server checks physical overlap with healthy members and repeats phase checks after acquiring cooperative locks. A refusal before submission is recorded separately from a lost reply. A reservation is local and cannot serialize external ZFS changes.

1. Open **Node → Disks → ZFS → Pool details**. Select the failed leaf and choose **Replace disk**. The labels follow the active language.
2. Inspect both disks and the healthy member. Choose the destination, then simulate. An empty signature scan cannot prove that the disk contains no valuable data.
3. Enter both identifiers and the exact pool/GUID phrase. Verify the planned destination again in the final prompt. The plan lasts ten minutes and the short-lived authorization lasts at most two minutes.
4. Follow the task and pool state. If the browser disconnects, inspect the task before retrying. Closing the window cannot cancel a submitted operation.
5. For a supported root mirror, wait for **ONLINE** and zero errors, then open **Status and boot**. Review the new ESP and confirm separately. Boot tools may synchronize other registered ESPs. Check the firmware boot order and test recovery before relying on redundancy.

### Recover a disconnected operation

Open **Status and boot** or run `disk-replace-wizard status rpool` with the affected pool name. Review the operation ID, pool, task UPID when available, last transition time and raw ZFS state. Elapsed time measures the age of a phase. The worker samples I/O for the writer and its visible Linux descendants at roughly five-second intervals. STALLED means no observed counter change for 120 seconds. Missing or stale samples show UNKNOWN. If the process tree is unavailable, PID I/O reports changes observed for the writer alone. The tree remains UNKNOWN and the idle timer resets. Short-lived children, kernel tasks and controller activity can be missed. During a long replacement submission the worker also samples read-only ZFS status. The Proxmox UPID is checked against the process start time. None of these diagnostics proves progress, stops a writer or authorizes a retry.

The journal distinguishes NOT_STARTED (a known launch refusal), STARTED, UNKNOWN (including lost communication) and EXITED with the exit code. A known refusal requires new approval. A nonzero writer exit blocks automatic recovery. A zero exit still requires phase-specific verification. Status can update the journal but cannot submit a disk write.

For an interrupted operation, after independent manual review and a new boot, the status dialog can offer CLOSE if it proves the original or replacement topology and finds no active writer. Confirm both identifiers and the exact phrase. For a kernel change, RENEW records fresh evidence with the old receipt retained and requires another independent boot. Both actions are journal-only. A missing proof, incomplete state or changed trust evidence requires investigation.

### What boot verification covers

The wizard lists the registered ESPs before confirmation. `proxmox-boot-tool init` may refresh all of them. Missing entries remain visible as unknown. Before GPT submission, the worker verifies every present registered ESP. It compares kernels and initrds against `/boot`, checks boot entries, and records SHA-256 digests in the private journal. It repeats these checks before boot writes and after initialization. Menu text can change during refresh, while protected binary drift blocks verification. Unsupported configurations can block a replacement before the first write.

- **BIOS** requires GRUB boot code indicators in the MBR, an EF02 core image with content, and the expected i386-pc modules. These are structural checks. Only a separate boot test exercises the installed code.
- **UEFI** requires `efibootmgr -v`, active BootOrder entries matching each ESP PARTUUID and loader path, and no pending BootNext. An existing fallback loader must match the checked binary. The wizard never edits firmware variables to pass a check.
- **GRUB** supports explicit entries and unambiguous static selection by index. Dynamic menu logic, saved defaults, submenus and unsupported generated configurations may be rejected. **systemd-boot** checks loader.conf, the entry set and recognized firmware entry overrides.
- **Secure Boot** requires the node's `sbverify` (sbsigntool), SetupMode off and independently provisioned signer certificates at `/etc/disk-replace-wizard/trust/{shim,grub,kernel}.pem`. Use root-owned directories and regular PEM files without group or other write access. Never derive trusted certificates from the disk being checked. Verification is against the configured certificates. Firmware trust stores, revocations and MOK policy still require platform testing. These optional tools and trust anchors are not installed by an upgrade.
- **Independent boot** remains an operator test. After a controlled lab boot using only the replacement as boot media, restore the healthy mirror and reopen **Status and boot**. A later operation in a different pool does not invalidate this receipt. The wizard requires a new boot session, matching identities, unchanged evidence, and BootCurrent on the new ESP for UEFI. Confirm both identifiers and the exact BOOT phrase only if the independent test succeeded. BIOS cannot prove disk selection to the OS. The wizard records the operator's statement and never initiates a reboot or offlines a member.

| Last known state | Next step |
| --- | --- |
| GPT_WRITING or GPT_VERIFIED | Verify partition identities and geometry. A fresh confirmation may submit the replacement only. |
| REPLACE_SUBMITTING or RESILVERING | Check the task and actual ZFS group. Never issue a second replacement on a timeout. |
| BOOT_PENDING | Confirm the new ESP only after the new member and all healthy peers are verified. |
| ESP_FORMATTING or ESP_FORMATTED | Verify the new FAT volume. A fresh confirmation can authorize the first `init` without formatting again. |
| BOOT_INITIALIZING | A submitted `init` cannot be repeated. The wizard checks the registry, pool, ESP and boot files without writing to disk. If verification fails, preserve the journal and investigate. After an init exit error, the ESP review action checks the existing result again with fresh confirmations and retains the original error. It cannot run init or format. A confirmed pre-launch refusal returns to ESP_FORMATTED. |
| NEEDS_REVIEW or LEGACY_REVIEW | Preserve all evidence. Resolve the cause with an independent console. Do not edit or remove the journal to unlock the wizard. |
| BOOT_VERIFIED | Logical checks passed. The independent test remains pending. Normal upgrades can proceed. |
| CLOSED_AFTER_REVIEW | A separate administrative acknowledgement ended the workflow. No storage operation was replayed and no boot success was inferred. |
| COMPLETE | Data verification finished, or a root-mirror test was explicitly confirmed. Historical v0.9 and earlier boot completions are labelled LEGACY_UNVERIFIED. |

Root-only records live under `/var/lib/disk-replace-wizard`. Plans and short-lived proofs live under `/run/disk-replace-wizard`. Preserve the journal across upgrades. SHA-256 detects accidental journal corruption. A privileged user can rewrite both a record and its checksum. The journal includes hardware identifiers and survives package removal. If the root filesystem is lost, the local journal can be lost with it. Export diagnostic evidence securely. Read the [validation scope](docs/VALIDATION.md). The [safety matrix](docs/VALIDATION.md#safety-matrix) maps seven invariants to their tests.

### Optional recovery snapshots

Mount a separate private filesystem at `/mnt/disk-replace-wizard-export` with root ownership, mode 0700 and hard link support. Then enable `systemctl enable --now disk-replace-wizard-export.timer` for periodic export or run `disk-replace-wizard-plugin export` once. The timer is off by default. It runs roughly once a minute and copies validated journal snapshots only. Separate storage can still share physical disks, so use independent storage for disaster recovery. Protect the volume and manage retention. Files contain hardware identifiers and paths. Keep them private. Snapshots are for manual review and never authorize replay.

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

Starting with 0.8, the package installs a dedicated APT configuration file. APT transactions that include standard `pve-manager_*.deb` or `proxmox-widget-toolkit_*.deb` filenames detach an active overlay and attempt to restore it after the transaction. This hook does not cover direct dpkg installs of vendor packages, renamed archives or a migration transaction started before the hook existed. Recheck compatibility after major PVE changes. Use these commands only to turn off the integration or diagnose services.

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

The [workflow](.github/workflows/build.yml) tests the main branch and pull requests, then builds and inspects the package. The badge tracks the main branch. A push of the exact beta tag to the original public repository publishes the verified package and checksum as a pre-release. Only the approved tag can use the archive signing environment. See [release operations](docs/PUBLISHING.md). The internal Debian version `1.1.0~beta` sorts before the stable version.

## License and branding

[Zero-Clause BSD](LICENSE) permits modification and redistribution, including commercial forks. The [branding grant](BRANDING.md) lets forks keep, change or remove the original project name and artwork. Third-party marks remain with their respective owners. This independent project is unaffiliated with the platform vendor.
