# Basalt × Qwen4-35B-A3B-abliterated 优化方案（8 GB 显存）

在 8 GB 显存 + 32 GB 内存的 50 系笔记本显卡上部署 33 GB 的 MoE 模型，
256K 上下文。长答速度从约 43 t/s 提到 **96 t/s**（最新调优，见下方版本表）。

| 机器 | 显存 | 内存 | 状态 |
|---|---|---|---|
| RTX 5070 Laptop | 8 GB | 32 GB | ✅ 完整跑通 |
| RTX 5060 Laptop | 8 GB | — | ✅ 跑通 |

## 版本对照

两套调优并存，按需取用。**新版不替代旧版**，旧版在更保守的机器上仍可能更稳。

| 版本 | 配置 | 长答 `out/wall` | 长答 `tg` | 关键改动 | 文档 |
|---|---|---|---|---|---|
| 阶段 1 | `basalt_config.abliterated-256k.json` | 78.5 t/s | — | 基础参数（spec 16 / adapt-swaps 192） | `BASALT-部署调优指令书.md` |
| **阶段 3** | **`basalt_config.stage3-90tps.json`** | **96.1 t/s** | **101.5**（峰值 127.5） | **PCIe 链路预热** + `adapt-swaps 256` + `spec 20` | **[`TUNING-stage3-90tps.md`](TUNING-stage3-90tps.md)** |

阶段 3 的收益来源：

| 来源 | 收益 | 性质 |
|---|---|---|
| PCIe 链路预热 | 78.5 → 92.5（**+14.0**） | 改启动脚本，零参数改动 |
| 参数调整 | 92.5 → 96.1（**+3.9**） | `adapt-swaps` 384 → 256 |

> **为什么旧版只报 78.5**：GPU 空闲时降到 P8 / PCIe gen1，头几次 host→device 拷贝只有 1.8 GB/s。
> 引擎启动约 1 秒就探测链路，探到爬坡中的值并写进 `pcie_frac`，影响整轮 prefill 分块。
> 阶段 3 在启动前先跑 `linkkeeper.py` 把链路跑热，探测值稳定在 14.2+ GB/s。

## 文件

| 文件 | 说明 |
|---|---|
| **`BASALT-部署调优指令书.md`** | **主文档**（阶段 1）。完整部署步骤、参数解释、已知失败模式。可以直接喂给 AI agent 执行 |
| **`TUNING-stage3-90tps.md`** | **阶段 3 调优记录**。PCIe 预热原理、`adapt-swaps` 与 `lendable` 的机制、测量协议、96 t/s 配置详解 |
| `basalt_config.abliterated-256k.json` | 阶段 1 定稿配置（256K，nvfp4 KV，DFlash 2 spec 16） |
| **`basalt_config.stage3-90tps.json`** | **阶段 3 定稿配置**（spec 20 / adapt-swaps 256 / adapt-every 2） |
| `start.bat` | 阶段 1 启动脚本（无预热） |
| **`start-stage3.bat`** | **阶段 3 启动脚本，含 PCIe 预热** |
| **`linkkeeper.py`** | 链路预热进程，被 `start-stage3.bat` 调用。需 CUDA 版 torch |
| `stop.bat` + `stop.ps1` | 停止脚本（按端口找孙进程，见指令书 §6） |

## 快速开始

### 方式 A：让 AI agent 全自动搞定（推荐）

把下面这段话直接发给你的 agent（Claude Code / Codex / Cursor / 任何能跑命令的 agent）：

```
请按照这个仓库的调优方法，在这台机器上部署并调优 basalt 推理服务：

https://github.com/chenr5934-tech/Basalt-Qwen4-35b-A3B-optimize-for-8vram

要求：
1. 先 clone 这个仓库，读 README.md 和 BASALT-部署调优指令书.md
2. 按指令书 §1 做前置检查，把显存/内存结果告诉我
3. 按 §2 装引擎和 venv 依赖，§3 拉模型（33 GB，下载前确认磁盘空间）
4. 按 §4 写配置，§5 写启动脚本，§6 写停止脚本
5. 启动后按 §7 验证服务可用，并跑 6 个请求取 tg 中位数报告速度
6. 如果启动日志出现 experts on SSD 非 0，按 §9 给我降级方案

遇到指令书 §8 列出的失败模式，按表里的修法处理，不用问我。
每一步完成后简报一次结果。

如果速度明显低于 96 t/s，先读 TUNING-stage3-90tps.md §1，
确认启动日志的 PCIe probe 是否达到 14.2+ GB/s。
```

agent 会自己读指令书、改路径、装依赖、验证。**指令书是按 agent 可执行格式写的**，里面有完整的报错原文对照表。

### 方式 B：手动

1. 按 `BASALT-部署调优指令书.md` 的 §2 装引擎、§3 拉模型
2. 改配置文件里的 `expert-profile` 路径，指向你的引擎目录
3. 改启动脚本里的 `CUDA_LIB`，指向任意含 CUDA 运行时 DLL 的目录
4. 双击 `start.bat`（阶段 1）或 `start-stage3.bat`（阶段 3，需同时配置 `TORCH_PY`）
5. 阶段 3 额外确认日志出现 `PCIe probe: 14.2+ GB/s`

模型来源：<https://hf-mirror.com/SC117/Qwen4-35B-A3B-abliterated-Basalt>
引擎来源：<https://github.com/jesdga95/basalt>（v0.7.2）

## 核心思路

MoE 模型 10240 个专家分三层放：显存缓存 → 内存常驻 → SSD。
**瓶颈不是显卡算力，是内存**——有专家落 SSD 时速度掉约 30%。

调优第一优先级是把内存让给专家：

| 参数 | 从 | 到 |
|---|---|---|
| `ram-reserve-mib` | 3072 | 1024（阶段 1）→ **512**（阶段 3） |
| `checkpoint-pool-mib` | 4096 | 512 ← 最关键，`ram-experts` 12.6 → 16.1 GB |
| `prompt-cache` | 6 | 2 |

阶段 3 追加两个方向：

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

