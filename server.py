"""Single-player, RemoteLive Play Mode session."""
import asyncio, re, secrets, struct, sys, time, subprocess
from fractions import Fraction
from pathlib import Path
import av
from aiohttp import web, WSMsgType
from aiortc import (RTCConfiguration, RTCIceServer, RTCPeerConnection,
                    RTCSessionDescription, VideoStreamTrack)
import host
from catalog import session_caches
from pool import Pool
from monitor import Monitor
import os

ROOT = host.ROOT
CACHE = host.CACHE
HTML = Path(__file__).with_name('player.html')
TOKEN = secrets.token_urlsafe(32)
KEY = secrets.token_hex(32)
game = viewer = None
origin = ''
auto = host.AI or '--auto' in sys.argv
suffix = ('/?auto#' if auto else '/#') + TOKEN
session = CACHE / ('phone-session.txt' if auto else 'session.txt')
link = CACHE / ('phone-link.txt' if auto else 'link.txt')
play_task = None
last_seen = 0
pool = Pool(Path(os.environ['LOCALAPPDATA'])/'RemoteLive',session_caches(host.GAMES))
ID = ('ai:' if host.AI else '') + host.ID
closing = False
watch = auto and '--private' in sys.argv and not host.AI
revision = monitor = None
dirty = restarting = False
grace_until = 0


def refresh_idle():
    global restarting, game
    if (dirty and game and not viewer and not closing and time.monotonic() >= grace_until
            and pool.begin_update(ID)):
        # Detach the old stream before another viewer can connect. Keep the slot.
        restarting = True
        game = None


async def check_changes():
    global dirty
    if not game or not monitor:
        return
    if not monitor.due():
        if monitor.failed or monitor.changed == monitor.checked:
            refresh_idle()
        return
    stream, source = game, monitor
    stamp = source.changed
    try:
        current = await asyncio.to_thread(host.snapshot)
    except (OSError, ValueError):
        source.retry = time.monotonic() + 10
        return
    if stream is not game or closing or source.changed != stamp:
        return
    source.checked = time.monotonic() if source.failed else stamp
    if dirty != (current != revision):
        dirty = current != revision
        if viewer:
            pool.change(ID,'pending' if dirty else 'playing')
    refresh_idle()


async def launch(warm=False):
    global revision, monitor, dirty, restarting
    result = 'cold'
    try:
        notified = False
        while (viewer or warm) and not closing:
            pool.caches.update(session_caches(host.read_games()))
            if pool.reserve(ID):
                break
            if not viewer:
                return
            if not notified:
                await viewer.ws.send_json({'queued':True})
                notified = True
            await asyncio.sleep(.5)
        if (not viewer and not warm) or closing:
            return
        if notified:
            await viewer.ws.send_json({'launching':True})
        while not closing:
            dirty = False
            try:
                if watch:
                    monitor = Monitor()
                    revision = await asyncio.to_thread(host.snapshot, monitor)
                    monitor.start()
                code = await host.run()
            finally:
                if monitor:
                    monitor.close()
                    monitor = None
            if code:
                raise RuntimeError(f'Unity exited with code {code}')
            if not restarting or closing:
                break
            (CACHE/'idle').unlink(missing_ok=True)
            restarting = False
    except Exception as exc:
        result = 'failed'
        print('Play Mode failed:', exc, flush=True)
        if viewer and not viewer.ws.closed:
            await viewer.ws.send_json({'failed': True})
    finally:
        revision = monitor = None
        dirty = restarting = False
        pool.change(ID,result)


def start_play():
    global play_task, last_seen
    last_seen = time.monotonic()
    if game:
        pool.change(ID,'pending' if dirty else 'playing')
    if not game and (not play_task or play_task.done()):
        play_task = asyncio.create_task(launch())


class Video(VideoStreamTrack):
    def __init__(self):
        super().__init__()
        self.pending = asyncio.Event()
        self.frame = None

    async def recv(self):
        await self.pending.wait()
        self.pending.clear()
        f = self.frame
        f.pts = int(time.monotonic() * 90000)
        f.time_base = Fraction(1, 90000)
        return f


class Player:
    def __init__(self, ws):
        self.ws = ws
        self.pc = RTCPeerConnection(RTCConfiguration(
            iceServers=[RTCIceServer('stun:stun.l.google.com:19302')]))
        self.video = Video()
        self.pc.addTrack(self.video)
        self.direct = False
        self.audio = False
        self.outstanding = 0
        self.jpeg = None
        self.encoder = None
        self.format = None
        self.sent = 0
        self.next_frame = 0
        self.channel = None
        self.last = -1
        self.answer = None
        self.relay_at = time.monotonic() + 18
        self.pc.on('datachannel', self.data)
        self.pc.on('connectionstatechange', self.state)
        self.closed = asyncio.Event()

    def state(self):
        print('WebRTC', self.pc.connectionState, flush=True)
        if self.pc.connectionState in ('closed', 'failed'):
            self.closed.set()

    def data(self, channel):
        self.channel = channel
        channel.on('message', self.touch)

    def touch(self, msg):
        if viewer is not self or not game or not isinstance(msg, str) or len(msg) > 100:
            return
        try:
            seq, phase, finger, x, y = map(int, msg.split(','))
        except ValueError:
            return
        if not (self.last < seq and 1 <= phase <= 4 and 1 <= finger <= 10
                and 0 <= x <= 65535 and 0 <= y <= 65535):
            return
        self.last = seq
        game.write(struct.pack('<BBHH', phase, finger, x, y))

    async def negotiate(self, sdp):
        try:
            await self.pc.setRemoteDescription(RTCSessionDescription(sdp, 'offer'))
            await self.pc.setLocalDescription(await self.pc.createAnswer())
            await self.ws.send_json({'answer': self.pc.localDescription.sdp})
            self.relay_at = time.monotonic() + 4
        except Exception as e:
            print('WebRTC fallback:', type(e).__name__, flush=True)
            self.relay_at = 0

    def encode(self, f):
        if self.format == 'h264':
            f = f.reformat(format='yuv420p')
            if not self.encoder or (self.encoder.width, self.encoder.height) != (f.width, f.height):
                c = self.encoder = av.CodecContext.create('libx264', 'w')
                c.width, c.height = f.width, f.height
                c.pix_fmt = 'yuv420p'
                c.time_base = Fraction(1, 30)
                c.framerate = Fraction(30)
                c.profile = 'Baseline'
                c.options = {'tune':'zerolatency','preset':'ultrafast','level':'3.1',
                             'x264-params':'keyint=60:scenecut=0:repeat-headers=1:crf=26:vbv-maxrate=850:vbv-bufsize=180'}
            f.pts = self.sent
            packet = self.encoder.encode(f)[0]
            return bytes([int(packet.is_keyframe)]) + bytes(packet)
        f = f.reformat(format='yuvj420p')
        if not self.jpeg or (self.jpeg.width, self.jpeg.height) != (f.width, f.height):
            self.jpeg = av.CodecContext.create('mjpeg', 'w')
            self.jpeg.width, self.jpeg.height = f.width, f.height
            self.jpeg.pix_fmt = 'yuvj420p'
            self.jpeg.time_base = Fraction(1, 60)
            self.jpeg.options = {'qmin': '7', 'qmax': '10'}
        return bytes(self.jpeg.encode(f)[0])

    async def send(self, f):
        if not self.ws.closed and not self.direct and self.outstanding < (4 if self.format == 'h264' else 2) and time.monotonic() >= max(self.relay_at, self.next_frame):
            self.next_frame = time.monotonic() + 0.029
            packet = await asyncio.to_thread(self.encode, f)
            self.sent += 1
            self.outstanding += 1
            await self.ws.send_bytes(packet)
        if self.pc.connectionState == 'connected':
            self.video.frame = f
            self.video.pending.set()


def signal(phase):
    if game:
        game.write(bytes([phase, 0, 0, 0, 0, 0]))


async def audio(reader):
    # A separate authenticated stream prevents audio writes from corrupting video frames.
    while True:
        count, rate = struct.unpack('<II', await reader.readexactly(8))
        if not (0 < count <= 16384 and 8000 <= rate <= 96000):
            return
        pcm = await reader.readexactly(count * 2)
        p = viewer
        if p and p.audio and game and not p.ws.closed:
            await p.ws.send_bytes(struct.pack('<4sI', b'PCM1', rate) + pcm)


async def editor(reader, writer):
    global game
    try:
        first = await asyncio.wait_for(reader.readexactly(1), 3)
        if first == b'A':
            if secrets.compare_digest(await asyncio.wait_for(reader.readexactly(64), 3), KEY.encode()):
                await audio(reader)
            return
        if not secrets.compare_digest(first + await asyncio.wait_for(reader.readexactly(63), 3), KEY.encode()) or game or restarting:
            return
        game = writer
        if auto:
            pool.change(ID,'playing' if viewer else 'ready')
        print('Unity connected', flush=True)
        if viewer:
            signal(5)
        while True:
            w, h = struct.unpack('<II', await reader.readexactly(8))
            if not (0 < w <= 1280 and 0 < h <= 1280 and w % 16 == h % 2 == 0):
                break
            raw = await reader.readexactly(w*h*4)
            if viewer:
                frame = av.VideoFrame(w, h, 'rgba')
                frame.planes[0].update(raw)
                try:
                    await viewer.send(frame)
                except ConnectionError:
                    pass
    except (asyncio.IncompleteReadError, ConnectionError, TimeoutError):
        pass
    finally:
        if game is writer:
            game = None
            if auto and play_task and not play_task.done():
                pool.change(ID,"stopping")
            if viewer and not viewer.ws.closed:
                await viewer.ws.send_json({'waiting': True})
        writer.close()


async def socket(request):
    global viewer, last_seen, grace_until
    quit_game = False
    if closing or request.headers.get('Origin') != origin:
        raise web.HTTPForbidden()
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=65536, compress=False)
    await ws.prepare(request)
    try:
        first = await ws.receive(timeout=15)
        if first.type != WSMsgType.TEXT or not secrets.compare_digest(first.data.encode(), TOKEN.encode()):
            return await reject(ws, 4001)
        if viewer:
            return await reject(ws, 4002)
        print('Player connected', flush=True)
        p = viewer = Player(ws)
        if auto:
            start_play()
        signal(5)
        await ws.send_json({'ready': True, 'waiting': not game, 'launching': auto and not game,
                            'updating': watch and pool.state(ID) == 'updating'})
        async for message in ws:
            if message.type != WSMsgType.TEXT:
                break
            data = message.data
            if data == 'quit':
                quit_game = True
                break
            if data in ('audio:on', 'audio:off'):
                p.audio = data == 'audio:on'
            elif data == 'ack':
                p.outstanding = max(0, p.outstanding - 1)
                if p.sent == 1 or p.sent % 150 == 0:
                    print('Video acknowledged', p.sent, flush=True)
            elif data in ('h264', 'jpeg') and p.format is None:
                p.format = data
                p.relay_at = 0
                print('Stream',data,flush=True)
            elif data in ('direct', 'relay'):
                p.direct = data == 'direct'
                print('Video',data,flush=True)
            elif data.startswith('offer:') and not p.answer:
                p.answer = asyncio.create_task(p.negotiate(data[6:]))
            elif data == 'ping':
                await ws.send_str('pong')
            else:
                p.touch(data)
    except (TimeoutError, ConnectionError):
        pass
    finally:
        if viewer and viewer.ws is ws:
            if not quit_game and p.pc.connectionState == 'connected':
                p.direct = True
                await p.closed.wait()
            viewer = None
            if auto:
                last_seen = time.monotonic()
                if game:
                    pool.change(ID,'ready')
                    grace_until = 0 if quit_game else last_seen + 8
                    refresh_idle()
            print('Player disconnected',flush=True)
            signal(0)
            if p.answer:
                p.answer.cancel()
            await p.pc.close()
    return ws


async def reject(ws, code):
    await ws.close(code=code)
    return ws


async def home(request):
    return web.Response(text=HTML.read_text(encoding='utf8'), content_type='text/html',
                        headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
                                 'Content-Security-Policy': "frame-ancestors 'none'; base-uri 'none'"})


async def keep_tunnel():
    global origin
    domain = re.compile(rb'https://[a-z0-9-]+(?:\.a)?\.free\.pinggy\.(?:link|net|online|io)')
    key = CACHE/'phone-key'
    if not key.exists():
        gen = await asyncio.create_subprocess_exec('ssh-keygen.exe','-q','-t','ed25519','-N','','-C','BobLive','-f',str(key),
            creationflags=subprocess.CREATE_NO_WINDOW)
        if await gen.wait():
            raise RuntimeError('Could not prepare tunnel key')
    while True:
        tunnel = None
        try:
            tunnel = await asyncio.create_subprocess_exec(
                'ssh.exe', '-F', 'NUL', '-T', '-o', 'BatchMode=yes', '-p','443','-o','IdentitiesOnly=yes','-i',str(key),'-o','ConnectTimeout=10',
                '-o', 'StrictHostKeyChecking=accept-new', '-o', 'UserKnownHostsFile=Library/BobLive/hosts',
                '-o', 'ServerAliveInterval=20', '-o', 'ExitOnForwardFailure=yes',
                '-R', '0:127.0.0.1:18764', 'anonymous@free.pinggy.io',
                stderr=asyncio.subprocess.STDOUT, stdout=asyncio.subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW)
            while True:
                line = await asyncio.wait_for(tunnel.stdout.readline(), 45 if not origin else None)
                if not line:
                    break
                found = domain.search(line)
                if found and not origin:
                    origin = found[0].decode()
                    link.write_text(origin+suffix)
                    print('Tunnel online',flush=True)
        except (OSError, TimeoutError) as e:
            print('Tunnel error',type(e).__name__,flush=True)
        finally:
            origin = ''
            link.unlink(missing_ok=True)
            if tunnel and tunnel.returncode is None:
                tunnel.terminate()
                await tunnel.wait()
        print('Reconnecting tunnel',flush=True)
        await asyncio.sleep(2)


async def main():
    global origin, last_seen, closing, play_task
    private = '--private' in sys.argv
    local = host.AI or private or '--local' in sys.argv
    app = web.Application()
    app.add_routes([web.get('/', home), web.get('/live', socket)])
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    port = 0 if host.AI else host.GAME["port"] if local else 18764
    site = web.TCPSite(runner, '127.0.0.1', port)
    await site.start()
    port = runner.addresses[0][1]
    bridge = await asyncio.start_server(editor, '127.0.0.1', 0)
    session.write_text(str(bridge.sockets[0].getsockname()[1])+'\n'+KEY)
    link.unlink(missing_ok=True)
    stop = CACHE/('phone-stop' if auto else 'stop')
    stop.unlink(missing_ok=True)
    if auto:
        pool.change(ID,'cold')
    if local:
        origin = f'http://127.0.0.1:{port}'
        link.write_text(origin+suffix)
        if host.AI:
            print(port,flush=True)
            sys.stdout=(CACHE/'private.log').open('a',buffering=1)
    task = None if local else asyncio.create_task(keep_tunnel())
    try:
        until = float('inf') if private else time.monotonic() + 4*3600
        # Restore only explicitly marked idle games after gateway maintenance.
        resume = CACHE/'resume-once'
        if watch and resume.exists():
            age = time.time() - resume.stat().st_mtime
            resume.unlink()
            if 0 <= age < 120:
                last_seen = time.monotonic()
                play_task = asyncio.create_task(launch(warm=True))
        if host.AI:last_seen=time.monotonic()
        while time.monotonic() < until and not stop.exists():
            if auto and viewer:
                last_seen = time.monotonic()
            elif host.AI:
                # A dropped browser can briefly reconnect without leaving an editor running.
                if time.monotonic()-last_seen > (8 if play_task else 90):break
            elif auto and game:
                pool.expire(ID, time.monotonic() - last_seen)
            if watch and game:
                await check_changes()
            await asyncio.sleep(1)
    finally:
        closing = True
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if host.AI:
            if play_task and not play_task.done():
                (CACHE/'idle').touch()
                if pool.state(ID) in ('starting','playing','ready'):pool.change(ID,'stopping')
                await play_task
        for file in (session, link):
            file.unlink(missing_ok=True)
        bridge.close()
        if game:
            game.close()
        current = viewer
        if current:
            await current.pc.close()
            await current.ws.close()
        await runner.cleanup()
        if auto:
            pool.change(ID,'offline')


if __name__ == '__main__':
    try:
        if host.AI:
            import msvcrt
            if CACHE.resolve()!=CACHE:raise RuntimeError('Redirected AI cache')
            CACHE.mkdir(parents=True,exist_ok=True)
            with (CACHE/'server.lock').open('a+b') as lock:
                try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
                except PermissionError:sys.exit('AI session already in use: '+host.ID)
                asyncio.run(main())
        else:
            asyncio.run(main())
    except KeyboardInterrupt:
        pass
