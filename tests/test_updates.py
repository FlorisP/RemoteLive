import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from previews import updates


class IndexTests(unittest.TestCase):
    def test_change_and_rejection(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            apk=base/'Game/Build/Android/Game.apk'
            (base/'allow-local-tests').touch()
            apk.parent.mkdir(parents=True)
            apk.write_bytes(b'old')
            with patch.object(updates,'RUNTIME',base),patch.object(updates,'ROOT',base), patch.object(updates,'INDEX',base/'index.json'), patch.object(updates,'builds',return_value=[('Game','com.tanoshimobile.game',apk)]),patch.object(updates,'verify',side_effect=[1,2,ValueError()]) as verify, patch.object(updates.logging,'exception'):
                self.assertEqual(updates.scan()[0]['version'],1)
                updates.scan()
                self.assertEqual(verify.call_count,1)
                apk.write_bytes(b'new build')
                entry=updates.scan()[0]
                self.assertEqual(entry['version'],2)
                self.assertEqual(entry['hash'],hashlib.sha256(b'new build').hexdigest())
                apk.write_bytes(b'untrusted')
                apk.touch()
                if apk.stat().st_mtime_ns==entry['stamp']:
                    apk.write_bytes(b'unknown signature')
                self.assertEqual(updates.scan(),[])

    def test_retired_package_is_not_relabelled_or_reverified(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base/'allow-local-tests').touch()
            apk = base/'Game/Build/Android/Game.apk'
            apk.parent.mkdir(parents=True)
            apk.write_bytes(b'old')
            builds = [('Game','com.tanoshimobile.game',apk)]
            with patch.multiple(updates, RUNTIME=base, ROOT=base, INDEX=base/'updates.json'), \
                    patch.object(updates,'builds',return_value=builds), \
                    patch.object(updates,'verify',return_value=2) as verify:
                import json
                updates.INDEX.write_text(json.dumps([dict(id='old.example.game',path=str(apk),
                    stamp=apk.stat().st_mtime_ns,size=3)]))
                self.assertEqual(updates.scan(), [])
                self.assertEqual(updates.scan(), [])
                verify.assert_not_called()
                apk.write_bytes(b'replacement')
                self.assertEqual(updates.scan()[0]['id'], 'com.tanoshimobile.game')
                verify.assert_called_once_with(apk, 'com.tanoshimobile.game')

    def test_only_matching_receipt_by_default(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            log=base/'Party Bobs/Build/ApkAutomation/build.log'
            log.parent.mkdir(parents=True)
            log.write_text('Ready https://github.com/FlorisP/PartyBobs/releases/tag/android-build-123 sha256:abcd')
            with patch.object(updates,'RUNTIME',base),patch.object(updates,'ROOT',base):
                entry=dict(id='com.tanoshimobile.partybobs',path='PartyBobs-123.apk',hash='abcd')
                self.assertTrue(updates.permitted(entry))
                self.assertFalse(updates.permitted(dict(entry,hash='other')))
                self.assertFalse(updates.permitted(dict(entry,id='com.tanoshimobile.game')))

    def test_bad_signer_and_package(self):
        with patch.object(updates,'command',side_effect=['bad','Signer #1 certificate SHA-256 digest: '+updates.SIGNER,"package: name='other' versionCode='1'"]):
            for _ in range(2):
                with self.assertRaises(ValueError):
                    updates.verify('file','com.tanoshimobile.game')
