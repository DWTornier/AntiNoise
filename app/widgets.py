"""Material You 风格的 Qt 组件：圆角卡片、胶囊按钮、导航轨、滑块、波形与电平。"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                             QSlider, QToolButton, QVBoxLayout, QWidget)

from .theme import ICON_FAMILY, icon_font


# ---------- Google Material Symbols ----------
def icon_pixmap(name: str, size: int = 22, color: str = "#ffffff") -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setFont(icon_font(int(size * 0.9)))
    p.setPen(QColor(color))
    p.drawText(QRect(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, name)
    p.end()
    return pm


class Glyph(QLabel):
    """用连字（ligature）直接显示 fonts.google.com/icons 的图标名。"""

    def __init__(self, name: str, size: int = 24, color: str = "#ffffff", parent=None):
        super().__init__(name, parent)
        self.setObjectName("glyph")
        self._size = size
        self.setFont(icon_font(size))
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_color(color)

    def set_color(self, color: str):
        self.setStyleSheet(f"color: {color}; font-size: {self._size}px;")

    def set_size(self, size: int):
        self._size = size
        self.setFont(icon_font(size))
        self.set_color("#ffffff")


class TitleBar(QWidget):
    """可拖动、可双击最大化的无边框标题栏。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.host = parent
        self._drag = None

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.host:
            self._drag = e.globalPosition().toPoint() - self.host.frameGeometry().topLeft()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag is not None and self.host and e.buttons() & Qt.MouseButton.LeftButton:
            self.host.move(e.globalPosition().toPoint() - self._drag)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag = None
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        if self.host:
            self.host.showNormal() if self.host.isMaximized() else self.host.showMaximized()
        super().mouseDoubleClickEvent(e)


class PillButton(QPushButton):
    def __init__(self, text: str = "", icon: str = "", variant: str = "filled", parent=None):
        super().__init__(text, parent)
        self._glyph = icon
        self._variant = variant
        self.setProperty("variant", variant)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(42 if variant == "filled" else 36)
        if icon:
            self.setIconSize(QSize(22, 22))

    def restyle(self, p):
        if not self._glyph:
            return
        color = p["on_primary"] if self._variant == "filled" else p["on_primary_container"]
        self.setIcon(QIcon(icon_pixmap(self._glyph, 22, color)))

    def set_label(self, text: str, icon: str = ""):
        self.setText(text)
        if icon:
            self._glyph = icon
            self.setIconSize(QSize(22, 22))


class IconButton(QToolButton):
    def __init__(self, glyph: str, size: int = 20, parent=None, tooltip: str = ""):
        super().__init__(parent)
        self._glyph = glyph
        self._size = size
        self.setToolTip(tooltip or glyph)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(size, size))
        self.setFixedSize(38, 38)

    def restyle(self, p, color=None):
        self.setIcon(QIcon(icon_pixmap(self._glyph, self._size, color or p["on_surface_variant"])))


class Card(QFrame):
    def __init__(self, tone: str = "", parent=None, radius: int = 26):
        super().__init__(parent)
        self.setObjectName("card")
        if tone:
            self.setProperty("tonal", tone)
        self._radius = radius
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(20, 18, 20, 18)
        self.lay.setSpacing(12)

    def add(self, w):
        self.lay.addWidget(w)
        return w


class Chip(QLabel):
    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        self.setObjectName("chip")


def label(text, kind="", parent=None):
    l = QLabel(text, parent)
    if kind:
        l.setObjectName(kind)
    return l


def row(*widgets, spacing=10):
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(spacing)
    for x in widgets:
        h.addWidget(x) if isinstance(x, QWidget) else h.addLayout(x)
    return w


class Segmented(QFrame):
    changed = Signal(str)

    def __init__(self, items, parent=None):
        """items: [(value, 文本, 图标名)]"""
        super().__init__(parent)
        self.setObjectName("segBox")
        h = QHBoxLayout(self)
        h.setContentsMargins(4, 4, 4, 4)
        h.setSpacing(2)
        self._buttons = []
        self._value = items[0][0]
        for value, text, glyph in items:
            b = QPushButton(text)
            b.setProperty("seg", "1")
            b.setProperty("active", "false")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _, v=value: self.set_value(v, emit=True))
            h.addWidget(b)
            self._buttons.append((value, b, glyph))
        self.set_value(self._value)

    def restyle(self, p):
        for value, b, glyph in self._buttons:
            active = value == self._value
            b.setProperty("active", "true" if active else "false")
            b.setIcon(QIcon(icon_pixmap(glyph, 20, p["on_primary_container"] if active else p["on_surface_variant"])))
            b.setIconSize(QSize(20, 20))
            b.style().unpolish(b)
            b.style().polish(b)

    def set_value(self, value, emit=False):
        self._value = value
        for v, b, _ in self._buttons:
            b.setProperty("active", "true" if v == value else "false")
            b.style().unpolish(b)
            b.style().polish(b)
        if emit:
            self.changed.emit(value)


class SliderRow(QWidget):
    valueChanged = Signal(float)

    def __init__(self, caption: str, minimum: float, maximum: float, value: float,
                 fmt=None, hint: str = "", parent=None):
        super().__init__(parent)
        self._min, self._max = minimum, maximum
        self._fmt = fmt or (lambda v: f"{v:.2f}")
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        top = QHBoxLayout()
        top.addWidget(label(caption))
        top.addStretch(1)
        self.val = label(self._fmt(value), "caption")
        top.addWidget(self.val)
        v.addLayout(top)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setSingleStep(5)
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.slider.valueChanged.connect(self._on)
        v.addWidget(self.slider)
        if hint:
            v.addWidget(label(hint, "caption"))
        self.set_value(value, emit=False)

    def _on(self, i):
        value = self._min + (self._max - self._min) * i / 1000.0
        self.val.setText(self._fmt(value))
        self.valueChanged.emit(value)

    def value(self):
        return self._min + (self._max - self._min) * self.slider.value() / 1000.0

    def set_value(self, value, emit=False):
        i = int(round((value - self._min) / max(self._max - self._min, 1e-9) * 1000))
        self.slider.blockSignals(True)
        self.slider.setValue(max(0, min(1000, i)))
        self.slider.blockSignals(False)
        self.val.setText(self._fmt(value))
        if emit:
            self.valueChanged.emit(value)


class Meter(QWidget):
    def __init__(self, color: str = "#fff", parent=None):
        super().__init__(parent)
        self._v = 0.0
        self._color = color
        self.setFixedHeight(10)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_value(self, v: float):
        self._v = max(0.0, min(1.0, v))
        self.update()

    def set_color(self, c: str):
        self._color = c
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self._color))
        p.setOpacity(0.13)
        p.drawRoundedRect(QRectF(r), 5, 5)
        p.setOpacity(1.0)
        if self._v > 0:
            g = QLinearGradient(0, 0, r.width(), 0)
            c = QColor(self._color)
            g.setColorAt(0, c)
            g.setColorAt(1, c.lighter(118))
            p.setBrush(QBrush(g))
            p.drawRoundedRect(QRectF(0, 0, max(8.0, r.width() * self._v), r.height()), 5, 5)
        p.end()


class WaveCanvas(QWidget):
    """参考噪声 / 反相波 + 低频频谱，Material You 的柔和渐变风格。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(210)
        self.wave = [0.0] * 96
        self.anti = [0.0] * 96
        self.spectrum = [0.0] * 28
        self.active = False
        self.p = None

    def set_palette(self, p):
        self.p = p
        self.update()

    def set_data(self, wave, anti, spectrum, active):
        self.wave, self.anti, self.spectrum, self.active = wave, anti, spectrum, active
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        W, H = self.width(), self.height()
        pal = self.p or {}
        on = QColor(pal.get("on_surface_variant", "#888888"))
        primary = QColor(pal.get("primary", "#8ec8ff"))
        anti_c = QColor(pal.get("anti", "#ff9d8a"))
        # 网格
        p.setPen(QPen(on, 1, Qt.PenStyle.DotLine))
        p.setOpacity(0.20)
        for i in range(1, 5):
            y = H * i / 5
            p.drawLine(QPointF(0, y), QPointF(W, y))
        for i in range(1, 8):
            x = W * i / 8
            p.drawLine(QPointF(x, 0), QPointF(x, H))
        p.setOpacity(1.0)
        # 频谱（底部）
        if self.spectrum:
            bw = W / len(self.spectrum)
            for i, v in enumerate(self.spectrum):
                h = max(2.0, min(1.0, v) * H * 0.30)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(primary)
                p.setOpacity(0.10 + 0.20 * min(1.0, v))
                p.drawRoundedRect(QRectF(i * bw + 1, H - h, bw - 3, h), 3, 3)
        p.setOpacity(1.0)
        scale = max(0.02, max(max(abs(v) for v in self.wave), max(abs(v) for v in self.anti)) * 1.25)
        mid = H * 0.46

        def path(data, sign=1.0):
            pp = QPainterPath()
            n = max(len(data), 2)
            for i, v in enumerate(data):
                x = i * W / (n - 1)
                y = mid - sign * min(1.0, max(-1.0, v / scale)) * H * 0.30
                if i == 0:
                    pp.moveTo(x, y)
                else:
                    pp.lineTo(x, y)
            return pp

        if self.active:
            # 噪声的面积渐变
            fill = path(self.wave)
            fill.lineTo(W, mid)
            fill.lineTo(0, mid)
            fill.closeSubpath()
            g = QLinearGradient(0, mid - H * 0.3, 0, mid + H * 0.2)
            g.setColorAt(0, QColor(primary.red(), primary.green(), primary.blue(), 60))
            g.setColorAt(1, QColor(primary.red(), primary.green(), primary.blue(), 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(g))
            p.drawPath(fill)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(primary, 2.2))
            p.drawPath(path(self.wave))
            p.setPen(QPen(anti_c, 2.0, Qt.PenStyle.DashLine))
            p.drawPath(path(self.anti))
        else:
            p.setPen(QPen(on, 2, Qt.PenStyle.DashLine))
            p.setOpacity(0.5)
            p.drawLine(QPointF(0, mid), QPointF(W, mid))
            p.setOpacity(1.0)
        # 图例
        f = QFont(self.font())
        f.setPointSize(9)
        p.setFont(f)
        p.setPen(primary)
        p.fillRect(QRectF(12, 10, 10, 3), primary)
        p.drawText(QPointF(28, 17), "参考噪声 x(t)")
        p.setPen(anti_c)
        p.fillRect(QRectF(146, 10, 10, 3), anti_c)
        p.drawText(QPointF(162, 17), "反相波 y(t)")
        p.setPen(on)
        p.setOpacity(0.75)
        p.drawText(QPointF(12, H - 8), "低频频谱" if self.active else "等待启动")
        p.setOpacity(1.0)
        p.end()


class NavRail(QFrame):
    changed = Signal(int)

    def __init__(self, items, parent=None):
        """items: [(文本, 图标名)]"""
        super().__init__(parent)
        self.setObjectName("nav")
        self.setFixedWidth(84)
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 16, 8, 16)
        v.setSpacing(6)
        v.addStretch(1)
        self._buttons = []
        for i, (text, glyph) in enumerate(items):
            b = QToolButton()
            b.setText(text)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setIconSize(QSize(24, 24))
            b.setFixedSize(68, 62)
            b.setProperty("nav", "1")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _, idx=i: self.set_index(idx, emit=True))
            v.addWidget(b, alignment=Qt.AlignmentFlag.AlignHCenter)
            self._buttons.append((b, glyph))
        v.addStretch(2)
        self._index = 0
        self.set_index(0)

    def restyle(self, p):
        for i, (b, glyph) in enumerate(self._buttons):
            active = i == self._index
            b.setProperty("active", "true" if active else "false")
            b.setIcon(QIcon(icon_pixmap(glyph, 24, p["on_primary_container"] if active else p["on_surface_variant"])))
            b.style().unpolish(b)
            b.style().polish(b)

    def set_index(self, i, emit=False):
        self._index = i
        for j, (b, _) in enumerate(self._buttons):
            b.setProperty("active", "true" if j == i else "false")
        if emit:
            self.changed.emit(i)


class StatTile(Card):
    def __init__(self, glyph: str, title: str, value: str, parent=None):
        super().__init__(tone="low", parent=parent, radius=22)
        self.lay.setContentsMargins(16, 14, 16, 14)
        self.glyph = Glyph(glyph, 22)
        self.glyph.setFixedWidth(28)
        h = QHBoxLayout()
        h.addWidget(self.glyph)
        h.addStretch(1)
        self.lay.addLayout(h)
        self.title = label(title, "caption")
        self.value = label(value, "value")
        self.lay.addWidget(self.title)
        self.lay.addWidget(self.value)

    def set_value(self, text):
        self.value.setText(text)

    def restyle(self, p):
        self.glyph.set_color(p["primary"])
