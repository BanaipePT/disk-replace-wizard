package DiskReplaceWizard;
use strict;
use warnings;
# This module is loaded only for the two systemd services and the local probe.
# The vendor Perl files and @INC resolution for PVE modules remain unchanged.
INIT {
    my $ok = eval {
        require PVE::API2::Nodes;
        require '/usr/lib/disk-replace-wizard/api.pl';
        DiskReplaceWizard::API::register_route('PVE::API2::Nodes::Nodeinfo');
        1;
    };
    if (!$ok) {
        my $failure = $@ || 'registration failed';
        warn "Disk Replace Wizard: $failure\n";
        exit(1) if $0 eq '/usr/bin/pvesh';
    }
}
1;
