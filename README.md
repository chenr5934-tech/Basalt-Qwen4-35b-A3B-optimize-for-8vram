# Basalt × Qwen4-35B-A3B-abliterated 优化方案（8 GB 显存）

在 8 GB 显存 + 32 GB 内存的 50 系笔记本显卡上部署 33 GB 的 MoE 模型，
256K 上下文，长答速度从约 43 t/s 提到 60–71 t/s（参考值，随配置浮动）。

| 机器 | 显存 | 内存 | 状态 |
|---|---|---|---|
| RTX 5070 Laptop | 8 GB | 32 GB | ✅ 完整跑通 |
| RTX 5060 Laptop | 8 GB | — | ✅ 跑通 |

## 文件

| 文件 | 说明 |
|---|---|
| **`BASALT-部署调优指令书.md`** | **主文档**。完整部署步骤、参数解释、已知失败模式。可以直接喂给 AI agent 执行 |
| `basalt_config.abliterated-256k.json` | 定稿配置（256K 上下文，nvfp4 KV，DFlash 2 spec 16） |
| `start.bat` | 启动脚本 |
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
```

agent 会自己读指令书、改路径、装依赖、验证。**指令书是按 agent 可执行格式写的**，里面有完整的报错原文对照表。

### 方式 B：手动

1. 按 `BASALT-部署调优指令书.md` 的 §2 装引擎、§3 拉模型
2. 改 `basalt_config.abliterated-256k.json` 里的 `expert-profile` 路径，指向你的引擎目录
3. 改 `start.bat` 里的 `CUDA_LIB`，指向任意含 CUDA 运行时 DLL 的目录
4. 双击 `start.bat`

模型来源：<https://hf-mirror.com/SC117/Qwen4-35B-A3B-abliterated-Basalt>
引擎来源：<https://github.com/jesdga95/basalt>（v0.7.2）

## 核心思路

MoE 模型 10240 个专家分三层放：显存缓存 → 内存常驻 → SSD。
**瓶颈不是显卡算力，是内存**——有专家落 SSD 时速度掉约 30%。

调优第一优先级是把内存让给专家：

| 参数 | 从 | 到 |
|---|---|---|
| `ram-reserve-mib` | 3072 | 1024 |
| `checkpoint-pool-mib` | 4096 | 512 ← 最关键，`ram-experts` 12.6 → 16.1 GB |
| `prompt-cache` | 6 | 2 |

细节、单项实测贡献、失败案例都写在指令书里。

## 免责

速度数值均为参考值，实际结果随显存、内存、功耗墙、驱动版本、并发负载浮动。
以**参数之间的相对关系**为准，不要拿绝对值当验收线。
