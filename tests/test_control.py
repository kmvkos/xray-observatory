import os,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/root/opt/lib/xray-status'))
import control as c

class ControlTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.old=(c.STATE,c.HISTORY,c.SNAPSHOTS,c.core.BASE,c.core.CONFIG_DIR)
        c.STATE=self.root/'state';c.HISTORY=c.STATE/'history';c.SNAPSHOTS=c.STATE/'snapshots';c.core.BASE=c.STATE;c.core.CONFIG_DIR=self.root/'configs';c.core.CONFIG_DIR.mkdir()
        c.init()
    def tearDown(self):
        c.STATE,c.HISTORY,c.SNAPSHOTS,c.core.BASE,c.core.CONFIG_DIR=self.old
        self.temp.cleanup()
    def test_history(self):
        with patch.object(c,'observations',return_value={'a':{'alive':True,'delay':20}}):c.collect()
        d=c.history(1,'a')
        self.assertEqual(d['nodes'][0]['uptime'],100)
        self.assertEqual(d['points'][0][1],20)
    def test_backup(self):
        c.write(c.core.CONFIG_DIR/'05_routing.json',{'routing':{}})
        n=c.saved_snapshot()
        self.assertEqual(c.load(c.snapshot_path(n)/'05_routing.json'),{'routing':{}})
        with self.assertRaises(ValueError):c.snapshot_path('../etc')
    def test_invalid_config_does_not_change_live(self):
        p=c.core.CONFIG_DIR/'05_routing.json';c.write(p,{'routing':{'old':1}})
        with patch.object(c.core,'xray_test',return_value=(False,'bad')):
            with self.assertRaises(ValueError):c.commit_configs({'05_routing.json':{'routing':{}}})
        self.assertEqual(c.load(p)['routing']['old'],1)
    def test_runtime_rollback(self):
        p=c.core.CONFIG_DIR/'05_routing.json';c.write(p,{'routing':{'old':1}})
        with patch.object(c.core,'xray_test',return_value=(True,'')),patch.object(c.core,'get_xray_pids',return_value={1}),patch.object(c.core,'restart_xkeen_verified',side_effect=[(False,'bad'),(True,'ok')]):
            with self.assertRaises(RuntimeError):c.commit_configs({'05_routing.json':{'routing':{}}})
        self.assertEqual(c.load(p)['routing']['old'],1)
    def test_token_required(self):
        with patch.object(c.core,'require_post_and_token',side_effect=PermissionError()):
            with self.assertRaises(PermissionError):c.dispatch({'action':'export'})
    def test_local_subscription_rejected(self):
        with self.assertRaises(ValueError):c.fetch_subscription('http://127.0.0.1')
    def test_jsonc_tunnels_and_costs(self):
        (c.core.CONFIG_DIR/'04_outbounds.json').write_text('{\n // XKeen comments\n "outbounds":[{"tag":"A","protocol":"vless","settings":{"vnext":[{"address":"example.invalid"}]}},],\n "note":"https://example.invalid/a/*b*/",\n}')
        (c.core.CONFIG_DIR/'05_routing.json').write_text('{/* routing */"routing":{"balancers":[{"tag":"b","strategy":{"type":"leastLoad","settings":{"costs":[{"match":"A","value":12}]}}}]}}')
        (c.core.CONFIG_DIR/'99_broken.json').write_text('{invalid')
        self.assertEqual(c.load(c.core.CONFIG_DIR/'04_outbounds.json')['note'],'https://example.invalid/a/*b*/')
        t=c.tunnel_info()
        self.assertEqual(t['outbounds'][0]['server'],'example.invalid')
        self.assertIn('99_broken.json',t['warnings'][0])
        with patch.object(c.core,'metrics_json',return_value={'observatory':{'A':{'alive':True,'delay':10}}}):
            self.assertEqual(c.metrics_data()['costs'][0]['value'],12)
    def test_flows_utc_ipv6_and_windows(self):
        p=self.root/'access.log';p.write_text('2026/12/23 15:00:00.123 from 10.1.1.2:3000 accepted tcp:example.invalid:443 [in -> A]\n2026/12/23 15:00:01 from tcp:[2001:db8::1]:4000 accepted udp:example.invalid:53 [in >> A]\n2026/12/23 14:50:00 from 10.1.1.3:5000 accepted tcp:example.invalid:443 [in -> B]\n')
        now=c.datetime.datetime(2026,12,23,15,0,20,tzinfo=c.datetime.timezone.utc).timestamp()
        with patch.object(c,'settings',return_value={'ACCESS_LOG':str(p)}),patch.object(c.time,'time',return_value=now):
            d=c.flow_data()
            self.assertEqual(d['counts']['A'],{'flows':2,'active_ips':2})
            self.assertEqual(len(d['clients']),2)
            self.assertEqual(len(c.flow_data(900)['clients']),3)
    def test_metrics_survive_bad_routing(self):
        (c.core.CONFIG_DIR/'05_routing.json').write_text('{bad')
        with patch.object(c.core,'metrics_json',return_value={'observatory':{'A':{'alive':True}}}):
            d=c.metrics_data()
            self.assertTrue(d['observatory']['A']['alive'])
            self.assertTrue(d['warnings'])
    def test_geo_server_dns_without_database(self):
        node={'outbounds':[{'tag':'A','server':'example.invalid'}]}
        with patch.object(c,'tunnel_info',return_value=node),patch.object(c.socket,'getaddrinfo',return_value=[(0,0,0,'',('192.0.2.1',0))]),patch.object(c.shutil,'which',return_value=None):
            d=c.geo('A')
            self.assertFalse(d['available'])
            self.assertEqual(d['ip'],'192.0.2.1')
    def test_geo_dns_error(self):
        with patch.object(c,'tunnel_info',return_value={'outbounds':[{'tag':'A','server':'example.invalid'}]}),patch.object(c.socket,'getaddrinfo',side_effect=OSError()):
            self.assertIsNone(c.geo('A')['ip'])
if __name__=='__main__':unittest.main()
