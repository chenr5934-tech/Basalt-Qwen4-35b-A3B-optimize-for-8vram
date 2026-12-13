# BASALT 部署调优指令书 V2

> 定稿日期：2026-12-13
> 适用：basalt v0.7.2 windows-x64 · Qwen4-35B-A3B-abliterated-NVFP4 · RTX 5070 Laptop 8 GB + 32 GB RAM
> 长答 **96.1 t/s**（阶段 1 为 78.5 t/s，+22%），256K 上下文，质量 17/20（真实 19/20）
>
> **本文档是 V1（`BASALT-部署调优指令书.md`）的增补，不是替代。** V1 讲完整部署流程与参数基础，V2 讲阶段 3 的两项新发现。两份配合读：先按 V1 把服务跑起来，再按 V2 提速。

---

## 0. 结论

| 指标 | 阶段 1（原仓库配置） | **阶段 3（本文档）** | 变化 |
| --- | --- | --- | --- |
| 长答 `out/wall` 中位 | 78.5 t/s | **96.1 t/s** | **+22%** |
| 长答 `tg` 中位 | — | **101.5 t/s**（峰值 127.5） | — |
| 质量（20 题） | 16/20 | **17/20**（2 个判分假阴性，真实 19/20） | +1 |
| 检索（169,954 token） | 9/9 | **9/9** | 持平 |
| expert cache | 2265 槽 | 2265 槽 | 持平 |
| SSD 上专家 | 0.0 GiB | 0.0 GiB | 持平 |

**收益拆成两块，来源完全不同：**

| 来源 | 收益 | 性质 |
| --- | --- | --- |
| **PCIe 链路预热** | 78.5 → 92.5（**+14.0**） | 改启动脚本，**零参数改动** |
| **参数调整** | 92.5 → 96.1（**+3.9**） | `adapt-swaps` 384 → 256 |

第一块是最重要的发现：**之前所有数字都偏低 14 t/s**，因为引擎在冷链路上探测了 PCIe 带宽。

---

## 1. 核心发现：PCIe 链路空闲降速

### 1.1 现象

同一份配置反复测，成绩在 67.2–79.0 之间乱跳。找出规律：**启动瞬间的 PCIe 探测值能解释 65% 的方差**（Pearson r = +0.81，n=18）。

| 探测值 | 落到的 long 区间 |
| --- | --- |
| 10.4–11.7 GB/s | 67–70 t/s |
| 14.2–14.4 GB/s | 79–80 t/s（修正协议后 92–96） |

### 1.2 根因

GPU 空闲时降到 **P8 / PCIe gen1**。实测（`linkcheck.py`，静置 60 s 后连续 12 次 64 MiB H2D）：

```
1.8  1.8  8.0  14.2  13.6  14.2  14.2  14.2  14.3  14.3  14.3  14.3  GB/s
```

前 3 次传输只有 1.8–8.0 GB/s，之后才爬到 14.2。而**引擎启动后约 1 秒就做 PCIe probe**，探到的是爬坡中的值。

这个值写进 `pcie_frac`（0.30 vs 0.39），进而决定 prefill 分块规划：

```
# 冷链路（probe 11.x GB/s）
pcie_frac 0.30 → prompt chunks stream every expert from 10240 tokens on

# 热链路（probe 14.4 GB/s）
pcie_frac 0.39 → prompt chunks stream every expert from 8192 tokens on
```

**影响整轮运行，不只是启动瞬间。** 组间卸载后的空闲期正好污染下一组测量，所以之前所有组间对比都建立在这个偏差上。

### 1.3 修法

启动引擎前先跑 `linkkeeper.py`：64 MiB pinned 缓冲反复 H2D，把链路拉回满速。

```bat
if exist "%TORCH_PY%" (
    echo [basalt] warming the PCIe link ...
    start "" /b "%TORCH_PY%" "%HOME_DIR%linkkeeper.py" 8
    ping -n 7 127.0.0.1 >nul
)
```

**关键时序**：`linkkeeper.py` 只跑 8 秒，`ping -n 7` 等 6 秒，然后引擎启动。预热进程必须在引擎分配 expert cache **之前**退出 —— 否则它占的 64 MiB 显存会让 `expert-cache auto` 少算约 105 槽（2265 → 2160），反而更慢。

> 踩过的坑：最初版本让 linkkeeper 一直挂到 bench 结束，expert cache 掉到 2160 槽，基线从 94.5 掉回 92.6。修正后恢复 2265 槽。

### 1.4 验证方法

启动后检查日志：

```
PCIe probe: 14.4 GB/s host->device (best of 14.4 14.3 14.3 14.4) -> pcie_frac 0.39
```

- `14.2+ GB/s` → 预热生效
- `11.x GB/s` 或 `pcie_frac 0.30/0.32` → 预热没跑上，速度会掉回 78 附近

`start-stage3.bat` 已内置这段逻辑。如果 `TORCH_PY` 路径不存在，脚本会打印 WARNING 并以冷链路启动。

---

## 2. 参数调整：`adapt-swaps` 越小越好

### 2.1 结论反转

阶段 1/2 在噪声里得出「192 → 384 更快」，修正测量协议后结论**反过来**：

| `adapt-swaps` | long 中位 | n | p 值（Mann-Whitney vs 基线） | `lendable` 中位 |
| --- | --- | --- | --- | --- |
| 192 | 97.2 | 3 | 0.094 | 1298 |
| **256** | **96.4** | 8 | **0.009（显著）** | 1126 |
| 384（阶段 2） | 92.5 | 16（基线） | — | 665 |
| 768 | 92.5 | 1 | — | — |

### 2.2 机制：`lendable` 槽位

引擎日志里这行是独立于速度数字的机制证据：

```
FileExpertSource: N of the prompt path's 2265 lendable slots keep their experts
in RAM too (the others are read from the file when lent: not enough RAM for them)
```

`adapt-swaps` 越大，RAM 侧要给被换出的专家预留 **4×N** 个空位（引擎文档：`The RAM copy keeps four times N free places for the evicted experts`），挤占常驻预算 → `lendable` 变少 → prefill 借出槽位时更多走 SSD 读文件。

sw256 的 `lendable` 是基线（sw384）的 **1.7 倍**。

### 2.3 外推方向（未测完）

`lendable` 随 `adapt-swaps` 单调上升，sw192 已达 1298（最高）。理论最优点可能在 192 以下：

| 待测 | 预期 |
| --- | --- |
| `adapt-swaps 192` 补测 | n=3 中位 97.2，只差样本量 |
| `adapt-swaps 128 / 96` | lendable 继续上升，但换入频率过高可能反噬 |

---

## 3. 完整配置

`basalt_config.stage3-90tps.json`，相比阶段 1 只改 5 项 + 新增 1 项：

| 字段 | 阶段 1 | **阶段 3** | 依据 |
| --- | --- | --- | --- |
| `ram-reserve-mib` | 1024 | **512** | 压到安全下限，让专家全进 RAM（0 GiB 落 SSD） |
| `spec` | 16 | **20** | 阶段 2 实测，验证窗口更长，命中率提升 |
| `adapt-swaps` | 192 | **256** | 本文档 §2，lendable 最优 |
| `route-prior` | 1.0 | **1.2** | 路由先验偏移，配合 spec 20 |
| `adapt-every` | （无） | **2**（新增） | 自适应间隔，阶段 2 定稿值 |
| `vision` | dynamic | dynamic | **保持开启** |

其余 21 项与阶段 1 完全相同。

### 3.1 关于 `ram-reserve-mib 512`

这是让「SSD 上专家 = 0.0 GiB」的关键。启动日志会显示：

```
[server] ram      floor 3.0 GiB (0.0 file cache) of 19.1 GiB free, 0.0 GiB experts on SSD, RAM copy target 13.1 GiB
```

**不要设 0** —— 会关闭 RAM guard，60K prefill 直接卡死（实测）。

---

## 4. 已排除的参数（不要重试）

### 4.1 阶段 3 新增排除

| 参数 | long 中位 | 结论 |
| --- | --- | --- |
| **`vram-elastic`** | **84.1** | **−8.4，排除**。expert cache 掉到 1204 槽 / 1.98 GiB，hit 73.5% |
| `pool-workers 14` | 96.1 / 91.2（两次） | 不复现，不采用 |
| `pool-workers 18` | 91.7 | 不如默认 15 |
| `pool-affinity p-cores` | 91.6 | 不如 auto（本机非混合架构，无 E 核） |
| `adapt-every 3` | 91.5 | 不如 2 |
| `expert-cache 2300` | 92.6 | 噪声（VRAM free 掉到 547 MiB） |
| `adapt-swaps 768` | 92.5 | 噪声 |
| `relaxed-drafting 0.25` | 93.0 | 噪声 |
| `conversation-cache-mib 2048` | 93.0 | 噪声 |

### 4.2 阶段 1/2 遗留（结论仍成立）

`drafter: dmtp`（包内无 dmtp 段）· `kv-resident 32k/64k` · `route-tail-skip 6` · `route-prior 1.5` · `spec 24/32` · `relaxed-drafting 0.2` · `pool-affinity all` · `adapt-decay 0.7` · `short-read 0` · `mtp-window 16384` · `vram-reserve-mib 256` · `suffix-draft 0`（崩溃）· `mtp-max-t 8`（崩溃）· `prefill-cpu-share 0.3` · **`ram-reserve-mib 0`（卡死）**

---

## 5. 测量协议（重要）

阶段 3 的收益有一半来自**测量协议修正**。复现时务必遵守：

### 5.1 三条硬规则

1. **启动前预热 PCIe 链路**（`linkkeeper.py`）
2. **丢弃首轮数据** —— 首轮系统性偏慢，`r1/r3` 均值 0.93
3. **每组至少 3 轮取中位**，判定显著用 Mann-Whitney U 而非单次中位比较

### 5.2 噪声水平

| | 修正前 | 修正后 |
| --- | --- | --- |
| 基线中位 | 78.5 | 92.5 |
| 基线极差（16 次） | 11.8 | 9.6（含 2 个离群慢样本） |
| 剔除离群后极差 | — | **2.9**（91.1–94.0） |

### 5.3 测速口径

短提示 400 tok ×4 + 长答 600 tok ×2，`temperature 0.7 / top_p 0.8 / top_k 20 / presence_penalty 1.5`，取 `out/wall` 中位。

> `tg` 是引擎内部统计的纯生成速度，`out/wall` 含排队和首 token 延迟，后者更接近实际体感。两者都报，不要混用。

---

## 6. 硬件与实测边界

| 项 | 值 |
| --- | --- |
| GPU | RTX 5070 Laptop，8151 MiB |
| RAM | 31.2 GB（启动时约 19–20 GiB 空闲） |
| CPU | Ryzen 9 8940HX，16 物理核 / 32 逻辑核 |
| PCIe | **Gen4 x8**（笔记本物理上限，理论 15.75 GB/s），实测满速 14.2–14.4 |
| 驱动 / 功耗墙 | 617.42 / CUDA 13.4 / 115 W |

**PCIe x8 是笔记本的物理限制**，不是配置问题。满速 14.2 GB/s 已经贴着理论上限（15.75 × 90%）。

---

## 7. 仍未达成：100 t/s 稳态

- 单请求 `tg` 已多次破 100（中位 101.5，峰值 127.5）
- 但 `out/wall` 口径中位卡在 96 附近

差距来自首 token 延迟和 prefill。下一步优先级：

1. `adapt-swaps 192 / 128 / 96` 补测（lendable 单调上升）
2. `ple-io ram`（n-gram 表锁进 RAM）
3. `prefill auto:16384 / 32768`（显式分块，绕开 pcie_frac 推断）
4. `kv int8`（引擎推荐值，nvfp4 是「未测」）

---

## 8. 文件说明

| 文件 | 说明 |
| --- | --- |
| `basalt_config.stage3-90tps.json` | **本文档对应配置**（96.1 t/s） |
| `basalt_config.abliterated-256k.json` | 阶段 1 配置（保留，78.5 t/s 档） |
| `start-stage3.bat` | 阶段 3 启动脚本，**含 PCIe 预热** |
| `linkkeeper.py` | 链路预热进程，被 `start-stage3.bat` 调用 |
| `start.bat` | 阶段 1 启动脚本（保留，无预热） |

### 8.1 使用阶段 3

1. 复制 `linkkeeper.py` 到与 `start-stage3.bat` 同目录
2. 改 `start-stage3.bat` 里三处路径：
   - `ENGINE` → 你的引擎目录
   - `CUDA_LIB` → 任意含 CUDA 运行时 DLL 的目录
   - `TORCH_PY` → 装了 torch 的 Python（**必须有 CUDA 版 torch**，用于预热）
3. 改 `basalt_config.stage3-90tps.json` 里的 `expert-profile` / `expert-profile-save` 路径
4. 双击 `start-stage3.bat`
5. 确认日志出现 `PCIe probe: 14.2+ GB/s`

**`TORCH_PY` 和 `PY` 是两个不同的解释器**：
- `PY`（`.venv`）跑引擎的 tokenizer，只需 regex/numpy
- `TORCH_PY` 只用于 `linkkeeper.py`，必须有 CUDA torch

如果机器上只有一套 Python 且装了 CUDA torch，两个指向同一个即可。

---

## 9. 免责

速度数值均为本机实测参考值。**PCIe 预热带来的 +14 t/s 具有普遍性**（任何空闲降频的 GPU 都会遇到），但具体幅度取决于 PCIe 代数、通道数和驱动降频策略。

参数之间的**相对关系**（`adapt-swaps` 与 `lendable` 的反比、`ram-reserve-mib` 与 SSD 落盘的关系）比绝对值更可移植。
