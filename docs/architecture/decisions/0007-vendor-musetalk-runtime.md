# ADR-0007：MuseTalk 推理代码纳入本仓库 vendor 目录

- 状态：accepted
- 日期：2026-09-01
- 决策者：项目维护者
- 关联需求：FR-301—FR-307、FR-601
- 被替代：无

## 背景

MuseTalk 后端没有自己的推理实现，它通过 `sys.path` 复用部署机上的
[LiveTalking](https://github.com/lipku/LiveTalking) 仓库工作树：`MuseTalkBackend` 导入
`avatars.musetalk_avatar`，形象预处理以 `python -m avatars.musetalk.genavatar` 运行。

这带来三个具体问题：

1. **本地适配无版本管理。** 让预处理能以模块方式运行需要 3 处 import 修正，它们只存在于
   第三方仓库的工作树里。任何 `git checkout .` 或 `git clean -fd` 都会让形象预处理失效，
   而这些改动不在本项目的任何提交中。
2. **数据与可抛弃目录混放。** 权重、形象预处理产物和 Python 环境都在该仓库目录内，
   其中 `data/` 未被上游 gitignore 覆盖。2026-09-01 该目录被删除时，形象数据一并丢失
   且无法恢复。
3. **依赖面虚高。** `BaseAvatar.__init__` 按 `opt.tts` / `opt.transport` 动态 import
   `tts.*` 与 `streamout.*`，使这两个与 dh-render 完全无关的目录成为硬性 import 依赖——
   dh-render 自己负责音频输入与编码输出，这些插件永远空闲。

## 候选方案

1. **维持现状**，用 patch 文件在本仓库存档本地改动。改动量最小，但每次重装都要人工重新
   应用，且数据仍与第三方工作树混放。
2. **改用 MuseTalk 官方仓库。** 经查证官方 `Avatar.inference(audio_path, ...)` 是文件级
   批处理：要求完整音频文件、一次性提取全部 whisper 特征、写出视频文件，没有流式接口；
   `load_all_model()` 的返回值也与当前适配层不同。改用它等于重新实现一遍 LiveTalking
   已完成的流式改造，并需重新验证首帧延迟、背压、打断，重调口型对齐。
3. **把实际依赖的模块 vendored 进本仓库**，代码、环境、数据三者分置。

## 决定

选择方案 3。

通过运行时 import 闭包分析（分别测量服务运行与形象预处理两条路径，覆盖动态导入）确定
最小模块集合，复制到 `services/render-svc/vendor/livetalking/`，并移除 TTS 与 output
插件初始化。

`Settings` 相应拆成两个根：

- `musetalk_code_root`：推理代码，默认指向仓库内 vendor 目录
- `runtime_root`：数据根，存放 `models/` 与 `data/avatars`

上游 `load_all_model()` 按工作目录相对解析权重，因此进程工作目录必须是数据根而非
vendored 代码目录。

不选方案 2 的理由是它的成本与风险都远高于收益：当前基线 commit 恰好包含
「whisper 特征窗对齐、消除 80ms 系统性口型滞后」的修复，换实现后这类调校只能靠实机重做，
而 MuseTalk 当前并不在生产路径上（FlashHead 是默认后端）。

## 影响

- MuseTalk 后端不再依赖部署机上的第三方仓库工作树。实测把 `~/projects/LiveTalking` 改名后
  服务仍正常启动，进程内存映射中无该路径残留。
- 本地适配进入版本管理，`vendor/livetalking/NOTICE.md` 按 Apache-2.0 第 4 条登记全部改动。
- `tts/`、`streamout/` 及其传递依赖从 import 闭包中消失。
- vendor 目录约 3.0M 代码进入仓库，排除在 ruff 与 pytest 收集之外，以保持与上游可比。
- 权重与形象移至 `~/models/render/musetalk/`，Python 环境移至 `~/runtimes/musetalk/`，
  三者可独立重建。
- 升级上游需重新做 import 闭包分析并更新 `NOTICE.md`；这是刻意的取舍——用升级成本换取
  运行时的确定性。
