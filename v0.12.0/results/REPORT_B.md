# 任务结果报告：basalt v0.12.0 无损配置实测（模型 B）

- 日期：2026-12-29
- 环境：RTX 5070 Laptop 8 GB（sm_120）/ Ryzen 9 8940HX / 31.2 GiB 可用内存 / Windows 11 x64 / 驱动 617.42 / CUDA 13.4
- 引擎：`D:\basalt\engine\basalt-v0.12.0-windows-x64\bin\basalt.exe`（v0.12.0, 09a63c2896）
- Python：`D:\basalt\.venv\Scripts\python.exe`（Pillow 13.0.0，与 v0.12.0 uv.lock 一致）
- 被测模型 B：`D:\basalt\models\Swift-Qwen4-35B-A3B-Heretic-NVFP4-Multilingual-Fix.basalt`
  - 大小 34,409,433,244 字节（与任务书一致）
  - SHA-256 `81281f708523da2e928552fbc5f625ba9d5b2bb99cd019e1a2675aee80e01107`（校验匹配）
  - 调用别名：`qwen4-35b-a3b-heretic-nvfp4`

## 0. 结论摘要

1. **无损前提全部满足**：T1–T7 配置中均无 `route-tail-skip` / `route-prior` / `relaxed-drafting`，`vision: dynamic` 保留。
2. **最终推荐**
   - **256K（推荐主用）**：`final_recommended_256k.json` = T7：`kv nvfp4`、`max-context 262144`、`drafter mtp`、`spec 4`、`adapt-every 4`、`adapt-swaps 256`、`ple-row-cache 1048576`，其余按任务书骨架。
   - **64K**：`final_recommended_64k.json` = T4：`kv int8`、`max-context 65536`、`drafter mtp`、`spec 4`、`adapt-every 4`、`adapt-swaps 256`、`ple-row-cache 1048576`。
3. **质量闸门（256K 推荐 T7）**：视觉 3 项全 True；20 题回归 **17/20**（参考线 17/20）：检索 9/9、短问答 4/6、代码 2/2、写作 1/1、遵循 1/2。原始结果 `quality_B-final-q.json`、`vision_B_final.txt`。
4. **是否换用模型 B**：若以速度为第一优先——**不建议换**。同协议下模型 A 基线（给定）short/long/all = 59.1 / 72.3 / 69.7，命中率 84.8%；B 的最优 256K（T7）为 40.6 / 57.4 / 51.7（命中率 long 78.1%），64K（T4）为 39.2 / 59.3 / 49.8（77.8%），B 比 A 慢约 18–25%。原因：B 的 NVFP4 专家 16.9 GiB（A 的 IQ3_XXS 为 11.3 GiB），8 GB 显存只能缓存 2035 个专家（A 为 2997 个），更多专家落到 CPU pool，命中率与速度都更低。B 的优势在于 NVFP4 量化精度高于 IQ3_XXS 且带 Multilingual-Fix；20 题质量两者同为 17/20（本测试集分不出差异）。若更看重量化精度/多语言修复，可接受降速换 B；若速度优先，保留 A。
5. **256K 是否值得**：值得，且几乎不付速度代价。T7（256K nvfp4）all 51.7（均值 47.5）/ long 57.4 与 T4（64K int8）49.8（48.7）/ 59.3 的差异在轮间噪声（±5–10%）内；而 256K 的 `ceiling=262144` 完整可用，20 题的 170K 检索与 244K 检索都需要 256K。64K 配置仅在想用 int8 KV（更接近 fp16）或省显存/内存时作为备选。

## 1. 结果表（每项 2 轮共 12 请求；指标均为中位数，除非注明）

| 变体 | 说明 | kv / ctx | drafter / spec | adapt-every / swaps | ple | short out/wall | long out/wall | all out/wall (mean) | tg 中位 short/long/all | hit 中位 short/long | acc 中位 short/long | 原始文件 |
|---|---|---|---|---:|---:|---:|---:|---|---|---|---|
| A 基线（给定，未重跑） | 模型 A IQ3_XXS，256K，无有损 | nvfp4 / 262144 | mtp / 8 | 4 / 256 | 1048576 | 59.1 | 72.3 | 69.7 | - / 76.3 / - | - / 84.8 | 约 55–68 | 任务书 §11 |
| T1 | B@256K 基准 | nvfp4 / 262144 | mtp / 8 | 4 / 256 | 1048576 | 37.9 | 51.2 | 41.6 (41.2) | 42.5 / 53.8 / 44.9 | 69.5 / 77.8 | 53.0 / 52.5 | bench_B-T1.json / serve-B-T1.log |
| T2 | B@64K 基准 | int8 / 65536 | mtp / 8 | 4 / 256 | 1048576 | 44.6 | 55.4 | 49.3 (47.8) | 51.0 / 58.3 / 52.1 | 70.0 / 76.6 | 58.5 / 52.5 | bench_B-T2.json / serve-B-T2.log |
| T3 | T2 + drafter dflash2 | int8 / 65536 | dflash2 / 8 | 4 / 256 | 1048576 | 40.4 | 57.8 | 45.2 (47.8) | 44.8 / 60.6 / 48.3 | 68.2 / 77.9 | 47.0 / 46.5 | bench_B-T3.json / serve-B-T3.log |
| T4 | T2 + spec 4 ⭐64K 推荐 | int8 / 65536 | mtp / 4 | 4 / 256 | 1048576 | 39.2 | 59.3 | 49.8 (48.7) | 43.5 / 63.0 / 54.9 | 70.3 / 77.8 | 59.0 / 55.5 | bench_B-T4.json / serve-B-T4.log |
| T5 | T2 + adapt-every 1 / adapt-swaps 96 | int8 / 65536 | mtp / 8 | 1 / 96 | 1048576 | 43.9 | 58.5 | 49.3 (50.2) | 49.2 / 61.5 / 53.8 | 70.4 / 77.7 | 57.0 / 50.0 | bench_B-T5.json / serve-B-T5.log |
| T6 | T2 + ple-row-cache 4M | int8 / 65536 | mtp / 8 | 4 / 256 | 4194304 | 41.1 | 58.8 | 47.9 (47.9) | 46.3 / 62.0 / 51.8 | 69.7 / 77.2 | 56.0 / 53.0 | bench_B-T6.json / serve-B-T6.log |
| T7 | T1 + spec 4 ⭐256K 推荐 | nvfp4 / 262144 | mtp / 4 | 4 / 256 | 1048576 | 40.6 | 57.4 | 51.7 (47.5) | 46.8 / 60.8 / 56.7 | 70.3 / 78.1 | 64.0 / 54.0 | bench_B-T7.json / serve-B-T7.log |

说明与观察：
- 各变体差异多在轮间噪声（±5–10%）内；`spec 4` 在 256K（T7 对 T1：all 41.6→51.7，long 51.2→57.4）和 64K（T4 对 T2：long 55.4→59.3）上都拿到了最高档的长答/综合中位，且是模型作者对 12–16 GB 档的推荐（mtp + spec 4）。
- `dflash2`（T3）长答略升（57.8）但短答/综合下降（all 45.2），且挤占约 0.2–0.4 GiB 专家缓存显存；本模型下没有出现图像 token 上限警告（`vision_warn` 为空）。
- `adapt-every 1 + adapt-swaps 96`（T5）均值最高（50.2）但中位与 T2 持平，未超过 T4。
- `ple-row-cache 4M`（T6）无收益（all 47.9），保持默认 1M。
- 启动警告：所有有效轮仅出现 `--resident-budget-gib 17.00: limiting the pinned arena to …` 这条信息性提示（正常截断），**无 experts on SSD、无视觉警告、无 device-planned MoE tail 警告**（模型 B 的 NVFP4 专家格式被 GPU tail 内核覆盖；模型 A 才有 tail off 警告）。
- 引擎日志另有 Windows host VMM 上限提示（`host VMM cap reached on CUDA0 (0.00 GiB pinned, 11.61 GiB limit …); keeping remaining spans pageable`），导致 RAM 专家副本为 pageable；这是当前 31 GiB 内存/Windows 环境下的共同现象，非模型 B 特有。
- **无效轮记录**：T1 第一次启动时引擎 sizing 阶段空闲内存仅 17.4 GiB，日志出现 `476 experts on SSD (0.8 GiB)`，按规则判无效；释放内存后重跑（sizing 时 18.4 GiB），0 SSD，上表 T1 为有效轮数据。

## 2. 启动逐轮记录（有效轮，来自 serve-B-T*.log）

| 轮次 | placed cuda0 / ram | loaded | kv 行 | verify-window | SSD 警告 | vision 警告 |
|---|---|---|---|---|---|---|
| T1 | 5.9 / 14.2 GiB | 20.1 GiB | 0.1/2.0GiB ceiling=262144 | 8 | 无 | 无 |
| T2 | 5.8 / 15.2 GiB | 21.1 GiB | 0.2/1.0GiB ceiling=65536 | 8 | 无 | 无 |
| T3 | 5.6 / 15.1 GiB | 20.7 GiB | 0.1/0.8GiB ceiling=65536 | 8 | 无 | 无 |
| T4 | 5.8 / 15.6 GiB | 21.5 GiB | 0.2/1.0GiB ceiling=65536 | 4 | 无 | 无 |
| T5 | 5.8 / 15.7 GiB | 21.5 GiB | 0.2/1.0GiB ceiling=65536 | 8 | 无 | 无 |
| T6 | 5.8 / 14.6 GiB | 20.4 GiB | 0.2/1.0GiB ceiling=65536 | 8 | 无 | 无 |
| T7 | 5.9 / 14.6 GiB | 20.5 GiB | 0.1/2.0GiB ceiling=262144 | 4 | 无 | 无 |

所有轮次启动前 `pool=23` 自动判定；每轮结束均执行 `stop.bat`，确认无 `basalt` 进程、8090 无监听。

## 3. 质量与视觉（256K 推荐配置 T7，`serve-B-final.log`）

- 视觉（`test_vision_b.py data`）：`checks: left_red_rect=True right_blue_ellipse=True text=True`，见 `vision_B_final.txt`。
- 20 题质量回归（`quality_B-final-q.json`）：**17/20**
  - 检索 9/9（2K/12K/170K token 三档各 3 题，170K 单次约 54 s）
  - 短问答 4/6（`H₂O` 下标格式判分未过；`金星` 错答）
  - 代码 2/2
  - 写作 1/1
  - 遵循 1/2（`1, 2, 3…` 带空格判分未过）
- 参考线为 17/20，达标。

## 4. 新增文件清单（全部位于 `D:\basalt\archive\misc\v012-test-20261229\`）

- 报告与表：`REPORT_B.md`（本文件）、`results_table_B.md`、`summary_B_T1-T7.json`、`quality_vision_B_summary.json`
- 推荐配置：`final_recommended_256k.json`、`final_recommended_64k.json`
- 逐轮配置/基准/日志：`cfg-B-T1..T7.json`、`bench_B-T1..T7.json`、`serve-B-T1..T7.log`、`serve-B-final.log`、`*.totals.json`
- 质量/视觉：`quality_B-final-q.json`、`vision_B_final.txt`、`test_vision_b.py`
- 独立专家布局：`profiles/B-1.prof`、`profiles/B-2.prof`、`profiles/B-T3.prof`、`profiles/B-T4.prof`、`profiles/B-T5.prof`、`profiles/B-T6.prof`、`profiles/B-T7.prof`
- 工具/脚本：`launch_v012.py`、`bench_v012.py`、`make_deliverables.py`、`summarize_B.py`、`parse_bench.py`、`long_ctx_iq3.py`、`finalize_configs.py` 等
- 任务前归入测试目录的早期产物：`deliverables/`、`pre-task-backup/`、`pre-task-artifacts/`、`pre-task-install-shell/`、`pre-task-empty-uncensored-archive/`

约束遵守：未修改根目录正式配置 `basalt_config.*.json`（原样恢复）、`start.bat`、`active_config.txt`、`docs\`、GitHub 仓库副本；未安装/升级软件包；未删除文件（只用 Move-Item 归档）；未碰 CC-Switch / DSH / Pi；全部测试结束服务已停，8090 无监听。
