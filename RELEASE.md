# Disk Replace Wizard v0.8.0-beta

**Disposable lab nodes only. Read-only by default.** GitHub releases v0.4.0-beta through v0.7.0-beta are preserved. APT retains the previous signed 0.6 and 0.7 packages.

## Upgrade

With current package indexes, run `apt-get upgrade` during maintenance. The package automatically detaches the integration, checks compatibility, restores the interface and resets write permissions. Management services can restart. Pending work blocks upgrades, including dpkg's failed-upgrade fallback.

**Migration from 0.6 or 0.7** — older uninstall scripts discard the activation state. The first upgrade activates read-only on compatible nodes. To keep it disabled, create an empty root-owned `/etc/disk-replace-wizard.disabled` before upgrading. Subsequent disable commands persist the preference.

- A scoped APT hook suspends the overlay during standard PVE manager and widget-toolkit upgrades after the hook is installed.
- New checks cover descriptor exhaustion, PID reuse, EFI sections, entry points and byte comparison with the healthy ESP. Secure Boot trust and hardware boot remain unverified.
- Optional private export to a separate filesystem is documented in the guide.
- Tests use real apt-get and dpkg in an offline Debian container with simulated PVE services.

- The signed package is available through the [beta APT channel](https://banaipept.github.io/disk-replace-wizard/). The [Portuguese guide](https://github.com/BanaipePT/disk-replace-wizard/blob/v0.8.0-beta/GUIDE.pt-PT.md) and [README](https://github.com/BanaipePT/disk-replace-wizard/blob/v0.8.0-beta/README.md) cover setup, verification and upgrades.

## Verify the download

The archive key is scoped to the APT channel. The single-release key signs the embedded Debian origin signature, the complete .deb and SHA256SUMS. Check the release key against an independent fingerprint. The package version is 0.8.0~beta.

```sh
gh attestation verify disk-replace-wizard_0.8.0-beta_all.deb -R BanaipePT/disk-replace-wizard --source-ref refs/tags/v0.8.0-beta
```

Finish pending work before upgrading. External changes cannot be fully excluded and physical boot and replacement on real hardware remain unverified.
