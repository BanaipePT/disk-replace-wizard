# Disk Replace Wizard v0.7.0-beta

**Disposable lab nodes only. Read-only by default.** Releases v0.4.0-beta through v0.6.0-beta remain on GitHub. The APT index retains v0.6.0-beta alongside the new candidate.

- Confirm which registered ESPs may be refreshed. The wizard checks UUID mappings, reported kernel versions, GRUB or systemd-boot entries, ZFS root, EFI headers and the full contents of kernel/initrd pairs.
- Writer launch refusals, lost communication and process exits are recorded separately. A failed exit requires manual review. Read-only status never replays storage commands.
- The monitor includes active descendants, Proxmox worker identity and sampled ZFS status during long submissions.
- Regression tests cover disk swaps, interrupted journal commits, changed boot files and a disposable file-backed OpenZFS mirror.

- The signed package is available through the [beta APT channel](https://banaipept.github.io/disk-replace-wizard/). The [Portuguese guide](https://github.com/BanaipePT/disk-replace-wizard/blob/v0.7.0-beta/GUIDE.pt-PT.md) and [README](https://github.com/BanaipePT/disk-replace-wizard/blob/v0.7.0-beta/README.md) cover setup, verification and upgrades.

## Verify the download

The archive key is scoped to the APT channel. The single-release key signs the embedded Debian origin signature, the complete .deb and SHA256SUMS. Check the release key against an independent fingerprint. The package version is 0.7.0~beta.

```sh
gh attestation verify disk-replace-wizard_0.7.0-beta_all.deb -R BanaipePT/disk-replace-wizard --source-ref refs/tags/v0.7.0-beta
```

Finish pending work before upgrading. External changes cannot be fully excluded and physical boot and replacement on real hardware remain unverified.
