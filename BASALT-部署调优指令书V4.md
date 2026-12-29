# BASALT 部署调优指令书 V4：basalt v0.12.0 无损方案（8 GB 显存，256K + 视觉）

> 实测日期：2026-12-29 · Windows 11 x64 · RTX 5070 Laptop 8 GB（sm_120）· 31.2 GiB 可用内存（单条 32 GB DDR5，单通道，实测 24.3 GB/s）· Ryzen 9 8940HX · 驱动 617.42 / CUDA 13.4
> 引擎：basalt v0.12.0 windows-x64
> 目标：**不降智优先**，256K 上下文，视觉开启（`vision: dynamic`），在无损前提下把速度调到最高

V3（v0.8.0）为了 100+ t/s 启用了三项有损开关（`route-tail-skip 2`、`route-prior 1.2`、`relaxed-drafting 0.3`）。V4 关闭全部有损项，只保留精确的投机解码，并换到 v0.12.0。

## 0. 结论

| 配置 | 模型 | 长答 out/wall 中位 | 长答 tg 中位 | 短答 out/wall | 全部 12 请求 | 视觉 | 20 题 |
|---|---|---:|---:|---:|---:|---|---|
| `v0.12.0/basalt_config.heretic.json` | Swift-Qwen4-35B-A3B-Heretic-GSQ-RCO-IQ3_XXS-Multilingual-Fix.basalt（29.09 GiB） | **78.0** | **82.3**（最高 96.3） | 63.2 | 70.0（均值 68.8） | 通过（2.4 s） | **18/20** |
| `v0.12.0/basalt_config.abliterated.json` | Qwen4-35B-A3B-abliterated-NVFP4.basalt（32.02 GiB） | 64.7 | 67.9 | 49.1 | 57.0（均值 55.2） | 通过（3.3 s） | 未跑 |
| `v0.12.0/basalt_config.heretic-nvfp4.json` | Swift-Qwen4-35B-A3B-Heretic-NVFP4-Multilingual-Fix.basalt（32.05 GiB） | 57.4 | 60.8 | 40.6 | 51.7 | 通过 | 17/20 |

三份配置都：无任何 lossy 项、`kv nvfp4`、`max-context 262144`、`vision dynamic`、256K 完整可达（`ceiling=262144`）。heretic-nvfp4 在内存不足时会有专家落 SSD（见 §1.1）。

## 1. 配置差别

| 项 | heretic（Swift） | abliterated（ab） |
|---|---|---|
| 模型 | GSQ-RCO IQ3_XXS（专家 3.25 bpw） | NVFP4 |
| alias | `qwen4-35b-a3b-heretic` | `qwen4-35b-a3b-abliterated` |
| `resident-budget-gib` | **11**（让引擎真正 pin 住 RAM 专家） | **17**（pageable；pin 会把约 2.5 GiB 专家挤到 SSD） |
| `adapt-every` | **1** | 4 |
| `spec` / `drafter` | 8 / mtp | 8 / mtp |
| 专家在 RAM 的体积 | 8.0 GiB | 约 13.5 GiB |

其余参数相同：`vram-reserve-mib 256`、`ram-reserve-mib 512`、`ple-io direct`、`ple-row-cache 1048576`、`ple-inflight 1024`、`checkpoint-pool-mib 512`、`prompt-cache 2`、`adapt-swaps 256`、`stall-seconds 300`、`fit-max-tokens true`。

**为什么 heretic 用 `resident-budget-gib 11`**：这台机器的 Windows host VMM 上限是 11.61 GiB。申请超过它时引擎会整块退回 pageable（日志 `pinned 0.00 GiB … kept pageable`），命中率和 prefill 都会变差。IQ3 包的 RAM 专家只有 8.0 GiB，11 GiB 的 arena 能全部 pin 住且仍有 0 SSD；NVFP4 包的 RAM 专家约 13.5 GiB，超过上限，所以保持 17 的 pageable 方案。

### 1.1 第三份配置：Swift NVFP4（`heretic-nvfp4`）

权重精度比 IQ3_XXS 档更高（GPTQ NVFP4 对比 3.25 bpw 的 GSQ-RCO），20 题同样是 17/20，但慢约 20%。参数：`spec 4`、`adapt-every 4`、`adapt-swaps 256`、`resident-budget-gib 17`，其余同 ab 配置。

它和 ab 配置一样需要更多内存：RAM 专家约 13.5–14.6 GiB，引擎侧要有约 18 GiB 可用内存（系统空闲约 22 GiB）。实测系统空闲只有 20.5 GiB 时，引擎看到 15.0 GiB，2725 个专家（4.5 GiB）落到 SSD，长答从 57.4 掉到 49.5、tg 从 60.8 掉到 53.4。启动前关掉占内存的后台程序即可；日志出现 `experts on SSD` 就说明内存不够。

## 2. 实测过程里确认的事实

- **pin 住内存的效果**：专家命中率长答 84.8% → 92.0%，170K 检索从 64–68 秒降到 43.7–45.7 秒；解码速度基本不变（69.9 / 74.5），`adapt-every 1` 加上后到 78.0 / 82.3。
- **轻度有损在 IQ3 包上无效**：`route-tail-skip 5` 只快约 5%，因为该格式的 GPU 解码 tail 未被内核覆盖（日志 `device-planned MoE tail is off`）。
- **NVFP4 包的 Swift 版**（Heretic-NVFP4-Multilingual-Fix，32.05 GiB，SHA-256 `81281f70…01107`）：无损 256K 下长答 57.4 / tg 60.8，20 题 17/20，64K 与 256K 无差别。权重精度更高但慢约 20%，本次未作为默认。
- **硬件上限**：内存读取 24.3 GB/s（单通道），H2D 13.5 GB/s，GPU 功耗上限 115 W。社区 8 GB + 31 GiB 的无损记录是 136–259 tok/s（内存带宽 45–80 GB/s，65K 上下文），同款 5070 Laptop 配 63 GiB 内存是 226–268。

## 3. 启动

- 双击 `start.bat` 弹菜单选 `heretic`、`heretic-nvfp4` 或 `abliterated`；`start.bat -y` 直接用 `active_config.txt`（当前 `heretic`）。
- 停止：`stop.bat`。
- 两份 NVFP4 配置（`abliterated`、`heretic-nvfp4`）启动时需要系统空闲约 22 GiB 内存，否则会有专家落 SSD（出现 `experts on SSD` 时该轮作废，关掉占内存的程序后重试）。

## 4. 回滚到 v0.8.0

- `.venv` 的 Pillow 已是 13.0.0（v0.12.0 `uv.lock` 的要求）。v0.8.0 的 `uv.lock` 要求 12.3.0，直接切引擎会被自检拒绝：先 `pip install pillow==12.3.0`，再把 `start.bat` 的 `ENGINE` 改回 `basalt-v0.8.0-windows-x64`。
- v0.8.0 的三份旧配置备份在 `backup\v080-20261216\`，v0.8.0 的定稿说明见 V3。

## 附：有损配置（质量换速度）

同一仓库里另有两份带 `-lossy` 后缀的配置，用的是 v0.8.0 定稿的三项有损开关（`route-tail-skip 2`、`route-prior 1.2`、`relaxed-drafting 0.3`），面向“愿意用少量质量换速度”的场景：

| 配置 | 模型 | alias |
|---|---|---|
| `v0.12.0/basalt_config.abliterated-lossy.json` | Qwen4-35B-A3B-abliterated-NVFP4.basalt | `qwen4-35b-a3b-abliterated` |
| `v0.12.0/basalt_config.heretic-nvfp4-lossy.json` | Swift-Qwen4-35B-A3B-Heretic-NVFP4-Multilingual-Fix.basalt | `qwen4-35b-a3b-heretic-nvfp4` |

- `spec`：ab 用 **16**，Swift NVFP4 用 **8**（实测见下）。v0.8.0 把配置里的 20 截成 8；v0.12.0 会真的按配置开窗口，所以要实测决定。
- 标注方式：文件名带 `-lossy`，菜单显示 `[有损] 质量换速度` 和具体有损项，`start.bat` 横幅打印 `[有损配置]`，引擎启动时也会打印 `warning: lossy flags enabled…`。
- alias 与无损版相同，同一时间只能起一份配置。
- **v0.12.0 实测（2026-12-29，256K，视觉开，0 SSD）**：

| 配置 | 短答 out/wall / tg | 长答 out/wall / tg | 全部 | 20 题 | 视觉 | 扩展 16 题 |
|---|---|---|---|---|---|---|
| abliterated-lossy（`spec 16`） | 80.0 / 88.0 | **97.2 / 101.2** | 86.0 / 92.0 | 18/20 | 通过 | 自动 8/8、提示词 4/4；小说 747 / 871 / 436 / 360 字，0 个英文词 |
| heretic-nvfp4-lossy（`spec 8`） | 73.1 / 82.7 | **96.5 / 100.2** | 78.7 / 84.7 | 18/20 | 通过 | 自动 8/8、提示词 4/4；小说 732 / 736 / 585 / 428 字，0 个英文词 |
| 对照：无损 abliterated | 49.1 / 55.6 | 64.7 / 67.9 | 57.0 | 未跑 | 通过 | 小说 689 / 962 / 619 / 326 字，2 个英文词 |
| 对照：无损 heretic-nvfp4 | 40.6 / 46.8 | 57.4 / 60.8 | 51.7 | 17/20 | 通过 | 小说 857 / 812 / 590 / 430 字，1 个禁用词 |

  小说超字数在无损版同样出现，说明主要是模型与提示词的行为；这两份有损定稿的创作样本与无损版没有可测差别。
- 变体：ab 的 `route-tail-skip 3`（77.3 / 81.6）、`4`（71.0 / 75.2）、`spec 20`（87.3 / 91.3）、`spec 24`（100.8 / 104.6）、`R3 + spec 16`（105.7 / 110.1，但 3 个英文词）、原 `spec 8`（92.6 / 96.8，小说里 7 个英文词）；NVFP4 的 `spec 16`（97.6 / 101.4）、`spec 24`（100.9 / 105.0，提示词 3/4）。差异都在噪声内。
- v0.8.0 上这套参数在 abliterated NVFP4 上是长答 108.8 t/s、20 题 17/20、244K 检索 3/3；v0.12.0 上到不了那个数字（长答约 97）。

## 5. 文件

| 路径 | 说明 |
|---|---|
| `v0.12.0/basalt_config.heretic.json` | Swift 无损定稿（`resident-budget-gib 11`、`adapt-every 1`） |
| `v0.12.0/basalt_config.abliterated.json` | ab 无损定稿 |
| `v0.12.0/basalt_config.heretic-nvfp4.json` | Swift NVFP4 无损定稿（`spec 4`、`resident-budget-gib 17`） |
| `v0.12.0/basalt_config.abliterated-lossy.json` / `v0.12.0/basalt_config.heretic-nvfp4-lossy.json` | 有损配置（质量换速度，见附录） |
| `v0.12.0/results/bench_final-heretic.json` / `v0.12.0/results/quality_final-heretic-q.json` | heretic 的 12 请求基准与 20 题结果 |
| `v0.12.0/results/bench_final-ab.json` | ab 的 12 请求基准 |
| `v0.12.0/results/bench_heretic-nvfp4-ssd.json` | Swift NVFP4 在内存不足（2725 个专家落 SSD）时的基准 |
| `v0.12.0/results/bench_ab-r2s16.json`、`quality_ab-r2s16-q.json`、`quality_extended_ab-r2s16-ext.json` | ab 有损定稿的基准与质量 |
| `v0.12.0/results/bench_nv-r2s8.json`、`quality_nv-r2s8-q.json`、`quality_extended_nv-r2s8-ext.json` | Swift NVFP4 有损定稿的基准与质量 |
| `v0.12.0/results/bench_A-pin11.json` / `v0.12.0/results/bench_A-pin11-ts5.json` | pin 修复与轻度有损对照 |
| `v0.12.0/results/REPORT_B.md` / `v0.12.0/results/summary_B_T1-T7.json` | NVFP4 Swift 包的完整 7 轮对照 |
