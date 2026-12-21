"""HEVC/H.264 video playback for HEIC Viewer (decoded by the bundled FFmpeg)."""
import collections
import threading
import time

import av

try:
    import sounddevice as sd
except Exception:  # no audio library / no PortAudio: play video silently
    sd = None


class VideoPlayer:
    """Decodes a video on a background thread; audio drives the clock when present."""

    RATE = 48000

    def __init__(self, path, target):
        self.container = av.open(path)
        self.vs = self.container.streams.video[0]
        self.vs.codec_context.thread_type = "AUTO"
        self.duration = (self.container.duration / av.time_base if self.container.duration
                         else float(self.vs.duration * self.vs.time_base) if self.vs.duration else 0.0)
        self.target = target
        self.user_rot = 0
        self.lock = threading.RLock()
        self.frames = collections.deque()      # (time, PIL image)
        self.audio = collections.deque()       # int16 arrays shaped (n, 2)
        self.audio_pos = self.buffered = self.played = 0
        self.base, self.wall0, self.paused_at = 0.0, time.perf_counter(), 0.0
        self.paused = self.eof = self.ended = self.muted = self.stop = False
        self.gen, self.seek_target, self.skip_before = 0, None, -1.0
        self.need_first = True
        self.last_img = None
        self.error = None

        self.stream = None
        self.as_ = self.container.streams.audio[0] if self.container.streams.audio else None
        if self.as_ is not None and sd is not None:
            try:
                self.stream = sd.OutputStream(samplerate=self.RATE, channels=2, dtype="int16",
                                              callback=self._audio_cb)
            except Exception:
                self.stream = None
        if self.stream is None:
            self.as_ = None                     # nobody would consume the audio
        self.thread = threading.Thread(target=self._decode, daemon=True)
        self.thread.start()
        if self.stream is not None:
            self.stream.start()

    # ---- clock ----
    def clock(self):
        with self.lock:
            if self.stream is not None:
                return self.base + self.played / self.RATE - self.stream.latency
            if self.paused:
                return self.paused_at
            return self.base + time.perf_counter() - self.wall0

    def set_paused(self, p):
        with self.lock:
            if p == self.paused:
                return
            if self.stream is None:
                if p:
                    self.paused_at = self.clock()
                else:
                    self.base, self.wall0 = self.paused_at, time.perf_counter()
            self.paused = p

    def seek(self, t):
        if self.duration:
            t = min(t, max(0.0, self.duration - 0.05))
        t = max(0.0, t)
        with self.lock:
            self.gen += 1
            self.seek_target = self.skip_before = t
            self.frames.clear(); self.audio.clear()
            self.audio_pos = self.buffered = self.played = 0
            self.eof = self.ended = False
            self.base, self.wall0, self.paused_at = t, time.perf_counter(), t
            self.need_first = True

    # ---- audio ----
    def _audio_cb(self, out, frames, _time, _status):
        n = 0
        with self.lock:
            if not self.paused:
                while n < frames and self.audio:
                    chunk = self.audio[0]
                    take = min(frames - n, len(chunk) - self.audio_pos)
                    out[n:n + take] = chunk[self.audio_pos:self.audio_pos + take]
                    n += take
                    self.audio_pos += take
                    self.buffered -= take
                    if self.audio_pos >= len(chunk):
                        self.audio.popleft()
                        self.audio_pos = 0
                self.played += n
                if n < frames and self.eof:     # audio ended: keep the clock running
                    self.played += frames - n
            out[n:] = 0
            if self.muted:
                out[:] = 0

    # ---- decoding ----
    def _convert(self, frame):
        rot = (int(round(getattr(frame, "rotation", 0) / 90)) * 90 + self.user_rot) % 360
        w, h = frame.width, frame.height
        dw, dh = (h, w) if rot in (90, 270) else (w, h)
        tw, th = self.target
        s = min(tw / dw, th / dh, 1.0)
        sw, sh = max(2, int(dw * s)), max(2, int(dh * s))
        fw, fh = (sh, sw) if rot in (90, 270) else (sw, sh)
        img = frame.reformat(width=fw, height=fh, format="rgb24").to_image()
        return img.rotate(rot, expand=True) if rot else img

    def _ahead(self):
        with self.lock:
            return (self.frames[-1][0] - self.clock()) if self.frames else 0.0

    def _decode(self):
        streams = [s for s in (self.vs, self.as_) if s is not None]
        resampler = None
        try:
            while not self.stop:
                with self.lock:
                    gen, target, skip = self.gen, self.seek_target, self.skip_before
                    self.seek_target = None
                if target is not None:
                    self.container.seek(int(target * av.time_base), backward=True)
                if self.as_ is not None:
                    resampler = av.AudioResampler(format="s16", layout="stereo", rate=self.RATE)
                for packet in self.container.demux(*streams):
                    if self.stop or gen != self.gen:
                        break
                    for frame in packet.decode():
                        t = frame.time
                        if t is None or t < skip:
                            continue
                        if packet.stream is self.vs:
                            img = self._convert(frame)
                            with self.lock:
                                if gen == self.gen:
                                    self.frames.append((t, img))
                        else:
                            for rf in resampler.resample(frame):
                                arr = rf.to_ndarray().reshape(-1, 2)
                                with self.lock:
                                    if gen == self.gen:
                                        self.audio.append(arr)
                                        self.buffered += len(arr)
                        # stay about a second ahead, but never starve the audio
                        while (not self.stop and gen == self.gen and self._ahead() > 1.0
                               and (self.as_ is None or self.buffered > 0.3 * self.RATE)):
                            time.sleep(0.005)
                else:
                    with self.lock:
                        if gen == self.gen:
                            self.eof = True
                    while not self.stop and gen == self.gen:
                        time.sleep(0.03)
        except Exception as exc:
            self.error = exc
            with self.lock:
                self.eof = True
        finally:
            try:
                self.container.close()
            except Exception:
                pass

    def next_frame(self):
        """Called from the UI thread: returns a PIL image to show now, or None."""
        now = self.clock()
        show = None
        with self.lock:
            while self.frames and self.frames[0][0] <= now:
                show = self.frames.popleft()[1]
            if show is None and self.need_first and self.frames:
                show = self.frames.popleft()[1]
            if show is not None:
                self.need_first = False
                self.last_img = show
            if self.eof and not self.frames and self.buffered <= 0 and not self.ended:
                self.ended = True
                self.set_paused(True)
        return show

    def close(self):
        self.stop = True
        if self.stream is not None:
            try:
                self.stream.stop(); self.stream.close()
            except Exception:
                pass
        self.thread.join(timeout=2)
