# Disk Replace Wizard v1.1.0-beta

**Disposable lab nodes only. Read-only by default.** GitHub releases v0.4.0-beta through v1.0.0-beta are preserved. APT retains the previous signed 0.6, 0.7, 0.8, 0.9 and 1.0 packages.

## Upgrade

With current package indexes, run `apt-get upgrade` during maintenance. The package automatically detaches the integration, checks compatibility, restores the interface and resets write permissions. Management services can restart. Pending work blocks upgrades, including dpkg's failed-upgrade fallback.

**Migration from 0.6 or 0.7** — older uninstall scripts discard the activation state. The first upgrade activates read-only on compatible nodes. To keep it disabled, create an empty root-owned `/etc/disk-replace-wizard.disabled` before upgrading. Subsequent disable commands persist the preference.

## Audit and recovery changes

- [Review all 33 findings](https://github.com/BanaipePT/disk-replace-wizard/blob/v1.1.0-beta/docs/VALIDATION.md#v11-audit-disposition). Several risks remain partially mitigated. Native PVE replacement and service lifecycle gates are outstanding.
- Limit block writes with a transient device-filtered service. Verify partition bindings, source GPT attributes, future partition signatures and larger disk geometry. Accept recognized OpenZFS data layouts. Port-only devices remain available for inspection.
- Back up registered peer ESPs locally before refresh. Check versioned kernel paths, ZFS initramfs contents, UEFI geometry and BIOS sector references. Dynamic GRUB menus remain outside the parser.
- Separate manual closure and evidence renewal from disk commands. An unrelated pool no longer hides a pending boot attestation.
- Preserve installation recovery markers across reboots. Check deployed module digests and service-specific route registration. APT metadata expires after 90 days.

## Boot verification and recovery

- The wizard checks present registered ESPs before and after the operation, tracks protected binaries, validates supported boot defaults, and checks BIOS evidence or UEFI boot entries. Secure Boot additionally requires independent signer certificates and sbverify. Unsupported setups stay blocked.
- BOOT_VERIFIED means logical checks passed. COMPLETE on a new root-mirror operation requires explicit operator confirmation of an independent boot after a new boot session. The wizard never forces a reboot. Historical boot completions stay distinguishable.
- A failed init can be reviewed without resubmitting a write. The original exit code remains available. The v2 journal reads old history. Do not downgrade against new records.
- Additional checks bind every mirror group, reject stale pool history and compare the selected disk through final approval. The [validation matrix](https://github.com/BanaipePT/disk-replace-wizard/blob/v1.1.0-beta/docs/VALIDATION.md) includes the four QEMU boot scenarios and the limits of virtual testing.
- CI tests upgrades from 0.6 through 0.9 with real APT and simulated PVE components. It checks automatic detachment and restoration during a combined manager, toolkit and wizard upgrade.
- The signed package is available through the [beta APT channel](https://banaipept.github.io/disk-replace-wizard/). The [Portuguese guide](https://github.com/BanaipePT/disk-replace-wizard/blob/v1.1.0-beta/GUIDE.pt-PT.md) and [README](https://github.com/BanaipePT/disk-replace-wizard/blob/v1.1.0-beta/README.md) cover setup, verification and upgrades.

## Verify the download

The archive key is scoped to the APT channel. The single-release key signs the embedded Debian origin signature, the complete .deb and SHA256SUMS. Check the release key against an independent fingerprint. The package version is 1.1.0~beta.

```sh
gh attestation verify disk-replace-wizard_1.1.0-beta_all.deb -R BanaipePT/disk-replace-wizard --source-ref refs/tags/v1.1.0-beta
```

Finish pending work before upgrading. External changes cannot be fully excluded and physical boot and replacement on real hardware remain unverified.
