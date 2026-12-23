# Disk Replace Wizard v1.0.0-beta

**Disposable lab nodes only. Read-only by default.** GitHub releases v0.4.0-beta through v0.8.0-beta are preserved. APT retains the previous signed 0.6, 0.7 and 0.8 packages.

## Upgrade

With current package indexes, run `apt-get upgrade` during maintenance. The package automatically detaches the integration, checks compatibility, restores the interface and resets write permissions. Management services can restart. Pending work blocks upgrades, including dpkg's failed-upgrade fallback.

**Migration from 0.6 or 0.7** — older uninstall scripts discard the activation state. The first upgrade activates read-only on compatible nodes. To keep it disabled, create an empty root-owned `/etc/disk-replace-wizard.disabled` before upgrading. Subsequent disable commands persist the preference.

## Recovery and maintenance

- A lost reply during boot initialization no longer offers another `init`. The API, UI and journal prevent resubmission. A proven launch refusal allows a fresh confirmation. Inspect pending work before upgrading from an earlier release.
- The status view distinguishes process-only I/O from full monitoring and clears stale command results after successful reconciliation.
- The [safety matrix](https://github.com/BanaipePT/disk-replace-wizard/blob/v1.0.0-beta/docs/VALIDATION.md#safety-matrix) covers seven invariants. Tests inject interruptions at each write stage and compare protected images.
- The APT suite includes a combined upgrade of the signed 0.8 package, a simulated PVE manager and widget toolkit. Starting with 0.8, the hook handles standard vendor package names through APT. Direct dpkg changes and renamed vendor archives are outside its scope.
- The signed package is available through the [beta APT channel](https://banaipept.github.io/disk-replace-wizard/). The [Portuguese guide](https://github.com/BanaipePT/disk-replace-wizard/blob/v1.0.0-beta/GUIDE.pt-PT.md) and [README](https://github.com/BanaipePT/disk-replace-wizard/blob/v1.0.0-beta/README.md) cover setup, verification and upgrades.

## Verify the download

The archive key is scoped to the APT channel. The single-release key signs the embedded Debian origin signature, the complete .deb and SHA256SUMS. Check the release key against an independent fingerprint. The package version is 1.0.0~beta.

```sh
gh attestation verify disk-replace-wizard_1.0.0-beta_all.deb -R BanaipePT/disk-replace-wizard --source-ref refs/tags/v1.0.0-beta
```

Finish pending work before upgrading. External changes cannot be fully excluded and physical boot and replacement on real hardware remain unverified.
