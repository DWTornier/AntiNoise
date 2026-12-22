"""低延迟声学引擎：参考麦克风 → 数字反相/自适应滤波 → 抵消扬声器。

信号约定（前馈 ANC）：
  x  参考麦克风采到的原始噪声（含 F*y 的声学回授）
  F  扬声器 → 参考麦克风的声学反馈路径（啸叫的根源）
  F̂  F 的辨识模型（校准得到），用于声反馈中和 x₀ = x − F̂*y
  w  控制滤波器（FxLMS 自适应，或固定反相增益），输入是 x₀ 而非 x
  y  = w * x₀                     注入扬声器的反相波
  S  次级路径（扬声器 → 目标点/误差麦克风，含 DAC、功放、空气传播）
  Ŝ  次级路径模型（校准得到，或用「延迟 + 低通」近似）
  e  = d + S*y                    残余噪声；无误差麦克风时用 d + Ŝ*y 合成
  x̂  = Ŝ * x₀                    filtered reference
  w -= μ · e · x̂ / (‖x̂‖² + ε)    归一化 FxLMS

防啸叫三层：① AFC 用 F̂ 从参考信号里减掉扬声器回授，先断开闭环；
② 检测到窄带自激峰时对输出加自适应陷波；③ 环路增益上限 + 增益压低 + 冻结自适应。
只有一支麦克风时，用参考麦克风的位置作为「虚拟误差点」，本质上是把
自适应回声抵消的框架搬来做前馈降噪；抵消只在该点附近成立。GUI 的
「原理」页面会明确写出这个限制。
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque

import numpy as np

try:
    import sounddevice as sd
except Exception:  # 打包环境缺 PortAudio 时，UI 仍可正常启动
    sd = None

SR_CHOICES = (48000, 44100)
BLOCK_CHOICES = (128, 256, 384)
WAVE_POINTS = 96
BANDS = 28


def dbfs(v: float) -> float:
    return 20.0 * math.log10(max(float(v), 1e-7))


def lowpass_taps(cutoff_hz: float, rate: int, n: int = 33) -> np.ndarray:
    """窗化 sinc 低通：ANC 只在低频有效，高频注入只会变成新的噪声。"""
    fc = min(max(cutoff_hz, 60.0), rate * 0.45)
    m = n - 1
    i = np.arange(n) - m / 2.0
    h = np.sinc(2.0 * fc / rate * i)
    h *= np.hanning(n)
    h /= max(h.sum(), 1e-9)
    return h.astype(np.float32)


class Fir:
    """带历史状态的 FIR，按块处理，纯 numpy（无 scipy 依赖）。"""

    def __init__(self, taps=None, size=1):
        self.taps = np.zeros(size, dtype=np.float32) if taps is None else np.asarray(taps, dtype=np.float32)
        self.hist = np.zeros(max(0, len(self.taps) - 1), dtype=np.float32)

    def set_taps(self, taps):
        taps = np.asarray(taps, dtype=np.float32)
        self.taps = taps
        self.hist = np.zeros(max(0, len(taps) - 1), dtype=np.float32)

    def __call__(self, x: np.ndarray) -> np.ndarray:
        L = len(self.taps)
        if L == 0:
            return np.zeros_like(x)
        need = L - 1
        buf = np.concatenate((self.hist, x))
        self.hist = buf[-need:].copy() if need else buf[:0].copy()
        return np.convolve(buf, self.taps)[L - 1:L - 1 + len(x)].astype(np.float32)


class BiquadNotch:
    """二阶陷波器（DF-II transposed），只在检测到自激时启用，Q 高、不伤及邻频。"""

    def __init__(self, rate: int):
        self.rate = rate
        self.active = False
        self.reset()

    def reset(self):
        self.active = False
        self.b0, self.b1, self.b2, self.a1, self.a2 = 1.0, 0.0, 0.0, 0.0, 0.0
        self.z1 = self.z2 = 0.0

    def set(self, f0: float, q: float = 18.0):
        f0 = min(max(f0, 60.0), self.rate * 0.45)
        w0 = 2.0 * math.pi * f0 / self.rate
        alpha = math.sin(w0) / (2.0 * q)
        c = math.cos(w0)
        a0 = 1.0 + alpha
        self.b0 = 1.0 / a0
        self.b1 = -2.0 * c / a0
        self.b2 = 1.0 / a0
        self.a1 = -2.0 * c / a0
        self.a2 = (1.0 - alpha) / a0
        self.z1 = self.z2 = 0.0
        self.active = True

    def __call__(self, x: np.ndarray) -> np.ndarray:
        if not self.active:
            return x
        out = np.empty_like(x)
        z1, z2 = self.z1, self.z2
        b0, b1, b2, a1, a2 = self.b0, self.b1, self.b2, self.a1, self.a2
        for i, v in enumerate(x):
            o = b0 * v + z1
            z1 = b1 * v - a1 * o + z2
            z2 = b2 * v - a2 * o
            out[i] = o
        self.z1, self.z2 = float(z1), float(z2)
        return out


class ANCEngine:
    """所有音频回调都在 PortAudio 线程里；GUI 通过 snapshot() 取指标。"""

    def __init__(self):
        self.params = {
            "mode": "invert",        # invert | fxlms
            "gain": 0.85,            # 反相注入增益
            "delay_ms": 0.0,         # 声学/系统补偿延迟
            "cutoff_hz": 700.0,      # 抵消带宽上限
            "mu": 0.08,              # FxLMS 归一化步长
            "taps": 128,             # 控制滤波器长度
            "strength": 0.9,         # 自适应输出强度
            "limit": 0.55,           # 软限幅
            "afc": 1.0,              # 声反馈中和强度（0 关闭）
            "guard": 0.85,           # 啸叫抑制强度（0 关闭）
            "in_device": None,
            "err_device": None,
            "out_device": None,
        }
        self.state = "idle"
        self.message = "就绪"
        self.rate = 48000
        self.blocksize = 128
        self.in_ch = 1
        self.out_ch = 2
        self.started_at = 0.0
        self.shat = np.zeros(48, dtype=np.float32)
        self.shat[8] = 0.9
        # F̂：扬声器→参考麦克风反馈路径（物理增益，校准后更新；首采样必须为 0 保证因果）
        self.fhat = np.zeros(48, dtype=np.float32)
        self.fhat[8] = 0.18
        self.fb_confidence = 0.0  # F̂ 拟合优度；0 表示模型不可信，环路增益上限要保守
        self.fb_fir = Fir(self.fhat)
        self._fb_saved_hist = np.zeros(47, dtype=np.float32)
        self.notch = BiquadNotch(self.rate)
        self.guard_level = 1.0
        self.howl_hz = 0.0
        self.howl_hits = 0
        self.howl_cooldown = 0
        self._prev_rms = 0.0
        self._slow_rms = 0.0
        self._peak_k = 0
        self._peak_persist = 0
        self._slow_peak = 0.0
        self._detect_warmup = 40
        self.loop_margin = 1.0
        self._lock = threading.Lock()
        self._metrics = self._blank_metrics()
        self._wave_x = np.zeros(2048, dtype=np.float32)
        self._wave_y = np.zeros(2048, dtype=np.float32)
        self._wave_pos = 0
        self._queue = deque(maxlen=8)
        self._err_queue = deque(maxlen=8)
        self._in_stream = None
        self._err_stream = None
        self._out_stream = None
        self._cal = None
        self._build_dsp()

    # ---------- 设备 ----------
    @staticmethod
    def available() -> bool:
        return sd is not None

    @staticmethod
    def devices():
        if sd is None:
            return [], []
        try:
            apis = sd.query_hostapis()
            out = []
            for i, d in enumerate(sd.query_devices()):
                api = apis[d["hostapi"]]["name"] if d["hostapi"] < len(apis) else ""
                out.append({
                    "index": i, "name": d["name"], "api": api,
                    "in": int(d["max_input_channels"]), "out": int(d["max_output_channels"]),
                    "rate": float(d.get("default_samplerate") or 48000),
                })
            return out, [a["name"] for a in apis]
        except Exception:
            return [], []

    def defaults(self):
        devs, _ = self.devices()
        if not devs:
            return None, None, None
        ins = [d for d in devs if d["in"] > 0]
        outs = [d for d in devs if d["out"] > 0]
        def pick(seq):
            wasapi = [d for d in seq if "WASAPI" in d["api"].upper()]
            return (wasapi or seq)[0]["index"]
        return (pick(ins) if ins else None, None, pick(outs) if outs else None)

    # ---------- DSP ----------
    def _build_dsp(self):
        p = self.params
        self.lp_x = Fir(lowpass_taps(p["cutoff_hz"], self.rate))
        self.lp_y = Fir(lowpass_taps(p["cutoff_hz"], self.rate))
        self.lp_e = Fir(lowpass_taps(p["cutoff_hz"], self.rate))
        n = int(p["taps"])
        self.w = np.zeros(n, dtype=np.float32)
        self.fy = Fir(np.zeros(n, dtype=np.float32))
        self.xf_hist = np.zeros(max(0, n - 1), dtype=np.float32)
        self.fx = Fir(np.asarray(self.shat, dtype=np.float32))
        self.fe = Fir(np.asarray(self.shat, dtype=np.float32))
        self.fmetric = Fir(np.asarray(self.shat, dtype=np.float32))
        self.delay_hist = np.zeros(max(1, int(self.rate * p["delay_ms"] / 1000.0)), dtype=np.float32)
        self.fb_fir.set_taps(self.fhat)
        self._fb_saved_hist = self.fb_fir.hist.copy()
        self.notch.reset()
        self.guard_level = 1.0
        self.howl_hz = 0.0
        self.howl_hits = 0
        self.howl_cooldown = 0
        self._prev_rms = 0.0
        self._slow_rms = 0.0
        self._peak_k = 0
        self._peak_persist = 0
        self._slow_peak = 0.0
        self._detect_warmup = 40
        self.fade = 0.0
        self._wave_x = np.zeros(2048, dtype=np.float32)
        self._wave_y = np.zeros(2048, dtype=np.float32)
        self._wave_pos = 0

    def set_param(self, key, value):
        p = self.params
        if key not in p:
            return
        rebuild = key in ("cutoff_hz", "taps", "delay_ms")
        p[key] = value
        if rebuild:
            with self._lock:
                self._build_dsp()

    def set_shat(self, taps):
        self.set_paths(shat=taps)

    def set_paths(self, shat=None, fhat=None):
        """Ŝ 用于 FxLMS / 残余估计；F̂（物理增益）用于声反馈中和。"""
        with self._lock:
            if shat is not None:
                self.shat = np.asarray(shat, dtype=np.float32).copy()
                self.shat[0] = 0.0  # 次级路径至少有一个采样的声学延迟
                self.fx.set_taps(self.shat)
                self.fe.set_taps(self.shat)
                self.fmetric.set_taps(self.shat)
            if fhat is not None:
                h = np.clip(np.asarray(fhat, dtype=np.float32), -0.9, 0.9).copy()
                h[0] = 0.0  # 当前块的 y 尚未播出，中和必须是严格因果的
                l1 = float(np.sum(np.abs(h)))
                if l1 > 1.0:  # 物理回授增益不会大于 1，越界说明拟合失真
                    h *= 1.0 / l1
                self.fhat = h
                self.fb_fir.set_taps(self.fhat)
                self._fb_saved_hist = self.fb_fir.hist.copy()

    def _feedback_tail(self, n: int) -> np.ndarray:
        """用上一段已播出的 y 的历史，估计当前块麦克风里的扬声器回授 F̂*y。"""
        self._fb_saved_hist = self.fb_fir.hist.copy()
        return self.fb_fir(np.zeros(n, dtype=np.float32))

    def _push_feedback(self, y: np.ndarray):
        need = max(0, len(self.fb_fir.taps) - 1)
        self.fb_fir.hist = (np.concatenate((self._fb_saved_hist, y))[-need:]
                            if need else y[:0].copy()).astype(np.float32)

    def _detect_howl(self, x: np.ndarray):
        """窄带峰值 + 电平持续上涨 = 自激；压低增益、加陷波、冻结自适应。"""
        self._detect_warmup = max(0, self._detect_warmup - 1)
        a = np.roll(self._wave_x, -self._wave_pos)[-1024:]
        if len(a) < 1024 or self._detect_warmup > 0:
            return
        sp = np.abs(np.fft.rfft(a * np.hanning(1024)))
        lo = max(6, int(300 * 1024 / self.rate))
        hi = min(len(sp) - 1, int(min(5000.0, self.rate * 0.45) * 1024 / self.rate))
        if hi <= lo + 2:
            return
        k = lo + int(np.argmax(sp[lo:hi]))
        f0 = k * self.rate / 1024
        # 用全带均值做分母：低频稳态噪声占主导时不会把泄漏旁瓣误判成自激峰
        ratio = float(sp[k]) / (float(np.mean(sp[2:hi])) + 1e-9)
        rms = float(np.sqrt(np.mean(x * x)))
        self._slow_rms = 0.995 * self._slow_rms + 0.005 * rms
        self._prev_rms = 0.9 * self._prev_rms + 0.1 * rms
        # 峰值是否稳定在同一频点（稳态窄带噪声也会是「单峰」，靠这一点区分）
        self._peak_persist = self._peak_persist + 1 if abs(k - self._peak_k) <= 1 else 0
        self._peak_k = k
        self._slow_peak = 0.99 * self._slow_peak + 0.01 * float(sp[k])
        growing = ((self._slow_rms > 0.002 and rms > max(0.008, 1.35 * self._slow_rms))
                   or float(sp[k]) > max(0.01, 1.3 * self._slow_peak))
        tonal = (ratio > 12.0 and f0 > 300.0 and self._peak_persist >= 3 and growing)
        if tonal and self.params["guard"] > 0:
            self.howl_hits += 1
            if self.howl_hits >= 3:
                self.howl_hz = f0
                self.guard_level = max(0.12, self.guard_level * 0.65)
                self.notch.set(f0)
                self.howl_cooldown = max(self.howl_cooldown, int(1.5 * self.rate / self.blocksize))
                self.howl_hits = 0
        else:
            self.howl_hits = max(0, self.howl_hits - 1)
            self.guard_level = min(1.0, self.guard_level + 0.004)
            if self.howl_cooldown == 0:
                self.howl_hz = 0.0

    def _process(self, x: np.ndarray, err: np.ndarray | None) -> np.ndarray:
        p = self.params
        n = len(x)
        # ① 声反馈中和：把 F̂*y 从参考信号里减掉，先断开 x → y → x 的闭环
        fb = self._feedback_tail(n)
        x0 = x - float(p["afc"]) * fb
        d = self.lp_x(x0)
        delayed = self._delay(d)
        # ③ 环路增益上限：gain · ‖残余反馈‖₁ < 0.75，留足稳定裕度
        afc_eff = min(float(p["afc"]), 1.0)
        quality = min(1.0, float(np.sum(np.abs(self.fhat))) * self.fb_confidence)
        # 模型不可信时按「最多还有 0.5 的未建模回授」留裕度，避免 AFC 关闭却放开增益
        residual = 0.02 + (1.0 - afc_eff * quality) * 0.5
        g_max = 0.75 / residual
        self.loop_margin = min(1.0, g_max / max(float(p["gain"]) if p["mode"] == "invert"
                                                else float(p["strength"]), 1e-3))
        e_signal = None
        if p["mode"] == "invert":
            y = -min(float(p["gain"]), g_max) * delayed
        else:
            self.fy.taps = self.w
            y = self.fy(d) * min(float(p["strength"]), g_max)
        y = self.lp_y(y)
        duck = 1.0 - float(p["guard"]) * (1.0 - self.guard_level)
        y *= duck
        lim = max(float(p["limit"]), 0.02)
        y = np.tanh(y / lim) * lim
        self.fade = min(1.0, self.fade + len(y) / max(self.rate * 0.05, 1))
        y *= self.fade
        # ② 自适应陷波（仅在检测到自激后的冷却期内生效）
        if self.howl_cooldown > 0:
            y = self.notch(y)
            self.howl_cooldown -= 1
            if self.howl_cooldown == 0:
                self.notch.reset()
        if p["mode"] == "fxlms":
            # 用实际注入的 y 计算残余，再按 filtered-x 的抽头梯度下降
            xf = self.fx(d)
            e = self.lp_e(err) if err is not None else d + self.fe(y)
            L = len(self.w)
            xf_ext = np.concatenate((self.xf_hist, xf))
            self.xf_hist = xf_ext[-(L - 1):].copy() if L > 1 else xf_ext[:0].copy()
            # ∂e²/∂w[k] ≈ Σ e[n]·x̂[n−k]，一次相关得到全部抽头的梯度
            grad = np.correlate(xf_ext, e, mode="valid")[::-1]
            energy = float(np.dot(xf_ext, xf_ext)) / len(xf_ext) + 1e-5
            mu_eff = float(p["mu"]) * (0.15 + 0.85 * self.guard_level)
            self.w = (self.w - mu_eff * grad / (len(e) * energy) * 0.015) * 0.9995
            np.clip(self.w, -1.5, 1.5, out=self.w)
            e_signal = e
        # 可视化与指标
        self._wave_x[self._wave_pos:self._wave_pos + n] = x[:n]
        self._wave_y[self._wave_pos:self._wave_pos + n] = y[:n]
        self._wave_pos = (self._wave_pos + n) % len(self._wave_x)
        self._detect_howl(x)
        self._push_feedback(y)
        rms_in = float(np.sqrt(np.mean(x * x)) + 1e-7)
        rms_out = float(np.sqrt(np.mean(y * y)) + 1e-7)
        e_est = e_signal if e_signal is not None else d + self.fmetric(y)
        rms_e = float(np.sqrt(np.mean(e_est * e_est)) + 1e-7)
        rms_d = float(np.sqrt(np.mean(d * d)) + 1e-7)
        att = 20 * math.log10(rms_e / rms_d) if rms_d > 1e-6 else 0.0
        metrics = {
            "in_db": dbfs(rms_in), "out_db": dbfs(rms_out),
            "attenuation": max(-40.0, min(20.0, att)),
            "w_norm": float(np.sqrt(np.dot(self.w, self.w))),
            "queue": len(self._queue),
            "guard": self.guard_level, "howl_hz": self.howl_hz,
            "feedback_db": dbfs(float(np.sqrt(np.mean(fb * fb)))),
            "loop_margin": self.loop_margin,
            "wave": self._downsample(),
            "anti": self._downsample_anti(),
            "spectrum": self._spectrum(),
        }
        with self._lock:
            self._metrics.update(metrics)
        return y.astype(np.float32)

    def _delay(self, x: np.ndarray) -> np.ndarray:
        d = len(self.delay_hist) - 1  # 预留 1 个块的历史，0 表示即时
        if d <= 0:
            return x
        buf = np.concatenate((self.delay_hist[-d:], x))
        self.delay_hist = buf[-d:].copy()
        return buf[:len(x)]

    def _downsample(self):
        a = np.roll(self._wave_x, -self._wave_pos)
        return np.interp(np.linspace(0, len(a), WAVE_POINTS), np.arange(len(a)), a).tolist()

    def _downsample_anti(self):
        a = np.roll(self._wave_y, -self._wave_pos)
        return np.interp(np.linspace(0, len(a), WAVE_POINTS), np.arange(len(a)), a).tolist()

    def _spectrum(self):
        a = np.roll(self._wave_x, -self._wave_pos)[-1024:] * np.hanning(1024)
        sp = np.abs(np.fft.rfft(a)) / 512.0
        idx = np.linspace(0, len(sp) - 1, BANDS + 1).astype(int)
        vals = [float(np.sqrt(np.mean(sp[idx[i]:idx[i + 1] + 1] ** 2))) for i in range(BANDS)]
        m = max(vals) or 1.0
        return [min(1.0, v / max(m, 1e-5)) for v in vals]

    # ---------- 流 ----------
    def _in_cb(self, indata, frames, time_info, status):
        try:
            x = indata[:, 0].astype(np.float32)
            if self._cal is not None:
                self._cal_collect(x)
                return
            err = None
            if self._err_stream is not None and len(self._err_queue):
                err = self._err_queue.popleft()
            y = self._process(x, err)
            self._queue.append(y)
        except Exception as exc:  # 回调里绝不能抛出
            self.message = f"DSP: {exc}"

    def _err_cb(self, indata, frames, time_info, status):
        try:
            self._err_queue.append(indata[:, 0].astype(np.float32).copy())
        except Exception:
            pass

    def _out_cb(self, outdata, frames, time_info, status):
        try:
            if self._cal is not None:
                y = self._cal_probe(frames)
            else:
                y = self._queue.popleft() if self._queue else np.zeros(frames, dtype=np.float32)
            if self.out_ch == 1:
                outdata[:, 0] = y
            else:
                for c in range(self.out_ch):
                    outdata[:, c] = y
        except Exception:
            outdata.fill(0)

    def start(self):
        if sd is None:
            self.state, self.message = "error", "缺少 PortAudio 运行时（sounddevice）"
            return False
        if self.state == "running":
            return True
        self.stop(silent=True)
        p = self.params
        devs, _ = self.devices()
        by_idx = {d["index"]: d for d in devs}
        in_d, out_d = by_idx.get(p["in_device"]), by_idx.get(p["out_device"])
        if in_d is None or out_d is None:
            self.state, self.message = "error", "请先选择参考麦克风与抵消扬声器"
            return False
        rate = 48000
        for r in (int(in_d["rate"]), 48000, 44100):
            if r in SR_CHOICES:
                rate = r
                break
        last = ""
        for block in BLOCK_CHOICES:
            try:
                self.rate, self.blocksize = rate, block
                self._queue.clear()
                self._err_queue.clear()
                opts = dict(samplerate=rate, blocksize=block, dtype="float32", latency="low")
                self.in_ch = 1
                self._in_stream = sd.InputStream(device=p["in_device"], channels=1,
                                                 callback=self._in_cb, **opts)
                self._err_stream = None
                if p["err_device"] is not None and p["err_device"] != p["in_device"]:
                    try:
                        self._err_stream = sd.InputStream(device=p["err_device"], channels=1,
                                                         callback=self._err_cb, **opts)
                    except Exception:
                        self._err_stream = None
                for ch in (2, 1):
                    try:
                        self._out_stream = sd.OutputStream(device=p["out_device"], channels=ch,
                                                          callback=self._out_cb, **opts)
                        self.out_ch = ch
                        break
                    except Exception as e:
                        last = str(e)
                if self._out_stream is None:
                    raise RuntimeError(last or "无法打开输出设备")
                with self._lock:
                    self._build_dsp()
                if self._err_stream:
                    self._err_stream.start()
                self._in_stream.start()
                self._out_stream.start()
                self.state, self.message = "running", "运行中"
                self.started_at = time.time()
                self._metrics = self._blank_metrics()
                self._metrics.update({
                    "rate": rate, "block": block,
                    "latency_ms": round((self._in_stream.latency + self._out_stream.latency) * 1000
                                        + block / rate * 1000, 1),
                    "err_mic": bool(self._err_stream),
                })
                return True
            except Exception as exc:
                last = str(exc)
                self._close_streams()
                continue
        self.state, self.message = "error", f"无法打开音频流：{last}"
        return False

    def _close_streams(self):
        for s in (self._out_stream, self._err_stream, self._in_stream):
            try:
                if s is not None:
                    s.stop()
                    s.close()
            except Exception:
                pass
        self._in_stream = self._err_stream = self._out_stream = None

    def stop(self, silent=False):
        self._cal = None
        self._close_streams()
        self._queue.clear()
        self._err_queue.clear()
        if not silent:
            self.state, self.message = "idle", "已停止"
            self._metrics = self._blank_metrics()

    # ---------- 次级路径校准 ----------
    def _cal_probe(self, frames):
        c = self._cal
        if c is None:
            return np.zeros(frames, dtype=np.float32)
        i = c["pos"]
        seq = c["probe"]
        idx = (np.arange(i, i + frames) % len(seq))
        y = seq[idx] * 0.16
        c["pos"] = (i + frames) % len(seq)
        c["ref"].append(y.copy())
        return y

    def _cal_collect(self, x):
        c = self._cal
        if c is None:
            return
        c["err"].append(x.copy())
        if len(c["err"]) >= c["need"]:
            try:
                n = min(len(c["ref"]), len(c["err"]))
                ref = np.concatenate(c["ref"][:n])
                err = np.concatenate(c["err"][:n])
                n = min(len(ref), len(err))
                ref, err = ref[:n], err[:n]
                L = len(self.shat)
                if n < L * 4:
                    raise ValueError("采集样本不足")
                # 去掉可能的直流与背景音，保留探针引起的响应
                err = err - float(np.mean(err))
                # 最小二乘辨识反馈路径：Toeplitz(probe/σ) · s ≈ captured
                # 有 s ≈ σ·F_true，因此 F̂ = s/σ 就是可直接用于中和的物理增益模型。
                A = np.column_stack([np.roll(ref, k) for k in range(L)])
                A[:L - 1] = 0.0
                sigma = max(float(np.std(ref)), 1e-6)
                An = A / sigma
                s, *_ = np.linalg.lstsq(An, err, rcond=None)
                s = np.clip(s, -2.0, 2.0).astype(np.float32)
                s[0] = 0.0
                # 拟合优度：探针解释不了的部分（环境噪声、流错位）不应被当成回授
                pred = An @ s
                resid = err - pred
                fit = 1.0 - float(np.dot(resid, resid)) / (float(np.dot(err, err)) + 1e-9)
                confidence = float(np.clip(fit, 0.0, 1.0))
                peak = float(np.max(np.abs(s)))
                if peak > 1e-4 and np.isfinite(peak):
                    self.set_paths(shat=s / peak, fhat=(s / sigma) * confidence)
                    self.fb_confidence = confidence
                    c["ok"] = True
                    self.message = (f"校准完成 · 反馈延迟 {int(np.argmax(np.abs(self.fhat)))} 采样 · "
                                    f"回授增益 {float(np.sum(np.abs(self.fhat))):.2f} · "
                                    f"置信度 {confidence:.0%}")
            except Exception as exc:
                c["ok"] = False
                self.message = f"校准失败：{exc}"
            finally:
                self._cal = None

    def calibrate(self):
        """注入一段低音量带限探针，用误差（或参考）麦克风辨识 Ŝ。"""
        if self.state != "running":
            return False
        rng = np.random.default_rng(7)
        noise = rng.standard_normal(self.rate).astype(np.float32)
        taps = lowpass_taps(min(1800.0, self.params["cutoff_hz"] * 2.5), self.rate, 65)
        probe = np.convolve(noise, taps, mode="same")
        probe /= max(float(np.max(np.abs(probe))), 1e-6)
        self._cal = {"probe": probe, "pos": 0, "ref": [], "err": [],
                     "need": max(24, int(self.rate * 1.2 / self.blocksize)), "ok": False}
        self.message = "正在校准次级路径…"
        return True

    def calibrating(self):
        return self._cal is not None

    # ---------- GUI 读取 ----------
    def _blank_metrics(self):
        return {
            "in_db": -90.0, "out_db": -90.0, "attenuation": 0.0,
            "w_norm": 0.0, "queue": 0, "rate": self.rate, "block": self.blocksize,
            "latency_ms": 0.0, "err_mic": False,
            "guard": 1.0, "howl_hz": 0.0, "feedback_db": -90.0, "loop_margin": 1.0,
            "wave": [0.0] * WAVE_POINTS, "anti": [0.0] * WAVE_POINTS,
            "spectrum": [0.0] * BANDS,
        }

    def snapshot(self):
        with self._lock:
            m = dict(self._metrics)
            m.update({
                "state": self.state, "message": self.message,
                "uptime": time.time() - self.started_at if self.state == "running" else 0.0,
                "mode": self.params["mode"],
            })
            return m
