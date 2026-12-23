# Safety and private reports

The wizard runs privileged operations. Treat a mismatch in identifiers, a stale plan, or an unexpected disk write as a reason to stop. After a partial failure, inspect the current pool and boot state before retrying. Do not remove the extension while a boot step is pending.

Keep security reports private. Use the repository's private reporting channel if available. If no channel exists, ask for a private contact without publishing sensitive details.

For ordinary bug reports, provide a software version, the affected step and a minimal reproduction with made-up identifiers. Remove hostnames, addresses, user names, disk paths, serial numbers, WWNs, pool and partition identifiers, session data and signed URLs. Check screenshots and archive metadata too.

The local system journal and task logs can contain operational identifiers. Never commit raw diagnostic output or generated copies of the running web interface.
