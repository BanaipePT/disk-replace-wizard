# Validation scope for v1.0.0-beta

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
