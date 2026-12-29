# BASALT 部署调优指令书 V3：basalt v0.8.0 × Swift-Qwen4-35B-A3B-Heretic（8 GB 显存）

> 实测日期：2026-12-16 · Windows 11 x64 · RTX 5070 Laptop 8 GB（Blackwell sm_120）· 32 GB 内存（可用约 31.2 GB）· Ryzen 9 8940HX · 驱动 617.42 / CUDA 13.4
> 引擎：basalt v0.8.0 windows-x64 · 模型：`Swift-Qwen4-35B-A3B-Heretic-Basalt`（32.02 GiB，qwen4exp，40 层 × 256 专家，带 vision / dflash2 / mtp）
> 目标：256K 上下文 + 视觉（`vision: dynamic`）+ 约 100 tok/s 解码 + 4k+ 预填 + 长程稳定 + 可回滚

> 版本关系：V1（`BASALT-部署调优指令书.md`）与 V2（`BASALT-部署调优指令书V2.md`）是 **v0.7.2** 的部署/调优记录；**V3 对应 v0.8.0**。V3 的定稿启用了三项有损开关（`route-tail-skip 2`、`route-prior 1.2`、`relaxed-drafting 0.3`）；需要不降智的方案请看 [V4](BASALT-部署调优指令书V4.md)（v0.12.0）。本文以 **Swift（Heretic）版**为例，记录把 basalt 从 v0.7.2 升级到 v0.8.0 并把 35B MoE 模型在 8 GB 显存笔记本上调到 100+ tok/s 的完整经验：定稿配置、每一项参数的依据、验证数据、失败清单，以及 DSH / Pi Agent / CC-Switch 的接入坑。基础部署（引擎/模型下载、目录结构）仍可沿用 V1；V3 的配套配置与原始结果在 [`v0.8.0-swift/`](v0.8.0-swift/)。

> 说明：完整的 20 题回归、244K 检索、速度与预填曲线是在**同一套参数**的 `basalt_config.stage3-final.json`（abliterated 模型）上跑的；Swift/Heretic 版是同一参数集 + 独立 `expert-profile-save`，通过了 `config check`、文本+视觉冒烟与真实插画识别。本机当时的模型配置（abliterated / heretic）共用这套定稿参数；uncensored 模型后来已删除。

---

## 0. 结果速览

| 项目 | 实测结果 |
|---|---|
| 视觉 | `vision: dynamic`，启动日志 `images=on` / `vision=gpu0`；合成测试图 2.6 s / 633 prompt tokens，红矩形、蓝椭圆、两行英文全对；Heretic 冒烟 2.4 s 全对 |
| 20 题固定回归 | **17/20**（检索 9/9、短问答 4/6、代码 1/2、写作 1/1、遵循 2/2） |
| 长上下文检索 | **244,054 token**（256K 的 93%）3/3 命中；单次全量 prefill 45–49 s，无 400、无崩溃 |
| Prefill 长度曲线（全新读） | 4,198 tok **1,969 t/s**；8,035 tok **4,136 t/s**；11,276 tok **4,898 t/s**；15,209 tok **5,575 t/s** |
| 解码 · 长答 600 tok ×4 | out/wall 中位 **108.8 t/s**，tg 中位 **115.0 t/s**（最高 137.5），命中率中位 94.3% |
| 解码 · 短答（≤400 tok）×8 | out/wall 中位 **92.1 t/s**，tg 中位 **107.4 t/s** |
| 全部 12 请求 | out/wall 中位 **96.0 t/s**，均值 103.7，tg 中位 107.4 |
| 扩展质量 16 题 | 9.19/10（147/160），自动题 8/8 通过 |

**读法**：绝对速度随 GPU 时钟、可用内存、驱动状态波动——同一配置不同时刻 long 中位可在 70–110 t/s 之间浮动。请以**参数之间的相对关系**为准，复测时保持同一预热与测量协议。原始数据都在 [`v0.8.0-swift/results/`](v0.8.0-swift/results/)。

---

## 1. 环境与目标

| 项 | 值 |
|---|---|
| GPU | RTX 5070 Laptop，8 GB 显存（sm_120） |
| 内存 | 32 GB（系统可用约 31.2 GB） |
| CPU | Ryzen 9 8940HX |
| 系统 | Windows 11 x64，驱动 617.42 / CUDA 13.4 |
| 引擎 | basalt **v0.8.0**（`basalt-v0.8.0-windows-x64`）；v0.7.2 留在同目录作回滚 |
| 模型 | `Swift-Qwen4-35B-A3B-Heretic.basalt`，alias `qwen4-35b-a3b-heretic` |
| 上下文 | 256K（`max-context: 262144`），`max-running: 1` |

经过的取舍：

- **512K 已证伪**，256K 足够且稳定，最终保持 256K。
- v0.7.2 旧引擎、旧配置与回滚步骤保留，随时可切回（见 §9.3）。
- `vision: dynamic` 必须保持开启；任何调参都不能把视觉关掉。

---

## 2. 最终配置（Swift / Heretic）

配置文件：[`v0.8.0-swift/basalt_config.heretic.json`](v0.8.0-swift/basalt_config.heretic.json)（完整内容如下，`expert-profile` 等路径按本机 `D:\basalt` 布局填写，换目录部署时改掉即可）。

```json
{
  "version": 2,
  "models": [
    {
      "model": "models/Swift-Qwen4-35B-A3B-Heretic.basalt",
      "alias": "qwen4-35b-a3b-heretic",
      "gpu": "0",
      "kv": "nvfp4",
      "max-context": 262144,
      "max-running": 1,
      "expert-cache": "auto",
      "vram-reserve-mib": 256,
      "expert-profile": "D:/basalt/engine/basalt-v0.8.0-windows-x64/data/profiles/qwen4exp-40x256.prof",
      "expert-profile-save": "D:/basalt/data/profiles/qwen4exp-40x256-5070laptop-heretic.prof",
      "resident-experts": true,
      "ram-reserve-mib": 512,
      "ple-io": "direct",
      "ple-row-cache": 1048576,
      "ple-inflight": 1024,
      "checkpoint-pool-mib": 512,
      "prompt-cache": 2,
      "drafter": "mtp",
      "spec": 20,
      "adapt-swaps": 256,
      "relaxed-drafting": 0.3,
      "route-tail-skip": 2,
      "route-prior": 1.2,
      "stall-seconds": 300,
      "vision": "dynamic",
      "fit-max-tokens": true,
      "adapt-every": 4,
      "resident-budget-gib": 17
    }
  ],
  "server": {
    "host": "127.0.0.1",
    "port": 8090
  }
}
```

### 2.1 相对 v0.8.0 原始 stage3-final 的 6 处改动

| 字段 | 原值 | 定稿 | 依据 |
|---|---|---|---|
| `vram-reserve-mib` | 512 | **256** | Windows 下可取的下限；专家槽 2255 → 2388–2406，仍保留 381–489 MiB VRAM 余量 |
| `drafter` | dflash2 | **mtp** | MTP 草稿器对中文长文的接受率更高且更稳；只多占 16 个专家槽 |
| `route-tail-skip` | 5 | **2** | 最有效的速度杠杆（有损）：丢弃 GPU 未持有的低排名专家；质量回归仍 17/20、检索 9/9 |
| `adapt-every` | 2 | **4** | 降低自适应换入频率与开销（8 会卡死，见 §8） |
| `resident-budget-gib` | 无（自动） | **17** | 自动预算被 45% RAM 上限锁在约 14.05 GiB，不够用；显式申请由引擎按可用内存截断 |
| `expert-profile` | v0.7.2 路径 | **v0.8.0 目录下的 `qwen4exp-40x256.prof`** | 与 v0.7.2 同文件（SHA-256 一致），指向当前引擎目录 |

其余全部保持：`kv nvfp4`、`max-context 262144`、`vision dynamic`、`route-prior 1.2`、`relaxed-drafting 0.3`、`adapt-swaps 256`、`spec 20`、`ple-row-cache 1048576`、`ple-inflight 1024`、`ram-reserve-mib 512`、`checkpoint-pool-mib 512`、`prompt-cache 2`。

### 2.2 参数分组说明

| 参数 | 值 | 说明 |
|---|---|---|
| `model` / `alias` | Swift-Qwen4-35B-A3B-Heretic.basalt / qwen4-35b-a3b-heretic | 客户端请求的 `model` 字段用 alias |
| `max-context` / `kv` / `max-running` | 262144 / nvfp4 / 1 | 256K 上下文；KV 用 nvfp4 省显存；单并发 |
| `vision` / `fit-max-tokens` | dynamic / true | 视觉必须开；`fit-max-tokens` 自动收缩到上下文上限 |
| `gpu` / `vram-reserve-mib` | 0 / 256 | 显存放给专家缓存，专家槽更多 |
| `resident-experts` / `resident-budget-gib` | true / 17 | 显式常驻预算，见 §3.1 |
| `expert-cache` / `ram-reserve-mib` / `checkpoint-pool-mib` | auto / 512 / 512 | 把 RAM 尽量让给专家，压到安全下限 |
| `expert-profile` / `expert-profile-save` | 初始 profile / 每模型独立 save | profile 给初始专家布局；save 保存自适应学到的布局，各配置各自独立（`-5070laptop` / `-heretic`） |
| `ple-io` / `ple-row-cache` / `ple-inflight` | direct / 1048576 / 1024 | PLE 直读，行缓存 1M，inflight 1024 |
| `drafter` / `spec` / `relaxed-drafting` | mtp / 20 / 0.3 | MTP 草稿器；spec 20 足够（引擎窗口上限为 8，给大无额外收益）；放宽草稿接受 |
| `adapt-every` / `adapt-swaps` | 4 / 256 | 每 4 步做一次自适应换入；换入槽位上限 256 |
| `route-prior` / `route-tail-skip` | 1.2 / 2 | 路由先验偏移；tail-skip 2 是最快的有损档 |
| `prompt-cache` / `stall-seconds` | 2 / 300 | 提示缓存 2 槽；卡死判定 300 s |

---

## 3. 调优过程：哪些改动真正带来了速度

**基线**：v0.8.0 原始 stage3-final（自动预算、dflash2、route-tail-skip 5、vram-reserve-mib 512、adapt-every 2）长答约 **71–72 t/s**（tg 72–76）。同机当前状态下 v0.7.2 约 70–75 t/s（历史记录的 96 t/s 未能稳定复现）。最终长答 **108.8 t/s**。

### 3.1 第一步：把常驻预算从 auto 改成显式 17 GiB

- v0.8.0 的自动常驻预算被 **45% 总 RAM 上限**锁在约 **14.05 GiB**。
- 预算是「专家补集 + 自适应空位 + prompt lend region」的总和；定稿的 `adapt-every 4 / adapt-swaps 256` 需要约 **14.9 GiB**。
- 不显式给 `resident-budget-gib` 就吃不满启动时的空闲内存，专家命中率上不去。
- 设为 `17` 后由引擎按当时可用 RAM 自动截断，不会硬抢内存。

### 3.2 `route-tail-skip` 5 → 2：最大杠杆（有损）

| `route-tail-skip` | 长答 out/wall（约） | 命中率（约） |
|---|---|---|
| 5 | ~70 t/s | 86% |
| 4 | 80–83 t/s | 89% |
| 3 | 92–96 t/s | 91.5% |
| **2** | **106.9 t/s** | **93.6%** |

**它具体决定什么**（引擎 `flags.toml` / `docs/precision/quality.md`）：只看解码窗口、只看 GPU 没持有的专家；如果某专家在当前窗口的**每一条**路由记录里按权重排名都是 R 或更低（0-based，在每 token 的 k 个路由专家里数；Qwen4-35B-A3B 的 k=10，R 取 1–9，`true` 等价于 9），就**既不拷贝也不计算**，门控权重置 0，其余权重不重新归一化。R 越小丢得越多；它不改路由选择（那是 `route-prior` 的事），也不影响 prompt / prefill 和草稿器路由。

**收益**：每降一档，GPU 未持有的低排名专家被更激进地丢弃（不再从 RAM 取），命中率与解码速度同步上升。

**代价**：有损解码。创作类偶发字数超限、局部逻辑瑕疵或英文词泄漏（见 §5.2）。定稿选 2，因为质量回归 17/20、检索 9/9 均未下降；若更看重创作稳定性，回退 `route-tail-skip 3`（实测约 95.6 / 99.3 t/s，仍接近目标）再复测。

### 3.3 草稿器：dflash2 → mtp

- MTP 对中文长文 prompt1 的接受率约 **54–59%**（dflash2 常见 30–38%），解码更稳。
- 只多占 16 个专家槽，显存代价可接受。
- `drafter: dmtp` 启动失败：模型包里只有 `mtp/*` 与 `dflash2` 两段，没有 `dmtp` section，不要试。

### 3.4 `vram-reserve-mib` 512 → 256

- Windows 下可取到 256 MiB；专家槽从 2255 提到 **2388–2406**。
- 仍保留 381–489 MiB VRAM 余量；视觉、244K 检索全部通过。

### 3.5 `adapt-every` 2 → 4，`adapt-swaps` 256

- `adapt-every 4` 降低自适应换入频率，稳定比 2 更快；`adapt-every 1` 实测 67.0 t/s 更慢；`adapt-every 8` 会卡死（§8）。
- `adapt-swaps` 沿用 V2 的最优值 256；本机试过 64/96/128 没有明确收益。

### 3.6 核心机理：decode 瓶颈在 CPU pool，不在算力

`decode-timing/wait-stats` 显示 **83.8% 的层在等 CPU pool**，平均每窗口 5.4–15 ms。专家命中率从约 86% 提到 **93.6%** 就直接转化为 100+ t/s——这也是 `resident-budget-gib`、`route-tail-skip`、`vram-reserve-mib` 三件事有效的原因：它们都在提高「需要时专家已在内存/显存」的概率。

### 3.7 沿用 V2 的 PCIe 预热

GPU 空闲时降到 P8 / PCIe gen1，头几次 host→device 拷贝只有约 1.8 GB/s，几次传输后才爬回 14.2+ GB/s。引擎启动约 1 秒就探测链路并把结果写进 `pcie_frac`，决定整轮的 prompt 分块规划（`stream from 10240` vs `8192 tokens`）。因此启动前用 `linkkeeper.py 8` 预热 6 秒左右，让探测值稳定在 **14.3–14.4 GB/s**；`linkkeeper.py` 在引擎分配专家缓存前退出，不占槽位。

---

## 4. 预填充曲线与长上下文

全新读取真实源码切片（`reused=0`，不带缓存复用）：

| 输入 tokens | 耗时 | 吞吐 |
|---:|---:|---:|
| 4,198 | 2.13 s | **1,969 t/s** |
| 8,035 | 1.94 s | **4,136 t/s** |
| 11,276 | 2.30 s | **4,898 t/s** |
| 15,209 | 2.73 s | **5,575 t/s** |

**为什么 4K 和 8K 差一倍**：引擎按 PCIe 探测值（本次 14.3–14.4 GB/s）决定在 chunk ≥ 7168/8192 时才启用「流式全部专家」快路径；4K 级短文档走另一条路径，约 2k t/s。**结论**：8K 以上稳定 4k+ t/s；4K 级短提示不要指望 4k+。

**长上下文**：输入 **244,054 token**（256K 的 93%），三个检索问题（答案 周四 / 302 / A7391）**3/3 全中**；每次全量 prefill 约 **45–49 s**（日志中稳态 prefill 约 5.0–5.4k t/s），无 400、无崩溃。原始结果见 [`v0.8.0-swift/results/verify_final.json`](v0.8.0-swift/results/verify_final.json) 和 [`v0.8.0-swift/results/benchpfsizes_final-sizes.json`](v0.8.0-swift/results/benchpfsizes_final-sizes.json)。

---

## 5. 质量评测

### 5.1 20 题固定回归（`verify_final.json` / `quality_final-quality.json`）

| 分类 | 得分 | 说明 |
|---|---|---|
| 检索（2K / 12K / 170K token 各 3 题） | **9/9** | 5,004 / 33,554 / 169,954 prompt tokens；答案 周四、302、A7391 全中 |
| 短问答 | 4/6 | |
| 代码 | 1/2 | 正则题被判分规则误伤，模型输出本身合法 |
| 写作 | 1/1 | |
| 遵循 | 2/2 | |
| **合计** | **17/20** | 与阶段 3 基线持平，调优未造成回归 |

### 5.2 扩展质量 16 题（`quality_extended_final-ext.json`）

| 维度 | 得分（10 分制） | 结论 |
|---|---:|---|
| 编码（4 题） | 9.6 | 4/4 单测/SQLite 通过，正确简洁 |
| 提示词写作（4 题） | 9.3 | 4/4 结构完整，可直接使用 |
| 小说创作（4 题） | 7.9 | 氛围与细节强；字数控制不稳（4 题中 3 题超上限，最多超 248 字），1 处句内自相矛盾，1 处英文词泄漏（`spilled`） |
| 逻辑推理（4 题） | 10.0 | 4/4 答案正确，步骤清晰 |
| **合计** | **9.19（147/160）** | 自动题 8/8 通过 |

这些瑕疵属于偶发文字/遵循问题；当前 `route-tail-skip 2` 是为 100+ t/s 采用的较激进有损解码，**可能**放大偶发用词失误（未做对照实验，不能直接归因）。若创作稳定性优先，按 §3.2 回退 `route-tail-skip 3` 后复测。

---

## 6. 视觉与推理：服务端能力实测（Heretic）

### 6.1 能力探测

- `GET /v1/models`：`architecture.input_modalities = ["text", "image"]`；`reasoning.supported_efforts = ["max", "high", "low", "none"]`，默认 `high`。
- `GET /props`：`supports_reasoning_effort: true`。
- 启动日志必须看到 `images=on` 与 `vision=gpu0`。

### 6.2 视觉调用

OpenAI 兼容（`/v1/chat/completions`，图片用 data URL）：

```python
body = {
    "model": "qwen4-35b-a3b-heretic",
    "messages": [{"role": "user", "content": [
        {"type": "text", "text": "描述这张图片"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}},
    ]}],
    "max_tokens": 80,
    "temperature": 0.0,
    "chat_template_kwargs": {"enable_thinking": False},
}
```

Anthropic 兼容（`/v1/messages` 与其别名 `/v1/v1/messages` 均实测可用）：

```python
body = {
    "model": "qwen4-35b-a3b-heretic",
    "max_tokens": 80,
    "messages": [{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}},
        {"type": "text", "text": "描述这张图片"},
    ]}],
}
# headers: Content-Type: application/json, anthropic-version: 2023-06-01,
#          x-api-key: 任意占位值（默认配置未启用鉴权）
```

实测：合成测试图（633 prompt tokens）2.6 s 正确识别红矩形/蓝椭圆/两行英文；Heretic 冒烟 2.4 s 全对；另用一张真实二次元插画验证（4.8 s，1068 prompt → 186 output tokens），主体、服饰、姿势、光影与画风描述均正确。

### 6.3 思考（reasoning）

- 用 `reasoning_effort` 控制：`low` / `high` / `max` 返回 `reasoning_content` 与 `reasoning_tokens`，`none` 为 0；不传时默认 `high`。
- qwen4 的档位映射：`max → xhigh`、`medium → high`。
- 不需要思考时：OpenAI 请求加 `reasoning_effort: "none"`，或 `chat_template_kwargs: {"enable_thinking": false}`。

---

## 7. 客户端接入：三个踩过的坑

### 7.1 DSH（DeepSeek Harness）：视觉要在客户端显式声明

- **现象**：服务端 `/v1/models` 已声明支持图片，但 DSH 里默认模型 `bs/qwen4-35b-a3b-heretic` 发送前就提示「不支持视觉」。
- **根因**：DSH 不会根据服务端返回自动探测视觉能力，模型条目缺少 `input: [text, image]`。
- **修法**：在 DSH 的 profile 配置里给对应模型补上 `input`（desktop 与 web 两份 profile 都要改；本机路径 `~/.dsh/profiles/desktop/cordis.patch.yml` 与 `~/.dsh/profiles/web/cordis.patch.yml`）：

```yaml
providers:
  bs:
    api: anthropic-messages
    baseURL: http://127.0.0.1:8090/v1
    models:
      - id: qwen4-35b-a3b-heretic
        name: qwen4-35b-a3b-heretic
        input: [text, image]
```

- 如果同时用 CC-Switch 管理 DSH 供应商：在 CC-Switch 数据库 `providers` 表（`app_type='dsh'`）给对应 provider 的模型写 `modalities = {"input":["text","image"],"output":["text"]}`，否则下次同步会把 `input` 覆盖掉。本机实测 CC-Switch 随后会把 `input` 字段合并回 DB，保持双写即可。
- DSH 默认 HMR 监听 `cordis.patch.yml`；界面仍显示旧状态时新开会话或重启 DSH。

### 7.2 Pi Coding Agent：reasoning 开关与档位映射

- **现象**：模型明明是推理模型（服务端 `reasoning.supported_efforts` 有 `max/high/low/none`，默认 `high`），Pi 里却不显示思考档位，且模型自称「我是无推理模型」不可靠。
- **根因**：`~/.pi/agent/models.json` 里 `qwen4/qwen4-35b-a3b-heretic` 写的是 `reasoning: false`。
- **修法**：改为 `reasoning: true` 并给出 `thinkingLevelMap`：

```json
{
  "id": "qwen4-35b-a3b-heretic",
  "name": "qwen4-35b-a3b-heretic",
  "reasoning": true,
  "thinkingLevelMap": {"off": "none", "minimal": null, "medium": null, "xhigh": "max"},
  "input": ["text", "image"],
  "contextWindow": 256000,
  "maxTokens": 16384
}
```

- `off` 必须显式映射到 `"none"`：basalt 不传 `reasoning_effort` 时默认 `high`，不显式关就关不掉思考。`minimal` / `medium` 设为 `null` 隐藏；`xhigh` 发送 `"max"`。Pi 实际提供 `off / low / high / xhigh` 四档。
- 验证：`pi --list-models qwen4` 显示 `256K / 16.4K / thinking: yes / images: yes`；`--thinking high` 返回 thinking 块与答案（usage reasoning 5），`--thinking off` 只有答案（reasoning 0）。
- CC-Switch 同步：数据库 `providers` 表 `app_type='pi'`、`id='qwen4'` 的 `settings_config` 模型条目同步写入 `reasoning` 与 `thinkingLevelMap`。Pi 打开 `/model` 会重新读取 `models.json`，或重启 Pi Agent。

### 7.3 CC-Switch 4.0.34：界面选项在哪

- 入口：**供应商编辑 → 模型行左侧 `>` 展开** → 勾选「支持扩展思考」「支持图片输入」；「思考档位」**只在打开「支持扩展思考」后才出现**。
- 「获取模型列表」不会自动读取 basalt 的能力字段，新拉取的模型默认是纯文本、不开启思考——必须手动勾选。
- 典型漏配：Pi 的条目开了图片输入但 `reasoning` 仍是 `false`；DSH 的条目两项都没开。
- 用 CC-Switch 管理时，即使改了客户端原生配置文件，也要确认数据库里的记录同步更新，否则可能被覆盖；修改前先备份 `cc-switch.db`。

---

## 8. 失败与排除清单（不要重试）

| 项 | 结果 |
|---|---|
| **`adapt-every 8`** | **token 187 处卡死，GPU 100% 空转 80 s+，已中止；不要使用** |
| `spec: 6` | 明显变慢（64.0 vs ~72） |
| `relaxed-drafting 0.1 / 0.2` | 无收益（0.1 反而 73.4） |
| `route-prior 1.4` | 无收益（68.8，hit 85.8） |
| `pool-workers 30` | SMT 争抢，明显变慢（约 50 t/s） |
| `adapt-every 1` | 67.0 t/s，较慢 |
| `prefill: 2048` | 关闭快路径，全长度掉到 1.3–1.45k t/s |
| `ple-row-cache 8388608` | 无收益（受 RAM 挤占） |
| `draft-vocab: none` | 引擎报 unknown argument: --draft-vocab |
| `no-pool: true` | 启动失败（需要 profile-filled VRAM expert tier） |
| `prefill-cpu-share 0 / 1` | 与默认 0.6 在噪声内 |
| `adapt-swaps 64 / 96 / 128` | 无明确收益 |
| `drafter: dmtp` | 启动失败：模型包无 dmtp section |
| `vram-elastic`、`kv-resident` | 历史已证伪，保持关闭 |
| 512K 上下文 | 已证伪，保持 256K |

---

## 9. 稳定性、复现与回滚

### 9.1 启动与检查

- 启动：`start.bat`（多配置菜单，写入 `active_config.txt`）或 `start.bat -y`（跳过菜单直接用 active 配置）；停止：`stop.bat`。
- `stop.bat` → `stop.ps1` 的流程：先 `POST /v1/unload` 优雅卸载（约 8 s，让引擎保存学到的专家布局），再按 8090 端口找实际监听的孙进程结束，最后按命令行签名兜底。
- 启动后检查日志：
  - 横幅 `basalt v0.8.0`
  - `images=on` / `vision=gpu0`
  - `spec=20`
  - `PCIe probe: 14.2+ GB/s`（本次 14.3–14.4）
  - resident RAM 模式正常、无专家落 SSD
- 各正式配置各自使用独立 `expert-profile-save`，不要共用同一个 save 文件。

### 9.2 环境波动与复测

- 同一配置不同时刻 long 中位可在 **70–110 t/s** 波动（GPU 时钟、可用 RAM 等）；`nvidia-smi` 显示 `Reliability: Active` 可能限制 boost 时钟。
- v0.7.2 历史测得的 96 t/s 在当前机器状态下无法稳定复现（约 70–75），对比时请用同一预热协议并看中位数 + 原始 JSON。
- 最终配置的完整验证（视觉 / 20 题 / prefill / 速度 / 244K 检索 / 多轮基准）全程无崩溃、无卡死；扫描期间唯一一次卡死来自 `adapt-every 8`，已排除。

### 9.3 回滚到 v0.7.2（约 1 分钟）

1. 停止服务：`stop.bat`。
2. 修改 `start.bat`：`ENGINE` 从 `basalt-v0.8.0-windows-x64` 改为 `basalt-v0.7.2-windows-x64`，横幅 `basalt v0.8.0` 改为 `basalt v0.7.2`；保留 PCIe 预热段。
3. 修改配置里的 `expert-profile`：`.../basalt-v0.8.0-windows-x64/data/profiles/qwen4exp-40x256.prof` → `.../basalt-v0.7.2-windows-x64/data/profiles/qwen4exp-40x256.prof`（两个文件 SHA-256 一致）。
4. 启动并检查 `logs/serve.log`：横幅 `basalt v0.7.2`、`spec=20`、`PCIe probe: 14.2+ GB/s`、resident RAM mode。
5. 回滚不删除 v0.8.0 目录，可随时切回。

---

## 10. 文件与来源

| 路径 | 说明 |
|---|---|
| [`v0.8.0-swift/basalt_config.heretic.json`](v0.8.0-swift/basalt_config.heretic.json) | Swift / Heretic 定稿配置（完整参数，视觉开启） |
| [`v0.8.0-swift/results/verify_final.json`](v0.8.0-swift/results/verify_final.json) | 全量验证原始记录：视觉、20 题质量尾部、prefill 曲线、12 请求解码、244K 检索、日志尾 |
| [`v0.8.0-swift/results/quality_final-quality.json`](v0.8.0-swift/results/quality_final-quality.json) | 20 题固定回归逐题结果 |
| [`v0.8.0-swift/results/quality_extended_final-ext.json`](v0.8.0-swift/results/quality_extended_final-ext.json) | 扩展质量 16 题逐题结果（编码 / 提示词 / 小说 / 逻辑） |
| [`v0.8.0-swift/results/bench_final-speed.json`](v0.8.0-swift/results/bench_final-speed.json) | 12 请求解码基准原始数据（short/long，含 tg、hit、acc） |
| [`v0.8.0-swift/results/benchpfsizes_final-sizes.json`](v0.8.0-swift/results/benchpfsizes_final-sizes.json) | 4K–16K 输入长度 prefill 曲线 |
| [`v0.8.0-swift/results/smoke_heretic-vision2.json`](v0.8.0-swift/results/smoke_heretic-vision2.json) | Swift / Heretic 冒烟测试（文本 + 合成视觉测试图） |

来源与相关文档：

- 引擎 basalt（v0.8.0）：<https://github.com/jesdga95/basalt>（releases 页下载 `basalt-v0.8.0-windows-x64.zip`）
- 模型 Swift-Qwen4-35B-A3B-Heretic-Basalt：<https://huggingface.co/johnlockejrr/Swift-Qwen4-35B-A3B-Heretic-Basalt>（国内可用 `hf-mirror.com` 镜像）
- 仓库内 v0.7.2 部署手册与 V2 调优（V1/V2 文档、PCIe 预热原理、`adapt-swaps` 机制）：[`README.md`](README.md)
- 回滚到 v0.7.2 的步骤已写在本文件 §9.3（本机原版文档在本地 `docs/ROLLBACK-v0.7.2.md`，未收入仓库）
