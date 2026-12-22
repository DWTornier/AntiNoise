"""Material You 动态配色 + QSS 主题。

配色思路来自 material-you-theme-netease：
  src/scheme-presets.js   预设（primary / secondary / bg / bg-darken）
  src/color-utils.js      normalizeColor（HSL 约束）、calcWhiteShadeColor（混合）
  src/styles.scss         用 primary @ 8% / 15% 叠在 bg 上得到 tonal surface
  src/dynamic-theme.scss  亮/暗两套 --md-accent-color-* 变量
这里把 CSS 变量换成 Qt 调色板字典，再由 qss() 生成样式表。
"""
from __future__ import annotations

import colorsys
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase

ICON_FAMILY = "Material Symbols Outlined"
UI_FAMILY = '"Segoe UI Variable", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif'

# 摘自已适配的 scheme-presets.js（RGB 三元组）
SCHEMES = {
    "极夜蓝": {"primary": [189, 230, 251], "bg": [30, 37, 41], "bg_darken": [23, 29, 32], "light": False},
    "暮光紫": {"primary": [216, 196, 241], "bg": [34, 31, 38], "bg_darken": [26, 24, 30], "light": False},
    "苔原绿": {"primary": [183, 241, 222], "bg": [26, 36, 33], "bg_darken": [21, 28, 25], "light": False},
    "霞光橙": {"primary": [255, 200, 182], "bg": [39, 30, 27], "bg_darken": [30, 23, 21], "light": False},
    "樱粉": {"primary": [255, 217, 228], "bg": [54, 41, 41], "bg_darken": [33, 26, 26], "light": False},
    "纯黑": {"primary": [240, 240, 240], "bg": [0, 0, 0], "bg_darken": [20, 20, 20], "light": False},
    "云与月": {"primary": [93, 131, 194], "secondary": [87, 111, 147],
             "bg": [237, 241, 248], "bg_darken": [247, 250, 245], "light": True},
    "晨曦紫": {"primary": [159, 116, 231], "secondary": [64, 43, 77],
             "bg": [249, 247, 249], "bg_darken": [255, 255, 255], "light": True},
    "天青": {"primary": [66, 141, 185], "secondary": [33, 33, 33],
           "bg": [243, 248, 251], "bg_darken": [223, 238, 243], "light": True},
    "薄荷": {"primary": [42, 225, 142], "secondary": [25, 72, 62],
           "bg": [246, 249, 249], "bg_darken": [229, 236, 235], "light": True},
}


def clamp(v, a=0, b=255):
    return max(a, min(b, v))


def mix(a, b, t):
    """把 b 按 t 混入 a。"""
    return [clamp(round(x * (1 - t) + y * t)) for x, y in zip(a, b)]


def hexc(c):
    return "#%02x%02x%02x" % tuple(clamp(int(v)) for v in c)


def rgba(c, a=1.0):
    return "rgba(%d,%d,%d,%s)" % (*[clamp(int(v)) for v in c], str(round(a, 3)))


def normalize_color(rgb):
    """color-utils.js normalizeColor 的等价实现：亮度/饱和/色相约束。"""
    r, g, b = [clamp(v) for v in rgb]
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    if lum < 60:
        r, g, b = mix([r, g, b], [255, 255, 255], 0.3 * (1 - lum / 60))
    elif lum > 180:
        r, g, b = mix([r, g, b], [0, 0, 0], 0.5 * ((lum - 180) / 76))
    h, s, l = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    s = max(0.30, min(0.80, s))
    l = max(0.50, min(0.80, l))
    return [round(v * 255) for v in colorsys.hls_to_rgb(h, l, s)]


def seed_from_spectrum(spectrum, dark=True):
    """像参考主题从封面取色那样，从当前频谱主峰生成动态种子色。"""
    n = max(len(spectrum), 1)
    k = max(range(n), key=lambda i: spectrum[i])
    hue = (0.58 - 0.52 * (k / n)) % 1.0
    r, g, b = colorsys.hls_to_rgb(hue, 0.68 if dark else 0.52, 0.62)
    return normalize_color([r * 255, g * 255, b * 255])


def make_palette(scheme="极夜蓝", dark=True, seed=None):
    s = SCHEMES.get(scheme, SCHEMES["极夜蓝"])
    bg = s["bg_darken"] if dark else s["bg"]
    surface = s["bg"] if dark else s["bg_darken"]
    light = not dark
    accent = normalize_color(seed) if seed is not None else s["primary"]
    if light:
        accent = mix(accent, [0, 0, 0], 0.34)
        base_on = [24, 26, 28]
        white = [255, 255, 255]
        primary = accent
        on_primary = white
        primary_container = mix(white, primary, 0.16)
        on_primary_container = mix(base_on, primary, 0.10)
        on_surface = mix(base_on, accent, 0.06)
        on_surface_variant = mix(on_surface, accent, 0.18)
        outline = mix(bg, base_on, 0.18)
        surface_low = mix(bg, primary, 0.04)
        surface_tonal = mix(surface, primary, 0.07)
        surface_high = mix(surface, primary, 0.13)
        hover = mix(surface_tonal, primary, 0.08)
    else:
        base_on = [238, 240, 243]
        white = [255, 255, 255]
        primary = mix(accent, white, 0.06)
        on_primary = mix([18, 20, 22], primary, 0.10)
        primary_container = mix(bg, primary, 0.28)
        on_primary_container = mix(white, primary, 0.14)
        on_surface = mix(base_on, primary, 0.10)
        on_surface_variant = mix(on_surface, bg, 0.36)
        outline = mix(bg, base_on, 0.22)
        surface_low = mix(bg, primary, 0.05)
        surface_tonal = mix(surface, primary, 0.08)
        surface_high = mix(surface, primary, 0.14)
        hover = mix(surface_tonal, primary, 0.10)
    secondary = normalize_color(s.get("secondary", accent))
    p = {
        "bg": bg, "surface": surface, "surface_low": surface_low,
        "surface_tonal": surface_tonal, "surface_high": surface_high,
        "hover": hover, "primary": primary, "on_primary": on_primary,
        "primary_container": primary_container, "on_primary_container": on_primary_container,
        "secondary": mix(secondary, primary, 0.35),
        "on_surface": on_surface, "on_surface_variant": on_surface_variant,
        "outline": outline, "outline_soft": mix(bg, outline, 0.55),
        "error": [255, 179, 173] if dark else [179, 38, 30],
        "on_error": [24, 20, 20] if dark else [255, 255, 255],
        "primary_hover": mix(primary, [255, 255, 255] if dark else [0, 0, 0], 0.10),
        "shadow": [0, 0, 0] if dark else [60, 60, 80],
        "wave": primary,
        "anti": [255, 170, 150] if dark else [200, 70, 90],
    }
    return {k: (hexc(v) if k not in ("shadow",) else v) for k, v in p.items()}


def qss(p, dark=True):
    """生成整份样式表；p 为 make_palette 的十六进制字典。"""
    return f"""
* {{ font-family: {UI_FAMILY}; font-size: 13px; color: {p['on_surface']}; }}
#root {{ background: {p['bg']}; border-radius: 22px; border: 1px solid {p['outline_soft']}; }}
QWidget#body, QWidget#page, QStackedWidget, QScrollArea {{ background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QLabel {{ background: transparent; }}
QLabel#h1 {{ font-size: 27px; font-weight: 650; letter-spacing: 0.2px; color: {p['on_surface']}; }}
QLabel#h2 {{ font-size: 17px; font-weight: 620; color: {p['on_surface']}; }}
QLabel#caption {{ font-size: 12px; color: {p['on_surface_variant']}; }}
QLabel#value {{ font-size: 21px; font-weight: 640; color: {p['on_surface']}; }}
QLabel#chip {{ background: {p['surface_high']}; color: {p['on_primary_container']};
              border-radius: 999px; padding: 5px 12px; font-size: 12px; }}
QLabel#glyph {{ font-family: "{ICON_FAMILY}"; background: transparent; }}

QFrame#card {{ background: {p['surface_tonal']}; border: 1px solid {p['outline_soft']}; border-radius: 26px; }}
QFrame#card[tonal="primary"] {{ background: {p['primary_container']}; border-color: {p['primary_container']}; }}
QFrame#card[tonal="low"] {{ background: {p['surface_low']}; border-color: {p['outline_soft']}; }}
QFrame#line {{ background: {p['outline_soft']}; border: none; }}

QPushButton {{ border: none; background: transparent; color: {p['on_surface']}; }}
QPushButton[variant="filled"] {{ background: {p['primary']}; color: {p['on_primary']};
    border-radius: 22px; padding: 11px 22px; font-size: 14px; font-weight: 620; }}
QPushButton[variant="filled"]:hover {{ background: {p['primary_hover']}; }}
QPushButton[variant="filled"]:pressed {{ background: {p['primary_container']}; color: {p['on_primary_container']}; }}
QPushButton[variant="tonal"] {{ background: {p['surface_high']}; color: {p['on_primary_container']};
    border-radius: 20px; padding: 9px 16px; font-weight: 560; }}
QPushButton[variant="tonal"]:hover {{ background: {p['hover']}; }}
QPushButton[variant="text"] {{ color: {p['primary']}; padding: 8px 12px; border-radius: 16px; }}
QPushButton[variant="text"]:hover {{ background: {p['surface_high']}; }}
QPushButton[seg="1"] {{ background: transparent; color: {p['on_surface_variant']};
    border-radius: 17px; padding: 8px 14px; font-weight: 560; }}
QPushButton[seg="1"][active="true"] {{ background: {p['primary_container']}; color: {p['on_primary_container']}; }}
QPushButton[seg="1"]:hover {{ background: {p['surface_high']}; }}
QPushButton[chip="1"] {{ background: {p['surface_low']}; color: {p['on_surface_variant']};
    border: 1px solid {p['outline_soft']}; border-radius: 999px; padding: 7px 14px; }}
QPushButton[chip="1"][active="true"] {{ background: {p['primary_container']}; color: {p['on_primary_container']};
    border-color: {p['primary_container']}; }}
QPushButton[chip="1"]:hover {{ background: {p['surface_high']}; }}

QToolButton {{ background: transparent; border: none; border-radius: 18px; color: {p['on_surface_variant']}; }}
QToolButton:hover {{ background: {p['surface_high']}; }}
QToolButton[nav="1"] {{ border-radius: 18px; }}
QToolButton[nav="1"][active="true"] {{ background: {p['primary_container']}; color: {p['on_primary_container']}; }}

QFrame#nav {{ background: {p['surface_low']}; border-radius: 26px; border: 1px solid {p['outline_soft']}; }}
QFrame#segBox {{ background: {p['surface_low']}; border-radius: 20px; border: 1px solid {p['outline_soft']}; }}

QSlider {{ background: transparent; }}
QSlider::groove:horizontal {{ height: 10px; border-radius: 5px; background: {p['surface_high']}; }}
QSlider::sub-page:horizontal {{ height: 10px; border-radius: 5px; background: {p['primary']}; }}
QSlider::handle:horizontal {{ width: 18px; height: 18px; margin: -4px 0; border-radius: 9px;
    background: {p['primary']}; border: 4px solid {p['surface_tonal']}; }}
QSlider::handle:horizontal:hover {{ background: {p['on_primary_container']}; }}

QComboBox, QLineEdit {{ background: {p['surface_low']}; border: 1px solid {p['outline_soft']};
    border-radius: 14px; padding: 9px 12px; color: {p['on_surface']}; selection-background-color: {p['primary_container']}; }}
QComboBox:hover, QLineEdit:hover {{ border-color: {p['primary']}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {p['surface_tonal']}; border: 1px solid {p['outline']};
    border-radius: 12px; color: {p['on_surface']}; selection-background-color: {p['primary_container']}; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 9px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p['outline']}; border-radius: 4px; min-height: 36px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}

QTableWidget {{ background: {p['surface_low']}; border: 1px solid {p['outline_soft']};
    border-radius: 16px; gridline-color: {p['outline_soft']}; color: {p['on_surface']}; }}
QTableWidget::item {{ padding: 6px 8px; border: none; }}
QHeaderView::section {{ background: {p['surface_tonal']}; border: none; padding: 8px;
    color: {p['on_surface_variant']}; font-weight: 600; }}
QTextBrowser {{ background: {p['surface_low']}; border: 1px solid {p['outline_soft']};
    border-radius: 18px; padding: 12px; color: {p['on_surface']}; }}
QProgressBar {{ background: {p['surface_high']}; border-radius: 6px; height: 12px; }}
QProgressBar::chunk {{ background: {p['primary']}; border-radius: 6px; }}
"""


def load_icon_font(assets: Path):
    for name in ("MaterialSymbolsOutlined.ttf", "MaterialSymbolsOutlined.otf"):
        f = assets / name
        if f.exists():
            QFontDatabase.addApplicationFont(str(f))
    return ICON_FAMILY


def icon_font(size: int) -> QFont:
    f = QFont(ICON_FAMILY)
    f.setPixelSize(size)
    return f
