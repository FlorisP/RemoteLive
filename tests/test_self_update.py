import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from previews import github_apps as apps


class SelfUpdate(unittest.TestCase):
    def test_release_pin_and_offline_fallback(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(apps, 'root', Path(tmp)), \
                patch.object(apps, 'api') as api, patch('previews.updates.verify') as verify:
            config = apps.root/'config.json'
            config.write_text('{}')
            digest = hashlib.sha256(b'apk').hexdigest()
            (apps.root/(digest+'.apk')).write_bytes(b'apk')
            api.return_value = dict(assets=[dict(name='RemoteLive.apk', size=3, digest='sha256:'+digest)])
            verify.return_value = 11
            entry, = apps.sync()
            api.assert_called_once_with('RemoteLive', '/releases/latest')
            _, package, cert = verify.call_args.args
            self.assertEqual(package, 'nl.florisp.remotelive')
            pin = hashlib.sha256(f'{package}:{cert}'.encode()).hexdigest()
            src = Path(__file__).resolve().parents[1]/'App/android/app/src/main/kotlin/nl/florisp/remotelive'
            self.assertIn(f'"{pin}"', (src/'Updates.kt').read_text(encoding='utf8'))
            self.assertEqual(entry['version'], 11)
            self.assertEqual(json.loads(config.read_text()), {})
            api.side_effect = OSError()
            self.assertEqual(apps.sync(), [entry])
            (apps.root/(digest+'.apk')).unlink()
            self.assertEqual(apps.sync(), [])
