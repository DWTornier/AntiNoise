# AntiNoise · 扬声器主动降噪

基于 [TornierService v1](https://github.com/DWTornier/TornierService) 契约的本地 GUI 实验应用：
麦克风采集环境噪声 → 生成反相波 → 从扬声器播出抵销。**窗口化 exe 启动器，无命令行黑窗、无云端上传**。

## 直接运行

双击 `dist/AntiNoise/AntiNoise.exe`（约 4.8 MB 的启动器，运行库在同目录 `_internal/`）。
`AntiNoise.exe` 用 PyInstaller `console=False` 的 `runw` bootloader 构建，只创建 Qt 窗口。

首次使用：进入「设备」选参考麦克风和抵消扬声器（优先 WASAPI）→ 回「控制台」点「启动降噪」→
在「调校」里选场景预设或调增益 / 补偿延迟 / 抵消带宽；条件允许时加一支误差麦克风并点「校准次级路径」。

## 算法与局限

| 模式 | 做法 |
|---|---|
| 反相注入 | `y = −gain · x(t−Δ)`，直观稳定，适合稳态低频 |
| FxLMS 自适应 | `x̂ = Ŝ*x`，`w ← w − μ·e·x̂/(‖x̂‖²+ε)` 逐抽头归一化 block LMS，带泄漏与限幅 |

两路 PortAudio/WASAPI 低延迟流（默认 48 kHz / 128 帧），窗化 sinc 低通把抵消限制在低频，
输出经 `tanh` 软限幅与启停淡入淡出。有误差麦克风时用真实残余 `e(t)`；只有一支麦克风时，
用参考麦克风位置作「虚拟误差点」，面板上的抵销量是**模型估计值**。

### 防啸叫（声学反馈闭环）

麦克风把扬声器的反相波再采回来：`x = d + F·y`，与 `y = −gain·x` 形成闭环，环路增益 ≥1
且相位满足正反馈时就啸叫。三层防护，均可在「调校」里调：

1. **声反馈中和 AFC**：`x₀ = x − F̂·y`，用校准得到的物理反馈模型 F̂ 抵消回授，
   控制滤波器只看「干净」参考信号；F̂ 首采样为 0，中和严格因果（只用已播出的 y 的历史）。
   校准同时给出拟合优度（置信度），低置信度的模型会被收缩，避免过减引发新的正反馈。
2. **自适应陷波**：窄带峰值持续上升且频点稳定时判定自激，输出加高 Q 二阶陷波，
   冷却期结束自动旁路；稳态单频/宽频噪声经全带归一化 + 峰值增长判据排除，不误触发。
3. **稳定保护**：按「残余反馈」设 `gain ≤ 0.75/‖残余‖` 的环路增益上限（模型不可信时按
   0.5 的未建模回授留裕度），检测期间压低输出增益、冻结 FxLMS 步长，之后缓慢恢复。

「控制台」新增「反馈保护」状态块与「回授抵消 F̂*y」电平条；检测到啸叫会上报
`anc.howl` 事件、「反馈保护」显示抑制频点。换了设备摆放位置请重新校准。

物理限制：抵消只在误差点附近成立；共享模式往返延迟通常 10–50 ms，只对窄带/稳态低频有效，
宽频噪声可能反而变响；麦克风听到反相波会形成声学反馈。详见应用内「原理」页。
建议低音量试听，逐步提高增益。

## 与框架的关系

TornierService 是「遥测 + 更新」框架，不是 DSP 框架，本项目复用它的**契约与身份**：

- `app/service/tornier_service.py`：`client/tornier-service.js` 的 Python 移植。
  同一 body（`service/kind/uid/path/payload/group`）、同名保留 kind（pageview/heartbeat/metric/param/session）、
  匿名 `v-xxxx` 设备 ID、30 s 心跳、上报失败静默。
- `app/service/local_host.py`：`server/route.js` 的本地适配器，127.0.0.1 临时端口，
  SQLite 表结构与 `server/schema.sql` 一致，实现 `POST /event`、`GET /health`、`GET /state`（`since` 游标回放）。
  「框架」页用 `/state` 回放显示事件流；上报 `anc.start / anc.stop / metric / preset / param / device_status / update` 等业务 kind。
- `app/service/update_plane.py`：`update/contract.md` 的清单检查（静态 manifest 或 `/check`）、
  语义化版本比较、size + sha256 校验、原子替换保留 `.old`、`current.json` 与一层回滚。
  填入框架的 `update/server/serve.mjs` 清单地址即可用；留空则完全离线（不发起网络请求）。
  注意契约是单文件产物，不能热替换正在运行的 exe，请用目录型/数据型产物。

`service_key` 为 `antinoise`，设置保存在 `%APPDATA%/AntiNoise/`（config.json、service.sqlite3、current.json、launch.log）。

## 界面

Material You：动态配色（预设 10 套、亮/暗、可跟随频谱主峰取色）、tonal surface、28 dp 圆角卡片、
胶囊按钮、导航轨、渐变波形与频谱。取色/配色思路参考
[material-you-theme-netease](https://github.com/solstice23/material-you-theme-netease)（GPL-3.0，仅参考设计，未引用其代码）。
图标使用随程序离线附带的 **Material Symbols Outlined**（fonts.google.com/icons，Apache-2.0），
通过字体连字名直接调用，如 `graphic_eq`、`noise_control_off`、`tune`、`hub`、`science`。

## 从源码运行 / 重新打包

依赖版本见 `requirements.txt`：

```bash
python -m pip install -r requirements.txt
python -m app.main                        # 开发运行（GUI，无控制台）
python -m PyInstaller --noconfirm AntiNoise.spec   # 生成 dist/AntiNoise/AntiNoise.exe
```

目录：`app/`（engine.py 音频与 DSP、window.py/widgets.py/theme.py 界面、service/ 框架适配层）、
`assets/`（图标字体与 .ico）、`launcher.py`（打包入口）、`AntiNoise.spec`、`dist/`（可直接运行的成品）。
