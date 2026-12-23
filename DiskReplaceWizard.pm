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
        # Only the actual systemd invocation can satisfy the runtime check.
        if ($0 =~ m{^/usr/bin/(pvedaemon|pveproxy)$}) {
            my $service = $1;
            my ($id) = ($ENV{INVOCATION_ID} // '') =~ /^([0-9a-f]{32})$/;
            die "Missing invocation ID" unless $id;
            my $dir='/run/disk-replace-wizard';
            mkdir($dir,0700) unless -d $dir;
            die "Invalid runtime directory" if -l $dir || !-d $dir || (stat($dir))[4] != 0 || ((stat($dir))[2] & 0077);
            my $proof="$dir/route-$service-$id";
            open(my $fh,'>',"$proof.tmp-$$") or die $!;
            print $fh "diskreplacewizard\n" or die $!;
            close($fh) or die $!;
            rename("$proof.tmp-$$",$proof) or die $!;
        }
        1;
    };
    if (!$ok) {
        my $failure = $@ || 'registration failed';
        warn "Disk Replace Wizard: $failure\n";
        exit(1) if $0 eq '/usr/bin/pvesh';
    }
}
1;
