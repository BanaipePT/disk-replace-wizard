package DiskReplaceWizard::API;
# Loaded in the same class that registers the node's 'status' route.
use strict;
use warnings;
use JSON::PP ();
use PVE::Tools ();
use PVE::RPCEnvironment ();
use PVE::INotify ();
use PVE::JSONSchema ();

sub register_route {
    my ($class) = @_;
    my %props = map { $_ => {type=>'string', optional=>1, maxLength=>256} }
        qw(pool leaf dest tag choice token confirm source target ack lang proof);
    $class->register_method({
        name => 'diskreplacewizard',
        path => 'diskreplacewizard',
        method => 'POST',
        protected => 1,
        proxyto => 'node',
        permissions => { check => ['perm','/nodes/{node}', ['Sys.Modify']] },
        description => 'Disk replacement wizard for root on this node.',
        parameters => {
            additionalProperties => 0,
            properties => {
                node => PVE::JSONSchema::get_standard_option('pve-node'),
                op => { type=>'string', enum=>[qw(inventory plan authorize apply status boot attest recheck renew close)] },
                %props,
            },
        },
        returns => {type=>'string'},
        code => sub {
            my ($p)=@_;
            my $rpc=PVE::RPCEnvironment::get();
            my $user=$rpc->get_user();
            die "root\@pam only\n" unless $user eq 'root@pam';
            die "wrong node\n" unless $p->{node} eq PVE::INotify::nodename();
            die "reserved field\n" if exists $p->{_worker};
            my $exec=sub {
                my ($worker,$upid)=@_;
                my $input=JSON::PP::encode_json(defined($upid) ? {%$p,_worker=>$upid} : $p);
                my ($out,$err)=('','');
                my $ok=eval {
                    PVE::Tools::run_command(
                        ['/usr/bin/python3','-I','/usr/lib/disk-replace-wizard/replacement.py','api'],
                        input=>$input,
                        outfunc=>sub { if ($worker) { print "$_[0]\n"; } else { $out.=$_[0]; } },
                        errfunc=>sub { $err.="$_[0]\n"; },
                    );
                    1;
                };
                die ($err || "Disk Replace Wizard failed\n") unless $ok;
                return $out;
            };
            if ($p->{op} eq 'apply' || $p->{op} eq 'boot' || $p->{op} eq 'attest' || $p->{op} eq 'recheck' || $p->{op} eq 'renew' || $p->{op} eq 'close') {
                return $rpc->fork_worker('diskreplacewizard',undef,$user,sub { $exec->(1,$_[0]); });
            }
            return $exec->(0);
        },
    });
}
1;
