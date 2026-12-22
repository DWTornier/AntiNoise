"""AntiNoise 主窗口：Material You 导航轨 + 五个页面，全部在 GUI 线程之外跑音频/网络。"""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QCursor, QFont, QIcon
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QGraphicsDropShadowEffect,
                             QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPushButton,
                             QScrollArea, QSizePolicy, QStackedWidget, QTableWidget,
                             QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget)

from . import APP_NAME, APP_VERSION, SERVICE_KEY, config
from .engine import ANCEngine
from .service import update_plane
from .service.local_host import LocalServiceHost
from .service.tornier_service import TornierService
from .theme import SCHEMES, make_palette, qss, seed_from_spectrum
from .widgets import (Card, Chip, Glyph, IconButton, Meter, NavRail, PillButton, Segmented,
                      SliderRow, StatTile, TitleBar, WaveCanvas, label)

PRESETS = {
    "低频嗡鸣": {"mode": "fxlms", "cutoff_hz": 300, "mu": 0.28, "gain": 0.90,
             "delay_ms": 0.0, "strength": 0.95, "limit": 0.50, "taps": 128},
    "风扇空调": {"mode": "invert", "cutoff_hz": 620, "mu": 0.12, "gain": 0.82,
             "delay_ms": 1.0, "strength": 0.90, "limit": 0.45, "taps": 128},
    "宽频底噪": {"mode": "fxlms", "cutoff_hz": 1100, "mu": 0.10, "gain": 0.70,
             "delay_ms": 0.0, "strength": 0.80, "limit": 0.35, "taps": 192},
    "人声环境": {"mode": "fxlms", "cutoff_hz": 850, "mu": 0.18, "gain": 0.75,
             "delay_ms": 0.5, "strength": 0.85, "limit": 0.40, "taps": 128},
}

PROTECTION = {"afc": 1.0, "guard": 0.85}  # 预设默认都开启防啸叫

NAV = [("控制台", "dashboard"), ("调校", "tune"), ("设备", "speaker"),
       ("框架", "hub"), ("原理", "science")]


class UpdateWorker(QThread):
    done = Signal(dict)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self):
        try:
            self.done.emit(self._fn())
        except Exception as exc:
            self.done.emit({"ok": False, "msg": str(exc)})


class MainWindow(QWidget):
    def __init__(self, assets: Path):
        super().__init__()
        self.assets = assets
        self.cfg = config.load()
        self.p = {}
        self._tick = 0
        self._last_metric = 0.0
        self._since = 0
        self._workers = []

        self.engine = ANCEngine()
        self.engine.params.update(self.cfg.get("params") or {})
        if self.cfg.get("shat") or self.cfg.get("fhat"):
            self.engine.set_paths(shat=self.cfg.get("shat"), fhat=self.cfg.get("fhat"))
        self.engine.fb_confidence = float(self.cfg.get("fb_confidence") or 0.0)
        self.devices, self.apis = self.engine.devices()
        if not self.engine.params.get("in_device") or not self.engine.params.get("out_device"):
            a, b, c = self.engine.defaults()
            self.engine.params.update({"in_device": a, "err_device": b, "out_device": c})

        self.host = LocalServiceHost(config.data_dir(), SERVICE_KEY)
        endpoint = self.host.start()
        self.svc = TornierService(SERVICE_KEY, endpoint, config.data_dir())
        self.svc.set_group(self.cfg.get("group", ""))
        self.svc.start()
        self.svc.event("device_status", {"app": SERVICE_KEY, "version": APP_VERSION,
                                        "platform": "windows-desktop", "audio": ANCEngine.available()})

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(980, 660)
        self.resize(1120, 740)
        if not update_plane.current_path(config.data_dir()).exists():
            update_plane.write_current(config.data_dir(), {
                "app": SERVICE_KEY, "version": APP_VERSION, "prev": None,
                "installedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            })
        self._build()
        self.apply_theme()
        self.refresh_devices()
        self.refresh_service()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(60)

    # ---------- 骨架 ----------
    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        self.root = QWidget()
        self.root.setObjectName("root")
        outer.addWidget(self.root)
        shadow = QGraphicsDropShadowEffect(self.root)
        shadow.setBlurRadius(36)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(0, 0, 0, 90))
        self.root.setGraphicsEffect(shadow)
        v = QVBoxLayout(self.root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self._titlebar())
        body = QWidget()
        body.setObjectName("body")
        h = QHBoxLayout(body)
        h.setContentsMargins(16, 4, 16, 16)
        h.setSpacing(16)
        self.nav = NavRail(NAV)
        self.nav.changed.connect(self._navigate)
        h.addWidget(self.nav)
        self.stack = QStackedWidget()
        self.pages = [self._dashboard(), self._tune(), self._devices(), self._service(), self._about()]
        for pg in self.pages:
            self.stack.addWidget(pg)
        h.addWidget(self.stack, 1)
        v.addWidget(body, 1)

    def _titlebar(self):
        bar = TitleBar(self)
        bar.setFixedHeight(58)
        h = QHBoxLayout(bar)
        h.setContentsMargins(22, 12, 14, 4)
        h.setSpacing(10)
        self.app_glyph = Glyph("noise_control_off", 25)
        self.app_glyph.setFixedSize(36, 36)
        h.addWidget(self.app_glyph)
        t = QVBoxLayout()
        t.setSpacing(0)
        name = label(APP_NAME)
        f = QFont(name.font())
        f.setPointSize(12)
        f.setBold(True)
        name.setFont(f)
        t.addWidget(name)
        t.addWidget(label("扬声器主动降噪 · TornierService v1", "caption"))
        h.addLayout(t)
        h.addStretch(1)
        self.status_chip = Chip("已就绪")
        self.status_chip.setFixedHeight(28)
        self.status_chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h.addWidget(self.status_chip)
        h.addSpacing(10)
        self.btn_dyn = IconButton("colorize", tooltip="动态配色（跟随频谱取色）")
        self.btn_dyn.setCheckable(True)
        self.btn_dyn.setChecked(bool(self.cfg.get("dynamic")))
        self.btn_dyn.clicked.connect(self.toggle_dynamic)
        self.btn_theme = IconButton("dark_mode", tooltip="切换亮/暗")
        self.btn_theme.clicked.connect(self.toggle_theme)
        self.btn_palette = IconButton("palette", tooltip="配色方案")
        self.btn_palette.clicked.connect(self.open_palette_menu)
        self.btn_min = IconButton("minimize", tooltip="最小化")
        self.btn_min.clicked.connect(self.showMinimized)
        self.btn_close = IconButton("close", tooltip="退出")
        self.btn_close.clicked.connect(self.close)
        for b in (self.btn_dyn, self.btn_theme, self.btn_palette, self.btn_min, self.btn_close):
            h.addWidget(b)
        return bar

    def _scroll(self, content: QWidget):
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sa.viewport().setObjectName("viewport")
        sa.viewport().setStyleSheet("QWidget#viewport { background: transparent; }")
        content.setObjectName("page")
        content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sa.setWidget(content)
        return sa

    def _page(self, title, subtitle):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(6, 10, 8, 12)
        v.setSpacing(16)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label(title, "h1"))
        titles.addWidget(label(subtitle, "caption"))
        head.addLayout(titles)
        head.addStretch(1)
        v.addLayout(head)
        return w, v

    # ---------- 控制台 ----------
    def _dashboard(self):
        w, v = self._page("控制台", "采集环境噪声，注入反相波进行抵销")
        hero = Card(tone="primary", radius=28)
        hero.lay.setContentsMargins(24, 22, 24, 22)
        top = QHBoxLayout()
        left = QVBoxLayout()
        left.setSpacing(8)
        self.hero_state = label("降噪未启动", "h2")
        self.hero_db = label("— dB", "h1")
        f = QFont(self.hero_db.font())
        f.setPointSize(30)
        self.hero_db.setFont(f)
        self.hero_hint = label("启动后实时显示模型估计的抵销量", "caption")
        self.hero_hint.setWordWrap(True)
        left.addWidget(self.hero_state)
        left.addWidget(self.hero_db)
        left.addWidget(self.hero_hint)
        left.addSpacing(10)
        self.btn_power = PillButton("启动降噪", "play_arrow")
        self.btn_power.setFixedWidth(180)
        self.btn_power.clicked.connect(self.toggle_engine)
        left.addWidget(self.btn_power)
        left.addStretch(1)
        top.addLayout(left, 1)
        self.canvas = WaveCanvas()
        self.canvas.setMinimumWidth(420)
        top.addWidget(self.canvas, 2)
        hero.lay.addLayout(top)
        v.addWidget(hero)

        tiles = QHBoxLayout()
        tiles.setSpacing(14)
        self.tiles = {
            "latency": StatTile("speed", "往返延迟", "— ms"),
            "rate": StatTile("graphic_eq", "采样率 / 块", "—"),
            "mode": StatTile("tune", "当前模式", "反相注入"),
            "uptime": StatTile("timer", "运行时长", "00:00"),
            "guard": StatTile("shield", "反馈保护", "正常"),
        }
        for t in self.tiles.values():
            tiles.addWidget(t, 1)
        v.addLayout(tiles)

        meters = Card(radius=24)
        meters.lay.addWidget(label("实时电平", "h2"))
        self.m_in = Meter()
        self.m_out = Meter()
        self.m_res = Meter()
        self.m_fb = Meter()
        self.l_in, self.l_out, self.l_res = label("−∞ dB", "caption"), label("−∞ dB", "caption"), label("0.0 dB", "caption")
        self.l_fb = label("−∞ dB", "caption")
        for cap, m, val in (("参考输入", self.m_in, self.l_in), ("反相输出", self.m_out, self.l_out),
                            ("模型残余", self.m_res, self.l_res),
                            ("回授抵消 F̂*y", self.m_fb, self.l_fb)):
            r = QHBoxLayout()
            r.addWidget(label(cap))
            r.addStretch(1)
            r.addWidget(val)
            meters.lay.addLayout(r)
            meters.lay.addWidget(m)
        v.addWidget(meters)
        v.addStretch(1)
        return self._scroll(w)

    # ---------- 调校 ----------
    def _tune(self):
        w, v = self._page("调校", "反相注入 / FxLMS 自适应，参数变化实时生效")
        mode_card = Card(radius=24)
        mode_card.lay.addWidget(label("抵消算法", "h2"))
        self.seg_mode = Segmented([("invert", "反相注入", "invert_colors"),
                                   ("fxlms", "FxLMS 自适应", "auto_awesome")])
        self.seg_mode.changed.connect(lambda val: self.on_param("mode", val))
        mode_card.lay.addWidget(self.seg_mode)
        self.lbl_mode = label("直接把参考信号取反、补偿延迟后送到扬声器；简单、稳定，适合稳态低频噪声。", "caption")
        self.lbl_mode.setWordWrap(True)
        mode_card.lay.addWidget(self.lbl_mode)
        v.addWidget(mode_card)

        preset_card = Card(radius=24)
        preset_card.lay.addWidget(label("场景预设", "h2"))
        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.preset_buttons = []
        for name in PRESETS:
            b = QPushButton(name)
            b.setProperty("chip", "1")
            b.setProperty("active", "false")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _, n=name: self.apply_preset(n))
            chips.addWidget(b)
            self.preset_buttons.append((name, b))
        chips.addStretch(1)
        preset_card.lay.addLayout(chips)
        v.addWidget(preset_card)

        sliders = Card(radius=24)
        sliders.lay.addWidget(label("滤波参数", "h2"))
        self.sliders = {}
        specs = [
            ("gain", "反相增益", 0.0, 2.0, lambda x: f"{x:.2f} ×"),
            ("delay_ms", "补偿延迟", 0.0, 20.0, lambda x: f"{x:.1f} ms"),
            ("cutoff_hz", "抵消带宽上限", 100.0, 4000.0, lambda x: f"{x:.0f} Hz"),
            ("mu", "自适应步长 μ", 0.01, 1.0, lambda x: f"{x:.2f}"),
            ("strength", "自适应输出强度", 0.0, 1.5, lambda x: f"{x:.2f} ×"),
            ("limit", "输出软限幅", 0.05, 1.0, lambda x: f"{x:.2f}"),
            ("taps", "滤波器抽头数", 32, 256, lambda x: f"{int(x)}"),
            ("afc", "声反馈中和", 0.0, 1.5, lambda x: f"{x:.2f} ×"),
            ("guard", "啸叫抑制强度", 0.0, 1.0, lambda x: f"{x:.0%}"),
        ]
        for key, cap, lo, hi, fmt in specs:
            s = SliderRow(cap, lo, hi, float(self.engine.params[key]), fmt)
            s.valueChanged.connect(lambda val, k=key: self.on_param(k, val))
            self.sliders[key] = s
            sliders.lay.addWidget(s)
        act = QHBoxLayout()
        self.btn_cal = PillButton("校准反馈 / 次级路径", "sensors", "tonal")
        self.btn_cal.clicked.connect(self.calibrate)
        self.btn_reset = PillButton("恢复默认", "restart_alt", "text")
        self.btn_reset.clicked.connect(lambda: self.apply_preset("低频嗡鸣", report=False))
        act.addWidget(self.btn_cal)
        act.addWidget(self.btn_reset)
        act.addStretch(1)
        sliders.lay.addLayout(act)
        self.lbl_cal = label("校准会短时间播放低音量探针，辨识扬声器→麦克风反馈路径 F̂ / 次级路径 Ŝ，"
                            "结果用于声反馈中和，是防啸叫最有效的一步。", "caption")
        self.lbl_cal.setWordWrap(True)
        sliders.lay.addWidget(self.lbl_cal)
        v.addWidget(sliders)
        v.addStretch(1)
        return self._scroll(w)

    # ---------- 设备 ----------
    def _devices(self):
        w, v = self._page("设备", "选择参考麦克风、误差麦克风与抵消扬声器")
        card = Card(radius=24)
        card.lay.addWidget(label("音频路由", "h2"))
        self.combos = {}
        for key, cap, hint in (("in_device", "参考麦克风", "采集环境噪声 x(t)"),
                               ("err_device", "误差麦克风（可选）", "放在目标静音区，FxLMS 用真实残余 e(t) 收敛"),
                               ("out_device", "抵消扬声器", "输出反相波 y(t)")):
            card.lay.addWidget(label(cap))
            c = QComboBox()
            c.setMinimumHeight(40)
            c.currentIndexChanged.connect(lambda _, k=key: self.on_device(k))
            self.combos[key] = c
            card.lay.addWidget(c)
            l = label(hint, "caption")
            l.setWordWrap(True)
            card.lay.addWidget(l)
        bar = QHBoxLayout()
        self.btn_refresh = PillButton("刷新设备列表", "refresh", "tonal")
        self.btn_refresh.clicked.connect(self.refresh_devices)
        bar.addWidget(self.btn_refresh)
        bar.addStretch(1)
        card.lay.addLayout(bar)
        v.addWidget(card)
        info = Card(tone="low", radius=24)
        info.lay.addWidget(label("运行时", "h2"))
        self.lbl_devinfo = label("—", "caption")
        self.lbl_devinfo.setWordWrap(True)
        info.lay.addWidget(self.lbl_devinfo)
        v.addWidget(info)
        v.addStretch(1)
        return self._scroll(w)

    # ---------- 框架 ----------
    def _service(self):
        w, v = self._page("框架", "TornierService v1 遥测平面 · TornierUpdate v1 更新平面")
        card = Card(radius=24)
        card.lay.addWidget(label("本地服务实例", "h2"))
        self.lbl_svc = label("—", "caption")
        self.lbl_svc.setWordWrap(True)
        self.lbl_svc.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.lay.addWidget(self.lbl_svc)
        v.addWidget(card)

        events = Card(radius=24)
        h = QHBoxLayout()
        h.addWidget(label("事件流 /api/service/state", "h2"))
        h.addStretch(1)
        self.lbl_events_count = Chip("0 条事件")
        h.addWidget(self.lbl_events_count)
        events.lay.addLayout(h)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["时间", "kind", "payload"])
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 92)
        self.table.setColumnWidth(1, 130)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(210)
        events.lay.addWidget(self.table)
        v.addWidget(events)

        upd = Card(radius=24)
        upd.lay.addWidget(label("TornierUpdate 清单", "h2"))
        self.edit_base = QLineEdit(self.cfg.get("update_base", ""))
        self.edit_base.setPlaceholderText("http://192.168.1.10:8443/manifest.json （留空则离线）")
        upd.lay.addWidget(self.edit_base)
        bar = QHBoxLayout()
        self.btn_check = PillButton("检查更新", "update", "tonal")
        self.btn_check.clicked.connect(self.check_update)
        self.btn_rollback = PillButton("回滚一层", "undo", "text")
        self.btn_rollback.clicked.connect(self.rollback)
        bar.addWidget(self.btn_check)
        bar.addWidget(self.btn_rollback)
        bar.addStretch(1)
        upd.lay.addLayout(bar)
        self.lbl_upd = label("遵循 update/contract.md：版本比较 → 下载 → size/sha256 校验 → 原子替换 → current.json。", "caption")
        self.lbl_upd.setWordWrap(True)
        upd.lay.addWidget(self.lbl_upd)
        v.addWidget(upd)
        v.addStretch(1)
        return self._scroll(w)

    # ---------- 原理 ----------
    def _about(self):
        w, v = self._page("原理与局限", "前馈主动降噪 FxLMS · 诚实地说明它能做什么")
        card = Card(radius=24)
        text = QTextBrowser()
        text.setOpenExternalLinks(True)
        text.setHtml(f"""
        <div style="font-family:'Segoe UI','Microsoft YaHei'; line-height:1.75;">
        <h2 style="font-size:16px;">信号链</h2>
        <p>麦克风采集环境噪声 <b>x(t)</b>，控制滤波器 <b>w</b> 生成反相波 <b>y = w * x</b>，
        经扬声器播出后在目标点与原始噪声 <b>d(t)</b> 叠加，理想情况下
        <b>d + S·y ≈ 0</b>（S 为扬声器→目标点的次级路径）。</p>
        <p>FxLMS 用估计的 <b>Ŝ</b> 过滤参考信号得到 <b>x̂</b>，再按
        <b>w ← w − μ·e·x̂/(‖x̂‖²+ε)</b> 逐抽头自适应；「反相注入」模式则直接
        y = −gain·x(t−Δ)，不收敛但更直观。低通与软限幅保证只处理低频。</p>
        <h2 style="font-size:16px;">防啸叫（声学反馈闭环）</h2>
        <p>麦克风会把扬声器的反相波再采回来：<b>x = d + F·y</b>，与 <b>y = −gain·x</b>
        构成闭环，环路增益 ≥1 且相位满足正反馈时就是刺耳的啸叫。三层防护：</p>
        <ol>
          <li><b>声反馈中和（AFC）</b>：用校准出的 <b>F̂</b> 估计回授并从参考信号里减掉
              <b>x₀ = x − F̂·y</b>，控制滤波器只看「干净的」噪声，从根上断开闭环；
              中和严格因果（F̂ 的首采样为 0，只用已播出的 y 的历史）。</li>
          <li><b>自适应陷波</b>：窄带峰值持续上升且频点稳定时判定为自激，在输出加高 Q
              二阶陷波器，只削该频点、不动邻频；冷却期结束自动旁路。</li>
          <li><b>稳定保护</b>：按残余反馈 <b>‖F̂‖₁</b> 设 <b>gain ≤ 0.75/‖残余‖</b> 的环路增益上限，
              检测期间压低输出增益并同步冻结 FxLMS 步长，恢复后缓慢回升。
              「调校」里的「声反馈中和 / 啸叫抑制强度」可分别开关。</li>
        </ol>
        <h2 style="font-size:16px;">现实约束（重要）</h2>
        <ul>
          <li>抵消只在<b>误差麦克风附近</b>成立；只配一支麦克风时，程序把参考麦克风位置当作「虚拟误差点」，
              面板里的抵销量是<b>模型估计值</b>，不是整个房间的实测降噪。</li>
          <li>WASAPI 共享模式的往返延迟通常 10–50 ms， causality 决定了<b>窄带 / 稳态低频</b>
              （嗡鸣、风扇、空调）最有效；宽频或突发噪声往往无法抵消，甚至变响。</li>
          <li>麦克风会听到扬声器发出的反相波，形成声学反馈；AFC 依赖 F̂ 的准确性，
              <b>换了设备摆放位置请重新「校准次级路径」</b>；把参考麦克风远离扬声器、
              加一支误差麦克风仍是最有效的物理手段。</li>
          <li>请先以低音量试听，逐步提高增益；输出有软限幅，但硬件仍可能过载。</li>
        </ul>
        <h2 style="font-size:16px;">工程</h2>
        <p>基于 <b>TornierService v1</b> 事件契约（client/tornier-service.js 的 Python 移植 +
        server/route.js 的本地 SQLite 适配器 + /state 回放），以及 <b>TornierUpdate v1</b>
        清单/原子替换/回滚；界面取色规则参考 <b>material-you-theme-netease</b>；
        图标为 Google <b>Material Symbols Outlined</b>（fonts.google.com/icons，随程序离线附带）。</p>
        <p style="opacity:.65;">{APP_NAME} v{APP_VERSION} · 本地 GUI 应用，不开命令行窗口、不上传任何音频。</p>
        </div>
        """)
        text.setMinimumHeight(430)
        card.lay.addWidget(text)
        v.addWidget(card)
        v.addStretch(1)
        return self._scroll(w)

    # ---------- 主题 ----------
    def apply_theme(self):
        dark = bool(self.cfg.get("dark", True))
        seed = self.cfg.get("seed")
        if self.cfg.get("dynamic") and self.cfg.get("last_spectrum"):
            seed = seed_from_spectrum(self.cfg["last_spectrum"], dark)
        self.p = make_palette(self.cfg.get("scheme", "极夜蓝"), dark, seed)
        self.setStyleSheet(qss(self.p, dark))
        for w in self.findChildren(QWidget):
            if isinstance(w, WaveCanvas):
                w.set_palette(self.p)
            elif isinstance(w, Meter):
                w.set_color(self.p["primary"] if w is not self.m_res else self.p["anti"])
            elif isinstance(w, Glyph):
                w.set_color(self.p["on_surface_variant"])
            elif hasattr(w, "restyle"):
                w.restyle(self.p)
        self.app_glyph.set_color(self.p["on_primary_container"])
        for t in getattr(self, "tiles", {}).values():
            t.restyle(self.p)
        self.btn_theme._glyph = "dark_mode" if dark else "light_mode"
        self.btn_theme.restyle(self.p)
        self.btn_dyn.restyle(self.p, self.p["primary"] if self.cfg.get("dynamic") else None)
        self.seg_mode.set_value(self.engine.params["mode"])
        self.seg_mode.restyle(self.p)
        self.nav.restyle(self.p)
        for b in (self.btn_power, self.btn_cal, self.btn_refresh, self.btn_check, self.btn_reset, self.btn_rollback):
            b.restyle(self.p)
        self.status_chip.setStyleSheet(
            f"background:{self.p['surface_high']}; color:{self.p['on_primary_container']};"
            f"border-radius:999px; padding:5px 12px;")

    def open_palette_menu(self):
        m = QMenu(self)
        m.setStyleSheet(f"QMenu {{ background:{self.p['surface_tonal']}; color:{self.p['on_surface']};"
                        f"border:1px solid {self.p['outline']}; border-radius:14px; padding:6px; }}"
                        f"QMenu::item {{ padding:8px 22px; border-radius:8px; }}"
                        f"QMenu::item:selected {{ background:{self.p['primary_container']}; }}")
        for name in SCHEMES:
            a = QAction(name, self)
            a.triggered.connect(lambda _, n=name: self.set_scheme(n))
            m.addAction(a)
        m.exec(QCursor.pos())

    def set_scheme(self, name):
        self.cfg["scheme"] = name
        self.cfg["seed"] = None
        self.cfg["dynamic"] = False
        self.btn_dyn.setChecked(False)
        self.svc.event("param", {"name": "scheme", "value": name})
        self.apply_theme()
        self.save()

    def toggle_theme(self):
        self.cfg["dark"] = not self.cfg.get("dark", True)
        self.svc.event("param", {"name": "dark", "value": self.cfg["dark"]})
        self.apply_theme()
        self.save()

    def toggle_dynamic(self):
        self.cfg["dynamic"] = self.btn_dyn.isChecked()
        self.svc.event("param", {"name": "dynamic_color", "value": self.cfg["dynamic"]})
        self.apply_theme()
        self.save()

    def _navigate(self, i):
        self.stack.setCurrentIndex(i)
        self.svc.event("pageview", {"page": NAV[i][0]})

    # ---------- 交互 ----------
    def on_param(self, key, value):
        if key == "taps":
            value = int(round(value / 32) * 32)
        self.engine.set_param(key, value)
        self.svc.param(key, round(value, 3) if isinstance(value, float) else value)
        if key == "mode":
            self.lbl_mode.setText(
                "直接把参考信号取反、补偿延迟后送到扬声器；简单、稳定，适合稳态低频噪声。"
                if value == "invert" else
                "归一化 filtered-x LMS：用次级路径模型 Ŝ 过滤参考信号，按残余噪声逐抽头收敛；"
                "适合窄带稳态噪声，需要一点时间收敛。")
            self.tiles["mode"].set_value("自适应 FxLMS" if value == "fxlms" else "反相注入")
        self.cfg["params"] = dict(self.engine.params)
        self.save()

    def apply_preset(self, name, report=True):
        p = {**PROTECTION, **PRESETS[name]}
        for k, v in p.items():
            self.engine.set_param(k, v)
        for k, s in self.sliders.items():
            s.set_value(float(self.engine.params[k]))
        self.seg_mode.set_value(self.engine.params["mode"])
        self.seg_mode.restyle(self.p)
        self.tiles["mode"].set_value("自适应 FxLMS" if p["mode"] == "fxlms" else "反相注入")
        for n, b in self.preset_buttons:
            b.setProperty("active", "true" if n == name else "false")
            b.style().unpolish(b)
            b.style().polish(b)
        if report:
            self.svc.event("preset", {"name": name, "mode": p["mode"], "cutoff": p["cutoff_hz"]})
        self.cfg["params"] = dict(self.engine.params)
        self.save()

    def toggle_engine(self):
        if self.engine.state == "running":
            dur = time.time() - self.engine.started_at
            self.engine.stop()
            self.svc.event("anc.stop", {"duration": round(dur, 1), "mode": self.cfg["params"].get("mode", "invert")})
            self.btn_power.set_label("启动降噪", "play_arrow")
            self.btn_power.restyle(self.p)
        else:
            ok = self.engine.start()
            self.svc.event("anc.start", {"ok": ok, "mode": self.engine.params["mode"],
                                         "in": self.engine.params["in_device"],
                                         "out": self.engine.params["out_device"]})
            if ok:
                self.btn_power.set_label("停止降噪", "pause")
                self.btn_power.restyle(self.p)
        self.update_status()

    def calibrate(self):
        if self.engine.state != "running":
            self.lbl_cal.setText("请先启动降噪，再校准次级路径。")
            return
        self.engine.calibrate()
        self.svc.event("anc.calibrate", {"err_mic": self.engine.params.get("err_device")})
        self.lbl_cal.setText("正在播放探针并辨识 F̂ / Ŝ…约 1 秒后完成。")

    def refresh_devices(self):
        self.devices, self.apis = self.engine.devices()
        for key, combo in self.combos.items():
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("（不使用）" if key == "err_device" else "（默认）", None)
            for d in self.devices:
                if (d["in"] > 0) if key != "out_device" else (d["out"] > 0):
                    combo.addItem(f"{d['name']}  ·  {d['api'].replace('Windows ', '')}", d["index"])
            cur = self.engine.params.get(key)
            idx = combo.findData(cur)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            combo.blockSignals(False)
        n_in = sum(1 for d in self.devices if d["in"] > 0)
        n_out = sum(1 for d in self.devices if d["out"] > 0)
        self.lbl_devinfo.setText(
            f"检测到 {len(self.devices)} 个 PortAudio 设备（{n_in} 输入 / {n_out} 输出），"
            f"主机 API：{', '.join(a.replace('Windows ', '') for a in self.apis)}。\n"
            f"优先选 WASAPI 设备以获得最低延迟；误差麦克风留空时使用参考麦克风作为虚拟误差点。")

    def on_device(self, key):
        combo = self.combos[key]
        val = combo.currentData()
        if combo.currentIndex() <= 0:
            val = None
        self.engine.params[key] = val
        self.svc.event("device.select", {"name": key, "value": val})
        self.cfg["params"] = dict(self.engine.params)
        self.save()
        if self.engine.state == "running":
            self.lbl_devinfo.setText("设备已变更，下次启动降噪时生效。")

    def check_update(self):
        base = self.edit_base.text().strip()
        self.cfg["update_base"] = base
        self.save()
        if not base:
            self.lbl_upd.setText("离线模式：未配置清单地址，未发起任何网络请求。")
            return
        self.lbl_upd.setText("正在检查清单…")
        cur = update_plane.read_current(config.data_dir(), SERVICE_KEY)

        def job():
            m = update_plane.fetch_manifest(base, SERVICE_KEY, "stable", cur.get("version", "0.0.0"))
            if m is None:
                return {"ok": True, "msg": f"已是最新版本（{cur.get('version')}）", "manifest": None}
            data = update_plane.download(m, base)
            target = update_plane.apply(config.data_dir(), m, data)
            self.svc.event("update", {"version": m.get("version"), "prev": cur.get("version")})
            self.svc.event("device_status", {"app": SERVICE_KEY, "version": m.get("version")})
            return {"ok": True, "msg": f"已更新到 {m.get('version')} · {target}", "manifest": m}

        self._run_worker(job, self.on_update_done)

    def on_update_done(self, r):
        self.lbl_upd.setText(r.get("msg") or ("失败：" + str(r.get("msg"))))
        self.refresh_service()

    def rollback(self):
        def job():
            target = update_plane.rollback(config.data_dir())
            cur = update_plane.read_current(config.data_dir(), SERVICE_KEY)
            self.svc.event("update", {"version": cur.get("version"), "rollback": True})
            return {"ok": True, "msg": f"已回滚 · {target}"}
        self._run_worker(job, self.on_update_done)

    def _run_worker(self, fn, slot):
        w = UpdateWorker(fn, self)
        w.done.connect(slot)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        self._workers.append(w)
        w.start()

    def refresh_service(self):
        h = self.svc.health()
        s = self.host.stats(SERVICE_KEY)
        self.lbl_svc.setText(
            f"service_key: {SERVICE_KEY}    uid: {self.svc.uid}    平台: {h.get('platform', '离线')} "
            f"(v{h.get('version', 1)})\n"
            f"本地端点: {self.svc.endpoint}    健康检查: {'ok' if h.get('ok') else '不可用'}\n"
            f"事件总数: {s['total']}    伪云组: {self.svc.group or '（未设置）'}    "
            f"当前版本: {update_plane.read_current(config.data_dir(), SERVICE_KEY).get('version')}")
        self.lbl_events_count.setText(f"{s['total']} 条事件")
        from .service.local_host import _parse
        if self.svc.group:
            events = self.svc.state(since=self._since, group=self.svc.group).get("events", [])
        else:
            events = [{"id": r[0], "kind": r[1], "ts": r[2], "payload": _parse(r[3])}
                      for r in reversed(s["recent"]) if r[0] > self._since]
        for e in events:
            self._since = max(self._since, int(e.get("id") or 0))
            self.table.insertRow(0)
            ts = time.strftime("%H:%M:%S", time.localtime(int(e.get("ts") or time.time())))
            self.table.setItem(0, 0, QTableWidgetItem(ts))
            self.table.setItem(0, 1, QTableWidgetItem(str(e.get("kind") or "")))
            self.table.setItem(0, 2, QTableWidgetItem(
                json.dumps(e.get("payload") or {}, ensure_ascii=False)[:120]))
        while self.table.rowCount() > 120:
            self.table.removeRow(self.table.rowCount() - 1)

    # ---------- 定时刷新 ----------
    def update_status(self):
        s = self.engine.snapshot()
        running = s["state"] == "running"
        text = {"idle": "已就绪", "running": "降噪运行中", "error": "启动失败"}.get(s["state"], s["state"])
        if running and s["howl_hz"] > 0:
            text = "啸叫抑制中"
        self.status_chip.setText(text)
        self.hero_state.setText("正在抵消" if running else "降噪未启动")
        if s["state"] == "error":
            self.hero_hint.setText(s["message"])
        elif running:
            self.hero_hint.setText("反相波正在从扬声器播出 · 请保持低音量试听")
        else:
            self.hero_hint.setText("启动后实时显示模型估计的抵销量")

    def tick(self):
        self._tick += 1
        s = self.engine.snapshot()
        running = s["state"] == "running"
        self.canvas.set_data(s["wave"], s["anti"], s["spectrum"], running)
        att = s["attenuation"]
        self.hero_db.setText(f"{att:+.1f} dB" if running else "— dB")
        self.m_in.set_value(max(0.0, (s["in_db"] + 70) / 70))
        self.m_out.set_value(max(0.0, (s["out_db"] + 70) / 70))
        self.m_res.set_value(max(0.0, min(1.0, abs(att) / 30 if att < 0 else 0.04)))
        self.l_in.setText(f"{s['in_db']:.1f} dBFS")
        self.l_out.setText(f"{s['out_db']:.1f} dBFS")
        self.l_res.setText(f"{att:+.1f} dB")
        self.m_fb.set_value(max(0.0, (s["feedback_db"] + 70) / 70))
        self.l_fb.setText(f"{s['feedback_db']:.1f} dBFS")
        howl = s["howl_hz"]
        self.tiles["guard"].set_value(f"抑制 {howl/1000:.1f} kHz" if howl > 0
                                      else (f"压低 {s['guard']*100:.0f}%" if s["guard"] < 0.95 else "正常"))
        if howl > 0 and howl != getattr(self, "_last_howl", 0):
            self.svc.event("anc.howl", {"hz": round(howl), "guard": round(s["guard"], 2)})
        self._last_howl = howl
        if running:
            self.tiles["latency"].set_value(f"{s['latency_ms']:.1f} ms")
            self.tiles["rate"].set_value(f"{s['rate']/1000:.1f} kHz / {s['block']}")
            up = int(s["uptime"])
            self.tiles["uptime"].set_value(f"{up//60:02d}:{up%60:02d}")
            if time.time() - self._last_metric > 10:
                self._last_metric = time.time()
                self.svc.metric("attenuation", round(att, 2))
                self.svc.metric("latency_ms", s["latency_ms"])
                self.svc.metric("guard_level", round(s["guard"], 2))
        if self._tick % 10 == 0:
            self.update_status()
            if self.engine.calibrating() is False and "正在播放探针" in self.lbl_cal.text():
                self.lbl_cal.setText(self.engine.message + "（F̂ / Ŝ 已保存到配置）")
                self.cfg["shat"] = [round(float(v), 5) for v in self.engine.shat]
                self.cfg["fhat"] = [round(float(v), 5) for v in self.engine.fhat]
                self.cfg["fb_confidence"] = self.engine.fb_confidence
                self.save()
                self.svc.event("anc.calibrated", {
                    "delay": int(abs(self.engine.shat).argmax()),
                    "feedback_gain": round(float(abs(self.engine.fhat).sum()), 3)})
            if self.cfg.get("dynamic") and running:
                self.cfg["last_spectrum"] = s["spectrum"]
                if self._tick % 100 == 0:
                    self.apply_theme()
        if self._tick % 50 == 0:
            self.refresh_service()

    def save(self):
        config.save(self.cfg)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()

    def closeEvent(self, e):
        if self.engine.state == "running":
            self.svc.event("anc.stop", {"duration": round(time.time() - self.engine.started_at, 1)})
        self.engine.stop(silent=True)
        self.cfg["params"] = dict(self.engine.params)
        self.cfg["shat"] = [round(float(v), 5) for v in self.engine.shat]
        self.cfg["fhat"] = [round(float(v), 5) for v in self.engine.fhat]
        self.cfg["fb_confidence"] = self.engine.fb_confidence
        self.save()
        self.svc.event("device_status", {"app": SERVICE_KEY, "version": APP_VERSION, "offline": True})
        self.timer.stop()
        time.sleep(0.15)  # 给后台上报队列留一点时间
        self.svc.stop()
        self.host.stop()
        super().closeEvent(e)
