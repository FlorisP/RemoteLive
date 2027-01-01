"""Per-viewer video encoding, WebRTC and touch input."""
import asyncio
from fractions import Fraction
import struct
import time

import av
from aiortc import (RTCConfiguration, RTCIceServer, RTCPeerConnection,
                    RTCSessionDescription, VideoStreamTrack)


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
    def __init__(self, ws, session):
        self.session = session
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
        self.session.log('WebRTC', self.pc.connectionState)
        if self.pc.connectionState in ('closed', 'failed'):
            self.closed.set()

    def data(self, channel):
        self.channel = channel
        channel.on('message', self.touch)

    def touch(self, msg):
        if self.session.viewer is not self or not self.session.game or not isinstance(msg, str) or len(msg) > 100:
            return
        try:
            seq, phase, finger, x, y = map(int, msg.split(','))
        except ValueError:
            return
        if not (self.last < seq and 1 <= phase <= 4 and 1 <= finger <= 10
                and 0 <= x <= 65535 and 0 <= y <= 65535):
            return
        self.last = seq
        self.session.game.write(struct.pack('<BBHH', phase, finger, x, y))

    async def negotiate(self, sdp):
        try:
            await self.pc.setRemoteDescription(RTCSessionDescription(sdp, 'offer'))
            await self.pc.setLocalDescription(await self.pc.createAnswer())
            await self.ws.send_json({'answer': self.pc.localDescription.sdp})
            self.relay_at = time.monotonic() + 4
        except Exception as e:
            self.session.log('WebRTC fallback:', type(e).__name__)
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
