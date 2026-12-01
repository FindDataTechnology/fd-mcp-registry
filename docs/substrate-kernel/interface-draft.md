# 底座内核面 · 接口草案（P0）

> 状态：P0 契约草案，零实现。对应 change `facet-substrate-kernel`，spec 为
> `openspec/specs/substrate-kernel`。本文只定义**宿主要消费的接口形状与语义**，
> 不放实现细节；实现从 tasks P1 起在 `paas/` 抽取、P2 起由本仓承载第三方安装链。

## 0. 一句话

内核 = 四条**相互独立、可分别替换/省略**的路由接口。宿主（壹座/萬星/第三方 harness）
只依赖这些接口，内核不依赖任一宿主。任何一条路由缺失都**开放降级**（未知 ≠ 失败）。

```
                    内核面（本文定义的部分）
     +---------+---------+----------+-----------+
     | harness |capability|  memory  | economic  |
     |  路由   |  路由    |   路由   |   路由    |
     +----+----+----+----+----+-----+-----+-----+
          |         |         |           |
    spawn/turn   discover    read/write  select/route
    cancel/pid   install     user-root   meter
    capability   bind        portable    provider
          ^         ^         ^           ^
          |         |         |           |
     [宿主适配层：dsh / Claude Code / Codex / Gemini CLI ...]
          |
    壹座(单机富形态) · 萬星(多机服务形态) · 第三方 harness(第三类宿主)
```

## 1. 通用约束（对四条路由都成立）

- **宿主无关**：接口签名里不得出现某宿主的私有概念（进程模型、会话 id 语义、home 布局）。
  这些只活在宿主适配层。
- **开放降级**：任何能力/路由未提供 → 返回「未知/未配置」，不是硬失败；调用方保留 legacy 路径。
- **可单独替换**：替换/省略任一路由实现，不得改变其余三条的行为。
- **可离线**：开核部分不依赖任何收费服务在线（见 `open-core-batches.md`）。

## 2. harness 路由

**职责**：选择并驱动一个执行引擎（harness），跑一个回合，暴露用量与生命周期。

| 操作 | 语义 | 对应 spec |
|---|---|---|
| `spawn(agentHome)` | 为一个已组合的 agent home 启动一个 harness 运行时 | 内核接口与宿主无关 |
| `runTurn(sessionId, input)` | 跑一回合，返回助手文本 + 引擎上报的 usage | 四路由各自独立 |
| `cancel(sessionId)` | 取消/停止运行时 | 四路由各自独立 |
| `pid(handle)` | 暴露 pid 供足迹采样（可缺省） | 开放降级 |
| `capabilities()` | 自报能力：live 换模型 / 会话取消 / 流式增量 / 每会话 persona | 开放降级 |

**边界纪律**：agent 级 only；密度技巧（多 agent 共宿）、wire 会话命名空间、persona 停放、
live-control RPC 都是**某个 harness 的实现细节**，不进接口。

**现状对齐**：`paas/openspec/specs/harness-adapter/spec.md` 已定义该契约的服务侧形态；
P1 把「本地侧消费同一契约」补齐，并把它从壹座内部迁到内核面归属。

## 3. 能力路由（capability / pack）

**职责**：发现、安装、绑定能力包（pack）。

| 操作 | 语义 | 对应 spec |
|---|---|---|
| `discover(query)` | 在 registry 找 pack/skill/MCP | 四路由各自独立 |
| `install(packRef, hostAdapter)` | 装进某宿主，产出该宿主的原生形态 | 第三方宿主安装链 |
| `bind(packRef)` | 把 pack 绑定到当前 agent 上下文 | 四路由各自独立 |
| `list()` | 列出已绑定能力 | 内核接口与宿主无关 |

**边界纪律**：安装产物是**宿主原生形态**（Claude Code 插件 / MCP 引用 / dsh 组合），
路由本身不规定宿主形态的细节。

**现状对齐**：最成熟的一条。registry + pack 格式 + 发布门在产；`facet-install-anywhere`
技能有装进外部 harness 的雏形，P2 收敛为可证链路。

## 4. 记忆路由

**职责**：读写可移植状态；记忆归**用户根**，跨 harness 存活。

| 操作 | 语义 | 对应 spec |
|---|---|---|
| `read(scope)` | 从用户根读记忆内容/schema | 可移植状态归用户根 |
| `write(entry, scope)` | 写入用户根（永不删页，只 supersede） | 可移植状态归用户根 |
| `injectFor(harness, session)` | 产出某 harness 的记忆注入适配 | 内核接口与宿主无关 |
| `importFrom(harness, payload)` | 导入某 harness 的历史记忆 | 跨 harness 存活 |

**边界纪律**：pack 只携带记忆 **schema/绑定**，不携带记忆**内容**；内容归用户根。

**现状对齐**：`yongyi-cross-harness-memory` 已立「记忆跟人走」口径，但格式的 harness 中立性
**未实证**（今天大体是 Claude Code 文件式）。P2 task 3.1 必须先做 Claude Code ↔ dsh 双向
读写实证，不通过则先修格式契约再进 P2。

## 5. 经济路由

**职责**：选择模型×订阅供给并计量；收费面可外包。

| 操作 | 语义 | 对应 spec |
|---|---|---|
| `resolve(request)` | 按凭证解析链选 provider/model（请求引用→BYOK→线池→服务默认） | 四路由各自独立 |
| `meter(usage, scope)` | 记录用量（归属调用者/租户） | 收费面外包而非内嵌 |
| `providerPlug(spec)` | 自托管者插入自有 provider | open-core 可离线自托管 |

**边界纪律**：词元/sub2api 是**托管默认供给**，不是内核必需；自托管者可插自己的 provider，
内核本地回合不得因缺词元而失败。

**现状对齐**：词元/sub2api 在产，接口未成契约；P1/P3 把它收敛为「可插 provider」的开放接口。

## 6. 宿主适配边界

每个宿主的适配层负责把上表接口映射到自己的原生形态；**内核侧不出现宿主的私有概念**。

| 宿主 | 适配层职责 | 现状 |
|---|---|---|
| 壹座（dsh-native 单机富形态） | cell/preset/runtime 映射到 harness 路由；记忆注入 dsh 形态 | 已有，P1 显式化 |
| 萬星（多机服务形态） | serving 的 agent-runner 映射到 harness 路由；记忆按用户根 | 服务侧 harness-adapter 已有 |
| 第三方 harness（第三类宿主） | 装 pack 为该 harness 原生插件/MCP；记忆注入/导入适配 | **P2 首证：Claude Code** |

## 7. 验收判据（spec 的硬要求）

内核「真的存在」的唯一判据是**第三方宿主真机安装链**，不是本文或单测。链通之前，
不对外宣称「谦面是开源执行底座」。四段：装 pack → 跑回合 → 经济路由 → 跨 harness 记忆
（+ 离线开核可运行）。见 spec requirement「第三方宿主安装链为底座真伪的验收判据」。

## 8. 路由 → spec requirement 对照（自检）

| 路由/约束 | spec Requirement |
|---|---|
| 通用约束 | 内核接口与宿主无关 |
| 四路由独立 | 四路由各自独立成接口 |
| 可离线 | open-core 开闭分界是可离线自托管的分布契约 |
| 记忆归用户根 | 可移植状态归用户根并跨 harness 存活 |
| 第三方安装链 | 第三方宿主安装链为底座真伪的验收判据 |
| 依赖方向 | 宿主消费内核，内核不内嵌宿主 |

无悬空映射：六条 requirement 全部被本文至少一处接口语义承接；反向，本文每条接口都有对应
requirement（见各表「对应 spec」列）。
