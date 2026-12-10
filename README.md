# Basalt × Qwen4-35B-A3B-abliterated 优化方案（4–8 GB 显存）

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
