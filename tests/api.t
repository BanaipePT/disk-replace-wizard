use strict;
use warnings;
use Test::More;
use FindBin;
BEGIN {
    $INC{"PVE/$_.pm"}=1 for qw(Tools RPCEnvironment INotify JSONSchema);
}
{ package PVE::JSONSchema; sub get_standard_option { return {type=>'string'} } }
{ package PVE::INotify; sub nodename {return 'lab-01'} }
{ package PVE::RPCEnvironment;
  our $user='root@pam'; sub get {return bless {},__PACKAGE__} sub get_user {return $user}
  sub fork_worker {return 'UPID_mock'}
}
{ package PVE::Tools;
  sub run_command {
    my ($args,%opts)=@_;
    die unless @$args==4 && $args->[0] eq '/usr/bin/python3' && $args->[3] eq 'api';
    $opts{outfunc}->($opts{input});
  }
}
{ package FakeNode; our $m; sub register_method {$m=$_[1]} }
require "$FindBin::Bin/../api.pl";
DiskReplaceWizard::API::register_route('FakeNode');
my $m=$FakeNode::m;
is($m->{path},'diskreplacewizard','route matches UI');
is($m->{method},'POST','POST');
ok($m->{protected},'PVE protected worker');
is($m->{proxyto},'node','node route');
is($m->{parameters}->{additionalProperties},0,'closed schema');
is($m->{permissions}->{check}->[2]->[0],'Sys.Modify','PVE access');
my $go=$m->{code};
my $req={node=>'lab-01',op=>'inventory'};
is_deeply(JSON::PP::decode_json($go->($req)),$req,'input via stdin');
is($go->({node=>'lab-01',op=>'apply'}),'UPID_mock','async task');
eval {$go->({node=>'lab-02',op=>'plan'})}; like($@,qr/wrong node/,'wrong node');
for ('root@pam!api','user@pve','guest@pam') {
  local $PVE::RPCEnvironment::user=$_;
  eval {$go->($req)}; like($@,qr/root\@pam only/,'denied '.$_);
}
is($go->({node=>'lab-01',op=>'boot'}),'UPID_mock','async boot');
for my $op (qw(authorize status)) { my $q={node=>'lab-01',op=>$op}; is_deeply(JSON::PP::decode_json($go->($q)),$q,$op); }
done_testing();
