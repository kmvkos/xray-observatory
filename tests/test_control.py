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
if __name__=='__main__':unittest.main()
