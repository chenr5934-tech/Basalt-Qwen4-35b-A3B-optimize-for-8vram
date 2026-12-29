# Basalt × Qwen4-35B-A3B-abliterated 优化方案（8 GB 显存）

在 8 GB 显存 + 32 GB 内存的 50 系笔记本显卡上部署 33 GB 的 MoE 模型，
256K 上下文。长答速度从约 43 t/s 提到 **96 t/s**。

v0.7.2 上提供两套调优：**V1** 从零到能跑（78.5 t/s），**V2** 在此基础上再快 18 t/s。
两者是分工关系，不是版本迭代；**v0.8.0 见下方的 V3 指令书**。

---

## v0.8.0 更新：Swift-Qwen4-35B-A3B-Heretic 版（2026-12-16）

新增 **[`BASALT-部署调优指令书V3.md`](BASALT-部署调优指令书V3.md)**（V3 指令书）：在 **basalt v0.8.0** 上以 **Swift-Qwen4-35B-A3B-Heretic** 为例的完整调优与客户端接入实录。

| 项目 | 实测 |
|---|---|
| 上下文 / 视觉 | 256K · `vision: dynamic` 开启（启动日志 `images=on` / `vision=gpu0`） |
| 长答解码（600 tok ×4） | out/wall 中位 **108.8 t/s**，tg 中位 **115.0 t/s**（最高 137.5），命中率中位 94.3% |
| 全部 12 请求（短+长） | out/wall 中位 **96.0 t/s**，均值 103.7，tg 中位 107.4 |
| Prefill（全新读） | 4K 1,969 t/s；8K **4,136**；11K **4,898**；15K **5,575** t/s |
| 长上下文检索 | 244,054 token（256K 的 93%）**3/3** 命中 |
| 质量回归 | 20 题 **17/20**；扩展 16 题 **9.19/10**（自动题 8/8） |

核心改动：`resident-budget-gib 17`（解锁被 45% RAM 上限锁在 ~14.05 GiB 的自动预算）、`route-tail-skip 2`（有损但最大杠杆：丢弃 GPU 未持有的低排名专家，long ~70 → 106.9 t/s；R 越小丢得越多，k=10 时取 1–9）、`drafter mtp`、`vram-reserve-mib 256`、`adapt-every 4`。文档还包含视觉与 reasoning 的服务端实测/调用示例、DSH / Pi Agent / CC-Switch 接入坑、失败清单，以及 v0.7.2 回滚步骤。

- 定稿配置：[`v0.8.0-swift/basalt_config.heretic.json`](v0.8.0-swift/basalt_config.heretic.json)
- 原始验证数据：[`v0.8.0-swift/results/`](v0.8.0-swift/results/)

> 下面的 V1 / V2 文档是 **v0.7.2（abliterated 模型）** 的部署与调优记录，仍然有效；v0.8.0 见 **V3 指令书**。想直接上 v0.8.0 的，让 agent 读 `BASALT-部署调优指令书V3.md`，配合 `v0.8.0-swift/` 里的配置与失败清单执行。

---

## v0.12.0 更新：不降智方案（2026-12-29）

新增 **[`BASALT-部署调优指令书V4.md`](BASALT-部署调优指令书V4.md)**：basalt v0.12.0，关闭全部三项有损开关（`route-tail-skip` / `route-prior` / `relaxed-drafting`），256K 上下文、视觉开启。

| 配置 | 模型 | 长答 out/wall 中位 | 长答 tg 中位 | 20 题 |
|---|---|---:|---:|---|
| `v0.12.0/basalt_config.heretic.json` | Swift-Qwen4-35B-A3B-Heretic-GSQ-RCO-IQ3_XXS-Multilingual-Fix | **78.0** | **82.3**（最高 96.3） | 18/20 |
| `v0.12.0/basalt_config.abliterated.json` | Qwen4-35B-A3B-abliterated-NVFP4 | 64.7 | 67.9 | 未跑 |
| `v0.12.0/basalt_config.heretic-nvfp4.json` | Swift-Qwen4-35B-A3B-Heretic-NVFP4-Multilingual-Fix | 57.4 | 60.8 | 17/20 |
| `v0.12.0/basalt_config.abliterated-lossy.json`（有损） | Qwen4-35B-A3B-abliterated-NVFP4 | 97.2 | 101.2 | 18/20 |
| `v0.12.0/basalt_config.heretic-nvfp4-lossy.json`（有损） | Swift-Qwen4-35B-A3B-Heretic-NVFP4-Multilingual-Fix | 96.5 | 100.2 | 18/20 |

> V3 的定稿为了 100+ t/s 启用了三项有损开关；追求不降智请用 V4。V3 的配置与结果仍保留在 `v0.8.0-swift/`。

## 实测质量对比（两套配置都测过）

同一台机器、同一个模型包，唯一变量是推理参数。**没有全面赢家，各有强项。**

| 评测 | V1 | stage3 | 优势方 |
|---|---|---|---|
| **逻辑/写作**（22 题 + 一致性） | **18/23** | 16/23 | **V1** |
| **文学/文采**（6 题） | 64.2 | **68.2** | **stage3** |

**关键发现**：

- **stage3 长文倾向写超 11%**（1603/1583/1289 vs 1487/1413/1096 字），V1 有 2 题精准命中字数区间
- **stage3 句式变化明显更好**（句长 CV 0.44 → **0.52**，跨过真人下限 0.45），对话题 +15 分
- **代码题 stage3 快 1.67×**，长文几乎无差别（瓶颈是 prefill 不是解码）
- **两套 AI 腔都极低**（0.0–0.7/千，阈值 2），60 个套话词几乎一个没用
- **共同短板**：独用字只有真人一半（hapax 0.26 vs 0.45+），成语密度为 0

**怎么选**：

| 用途 | 推荐 |
|---|---|
| 严格字数写作（摘要、稿件、文案） | **V1** |
| 对话、客服、角色扮演 | **stage3** |
| 代码生成 | **stage3**（正确率同，快 1.67×） |
| 感官/景物描写 | **V1** |
| 通用对话（无严格字数） | **stage3** |

完整数据、判分方法、复现步骤 → **[`BENCHMARK-质量评测-V1-vs-stage3.md`](BENCHMARK-质量评测-V1-vs-stage3.md)**

| 机器 | 显存 | 内存 | 状态 |
|---|---|---|---|
| RTX 5070 Laptop | 8 GB | 32 GB | ✅ 完整跑通 |
| RTX 5060 Laptop | 8 GB | — | ✅ 跑通 |

## 四版文档的分工

仓库里现在有四份指令书：**V1 / V2 是 v0.7.2 的分工组合，V3 是 v0.8.0（有损提速），V4 是 v0.12.0 的不降智方案**。V2 增补 V1，不替代它；V3、V4 的调优、配置与接入部分可独立参考，基础部署（装引擎、拉模型、目录结构）仍建议先看 V1。

| | **V1** `BASALT-部署调优指令书.md` | **V2** `BASALT-部署调优指令书V2.md` | **V3** `BASALT-部署调优指令书V3.md` |
|---|---|---|---|
| **回答什么问题** | 怎么从零把服务跑起来 | 跑起来之后怎么再快 18 t/s | v0.8.0 怎么调到 100+ t/s：参数、验证、视觉/推理、客户端接入、回滚 |
| **内容性质** | 完整部署手册（v0.7.2） | 增量调优记录（v0.7.2） | 完整调优与接入实录（v0.8.0，Swift-Heretic 示例） |
| **覆盖范围** | 前置检查、装引擎、拉模型、写配置、启停脚本、验证、失败模式对照表 | PCIe 预热原理、`adapt-swaps` 与 `lendable` 机制、测量协议、参数排除清单 | 定稿配置与 6 处改动、调优数据、prefill 曲线、质量评测、失败清单、DSH/Pi/CC-Switch 接入、回滚 |
| **适合谁** | 第一次部署，或换机器重装 | 已经跑通 V1，想继续提速 | 升级 v0.8.0、需要视觉/推理或客户端接入 |
| **能否单独用** | ✅ 可以，从零到可用 | ❌ 不能，需要先有 V1 的环境 | ⚠️ 调优/配置/接入可独立参考；引擎与模型获取等基础步骤沿用 V1 |
| **配套配置** | `basalt_config.abliterated-256k.json` | `basalt_config.stage3-90tps.json` | `v0.8.0-swift/basalt_config.heretic.json` |
| **配套启动脚本** | `start.bat` | `start-stage3.bat` + `linkkeeper.py` | 启动/停止约定与检查项见 V3 §9.1（预热逻辑同 V2 的 `linkkeeper.py`） |
| **长答速度** | 78.5 t/s | **96.1 t/s** | **108.8 t/s**（全部 12 请求 out/wall 中位 96.0） | **78.0 t/s**（无损；全部 12 请求中位 70.0） |
| **是否有损** | 无 | 无 | 有（3 项 lossy 开关） | **无** |
| **引擎** | v0.7.2 | v0.7.2 | v0.8.0 | **v0.12.0** |

**建议读法**：先按 V1 完整走一遍把服务跑起来，再按 V2 §1 加 PCIe 预热、§2 调 `adapt-swaps`（仍在 v0.7.2 上）。要升级到 **v0.8.0**，直接读 **V3**；要 **不降智** 的 v0.12.0 方案，读 **V4**。两者的调优数据、失败清单与客户端接入都可独立参考。

### V1 → V2 的关键差异（v0.7.2）

**V1 的核心结论**：MoE 的 10240 个专家分三层放（显存 → 内存 → SSD），瓶颈是内存不是算力。把 `ram-reserve-mib` 和 `checkpoint-pool-mib` 压下来，让专家全进内存，速度从 43 提到 78.5。

**V2 的两项新发现**：

| 发现 | 收益 | 为什么 V1 没写 |
|---|---|---|
| **PCIe 链路预热** | 78.5 → 92.5（**+14.0**） | V1 的所有测量都在冷链路上做的，78.5 本身就是被污染的数字 |
| **`adapt-swaps` 要小不要大** | 92.5 → 96.1（**+3.9**） | V1 只有单次测量，噪声 ±6 盖住了 3.9 的差异 |

> **为什么 V1 只报 78.5**：GPU 空闲时降到 P8 / PCIe gen1，头几次 host→device 拷贝只有 1.8 GB/s。
> 引擎启动约 1 秒就探测链路，探到爬坡中的值并写进 `pcie_frac`（0.30 vs 0.39），
> 进而决定 prefill 分块规划（`stream from 10240` vs `8192 tokens`），影响整轮运行。
> V2 在启动前先跑 `linkkeeper.py` 把链路跑热，探测值稳定在 14.2+ GB/s。
>
> **这是真实的运行时差异，不是测量技巧。** 按 V2 启动，用户拿到的是 92.5 起，不是 78.5。

### V1 → V2 配置的实际差异（v0.7.2）

`basalt_config.stage3-90tps.json` 相对 `basalt_config.abliterated-256k.json` 改了 5 项 + 新增 1 项：

| 字段 | V1 | V2 | 依据 |
|---|---|---|---|
| `ram-reserve-mib` | 1024 | **512** | 压到安全下限，让专家全进 RAM（0 GiB 落 SSD） |
| `spec` | 16 | **20** | 验证窗口更长，命中率提升 |
| `adapt-swaps` | 192 | **256** | `lendable` 槽位最优（见 V2 §2） |
| `route-prior` | 1.0 | **1.2** | 路由先验偏移，配合 spec 20 |
| `adapt-every` | 无 | **2**（新增） | 自适应间隔 |
| `vision` | dynamic | dynamic | **保持开启** |

其余 21 项完全相同。

### 什么时候该用 V1 的配置

V2 的配置在 8 GB 显存 / 32 GB 内存上验证过。如果你的机器：

- 内存少于 28 GB（`ram-reserve-mib 512` 可能触发 RAM guard）
- 不需要 PCIe 预热（桌面卡常驻高频，降频策略不同）
- 只需要能跑，不追求极限速度

那 V1 的 `basalt_config.abliterated-256k.json` 更保守，风险更低。

## 文件

| 文件 | 说明 |
|---|---|
| **`BASALT-部署调优指令书V4.md`** | **V4 指令书**（v0.12.0，不降智）：两份无损配置（Swift IQ3 / abliterated）、pin 内存要点、实测数据、回滚 |
| `v0.12.0/basalt_config.heretic.json` / `v0.12.0/basalt_config.abliterated.json` | V4 配套定稿配置 |
| `v0.12.0/results/` | V4 定稿验证原始结果（bench / quality / pin 修复对照 / NVFP4 包 7 轮报告） |
| **`BASALT-部署调优指令书V3.md`** | **V3 指令书**（v0.8.0，Swift-Heretic 示例）：定稿配置、调优数据、失败清单、视觉/推理调用、DSH/Pi/CC-Switch 接入、回滚 |
| `v0.8.0-swift/basalt_config.heretic.json` | V3 配套定稿配置（Swift-Heretic，256K，视觉开启） |
| `v0.8.0-swift/results/` | V3 定稿验证原始结果（verify / bench / prefill / quality / vision smoke） |
| **`BASALT-部署调优指令书.md`** | **V1 主文档**。完整部署步骤、参数解释、已知失败模式。可以直接喂给 AI agent 执行 |
| **`BASALT-部署调优指令书V2.md`** | **V2 指令书**。相对 V1 的增量：PCIe 预热原理、`adapt-swaps` 与 `lendable` 的机制、测量协议、96 t/s 配置详解 |
| `basalt_config.abliterated-256k.json` | V1 定稿配置（256K，nvfp4 KV，DFlash 2 spec 16） |
| **`basalt_config.stage3-90tps.json`** | **V2 定稿配置**（spec 20 / adapt-swaps 256 / adapt-every 2） |
| `start.bat` | V1 启动脚本（无预热） |
| **`start-stage3.bat`** | **V2 启动脚本，含 PCIe 预热** |
| **`linkkeeper.py`** | 链路预热进程，被 `start-stage3.bat` 调用。需 CUDA 版 torch |
| `stop.bat` + `stop.ps1` | 停止脚本（按端口找孙进程，见 V1 §6） |

## 快速开始

### 方式 A：让 AI agent 全自动搞定（推荐）

把下面这段话直接发给你的 agent（Claude Code / Codex / Cursor / 任何能跑命令的 agent）：

```
请按照这个仓库的调优方法，在这台机器上部署并调优 basalt 推理服务：

https://github.com/chenr5934-tech/Basalt-Qwen4-35b-A3B-optimize-for-8vram

要求：
1. 先 clone 这个仓库，读 README.md 和 BASALT-部署调优指令书.md（V1 部署）
   再读 BASALT-部署调优指令书V2.md（V2 提速）
2. 按指令书 §1 做前置检查，把显存/内存结果告诉我
3. 按 §2 装引擎和 venv 依赖，§3 拉模型（33 GB，下载前确认磁盘空间）
4. 按 §4 写配置，§5 写启动脚本，§6 写停止脚本
5. 启动后按 §7 验证服务可用，并跑 6 个请求取 tg 中位数报告速度
6. 如果启动日志出现 experts on SSD 非 0，按 §9 给我降级方案

遇到指令书 §8 列出的失败模式，按表里的修法处理，不用问我。
每一步完成后简报一次结果。

如果速度明显低于 96 t/s，先读 BASALT-部署调优指令书V2.md §1，
确认启动日志的 PCIe probe 是否达到 14.2+ GB/s。
```

agent 会自己读指令书、改路径、装依赖、验证。**指令书是按 agent 可执行格式写的**，里面有完整的报错原文对照表。

> 想直接部署 v0.8.0（Swift/Heretic）：让 agent 读 `README.md` 与 [`BASALT-部署调优指令书V3.md`](BASALT-部署调优指令书V3.md)，按其 §2 配置、§9.1 启动检查、§8 失败清单执行；装引擎、拉模型等基础步骤沿用 V1（引擎换成 v0.8.0，模型换成 [Swift-Qwen4-35B-A3B-Heretic-Basalt](https://huggingface.co/johnlockejrr/Swift-Qwen4-35B-A3B-Heretic-Basalt)）。

### 方式 B：手动

1. 按 `BASALT-部署调优指令书.md` 的 §2 装引擎、§3 拉模型
2. 改配置文件里的 `expert-profile` 路径，指向你的引擎目录
3. 改启动脚本里的 `CUDA_LIB`，指向任意含 CUDA 运行时 DLL 的目录
4. 双击 `start.bat`（V1）或 `start-stage3.bat`（V2，需同时配置 `TORCH_PY`）
5. 用 V2 时额外确认日志出现 `PCIe probe: 14.2+ GB/s`

模型来源：<https://hf-mirror.com/SC117/Qwen4-35B-A3B-abliterated-Basalt>
引擎来源：<https://github.com/jesdga95/basalt>（v0.7.2）

## 核心思路

MoE 模型 10240 个专家分三层放：显存缓存 → 内存常驻 → SSD。
**瓶颈不是显卡算力，是内存**——有专家落 SSD 时速度掉约 30%。

调优第一优先级是把内存让给专家：

| 参数 | 从 | 到 |
|---|---|---|
| `ram-reserve-mib` | 3072 | 1024（V1）→ **512**（V2） |
| `checkpoint-pool-mib` | 4096 | 512 ← 最关键，`ram-experts` 12.6 → 16.1 GB |
| `prompt-cache` | 6 | 2 |

V2 追加两个方向：

**1. 让 PCIe 链路保持热态**（启动前预热），否则引擎探测到慢链路，prefill 分块规划变差，整轮慢 14 t/s。

**2. `adapt-swaps` 要小不要大**——它决定 RAM 侧给换出专家预留多少空位（4×N）。值越大，常驻预算被挤占越多，`lendable` 槽位越少，prefill 借出专家时更多走 SSD。

| `adapt-swaps` | long 中位 | `lendable` 中位 |
|---|---|---|
| 192 | 97.2 | 1298 |
| **256** | **96.4** | 1126 |
| 384 | 92.5 | 665 |

细节、单项实测贡献、失败案例都写在两份文档里。

## 免责

速度数值均为参考值，实际结果随显存、内存、功耗墙、驱动版本、并发负载浮动。
以**参数之间的相对关系**为准，不要拿绝对值当验收线。

PCIe 预热带来的收益具有普遍性（任何空闲降频的 GPU 都会遇到），但幅度取决于 PCIe 代数、通道数和驱动降频策略。

