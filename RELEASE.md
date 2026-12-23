# Disk Replace Wizard v0.4.0-beta

An independent server-side replacement assistant for the ZFS details window in Proxmox VE. Test on a disposable node with recoverable data. This is a pre-release.

* Inspect both disks, simulate a replacement and confirm the exact identifiers.
* Use the available WWN, member GUID or eligible path when a serial number is missing.
* Complete the separate boot confirmation on supported root mirrors.
* Diagnose a missing web overlay before the status command reports success.

## Assets

Download `disk-replace-wizard_0.4.0-beta_all.deb` and `SHA256SUMS` to an empty directory. The internal Debian version `0.4.0~beta` sorts before 0.4.0. The checksum verifies file integrity. The package is unsigned.

```sh
sha256sum -c SHA256SUMS &&
apt install ./disk-replace-wizard_0.4.0-beta_all.deb &&
disk-replace-wizard-plugin check
```

Finish pending operations and remove any previous edition first. Read the README before activating. Activation restarts management services and may disconnect web consoles. Automated tests cover simulated operations. Physical boot and replacement on real disks remain unverified.
