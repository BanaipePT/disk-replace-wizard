# Beta channel operations

The release job runs for the exact authorized tag on the original public repository. Pull requests and branch builds use disposable test keys only. Approve a new version by reviewing its commit, updating the tag and package version in the workflow and scripts, and explicitly allowing its tag under the apt-beta and github-pages environments. Keep environment approvals scoped to reviewed release tags. Never move or replace a published tag.

The build creates a fresh OpenPGP signing key in a temporary directory, signs the three Debian ar payload members, appends the origin signature and signs the complete file and manifest. Only the public key, signatures, manifest and signed package leave the build job. The private key is destroyed. Publish a new version for any replacement build. Verify both the GitHub identity and the independent release fingerprint.

The separate archive signing identity is held only as a GitHub environment secret named DRW_APT_SIGNING_KEY. GitHub does not provide secret readback. Loss of that environment requires a new key and a separately verified client configuration. Distribute any key rotation before changing the repository. Never put signing credentials into artifacts, source files, command output or repository variables.

The Pages site is rebuilt from a fixed list of public files. It serves the current beta. Older releases stay on GitHub. The deployment checks a signed index and performs an isolated apt download against the public URL. A release upload and a Pages deployment are separate operations. If deployment fails, retry the failed job with the same tested package. Do not recreate the release or rerun a successful signing job.
