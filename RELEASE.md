# Disk Replace Wizard v0.5.0-beta

**Lab pre-release. Read-only by default.** The previous v0.4.0-beta release remains available. Finish any old operations before upgrading. Inspect the node and both disk identities before enabling any write.

- A durable operation journal tracks GPT preparation, ZFS submission, resilvering and boot recovery. The status view works while a writer holds the lock.
- A new operation rejects existing partitions and signatures, including GPT/UFS. Each write rechecks device identity, topology, task activity and availability.
- Recovery requires fresh confirmations. A verified formatted ESP can proceed to initialization without reformatting. An unknown replacement outcome never triggers automatic resubmission.
- The 37 language variants now refer to both identifiers even when a serial is unavailable. The demo includes a protected UFS disk.
- Normal removal refuses pending operations. Emergency UI detachment preserves the journal.

See [installation and recovery](https://github.com/BanaipePT/disk-replace-wizard/blob/v0.5.0-beta/README.md) and [validation limits](https://github.com/BanaipePT/disk-replace-wizard/blob/v0.5.0-beta/docs/VALIDATION.md). Cooperative locking cannot exclude all external users of a device. No production qualification is claimed.

## Assets

Download `disk-replace-wizard_0.5.0-beta_all.deb` and `SHA256SUMS` to an empty directory. The internal Debian version `0.5.0~beta` sorts before 0.5.0. The checksum verifies file integrity. The package is unsigned.

```sh
sha256sum -c SHA256SUMS &&
apt install ./disk-replace-wizard_0.5.0-beta_all.deb &&
disk-replace-wizard-plugin check
```

Finish pending operations and remove any previous edition first. Read the README before activating. Activation restarts management services and may disconnect web consoles. Automated tests cover simulated operations. Physical boot and replacement on real disks remain unverified.
