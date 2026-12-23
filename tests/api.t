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
  sub fork_worker {
    my $sink;
    open my $fh,'>',\$sink or die;
    local *STDOUT=$fh;
    $_[4]->('UPID:lab-01:mock:');
    return 'UPID_mock';
  }
}
{ package PVE::Tools;
  our $received;
  sub run_command {
    my ($args,%opts)=@_;
    die unless @$args==4 && $args->[0] eq '/usr/bin/python3' && $args->[3] eq 'api';
    $received=JSON::PP::decode_json($opts{input});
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
is($go->({node=>'lab-01',op=>'apply'}),'UPID_mock','worker launched');
is($PVE::Tools::received->{_worker},'UPID:lab-01:mock:','server UPID passed to journal');
ok(!exists $m->{parameters}->{properties}->{_worker},'UPID outside client schema');
eval {$go->({%$req,_worker=>'UPID:other:'})}; like($@,qr/reserved/,'reject external UPID');
for my $op (qw(attest recheck renew close)) {
    is($go->({node=>'lab-01',op=>$op}),'UPID_mock','async '.$op);
    local $PVE::RPCEnvironment::user='user@pve';
    eval {$go->({node=>'lab-01',op=>$op})}; like($@,qr/root\@pam only/,'denied '.$op);
}
done_testing();
