"""orb.py - animated assistant orb overlay (PySide6).

A frameless, always-on-top, click-through window near the bottom of the screen.
States:
  hidden    - invisible
  listening - cyan core that breathes with your microphone level
  thinking  - violet rings spinning fast around a dimmer core
  speaking  - bright core pulsing like a voice, rings slowly turning
Call the Orb's signals from any thread: state.emit("listening"), caption.emit(who, text).
"""
import ctypes
import math
import random
import time

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QPainter,
                           QPainterPath, QPen, QRadialGradient)
from PySide6.QtWidgets import QWidget

W, H = 560, 470          # window size
ORB_Y = 175              # orb centre (y) inside the window
BASE_R = 62              # core radius

PALETTE = {
    "listening": (QColor(64, 200, 255), QColor(150, 235, 255)),
    "thinking":  (QColor(150, 110, 255), QColor(210, 180, 255)),
    "speaking":  (QColor(70, 230, 255), QColor(235, 255, 255)),
    "hidden":    (QColor(64, 200, 255), QColor(150, 235, 255)),
}


def fullscreen_app():
    """True while a game or other full-screen app is in front."""
    state = ctypes.c_int(0)
    try:
        ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    except (AttributeError, OSError):
        return False
    return state.value in (2, 3)


def mix(c1, c2, t):
    return QColor(int(c1.red() + (c2.red() - c1.red()) * t),
                  int(c1.green() + (c2.green() - c1.green()) * t),
                  int(c1.blue() + (c2.blue() - c1.blue()) * t))


class Signals(QObject):
    state = Signal(str)
    caption = Signal(str, str)
    note = Signal(str)               # what Claude is doing right now


class Orb(QWidget):
    def __init__(self, levels=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.zoom = 1.0
        self._place()

        self.levels = levels if levels is not None else {"mic": 0.0}
        self.signals = Signals()
        self.signals.state.connect(self._set_state)
        self.signals.caption.connect(self._set_caption)
        self.signals.note.connect(self._set_note)

        self.state = "hidden"
        self.opacity = 0.0
        self.t0 = time.perf_counter()
        self.spin = 0.0
        self.level = 0.0                     # smoothed 0..1
        self.col_a, self.col_b = PALETTE["listening"]
        self.you = ""
        self.claude = ""
        self.note = ""
        self.particles = [(random.uniform(0, math.tau), random.uniform(1.25, 2.1),
                           random.uniform(0.2, 0.9), random.uniform(1.0, 2.6)) for _ in range(36)]

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._last = time.perf_counter()

    def _place(self):
        """Bottom centre normally; small in the top-right corner over a full-screen game."""
        geo = QGuiApplication.primaryScreen().availableGeometry()
        self.zoom = 0.5 if fullscreen_app() else 1.0
        w, h = int(W * self.zoom), int(H * self.zoom)
        self.resize(w, h)
        if self.zoom < 1:
            self.move(geo.x() + geo.width() - w - 10, geo.y() + 10)
        else:
            self.move(geo.x() + (geo.width() - w) // 2, geo.y() + geo.height() - h - 20)

    # ------------------------------------------------------------ API slots
    def _set_state(self, state):
        if state == "listening" and self.state == "hidden":
            self.you, self.claude = "", ""
        self.state = state
        if state != "hidden" and not self.isVisible():
            self._place()
            self._last = time.perf_counter()
            self.show()
            self.timer.start(16)

    def _set_caption(self, who, text):
        text = " ".join(text.split())
        if who == "you":
            self.you, self.claude = text, ""
        else:
            self.claude = text

    def _set_note(self, text):
        self.note = text

    # ------------------------------------------------------------ animation
    def _tick(self):
        now = time.perf_counter()
        dt = min(now - self._last, 0.05)
        self._last = now
        target_op = 0.0 if self.state == "hidden" else 1.0
        self.opacity += (target_op - self.opacity) * min(1.0, dt * 6)
        if self.state == "hidden" and self.opacity < 0.01 and self.isVisible():
            self.hide()
            self.timer.stop()                # costs nothing while hidden
            return

        t = now - self.t0
        if self.state == "listening":
            raw = min(1.0, self.levels.get("mic", 0.0) * 18)
        elif self.state == "speaking":       # follows the actual voice
            raw = min(1.0, 0.15 + self.levels.get("voice", 0.0) * 7)
        elif self.state == "thinking":
            raw = 0.25 + 0.1 * math.sin(t * 2.0)
        else:
            raw = 0.0
        self.level += (raw - self.level) * min(1.0, dt * 14)

        speed = {"thinking": 4.2, "speaking": 1.1, "listening": 0.6}.get(self.state, 0.4)
        self.spin += dt * speed
        ta, tb = PALETTE[self.state]
        k = min(1.0, dt * 5)
        self.col_a, self.col_b = mix(self.col_a, ta, k), mix(self.col_b, tb, k)
        self.update()

    def paintEvent(self, _):
        if self.opacity < 0.01:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self.opacity)
        p.scale(self.zoom, self.zoom)
        t = time.perf_counter() - self.t0
        c = QPointF(W / 2, ORB_Y)
        lvl = self.level
        r = BASE_R * (0.92 + 0.28 * lvl + 0.03 * math.sin(t * 2.2))
        a, b = self.col_a, self.col_b

        # outer glow
        g = QRadialGradient(c, r * 2.6)
        g.setColorAt(0.0, QColor(a.red(), a.green(), a.blue(), int(110 + 80 * lvl)))
        g.setColorAt(0.45, QColor(a.red(), a.green(), a.blue(), int(35 + 30 * lvl)))
        g.setColorAt(1.0, QColor(a.red(), a.green(), a.blue(), 0))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(c, r * 2.6, r * 2.6)

        # orbiting particles
        for ang, dist, spd, size in self.particles:
            th = ang + self.spin * spd * 0.8
            d = r * dist * (1 + 0.06 * math.sin(t * 1.7 + ang * 3))
            alpha = int(90 + 120 * (0.5 + 0.5 * math.sin(t * 2.5 + ang * 5)))
            p.setBrush(QColor(b.red(), b.green(), b.blue(), alpha))
            p.drawEllipse(QPointF(c.x() + math.cos(th) * d, c.y() + math.sin(th) * d), size, size)

        # segmented rings
        p.setBrush(Qt.NoBrush)
        rings = [(1.32, 3.0, 1.0, 6, 34), (1.55, 2.0, -0.7, 3, 70), (1.78, 1.2, 0.45, 12, 14)]
        for scale, width, direction, segs, span in rings:
            rr = r * scale
            pen = QPen(QColor(b.red(), b.green(), b.blue(), 200), width)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            rect = QRectF(c.x() - rr, c.y() - rr, rr * 2, rr * 2)
            base = math.degrees(self.spin * direction)
            for i in range(segs):
                start = base + i * 360 / segs
                p.drawArc(rect, int(start * 16), int(span * 16))

        # tick marks
        p.setPen(QPen(QColor(b.red(), b.green(), b.blue(), 120), 1.2))
        for i in range(60):
            th = math.radians(i * 6) - self.spin * 0.25
            r1, r2 = r * 2.0, r * (2.06 if i % 5 else 2.14)
            p.drawLine(QPointF(c.x() + math.cos(th) * r1, c.y() + math.sin(th) * r1),
                       QPointF(c.x() + math.cos(th) * r2, c.y() + math.sin(th) * r2))

        # core sphere
        core = QRadialGradient(QPointF(c.x() - r * 0.25, c.y() - r * 0.3), r * 1.15)
        core.setColorAt(0.0, QColor(255, 255, 255, 255))
        core.setColorAt(0.25, b)
        core.setColorAt(0.75, a)
        core.setColorAt(1.0, QColor(a.red() // 3, a.green() // 3, a.blue() // 3, 230))
        p.setPen(QPen(QColor(255, 255, 255, 90), 1.5))
        p.setBrush(core)
        p.drawEllipse(c, r, r)

        # inner waveform
        path = QPainterPath()
        n = 48
        for i in range(n + 1):
            x = c.x() - r * 0.7 + (r * 1.4) * i / n
            env = math.sin(math.pi * i / n)
            y = c.y() + env * r * 0.28 * lvl * math.sin(i * 0.55 + t * 10)
            path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
        p.setPen(QPen(QColor(255, 255, 255, 210), 2.2))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

        # status label
        label = {"listening": "LISTENING", "thinking": "THINKING", "speaking": "SPEAKING"}.get(self.state, "")
        if self.note and self.state != "listening":
            label = self.note.upper()
        f = QFont("Segoe UI", 9, QFont.DemiBold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 3)
        p.setFont(f)
        p.setPen(QColor(b.red(), b.green(), b.blue(), 230))
        p.drawText(QRectF(0, ORB_Y + r * 2.25, W, 20), Qt.AlignCenter, label)

        p.end()


if __name__ == "__main__":   # demo: cycles through the states
    import sys
    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv)
    levels = {"mic": 0.0}
    orb = Orb(levels)
    steps = [("listening", None), ("listening", ("you", "Open Spotify and play some music.")),
             ("thinking", None), ("speaking", ("claude", "Of course. Spotify is open and your music is playing.")),
             ("hidden", None)]
    state = {"i": 0}

    def step():
        s, cap = steps[state["i"] % len(steps)]
        orb.signals.state.emit(s)
        if cap:
            orb.signals.caption.emit(*cap)
        state["i"] += 1

    def fake_mic():
        levels["mic"] = abs(math.sin(time.perf_counter() * 4)) * 0.05
    QTimer.singleShot(0, step)
    t = QTimer(); t.timeout.connect(step); t.start(2500)
    m = QTimer(); m.timeout.connect(fake_mic); m.start(30)
    QTimer.singleShot(int(sys.argv[1]) * 1000 if len(sys.argv) > 1 else 60000, app.quit)
    app.exec()
