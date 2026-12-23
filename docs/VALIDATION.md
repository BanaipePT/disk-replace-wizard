# Validation scope for v1.1.0-beta

Use a disposable lab node only. The default installation permits inspection. Each release build runs the tests in a fresh environment. See the workflow for the exact revision and logs.

| Area | Automated evidence | Still needs a lab |
| --- | --- | --- |
| T01–T07 · persistence | Real temporary journals, failures immediately before rename and after rename before directory fsync, lost replies, corrupt or missing records, simulated loss of runtime state after 11 journal transitions and stale proofs | Power loss, filesystem faults, VM restart at each phase |
| T08–T13 · device selection | Synthetic cable swaps at three checkpoints, changed aliases, device numbers, disk sequence, busy partitions, reused bays, two candidate disks and read-only loop-device locks | Kernel reservations with real utilities, hot removal, full inactive control disk hashes |
| T14–T18 · pool | File-backed OpenZFS mirror, synthetic path and GUID trees, changed peers, nested replacement, pool changes during every reservation and final online state | Physical mirror and RAIDZ reconstruction, external maintenance |
| T19–T23 · boot | Simulated BIOS and UEFI, failed format or init, changed registries, mismatched kernel pairs, malformed loaders and changed binaries, no repeated format | Physical boot from each disk, Secure Boot, synchronization of other ESPs |
| T24–T26 · existing content | Synthetic UFS, mounts, protected filesystems, duplicate IDs and config references | Actual VM and container mappings, remote consumers and controller aliases |
| T27–T29 · concurrent use | Real file locks, busy status reads, simulated stalled I/O, fresh approvals and lost responses | Long-running tasks and service interruptions under load |
| T30–T32 · maintenance | Mocked services, overlay rollback, pending data operation and Debian archive inspection | Real install, upgrade, emergency detachment and removal on each PVE version |
| T33–T36 · interface | Perl route stubs, simulated Ext JS, 37 locales, wrong user, node and confirmation rejection | Actual PVE permissions, browser rendering, human translation review and hardware identification |

Run `bash testar.sh` for the Python, JavaScript and Perl suites. Run `bash scripts/test-images.sh` with gdisk, dosfstools and mtools installed. The latter creates temporary regular files, checks GPT cloning with fresh partition GUIDs, and compares binary files in a synthetic FAT image with reference files and rejects changed copies. It never mounts a filesystem or starts a VM. The boot files are placeholders. Run `bash scripts/package.sh` to build and inspect the archive without executing maintainer scripts.

On a dedicated node, record PVE, kernel, OpenZFS, utility and controller versions. Before and after each trial compare the complete contents of an unused control disk, the selected device paths, partition IDs and healthy-member sentinel files. Account for normal ZFS metadata changes and synchronization of registered ESPs. Interrupt each phase and inspect the journal from a second session. Reject any unexplained write, automatic destructive retry, silent loss of pending state or failed independent boot. Keep evidence containing hardware identifiers private.


## Publication checks

In hosted CI the lock test creates one private regular file, attaches it as a read-only loop device, and exercises the whole disk and partitions in a separate process. A raw read is possible during a cooperative reservation. A conflicting cooperative lock must fail. The separate scripts/test-zfs.sh job creates a disposable OpenZFS mirror with a temporary mount on fresh regular files. It changes member state between observations, verifies rejection of the stale topology, replaces a leaf by GUID, waits for cleanup and checks SHA-256 digests of data on the mirror and an unused control file. It takes the original healthy leaf offline to test reads from the replacement. This exercises the ZFS parser and CLI with file paths admitted by a test adapter. It does not exercise the entire PVE worker or actual device handoff.

The release job verifies the embedded origin signature with debsig-verify, checks detached signatures and requires rejection of the wrong fingerprint, a changed .deb and a changed manifest. An isolated APT test refreshes signed metadata, downloads the candidate and compares the entire file. A separate post-deployment check repeats this over HTTPS with the published deb822 source. The download checks install nothing. A separate offline Debian container runs real apt-get and dpkg with simulated PVE dependencies, service restarts and a proxy filesystem view. It checks automatic detachment before activation, an interrupted upgrade veto, reinstallation, disabled preference, read-only reset, UI toolkit transactions and removal. This is not a full Proxmox VM.

Tests for the fourth review also inject EMFILE and ENFILE before and after each writer launch, impose a low descriptor limit in a disposable process, compare synthetic EFI binaries and exercise journal exports. Four injected interruptions append markers to regular files representing the selected devices. SHA-256 checks ensure the protected fixtures stay unchanged during simulated recovery. In a real pool, normal metadata writes prevent expecting identical raw hashes on active members.

## Safety matrix

Use the tag and release package from the same build. All paths below are relative to that revision. Run `bash testar.sh` for the unit tests and inspect the tagged GitHub Actions run for the isolated integration tests.

| ID | Required behavior | Evidence and limits |
| --- | --- | --- |
| I1 | The destination must be physically distinct from every healthy member. | `tests/test_phase_safety.py` rejects healthy aliases, including during recovery. `tests/test_audit7.py` swaps devices before submission. Uncooperative external writers and hardware changes after the last check remain possible. |
| I2 | The old GUID must belong to the selected failed leaf in the planned pool. | `tests/test_core.py` checks the GUID and command arguments. `scripts/test-zfs.sh` checks the stale topology and a real file-backed replacement. |
| I3 | A hardware change invalidates authorization. | `tests/test_audit7.py` exercises SATA permutations and NVMe changes. `tests/test_recovery.py` covers reboot, identity and peer changes. Weak identity after reboot blocks recovery. |
| I4 | An unknown outcome cannot authorize a repeated write. | `tests/test_audit9.py` checks the journal, API, direct recovery and stale confirmation. `tests/ui.test.js` refuses contradictory authorizations. Only confirmed pre-submission refusal permits another attempt. A verified postcondition may allow the next distinct action. |
| I5 | Explicit formatting is restricted to the selected new ESP. | `tests/test_audit8.py` checks target paths and protected file hashes. `scripts/test-images.sh` checks the original GPT, reference ESP and control image. Proxmox initialization can synchronize all registered ESPs. |
| I6 | A boot operation requires successful boot checks before COMPLETE. | `tests/test_audit9.py` prevents direct completion at ZFS verification and rejects an altered initrd after interruption. `tests/test_audit8.py` covers invalid EFI files. Data-only operations have no boot step. Physical boot requires separate tests. |
| I7 | A lost worker or exit code alone cannot establish completion. | `tests/test_audit9.py` covers intent, interrupted worker, communication loss, nonzero exit and zero exit without verified effects at all four write phases. `tests/test_phase_safety.py` checks restart behavior. Real power loss remains a lab test. |

The combined upgrade test installs the prior signed package and synthetic vendor packages inside an offline Debian container. It checks a pending-operation veto, detachment before either vendor pre-install script, one return to the verified read-only interface and preservation of an explicitly disabled installation. Vendor fixtures are signed with an ephemeral test key and excluded from the published archive.

## v1.0 pre-production review

The firmware job boots an isolated GPT image under QEMU TCG with no network. SeaBIOS exercises installed GRUB, while fresh OVMF variables exercise systemd-boot, GRUB and signed shim with Secure Boot enabled. A Linux kernel and a temporary initramfs must run and report the expected mode on the serial console. The Secure Boot test checks the kernel's own enabled message. The job checks the real BIOS boot code indicators, modules and EFI structure. Its firmware and signed Ubuntu binaries differ from physical PVE hosts. These are independent boot-chain tests, separate from the file-backed OpenZFS test. They do not prove an end-to-end Proxmox replacement.

| Scenario | Automated check | Remaining evidence |
| --- | --- | --- |
| Late device change | `test_v1.py` removes the candidate, introduces duplicate serials or WWNs, changes GPT and moves a healthy alias at every final write check | Hot removal and hardware controller behavior |
| Pool identity | A second mirror loses or remaps a link or changes identity. Pool name reuse must not inherit a prior verification. | Multi-controller and RAIDZ lab trials |
| Wrong default or unhealthy reference | An invalid selected GRUB entry, missing reference kernel and post-refresh corruption must fail. Matching copies that both changed are rejected. | Vendor-generated menu variants and actual ESP refresh |
| Firmware | Bad EF02, mismatched PARTUUID, inactive BootOrder, wrong BootCurrent, missing trust and unsupported defaults must fail | Physical firmware, db/dbx, MOK, trust anchors and recovery console |
| Interrupted writes | Failure before and after submission, partial effects, lost replies and review after a failed init | Actual power loss and interrupted resilver on disposable devices |
| Confirmation and API | Changed path, WWN, protected list, serial, phrase or selection blocks submission. Separate review and attestation actions cannot issue a storage write. | Native UI across supported PVE releases |
| Maintenance | Signed 0.6, 0.7, 0.8 and 0.9 migrations, pending veto, combined package transaction and disabled preference | Each deployed PVE version and remote console recovery |

Record the host model, controller mode, PVE/kernel versions, firmware settings and recovery method before physical tests. Use only disposable disks with an independent backup and console. Test each member as the only available boot medium, verify the expected root and restored pool, and check control data. Never take a production mirror offline to run this checklist. Keep hardware identifiers and logs private.

## v1.1 audit disposition

The audit reviewed v1.0.0-beta at b3888f87. This register distinguishes code changes from operational evidence. **Partial** and **Open** remain release blockers for production. The public beta is for isolated evaluation.

| Finding | Disposition | Check and remaining limits |
|---|---|---|
| DRW-01 | Partial | writer_guard pins the approved block numbers and disk sequences inside a device-filtered service. test-locks swaps the alias before child open on two real read-only loops. A ZFS kernel reopen or hardware number reuse is outside that proof. |
| DRW-02 | Partial | Node lock, device locks, task inventory and a second check immediately before service launch. No global exclusion of unrelated storage managers. Require exclusive maintenance in the lab. |
| DRW-03 | Partial | Two identifiers, protected device inventory, future partition signature probes and physical confirmation. An empty probe does not establish ownership or detect all data. |
| DRW-04 | Changed | Match every healthy vdev to disk identity, PTUUID, partition GUID, geometry and filesystem identity at each boundary and final verification. |
| DRW-05 | Changed | Verify source GPT before and after backup. Compare partition attributes and sector bounds. Exercise a larger target and a residual signature with real gdisk and blkid. |
| DRW-06 | Partial | Lock registered peer ESPs during init, check space, retain private raw backups and compare content. A multi-ESP refresh is not atomic. Lab recovery from interrupted refresh remains open. |
| DRW-07 | Changed | Reject unsupported GRUB commands including unproven root selections. Match the actual selected paths in root or the versioned Proxmox directory. Dynamic menus may be refused. |
| DRW-08 | Partial | Reject discovered UKI and XBOOTLDR sources and ambiguous saved entries. Firmware auto-selection still requires a test boot. |
| DRW-09 | Partial | Check jump, core sector pointer and structural BIOS indicators. Exercise GRUB in QEMU. Only an independent boot exercises the replacement disk. |
| DRW-10 | Partial | Require globally unique ESP PARTUUID, partition number, offset and size, active path, and BootCurrent for UEFI attestation. Firmware fallback remains platform-specific. |
| DRW-11 | Partial | Real sbverify certificate positive and negative cases, pinned operator certificates and a Secure Boot guest. Actual firmware keys, revocation lists and MOK remain external. |
| DRW-12 | Partial | Verify init, zpool, ZFS scripts and matching modules using lsinitramfs in addition to binary equality. Root import is an independent lab gate. |
| DRW-13 | Changed | Permit disappearance after replacement of the positively identified failed drive. Reject a relocated identity or unexpected occupant. |
| DRW-14 | Partial | Explicit close after a new boot with validated original or replaced topology, dual identifiers, fresh proof and separate durable outcome. Unverifiable cases remain blocked. |
| DRW-15 | Changed | Confirm by operation ID and pool GUID independently of the global writer marker. Block another replacement on this pool while attestation is pending. |
| DRW-16 | Changed | Offer explicit renewal for revalidated kernel changes, retaining prior evidence. Require another independent boot. Do not silently accept platform drift. |
| DRW-17 | Changed | Record a human declaration separately from structural checks. BIOS disk selection remains an operator responsibility. |
| DRW-18 | Changed | Block port-only writes at planning. A unique WWN is accepted without a serial on a stable device link. |
| DRW-19 | Changed | Initialize an empty private journal directory after interrupted setup. Refuse nonempty unknown state. |
| DRW-20 | Partial | Bind a unique systemd service before launch. Check the service and cgroup before reconciliation. Exercise an independent filtered writer. Full worker-loss tests on PVE remain open. |
| DRW-21 | Changed | Show all protected groups, paths, serials and WWNs in the plan and status. |
| DRW-22 | Changed | Separate timestamped historical phase and current pool observation. |
| DRW-23 | Changed | A lost submit response opens a fresh status query. The original submit remains spent. |
| DRW-24 | Partial | Check local route, per-invocation registration receipts for both services and actual proxy overlay. An authenticated HTTPS request on PVE remains open. |
| DRW-25 | Changed | Atomic no-clobber publication of each synced drop-in and durable interrupted-install marker. Recover only recognized files. |
| DRW-26 | Changed | Persist maintenance separately from the journal, migrate previous markers, reconcile at startup for a configured package only. |
| DRW-27 | Partial | Safe manual closure can release a stale journal veto. A writer, invalid journal or unverified operation still vetoes affected upgrades. |
| DRW-28 | Changed | Check owner, permissions and installed module manifest including boot_safety and writer_guard. |
| DRW-29 | Changed | Signed Release expires after 90 days. Follow the renewal procedure in docs/PUBLISHING.md. |
| DRW-30 | Partial | Real partition images, signatures, loop devices, ZFS mirror, Linux boot guests and APT. PVE utilities and services still need a native integration run. |
| DRW-31 | Partial | Real delayed alias change between observation and guarded service open. Physical reattachment and ZFS reopen remain unproven. |
| DRW-32 | Open | No end-to-end installation of PVE 8/9 with a wizard-driven rpool replacement and independent reboot has been certified. |
| DRW-33 | Open | Real apt-get and dpkg in a disposable Debian container use simulated PVE components. Native PVE service upgrades remain unverified. |

### Independent integration gates

Use an isolated, disposable PVE VM with console access and synthetic disks for each supported firmware profile. Record PVE and OpenZFS versions, serials, pool GUID, boot ID, partition identities, sentinels and a digest of a fourth control disk. Exercise the installed plugin and actual root-only route. Replace a degraded mirror member, wait for resilver, confirm the ESP separately, power down, boot with only the replacement available, restore the peer and record independent confirmation. Verify sentinel reads, control digest, full identities, healthy ESP evidence and journal transitions. Repeat with interruptions and unconfirmed requests. Never accept an automatic retry of an uncertain command.

In separate snapshots, upgrade from each retained package with the overlay active and disabled. Include a joint pve-manager and toolkit upgrade and a reboot between detach and restore. Verify the real node API, browser, native service rollback, read-only reset, unchanged vendor files and persistent journal. Record command output and failures per platform before promoting beyond beta.
