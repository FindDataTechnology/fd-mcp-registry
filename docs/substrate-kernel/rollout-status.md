# 底座内核 · 上产与开源状态（P2/P3 登记）

> 对应 change `facet-substrate-kernel`。本文件登记第三方宿主安装入口、adapter 契约、
> open-core 当前公开状态、各线「上牌」清单与真机验收证据。机器可核的事实优先于叙述。

## 1. 第三方宿主安装入口（3.2）

安装入口是已公开的 npm 包 `@finddatatechnology/facet`（`npm view` = 0.5.0）。它把 pack 装进各 harness 的原生技能目录，并打印 MCP 引用（需 wgk- 调用键才写 MCP 配置）。

真机证据（无壹座机 guangzhou-xinru，docker node 容器）：

```
facet install u5-BTvDjiXpR6apQNnmBpQ --target codex --project /work
  ✓ /work/.codex/skills/ecommerce-dispute-workflow/SKILL.md
  ✓ /work/.codex/skills/evidence-card-organizer/SKILL.md
  ✓ /work/.codex/skills/litigation-drafting/SKILL.md
  MCP 引用：fd-legal-search-mcp、fd-find-data-business-mcp（需组 legal）
```

## 2. harness adapter 契约（open-core ⑤）

内核的 harness 路由契约是 **agent 级、harness 无关**：spawn 一个 harness 运行时、跑一个回合、
取消/停止、暴露 pid、自报能力（live 换模型 / 取消 / 流式 / 每会话 persona）。密度技巧、wire
会话命名空间、persona 停放、live-control RPC 属某 harness 实现细节，不进契约。缺能力即「未知」，
调用方开放降级。实现：dsh 与 ACP 两个 adapter 可互换（paas `agent-runner/harness/adapter.js`）。

## 3. open-core 当前公开状态（4.1 / 4.4）

| 批 | 内容 | 状态 | 公开落点 |
|---|---|---|---|
| ① | 协议 | **公开** | `FindDataTechnology/fd-open-data-protocol`（PUBLIC） |
| ② | pack 格式 | **公开** | `FindDataTechnology/fd-mcp-registry`（PUBLIC）+ npm `@finddatatechnology/facet` |
| ③ | 本地运行时（入口） | **部分公开** | facet CLI（npm 公开）是本地安装/运行入口；意见化的 壹座 全量运行时是收费服务 |
| ④ | 记忆格式 | **公开** | `FindDataTechnology/fd-memory`（PUBLIC），用户根明文 markdown |
| ⑤ | adapter 契约 | **公开（本文）** | 契约见本文 §2 |

永远收费（不进入开源面）：lex/wire/data/text 的语料/数据卷/策展、壹座托管、萬星多机服务、
词元模型×订阅路由、市场撮合与抽佣。

## 4. 各线「上牌」清单（4.3）

每条能力域拥有自己的 `tool-surface.json`（上牌能力面）：

| 线 | 上牌单元 |
|---|---|
| lex | `lex-ops-mcp/tool-surface.json` |
| wire | `wire-ops-mcp/tool-surface.json` |
| data | `fd-open-data-mcp/tool-surface.json` |
| text | `fd-text-core/tool-surface.json` |
| 业务 | `fd-find-data-business-mcp/tool-surface.json` |

## 5. 参考验收链真机证据（3.3 / 3.4 / 3.1）

| 段 | 结果 | 证据 |
|---|---|---|
| S1 内核加载 | ✅ | 无壹座机 `facet --version` = 0.5.0 |
| S2 装 pack 进第三方 harness | ✅ | codex target 落 3 个 SKILL.md + MCP 引用 |
| S3 harness 回合 | ✅ | `codex exec` → provider=router / deepseek-v4-pro → 回 `OK`，tokens 8991 |
| S4 经济路由 | ✅ | 铸 sk- 键直连 `router.finddatatech.cloud/v1`，`/v1/responses` 流式全事件 200 |
| S5 记忆用户根 | ✅ | 写入 `default/notes/k31-neutral.md` 再读回 |
| S6 断网 | ✅ | `--network none`：内核加载 + `facet self-test` 6/6 + pack 技能在 |
| 记忆格式中立 | ✅ | 用户根磁盘明文 markdown：`owners/u-*/wiki/default/notes/k31-neutral.md`；HTTP digest 可读 |

## 6. 萬星 serving 对齐（4.2）

`paas/agent-runner/compose-acp.js` 把 registry pack 物化进 ACP harness 布局（含
`memoryDiscipline` 记忆纪律段）；`agent-runner/harness/adapter.js` 提供 dsh/ACP 可互换 adapter。
ACP 端到端验收：「带技能 pack 也可用，部署→真回合→真实回复点名平台下发技能」
（`fd-wanxing/docs/acceptance-harness-acp-2026-11-30.md`）。

## 7. 内核运行时包（extract-substrate-kernel-package）

底座内核的本地运行时与四路由已抽出为公开 npm 包 **`@finddatatechnology/facet-kernel`**（0.1.0，buildless ESM、零运行时依赖）：

```bash
npm i @finddatatechnology/facet-kernel
```

```js
import { createKernel, kernelSummary } from "@finddatatechnology/facet-kernel";
const kernel = createKernel({ adapters, memoryClient, economicProvider });
kernelSummary(); // { ok, routes, missing }
```

四路由：harness（adapter 契约 + 宿主注入 registry）、capability（pack 格式/校验）、memory（用户根客户端 seam）、economic（provider 接口 + 凭证解析链）。宿主注入自己的 adapter/client/provider，缺则降级开放。
