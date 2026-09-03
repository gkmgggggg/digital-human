# Vendored LiveTalking MuseTalk 运行时

本目录是 [LiveTalking](https://github.com/lipku/LiveTalking) 的**部分副本**，只包含
`dh-render` 的 MuseTalk 后端实际依赖的模块。纳入本仓库的目的是消除对第三方仓库工作树的
运行时依赖，使本地适配可以正常进入版本管理。

## 来源

| 项 | 值 |
|---|---|
| 上游 | https://github.com/lipku/LiveTalking |
| 基线 commit | `36837f90f8db3f59e1d7fcdd111a7db3842515d0`（2026-08-20） |
| 许可证 | Apache License 2.0，见同目录 `LICENSE` |

上游该 commit 包含两项与口型质量直接相关的修复，是选定此基线的原因：whisper 特征窗对齐
（`[0,5]→[2,3]`，消除 80ms 系统性口型滞后）与 `inference_batch` 的 `@torch.no_grad()`。

## 相对上游的修改

依据 Apache License 2.0 第 4 条，此处列明所有改动。

### 1. 只保留必要模块

通过运行时 import 闭包分析（分别测量服务运行与形象预处理两条路径）确定保留范围。
未包含 `app.py`、`server/`、`web/`、`tts/`、`streamout/`、`avatars/ultralight*`、
`avatars/wav2lip*` 等 LiveTalking 独立运行时才需要的部分。

### 2. 修正模块导入方式（3 处）

上游依赖 `sys.path` 注入配合裸 import，而 `dh_render` 以模块方式运行形象预处理
（`python -m avatars.musetalk.genavatar`），该方式不成立。改为包内绝对导入：

- `avatars/musetalk/genavatar.py`：`from utils.face_parsing import FaceParsing`
  改为 `from avatars.musetalk.utils.face_parsing import FaceParsing`
- `avatars/musetalk/utils/preprocessing.py`：`from face_detection import ...`
  改为 `from avatars.musetalk.utils.face_detection import ...`
- `avatars/musetalk/utils/__init__.py`：移除 `sys.path.append` 注入

注意 `avatars/musetalk/utils/face_detection` 内部仍有动态字符串 import
（`__import__('face_detection.detection.' + ...)`），因此调用预处理时仍需把
`avatars/musetalk/utils` 加入 `PYTHONPATH`，由 `avatar_processing.py` 负责注入。

### 3. 移除 TTS 与 output 插件初始化

`avatars/base_avatar.py` 的 `BaseAvatar.__init__` 原本按 `opt.tts` / `opt.transport`
动态 import `tts.*` 与 `streamout.*`。在 dh-render 中音频输入与编码输出均由 `dh_render`
自己负责，这些插件永远空闲，却使整个 `tts/` 与 `streamout/` 成为硬性依赖。已移除该段，
详见文件内注释。

## 维护约定

- 这是 vendored 代码，**不要按个人偏好重构或格式化**，保持与上游的可比性。
- 修改必须在本文件登记，便于日后与上游对比或升级。
- 升级上游时重新做一次 import 闭包分析，模块集合可能变化。
- 新增文件后用 `git status --ignored` 复核：仓库根 `.gitignore` 的 `models/`、`data/` 等
  规则会静默吞掉此处的同名源码目录（`avatars/musetalk/models/` 已显式豁免）。
