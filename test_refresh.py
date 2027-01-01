"""Exercise the private restart loop with a disposable project and Unity stand-in."""
import asyncio
import _winapi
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
        self.pool = Pool(cache, {'test': cache})
        self.enterContext(patch.multiple(host, ROOT=root, read_games=lambda: {}))
        self.enterContext(patch.multiple(s, ID='test', CACHE=cache, pool=self.pool,
            watch=True, game=None, viewer=None, revision=None, monitor=None,
            restarting=False, dirty=False, grace_until=0, play_task=None))
        self.ram = self.enterContext(patch('pool.available_ram', return_value=MIN_AVAILABLE))

    def listen(self):
        s.monitor = s.Monitor()
        self.addCleanup(s.monitor.close)
        s.revision = host.snapshot(s.monitor)
        s.monitor.start()
        self.assertFalse(s.monitor.failed)

    async def wait_for_event(self):
        for _ in range(100):
            if s.monitor.changed != s.monitor.checked:
                return
            await asyncio.sleep(.01)
        self.fail('No Windows notification')

    async def test_quiet_and_burst(self):
        s.game = s.viewer = Mock()
        self.listen()
        (s.CACHE/'play.log').write_text('streaming')
        await asyncio.sleep(.05)
        self.assertIsNone(s.monitor.changed)
        with patch.object(host, 'snapshot', wraps=host.snapshot) as scan:
            for _ in range(10):
                await s.check_changes()
            scan.assert_not_called()
            self.scene.write_text('first')
            self.scene.write_text('second')
            await self.wait_for_event()
            await s.check_changes()
            scan.assert_not_called()
            await asyncio.sleep(2.1)
            await s.check_changes()
            await s.check_changes()
            scan.assert_called_once()
            self.assertTrue(s.dirty)

    async def test_shared_script_junction_and_cleanup(self):
        shared = host.ROOT/'shared'
        shared.mkdir()
        _winapi.CreateJunction(str(shared), str(host.ROOT/'Assets/+UnityScripts'))
        s.game = s.viewer = Mock()
        self.listen()
        self.assertIn((shared.resolve(), True), s.monitor.handles)
        (shared/'Shared.cs').write_text('class Shared {}')
        await self.wait_for_event()
        await asyncio.sleep(.05)
        with patch('monitor.QUIET', 0):
            await s.check_changes()
        self.assertTrue(s.dirty)

    async def test_saved_files_only_while_running(self):
        self.scene.write_text('first')
        await s.check_changes()
        self.assertEqual(self.pool.state('test'), 'offline')
        s.game = Mock()
        self.listen()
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
        await self.wait_for_event()
        await asyncio.sleep(.05)
        with patch('monitor.QUIET', 0):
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
            listener = s.monitor.thread
            self.scene.write_text('updated')
            await self.wait_for_event()
            await asyncio.sleep(.05)
            with patch('monitor.QUIET', 0):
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
            self.assertFalse(listener.is_alive())
            self.assertIsNone(s.monitor)
            self.assertEqual(run.await_count, 2)
            self.assertEqual(self.pool.state('test'), 'cold')

    async def test_eviction_wins(self):
        self.pool.change('test','ready')
        self.pool.stop('test')
        self.assertFalse(self.pool.begin_update('test'))
        self.assertEqual(self.pool.state('test'),'stopping')
