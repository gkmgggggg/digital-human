# 文档结构优化计划

- 状态：draft
- 优先级：P2（不阻塞功能开发，但影响新成员与代理的判断准确性）
- 最后更新：2026-09-02
- 负责人：待定
- 目标版本：随下一个补丁版本一并合入，不单独发布
- 关联需求：无新增功能需求；影响 ADR-0001 定义的文档驱动开发落地质量
- 关联 ADR：ADR-0001（文档驱动开发与分层文档结构），不新增 ADR

## 背景与目标

对 `docs/`、`plans/`、`tests/`、`shared/schemas/` 及根级代理约定共 48 份 Markdown 做了一次
结构核查。结论是分层设计本身健康：冲突裁决顺序、权威性标注、状态头部齐备，全部相对链接与
目录链接零断链，`plans/`、ADR 与 release-notes 三处索引均无遗漏。

问题集中在维护滞后与目录治理，而不是结构设计：验证矩阵漏掉了实际存在的前端 vitest；总入口
的「最后更新」早于其下多份文档；`plans/` 中 13 份里 10 份已完成却与活跃计划平铺在同一列表，
且状态词汇不统一；`AGENTS.md` 相对 `CLAUDE.md` 落后一周并保留了与事实矛盾的描述。

本计划目标是：

- 让 `tests/index.md` 完整覆盖当前真实存在的自动化门禁，按它执行不会漏测。
- 让 `plans/` 的活跃计划一眼可辨，完成件保留可追溯性但不占据主视野。
- 消除 `AGENTS.md` 与 `CLAUDE.md` 之间会导致错误判断的事实性差异。
- 明确两份服务器运维指南的职责边界，并给带日期的环境快照一个正确位置。

## 非目标

- 不重构 `docs/` 的目录分层，不改变「产品 / 架构 / 前端 / 后端 / 指南 / 发布记录」六分类。
- 不改动 `docs/index.md` 中已确立的文档优先级顺序与权威性标注规则。
- 不改写 ADR 内容，不重新裁决任何已接受的技术决定。
- 不改动 `shared/schemas/` 中的任何协议契约，本计划不触发跨端同步。
- 不引入文档站点生成器、链接检查 CI 或其他新工具链；本轮只做内容与组织治理。
- 不合并 `AGENTS.md` 与 `CLAUDE.md`，两份文件的分工保持现状。

## 设计与任务拆分

任务按「先补真实缺口，再做目录治理，最后处理边界模糊」排序。T1 与 T2 可独立合入，T3 之后
的改动建议同一次提交，避免索引反复变动。

### T1 · 补齐 `tests/index.md` 的前端单元测试门禁（P0）

`web/client` 与 `web/admin` 的 `package.json` 均已定义 `test: vitest run`，`CLAUDE.md` 也
要求「改动 client/admin 逻辑时跑对应 vitest」，但 [tests/index.md](../tests/index.md) 的
「当前自动化检查」表 10 行中没有这一层，「按变更范围选择验证」表同样未提及。按该文档执行
验证的人或代理会系统性漏掉前端单元测试。

1. 在「当前自动化检查」表 `前端类型` 行之后补两行：

   | 范围 | 位置 | 命令 | 当前覆盖 |
   |---|---|---|---|
   | 对话端单元测试 | `web/client/src/**/*.test.ts` | `cd web && pnpm --filter client test` | 媒体同步、播放排期、打断清理等客户端逻辑 |
   | Admin 单元测试 | `web/admin/src/**/*.test.ts` | `cd web && pnpm --filter admin test` | 管理后台数据处理与交互逻辑 |

   实际「当前覆盖」列须按仓库内真实测试文件填写，不得照抄本计划的示例措辞。
2. 在「按变更范围选择验证」表中，把 `前端或共享 TypeScript` 一行的必做验证从 `typecheck`
   改为 `typecheck + 对应包 vitest`。
3. 复核 `web/packages/shared` 是否需要独立测试行；该包当前只有 `typecheck` 脚本，若确实没有
   测试则不新增行，避免把不存在的能力写成事实。
4. 保留「`pnpm lint` 目前不是可用门禁」的说明，本计划不为子包补 lint 脚本。

### T2 · 修正总入口的新鲜度信号（P1）

[docs/index.md](../docs/index.md#L4) 头部写死「最后更新：2026-08-28」，而其下 8 份文档在
09-01 与 09-02 有实质更新。作为总入口，该日期最容易被当作全局新鲜度信号而产生误导。

方案二选一，倾向方案 B：

- 方案 A：每次改动 `docs/` 下任意文档时同步该日期。可读性好，但依赖人工纪律，本次滞后正是
  该纪律失效的结果。
- 方案 B（推荐）：把头部改为「状态：维护中 / 作用：项目长期知识与规范的总入口」，去掉全局
  日期，改为「各文档的时效以其自身头部与 Git 历史为准」。索引本身的信息架构变动频率远低于
  内容，用一个必然滞后的日期描述整棵树没有收益。

选定后同步 `docs/guides/document-driven-development.md`「文档状态和头部」一节的措辞，明确
索引类文档是否需要 `最后更新`。

### T3 · `plans/` 目录治理（P1）

当前 13 份计划中，`completed` 10 份，活跃仅 3 份（`technical-roadmap` active、
`audio-echo-noise-suppression` draft、`dual-render-backends`）。三个具体问题：

1. **完成件淹没活跃件**：[plans/index.md](../plans/index.md) 的「当前材料」是一个平铺列表，
   77% 是历史条目。改为两节：「进行中」与「已完成（保留追溯）」，同一列表内按状态分组，
   不移动文件，避免破坏 release-notes 与 docs 中已有的相对链接。

   > 若后续确实要建 `plans/archive/`，必须先全仓搜索引用并同步更新；本轮不做移动，风险
   > 收益不成比例。

2. **状态词汇不统一**：`docs/guides/document-driven-development.md` 规定计划至少使用
   `draft`、`active`、`completed`、`cancelled`，但：
   - [plans/flashhead-body-framing.md](flashhead-body-framing.md) 头部写「状态：方案 A 已实施，
     待实机验收」，是自由文本；应改为 `状态：active` 并另起一行写「方案 A 已实施，待实机验收」
     作为进度说明。
   - 头部格式本身有两种写法（`- 状态：` 列表式与 `> 状态：` 引用式）并存，本轮统一为引用式
     或列表式其一，以数量多的一种为准。

3. **索引与文件状态口径不一致**：[plans/dual-render-backends.md](dual-render-backends.md)
   头部为 `状态：active`，而 `plans/index.md` 的描述是「方案 A 已完成仓库实现与自动化验证，
   等待真实 GPU、长会话和打断延迟验收」。两处需统一：保留 `active`（因为实机验收未完成），
   并在文件头部补一行进度说明与索引措辞对齐。

### T4 · 同步 `AGENTS.md`（P1）

`AGENTS.md` 停留在 2026-08-25，`CLAUDE.md` 已于 08-31 更新。最严重的一处是仓库结构一节
写「`services/{asr,llm,tts,render}-svc/`：目前以服务契约和部署说明为主，**不要假定已有完整
推理实现**」，而 asr / tts / render 三个服务均已实现并各自带 pytest 套件。这是会直接导致
错误判断的事实性错误，不是措辞差异。

`CLAUDE.md` 已声明「两者冲突时以本文件为准」，但该声明只对 Claude Code 生效，对其他遵循
`AGENTS.md` 的代理无保护作用。

处理方式：

1. 以 `CLAUDE.md` 为基准，逐节比对并同步事实性内容 — 仓库结构表、常用命令（含各服务独立
   `uv sync`、`pnpm dev:admin`、各包 vitest）、渲染后端路由、admin 的 SQLAlchemy/Alembic/
   argon2 约束、`plans/` 与 `tests/` 的权威性说明。
2. 保留两份文件在定位与语气上的差异，不做逐字对齐；只保证事实一致。
3. 明确一条维护规则并写入 `docs/guides/document-driven-development.md`：改动 `CLAUDE.md` 中
   与仓库事实相关的章节时，同一次变更必须检查 `AGENTS.md`。

### T5 · 运维指南边界与环境快照归位（P2）

1. **边界模糊**：[local-server-deployment.md](../docs/guides/local-server-deployment.md)
   （449 行）的 8.1–8.5 是逐服务首次部署，
   [local-server-service-operations.md](../docs/guides/local-server-service-operations.md)
   （539 行）的 5.2–5.5 是逐服务更新与重启，两者都含代码同步与镜像重建命令。deployment 顶部
   已有指路句，但「改完代码后重建」归属仍不清晰。

   建议划线：**首次安装与依赖准备**归 deployment，**已部署实例的检查、启停、更新重建**归
   service-operations。在两份文档各自的相关章节头部加一句归属声明，并把重复的重建命令保留
   在 service-operations、在 deployment 中改为链接引用。本轮不合并两份文档。

2. **环境快照归位**：[server-environment-assessment.md](../docs/guides/server-environment-assessment.md)
   自述「状态：历史环境快照，不保证当前仍然有效」，08-25 后未更新，却与两份可执行手册并列在
   `docs/guides/index.md`。按 `docs/index.md` 自身的权威性规则，带日期的事实快照不属于长期
   权威指南。

   两个选项：
   - 选项 1（推荐）：留在 `guides/` 但在索引中单独分组为「历史快照（执行前须重新核验）」，
     并在文件头部补明确的采集日期与「不得据此直接执行部署」的说明。
   - 选项 2：移入 `plans/`。链接改动面更大，且它确实是运维参考而非迭代计划，语义不贴合。

   选项 1 需同步 `docs/guides/index.md` 末段已有的核验提示，避免同一告诫出现两次却措辞不同。

## 验证方案

本计划为纯文档变更，不触及代码、配置与协议，因此不需要运行推理服务或 GPU 验证。

### 必做检查

1. **链接完整性**：变更后重跑一次全仓相对链接扫描，确认仍为零断链：

   ```bash
   for f in $(find docs plans tests shared README.md AGENTS.md CLAUDE.md -name "*.md"); do
     d=$(dirname "$f")
     grep -oE '\]\([^)#]+\.md[^)]*\)' "$f" | sed 's/](//; s/)$//; s/#.*//' | while read -r l; do
       case "$l" in http*) continue;; esac
       [ -e "$d/$l" ] || echo "BROKEN $f -> $l"
     done
   done
   ```

2. **索引完整性**：`plans/index.md` 条目数与 `plans/*.md`（除 index）文件数一致；
   `docs/architecture/decisions/index.md` 与 ADR 文件数一致；`docs/release-notes/index.md`
   与发布记录文件数一致。
3. **命令可执行性**：`tests/index.md` 新增的两条 vitest 命令必须实际执行一次并通过，
   不得只按 `package.json` 推断。
4. **无代码副作用**：`git diff --stat` 确认改动只落在 `docs/`、`plans/`、`tests/`、
   `AGENTS.md`，不含任何 `services/`、`web/`、`shared/schemas/` 文件。

### 不需要执行

pytest、ruff、typecheck、build 均与本计划无关。若某次提交同时携带了代码改动，则按该代码
改动本身的范围补齐验证，不得以「文档变更」为由跳过。

## 风险与回滚

- **索引重排破坏外部引用**：`plans/index.md` 分组只调整顺序与小标题，不改锚点文本与文件名，
  风险低。若后续要建 `plans/archive/`，必须先全仓搜索引用，属于独立变更。
- **`AGENTS.md` 同步引入新的不一致**：两份文件长期双写本身是结构性风险，本轮只做事实对齐，
  不解决双写。若后续 `AGENTS.md` 再次漂移，应重新评估是否让它退化为指向 `CLAUDE.md` 的薄
  索引。
- **运维指南拆分导致操作步骤断裂**：加归属声明与交叉链接时，须保证任一入口都能走完一条完整
  路径，不能出现「部署到一半必须跳转另一文档且无返回指引」。改动后建议由未参与编写的人按
  文档走一遍纸面流程。
- **回滚**：全部为文档改动，`git revert` 即可完全回滚，无数据迁移与运行时影响。

## 完成条件

- `tests/index.md` 覆盖全部真实存在的自动化门禁，两条 vitest 命令已实际执行通过。
- `docs/index.md` 的新鲜度信号不再必然滞后，且规则写入文档驱动开发指南。
- `plans/index.md` 活跃与已完成分组清晰；全部计划头部使用统一格式与规定的状态词汇；
  索引描述与文件头部状态口径一致。
- `AGENTS.md` 与 `CLAUDE.md` 无事实性冲突，尤其是下游服务实现状态的描述。
- 两份服务器指南各自声明职责边界，重建类命令只有单一权威位置；环境快照的历史性质在索引中
  可见。
- 全仓相对链接扫描仍为零断链；三处索引与实际文件数一致。

## 结果与沉淀

尚未实施。本计划的产出全部落在既有长期文档内，不新增 `docs/` 文件、不新增 ADR、不触发
release note（无用户可见变化）。实施完成后本文件标记为 `completed`，并在「结果与沉淀」中
记录最终选定的方案（T2 的 A/B、T5 的选项 1/2）与实际改动清单，供下次文档核查参照。
