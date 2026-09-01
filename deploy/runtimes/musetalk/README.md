# MuseTalk 运行时部署资产

MuseTalk 后端由三部分组成，**分置于三个互不重叠的位置**：

| 组成 | 位置 | 说明 |
|---|---|---|
| 推理代码 | `services/render-svc/vendor/livetalking/` | 随本仓库分发，见其 `NOTICE.md` |
| Python 环境 | `~/runtimes/musetalk/`（约 8.6G） | 由本目录 `pixi.toml`/`pixi.lock` 重建 |
| 权重与形象 | `~/models/render/musetalk/` | `models/` 与 `data/avatars`，重装时保留 |

2026-09-01 之前这三者全部混在部署机的 `~/projects/LiveTalking` 工作树里，删除或
`git clean` 该目录会同时损坏代码、环境与形象数据。现已拆开，任何一部分都可以单独重建。

## 文件说明

| 文件 | 用途 |
|---|---|
| `pixi.toml` / `pixi.lock` | 环境定义。上游 LiveTalking 仓库不含这两个文件 |
| `BASELINE.txt` | vendored 代码对应的上游 commit，与 `NOTICE.md` 保持一致 |
| `musetalk-import-fixes.patch` | 历史存档。改动已合入 vendored 代码，重建环境时**不需要**再打 |
| `local-changes-all.patch` | 历史存档，含与 dh_render 无关的 LiveTalking 自身实验改动 |

## 外网访问必须显式带代理

服务器通过 `http://192.168.5.5:8890` 访问外网，代理配置在 `~/.profile` 里。
**SSH 非交互执行（`ssh host 'cmd'`、systemd 单元、nohup 脚本）不读 `~/.profile`**，
因此拿不到代理，直连 GitHub 会超时或报
`RPC failed; curl 16 Error in the HTTP2 framing layer`。

实测差异：走代理拉取约 3 秒完成，直连卡死十余分钟后失败。

```bash
export http_proxy="http://192.168.5.5:8890"
export https_proxy="http://192.168.5.5:8890"
export HTTP_PROXY="$http_proxy" HTTPS_PROXY="$https_proxy"
export no_proxy="localhost,127.0.0.1,::1,192.168.5.0/24,172.17.0.0/16,172.18.0.0/16,172.19.0.0/16"
export NO_PROXY="$no_proxy"
```

同类问题：`pixi` 不在非交互 shell 的 `PATH` 里，需用绝对路径 `~/.pixi/bin/pixi`。

## 环境定义的已知盲区

`pixi.toml` 原本不含 `fastapi` 与 `uvicorn`，而 `dh_render.main` 需要它们——旧环境是靠手工
`pip install` 补的，这部分状态不在任何声明里，导致重建后服务因
`ModuleNotFoundError: No module named 'fastapi'` 启动失败。已通过 `pixi add --pypi` 写入
manifest 修复。

`pixi.lock` 中出现的 `fastapi ; extra == '...'` 只是其他包的可选依赖声明，**不代表环境里
装了它**，不要以此判断。今后凡在该环境手工 `pip install` 的包都必须同步 `pixi add` 并更新
本目录的 `pixi.toml`/`pixi.lock`。

## 重建 Python 环境

代码和数据都不受影响，只重建环境：

```bash
# 先 export 上面的代理变量
export PATH="$HOME/.pixi/bin:$PATH"
mkdir -p ~/runtimes/musetalk && cd ~/runtimes/musetalk
cp <本目录>/pixi.toml <本目录>/pixi.lock .
pixi install
```

## 服务配置

`~/.config/digital-human/render.env`：

```bash
DH_RENDER_RUNTIME_ROOT=/home/yj/models/render/musetalk   # 数据根
# DH_RENDER_MUSETALK_CODE_ROOT 默认指向仓库内 vendor/livetalking，一般不设置
```

systemd 单元的 `WorkingDirectory` 必须是**数据根**——上游 `load_all_model()` 按工作目录
相对解析权重路径。`ExecStart` 指向 `~/runtimes/musetalk/.pixi/envs/default/bin/python`。

## 注意事项

- **服务启动依赖默认形象存在**：`MuseTalkBackend.__init__` 校验
  `data/avatars/$DH_RENDER_DEFAULT_AVATAR_ID`，缺失则 `RuntimeError`，服务按
  `Restart=always` 反复失败。形象预处理产物重建代价高，不要放进可能被删除的目录。
- **启动 `dh-render.service` 会触发 `Conflicts=`**，自动停止 `dh-flashhead-render.service`，
  反之亦然；切换后另一个不会自动恢复。
- 形象源素材由 admin 保存在 `~/.local/share/digital-human/admin-assets/avatar/`，
  形象丢失时可据此重新预处理，但没有 admin 记录的形象无法恢复。
