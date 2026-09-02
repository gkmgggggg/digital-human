# FlashHead 画面构图扩展到包含身体

> 状态：方案 A 已实施，待实机验收
> 日期：2026-09-02
> 关联需求：FR-303、FR-307、FR-501、NFR-004
> 关联 ADR：ADR-0006（隔离渲染后端）

## 背景与目标

当前 FlashHead 后端产出的画面只有头肩，看不到身体。目标是让 FlashHead 会话能输出包含
上半身（至少到胸腹）的画面，同时不破坏现有的媒体协议、打断语义和实时性门槛。

本文只做方案设计与取舍记录，不代表已实现。

## 非目标

- 不改浏览器媒体 framing、音频主时钟或控制 WebSocket 协议。
- 不改 MuseTalk 后端的既有行为。
- 不在缺少真实 GPU 验证的前提下宣称任一方案的画质、帧率或首帧延迟达标。
- 不引入身体动作生成模型；身体是否运动取决于所选方案本身的能力。

## 现状分析

### 画面被裁成头部的两级原因

**一、部署开启了人脸裁剪（主因）**

[deploy/systemd/flashhead-render.env.example:19](../deploy/systemd/flashhead-render.env.example#L19)
设置了 `DH_RENDER_FLASHHEAD_USE_FACE_CROP=true`，而
[services/render-svc/src/dh_render/config.py:41](../services/render-svc/src/dh_render/config.py#L41)
的代码默认是 `false`，两者不一致。

该开关经 `get_base_data` 传入上游 `FlashHeadPipeline.prepare_params`，最终由
`flash_head/utils/facecrop.py` 的 `process_image(face_ratio=2.0)` 处理：检测人脸框、以框中心
按 `ratio=2.0` 外扩成正方形、裁剪后 `resize` 到 512×512。`face_ratio=2.0` 的取景约等于
"头 + 少量肩"，身体在进入模型之前就已经不存在了。

该路径还有一个隐患：`get_scaled_bbox` 在触边时对坐标做 `max(0, …)` / `min(img_w, …)` 截断，
截断后的裁剪框不再是正方形，而后续 `crop_face.resize((512, 512))` 是非等比拉伸。因此人脸靠近
画面边缘的参考图会被拉变形。

**二、条件图被中心裁成正方形（次因）**

即使关闭人脸裁剪，`prepare_params` 仍会调用 `resize_and_centercrop`，按
`flash_head/configs/infer_params.yaml` 中的 `height: 512 / width: 512` 处理：先以
`scale = max(scale_h, scale_w)` 放大到能盖满目标框，再中心裁剪。竖构图的半身照会被裁掉上下，
结果仍偏向头部。

### 模型本身不限于头部

FlashHead 是对整张 512×512 条件图做视频生成的 DiT，条件图里有什么就生成什么，并非只驱动面部
区域。因此"画面里有没有身体"这件事，取决于送进模型的那张 512×512 里有没有身体。

### 会干扰验证的缓存行为

[flashhead_backend.py:290-303](../services/render-svc/src/dh_render/flashhead_backend.py#L290-L303)
的待机循环缓存 `idle_loop.mp4` 只按帧数和分辨率校验。改 `USE_FACE_CROP` 或换构图后分辨率不变，
旧缓存会被继续复用，待机画面仍是旧的头部循环。任何方案落地时都必须让这份缓存随裁剪配置与
参考图指纹失效，否则验证结论不可信。

另外 [avatar_processing.py](../services/render-svc/src/dh_render/avatar_processing.py) 中
`prepare_flashhead_avatar` 对已就绪的同名形象直接 return，不会覆盖 source 图；换素材需要
新建形象而不是原地替换。

## 方案

### 方案 A：关闭人脸裁剪 + 规范参考图构图（已实施）

保持模型分辨率 512×512 不变，让送进去的这张正方形图本身就是半身构图。

任务拆分（四项均已完成，见文末"结果与沉淀"）：

1. 把 `deploy/systemd/flashhead-render.env.example` 的 `DH_RENDER_FLASHHEAD_USE_FACE_CROP`
   改为 `false`，与代码默认对齐；在注释里写明开启后是头肩取景。
2. 待机循环缓存增加配置指纹：在 `idle_loop.mp4` 旁写一份 sidecar（或在 `avatar.json` 里记录）
   保存 `use_face_crop`、`width`、`height`、`fps`、`idle_seconds` 与 source 图哈希，
   `_read_idle_cache` 校验不一致时重新生成。
3. Admin 上传表单与 `docs/product/` 补充 FlashHead 参考图构图要求：接近 1:1、人物居中、
   取景到胸口或腰部以上、头部约占画面高度的三分之一。
4. `docs/guides/local-server-service-operations.md` 补一条换构图后的操作步骤（重新上传形象、
   确认待机循环重建）。

代价与边界：

- 零推理侧改动，风险最低，可立刻在现有部署上验证。
- 输出仍是 512×512 正方形，身体范围完全受参考图构图限制；想要更大的纵向取景，
  正方形画幅下就必须把人物拍得更小，脸部细节随之下降。

### 方案 B：改用竖版推理分辨率

把 `flash_head/configs/infer_params.yaml` 的 `height/width` 改成竖版（例如 512×768 或
480×832），让画幅本身容纳半身。

任务拆分：

1. 修改上游 runtime 的 `infer_params.yaml`。分辨率必须能被 VAE 空间 stride 与 DiT patch size
   的乘积整除（`prepare_params` 用 `target_h // vae_stride[1]` 求 latent 尺寸，模型再按
   `patch_size` 分块）。这两个值取自模型权重自带的 config，落地前需实际打印确认；
   若为常见的 stride 8 × patch 2，则要求是 16 的倍数，512×768 与 480×832 均满足。
2. render-svc 侧其实已经从 `infer_params` 读取宽高（[flashhead_backend.py:298-301](../services/render-svc/src/dh_render/flashhead_backend.py#L298-L301)、
   [flashhead_backend.py:649-653](../services/render-svc/src/dh_render/flashhead_backend.py#L649-L653)），
   改配置后编码器尺寸会自动跟随，但需确认 `validate_encoder_size` 的偶数约束与 NVENC 对该
   尺寸的支持。
3. 由于分辨率变化会让旧 `idle_loop.mp4` 校验失败并自动重建，方案 A 第 2 项的指纹改造在这里
   不是必需，但仍建议一并做掉。
4. 上游 runtime 属于仓库外的部署产物，改动需要记录到 `deploy/` 的运行时说明里，避免升级时丢失。

代价与边界：

- 偏离 512×512 训练分辨率。模型能否在竖版分辨率下保持画质与身份一致性，只能实测，
  存在明显退化风险。
- 计算量与画面面积近似成正比：512×768 相当于 1.5× token，Lite 模型在 4090 上的实时余量
  会被吃掉一大块，NFR-004 的 25fps 需要重新验收。
- 显存占用同步上升，`DH_RENDER_MAX_CONCURRENCY=1` 的前提下仍需确认单卡可行。

### 方案 C：头部生成结果合成回完整底图

保留 512×512 头部生成，在 render-svc 内把每帧结果按仿射变换贴回一张完整的半身/全身底图，
输出 720p 画面。这是 MuseTalk 的 `full_imgs + coords` 思路在 FlashHead 上的移植。

任务拆分：

1. 形象预处理阶段自己做裁剪（不复用上游 `process_image`，以便坐标可控）：检测人脸框，
   按固定比例外扩成正方形裁剪框，把裁剪结果存为 `source.png`，同时把完整底图与裁剪框坐标、
   缩放比例写入形象目录。
2. `NativeFlashHeadSession` 输出帧时把 512×512 结果 resize 回裁剪框尺寸，按羽化后的椭圆/软边
   mask alpha-blend 到底图副本上，再送 NVENC。编码尺寸改为底图尺寸。
3. 待机循环同样要走合成，且缓存应存合成前的 512×512 帧，合成在播放时做，避免缓存随底图翻倍。
4. `preview_path` 返回底图而非裁剪图。

代价与边界：

- 身体完全静止，只有头部区域在动；观感上是"会说话的头 + 静态身体"，颈肩衔接处的融合质量
  决定成败，光照与色彩不一致时会出现明显接缝。
- 热路径每帧新增一次 resize 与 alpha blend。720p 下单帧约几毫秒量级，25fps 时 CPU 占用可控，
  但需要实测确认不影响首帧与打断延迟；必要时用 GPU 或预分配缓冲优化。
- 改动面最大：涉及形象预处理、渲染热路径、待机循环、预览与形象目录结构，且形象目录结构变化
  意味着已有 FlashHead 形象需要重建。

## 推荐路径

先做方案 A 并实机确认效果。A 是零推理侧改动，能在一次形象重传内验证"模型是否会生成身体"这个
前提；若 A 的正方形画幅不满足产品要求，再按对画质与实时性的容忍度在 B 与 C 之间选择：
追求身体自然运动选 B（承担画质与帧率风险），追求稳定可控画质选 C（承担身体静止与融合痕迹）。

## 验证方案

通用：

- `cd services/render-svc && uv run pytest && uv run ruff check .`
- 涉及 admin 或文案改动时 `cd web && pnpm typecheck`，改 admin 逻辑时跑对应 vitest。

方案 A：

- 单测覆盖待机缓存指纹：裁剪配置或 source 变化时 `_read_idle_cache` 必须判定失效。
- 实机：上传半身参考图，确认生成画面包含身体，确认待机循环已重建而非复用旧文件。

方案 B：

- 实机 GPU 验证：显存占用、稳定帧率是否仍 ≥ 25fps、首帧延迟、长会话稳定性、画质与身份一致性
  是否可接受。
- 回归打断：媒体代际隔离与 abort 路径不受分辨率变化影响。

方案 C：

- 单测覆盖坐标记录、逆变换与 mask 合成的几何正确性（可用合成图像断言像素位置）。
- 实机验证融合接缝、色彩一致性、合成引入的额外延迟。

## 风险与回滚

- 方案 A 唯一的破坏性风险是缓存指纹改造误判导致待机循环频繁重建。重建发生在启动预热而非建流
  路径，实测每段约 2 秒，代价有限。回滚即恢复原校验逻辑。
- 方案 B 的回滚是把 `infer_params.yaml` 改回 512×512 并删除各形象的 `idle_loop.mp4`。
- 方案 C 引入新的形象目录结构，回滚需要同时回退预处理与渲染两侧，且已按新结构预处理的形象
  需重建。建议在形象 manifest 里带版本字段，让旧结构仍可被识别与降级处理。

## 完成条件

- FlashHead 会话输出的画面包含身体，待机与说话状态构图一致、无跳变。
- 待机循环缓存不会跨构图配置复用。
- MuseTalk 行为与既有测试不回退，浏览器侧协议与打断语义不变。
- 部署示例、形象上传提示与运维文档与实际行为一致。
- 交付说明写明尚未完成的 GPU / 帧率 / 长会话验收项。

## 待确认项

- 产品对画幅的期望：正方形半身是否可接受，还是必须竖版全身。
- 身体是否需要自然运动，还是静态身体即可接受。
- 目标 GPU 在竖版分辨率下的实测帧率，决定方案 B 是否可行。

## 结果与沉淀

方案 A 已于 2026-09-02 落地，方案 B、C 仍是备选，未实施。

- `deploy/systemd/flashhead-render.env.example` 的 `DH_RENDER_FLASHHEAD_USE_FACE_CROP` 改为
  `false`，与代码默认对齐，并注明开启后是头肩取景。
- `flashhead_backend.py` 增加待机循环指纹：循环旁落地 `idle_loop.json`，记录参考图名与
  sha256、裁剪开关、seed 与模型类型；`_read_idle_cache` 指纹不符或缺失时判定失效并重新生成。
  指纹先失效再写视频，中途崩溃只会多生成一次，不会让旧指纹认领新循环。
- `cached_idle_frames`、`_read_idle_cache`、`_write_idle_cache` 改为接收形象目录与参考图路径。
- Admin 上传表单在选中 FlashHead 时提示构图要求；`docs/product/requirements.md` 的 FR-501、
  render-svc README、部署指南与运维指南（新增 5.2.1 小节）同步。
- 顺带纠正了 README 与部署指南中"其余形象在首次建流时生成"的过时描述，以及"每次启动都为所有
  形象推理"的歧义表述：当前实现是预处理成功后立即生成，启动时逐个检查、只补算缺失或指纹失效的
  形象，建流路径只读缓存。

自动化验证：`services/render-svc` 全量 pytest 42 passed、`ruff check` 通过，其中 4 条新用例
覆盖指纹命中、裁剪开关变化、参考图变化与指纹缺失；`web` 侧 `pnpm typecheck` 与 admin vitest
23 passed。

实机验证（2026-09-02，目标机 lite 模型）：代码与 env 同步后重启 FlashHead 服务，6 个形象的待机
循环全部命中指纹失效并重算，第一段含冷启动 5.9 秒、其余每段 2.0 秒，合计约 17 秒，40 秒后
`/health` 就绪。抽帧确认关闭裁剪后画面完整还原参考图取景：半身参考图（1086×1448）的形象输出
到腰部以上，方案 A 目标达成；头肩特写参考图的形象仍然只有头肩，符合预期——取景由参考图决定。

竖构图仍会被中心裁剪：3:4 的参考图等比缩放后从 682 高里取中间 512，上下各裁掉约 85px。要保留
完整取景，参考图应先自行裁成 1:1 再上传。

原先"每段重算二十秒以上、启动明显变慢"的说法与实测不符，已按实测数据修正 README、部署指南、
运维指南与 `_warm_up_idle_loops` 的注释。
