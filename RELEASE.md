# Disk Replace Wizard v0.6.0-beta

**Disposable lab nodes only. Read-only by default.** The previous v0.4.0-beta and v0.5.0-beta releases remain available.

- The original ZFS member GUID stays separate from a disk currently occupying the old bay. Server checks reject overlapping identities.
- GPT, ZFS replacement, ESP formatting and boot initialization all repeat validation under cooperative locks. A refusal before submission is tracked separately from an unknown write outcome.
- The status view reports observed process I/O and flags STALLED without killing or replaying writes. All 37 locale variants warn about undetected data.
- The signed package is available through the [beta APT channel](https://banaipept.github.io/disk-replace-wizard/). The [Portuguese guide](https://github.com/BanaipePT/disk-replace-wizard/blob/v0.6.0-beta/GUIDE.pt-PT.md) and [README](https://github.com/BanaipePT/disk-replace-wizard/blob/v0.6.0-beta/README.md) cover setup, verification and upgrades.

## Verify the download

The archive key is scoped to the APT channel. The single-release key signs the embedded Debian origin signature, the complete .deb and SHA256SUMS. Check the release key against an independent fingerprint. The package version is 0.6.0~beta.

```sh
gh attestation verify disk-replace-wizard_0.6.0-beta_all.deb -R BanaipePT/disk-replace-wizard --source-ref refs/tags/v0.6.0-beta
```

Finish pending work before upgrading. External changes cannot be fully excluded and physical boot and replacement on real hardware remain unverified.
