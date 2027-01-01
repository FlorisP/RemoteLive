"""Exercise the private restart loop with a disposable project and Unity stand-in."""
import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import host
import server as s
from pool import Pool, MIN_AVAILABLE


class Refresh(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for folder in ('Assets', 'Packages', 'ProjectSettings', 'cache'):
            (root/folder).mkdir()
        self.scene = root/'Assets/Test.unity'
        self.scene.touch()
        (root/'ProjectSettings/EditorBuildSettings.asset').write_text(
            '- enabled: 1\n  path: Assets/Test.unity\n')
        cache = root/'cache'
        self.pool = Pool(root, {'test': cache})
        self.enterContext(patch.multiple(host, ROOT=root, read_games=lambda: {}))
        self.enterContext(patch.multiple(s, ID='test', CACHE=cache, pool=self.pool,
            watch=True, game=None, viewer=None, revision=None, candidate=None,
            restarting=False, dirty=False, grace_until=0, play_task=None))
        self.ram = self.enterContext(patch('pool.available_ram', return_value=MIN_AVAILABLE))

    async def test_saved_files_only_while_running(self):
        self.scene.write_text('first')
        await s.check_changes()
        self.assertEqual(self.pool.state('test'), 'offline')
        s.game = Mock()
        s.revision = host.snapshot()
        self.pool.change('test', 'ready')
        (host.ROOT/'Assets/.git').mkdir()
        (host.ROOT/'Assets/.git/index').touch()
        self.assertEqual(host.snapshot(), s.revision)
        self.scene.with_suffix('.meta').touch()
        await s.check_changes()
        self.scene.write_text('second')
        await s.check_changes()
        self.assertFalse(s.dirty)
        self.ram.return_value = 0
        await s.check_changes()
        self.assertTrue(s.dirty)
        self.assertFalse(s.restarting)
        self.ram.return_value = MIN_AVAILABLE
        s.grace_until = float('inf')
        s.refresh_idle()
        self.assertFalse(s.restarting)
        s.grace_until = 0
        s.refresh_idle()
        self.assertTrue(s.restarting)
        self.assertEqual(self.pool.state('test'), 'updating')

    async def test_wait_for_player_then_reuse_slot(self):
        first, stopped, second, finish = [asyncio.Event() for _ in range(4)]
        async def unity():
            if not first.is_set():
                s.game = Mock()
                self.pool.change('test','playing')
                first.set()
                await stopped.wait()
            else:
                self.assertEqual(s.revision, host.snapshot())
                self.assertFalse((s.CACHE/'idle').exists())
                second.set()
                await finish.wait()
            return 0
        with patch.object(host, 'run', side_effect=unity) as run:
            s.viewer = Mock()
            s.start_play()
            await asyncio.wait_for(first.wait(), 3)
            self.scene.write_text('updated')
            await s.check_changes()
            await s.check_changes()
            self.assertEqual(self.pool.state('test'), 'pending')
            self.assertFalse((s.CACHE/'idle').exists())
            s.viewer = None
            self.pool.change('test','ready')
            s.refresh_idle()
            self.assertTrue((s.CACHE/'idle').exists())
            s.viewer = Mock()
            s.start_play()
            self.assertIsNone(s.game)
            self.assertEqual(self.pool.state('test'),'updating')
            stopped.set()
            await asyncio.wait_for(second.wait(), 3)
            finish.set()
            await s.play_task
            self.assertEqual(run.await_count, 2)
            self.assertEqual(self.pool.state('test'), 'cold')

    async def test_eviction_wins(self):
        self.pool.change('test','ready')
        self.pool.stop('test')
        self.assertFalse(self.pool.begin_update('test'))
        self.assertEqual(self.pool.state('test'),'stopping')
