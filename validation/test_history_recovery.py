"""Recovery regression tests use synthetic databases only, never personal history."""
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from vdict import history_recovery as recovery
from vdict.storage import History

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)

    def database(self, name='source.sqlite3', long=False):
        path=self.root/name;con=sqlite3.connect(path);con.executescript(recovery.SCHEMA)
        row={'id':'s1','created':time.time(),'text':'synthetic '+('x'*15000 if long else 'body')}
        con.execute('INSERT INTO sessions VALUES(?,?,?)',(row['id'],row['created'],json.dumps(row)))
        con.commit();con.close();return path,row

    def test_new_database_preserves_source_and_deduplicates_export(self):
        source,row=self.database();before=source.read_bytes();export=self.root/'export.json'
        export.write_text(json.dumps([row,{**row,'id':'s2','text':'older export'}]),encoding='utf-8')
        result=recovery.recover(source,self.root/'new.sqlite3',[export])
        self.assertEqual(result['recovered']['sessions'],2);self.assertEqual(source.read_bytes(),before)
        self.assertIsNone(result['lost']['sessions']);self.assertEqual(result['origins'][1]['added'],1)

    def test_leaf_salvage_recovers_overflow_without_sqlite_index(self):
        source,row=self.database(long=True)
        rows=[values for table,values,page in recovery.leaf_rows(source) if table=='sessions']
        self.assertEqual(len(rows),1);self.assertEqual(json.loads(rows[0][-1]),row)
        raw=bytearray(source.read_bytes());raw[100]=0  # break schema access, retain real leaf records
        source.write_bytes(raw)
        result=recovery.recover(source,self.root/'new.sqlite3')
        self.assertEqual(result['recovered']['sessions'],1);self.assertEqual(result['quick_check'],'ok')

    def test_recovery_refuses_overwrite_and_does_not_invent_trace(self):
        source,row=self.database()
        with self.assertRaises(FileExistsError): recovery.recover(source,source)
        result=recovery.recover(source,self.root/'new.sqlite3')
        con=sqlite3.connect(result['target']);saved=json.loads(con.execute('SELECT data FROM sessions').fetchone()[0]);con.close()
        self.assertNotIn('delivery',saved);self.assertNotIn('request_payload',saved)
        self.assertFalse(recovery.valid_row('sessions',('other',row['created'],json.dumps(row))))

    def test_restore_rejects_live_core_before_touching_database(self):
        source,row=self.database();lease=SimpleNamespace(existing=True,close=lambda:None)
        with patch('vdict.native.SingleInstance',return_value=lease):
            with self.assertRaises(ValueError): recovery.restore(source,self.root)
        self.assertFalse((self.root/'backups').exists())

    def test_restore_preserves_damaged_original_and_sidecars(self):
        source,row=self.database();target=self.root/'history.sqlite3';target.write_bytes(b'damaged original')
        Path(str(target)+'-wal').write_bytes(b'preserve WAL')
        lease=SimpleNamespace(existing=False,close=lambda:None)
        with patch('vdict.native.SingleInstance',return_value=lease): result=recovery.restore(source,self.root)
        self.assertEqual((Path(result['backup'])/'history.sqlite3').read_bytes(),b'damaged original')
        self.assertEqual((Path(result['backup'])/'history.sqlite3-wal').read_bytes(),b'preserve WAL')
        con=sqlite3.connect(target);self.assertEqual(con.execute('PRAGMA integrity_check').fetchone()[0],'ok');con.close()

    def test_corrupt_history_emergency_saves_and_disabled_history_does_not(self):
        path=self.root/'history.sqlite3';path.write_bytes(b'bad');before=path.read_bytes()
        history=History(self.root,purge_on_open=False);self.addCleanup(history.close)
        item={'id':'new','created':time.time(),'text':'saved locally'};history.put(item)
        self.assertEqual(history.status()['state'],'corrupt')
        saved=list((self.root/'history-pending').glob('sessions-*.json'));self.assertEqual(len(saved),1)
        self.assertEqual(json.loads(saved[0].read_text())['data'],item)
        history.enabled=False;history.put({**item,'id':'disabled'})
        self.assertEqual(len(list((self.root/'history-pending').glob('sessions-*.json'))),1)
        self.assertEqual(path.read_bytes(),before)

    def test_emergency_usage_never_copies_transcript_or_credentials(self):
        (self.root/'history.sqlite3').write_bytes(b'bad');history=History(self.root,purge_on_open=False);self.addCleanup(history.close)
        history.call({'id':'call','text':'secret body','api_key':'never save','model':'fixture'})
        saved=json.loads(next((self.root/'history-pending').glob('calls-*.json')).read_text())['data']
        self.assertNotIn('text',saved);self.assertNotIn('api_key',saved);self.assertEqual(saved['model'],'fixture')

    def test_icon_contains_independent_small_and_high_dpi_frames(self):
        from vdict.brand_assets import build,SIZES
        from PIL import Image
        build(self.root);folder=self.root/'desktop/assets'
        with Image.open(folder/'icon.png') as png: self.assertEqual(png.size,(1024,1024))
        with Image.open(folder/'icon.ico') as ico:
            self.assertEqual(ico.info['sizes'],{(s,s) for s in SIZES})
            small=ico.ico.getimage((16,16));self.assertEqual(small.getpixel((0,0))[3],0)

if __name__=='__main__': unittest.main()
