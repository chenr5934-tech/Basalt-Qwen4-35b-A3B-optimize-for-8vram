# Basalt × Qwen4-35B-A3B-abliterated 部署与调优指令书

> 本文是给 AI agent 执行的完整指令。人类也可以照着做。
> 目标：在 Windows + NVIDIA 50 系显卡上部署该模型，达到 256K 上下文。
> 所有参数都经过实测，**不要凭"常识"改动**，改动前先读「为什么」那一栏。

> **关于本文里的速度数字**：全部是参考值，不是保证值。
> 实际结果随显存、内存、功耗墙、驱动版本、并发负载浮动。
> 请以**参数之间的相对关系**为准，不要拿绝对值当验收线。

---

## 0. 目标产物

| 项 | 值 |
|---|---|
| 引擎 | basalt **v0.7.2**（2026-12-08 发布） |
| 模型 | `Qwen4-35B-A3B-abliterated-NVFP4.basalt`（33 GB） |
| 上下文 | 262144（256K） |
| 加速 | DFlash 2 投机解码，spec 16 |
| 质量 | 20 题固定集 17/20，与无损配置一致 |
| 速度 | 长答 600 tok 中位参考 **60–71 t/s**，峰值参考 **90–102 t/s**（随配置浮动） |

**实验环境**（本方案已验证）：

| 机器 | 显存 | 内存 | 状态 |
|---|---|---|---|
| RTX 5070 Laptop | 8 GB | 32 GB | ✅ 完整跑通 |
| RTX 5060 Laptop | 8 GB | — | ✅ 跑通 |

**换机器时的预期**：
- 绝对速度会变。显存/内存更大、功耗墙更高时，`ram-experts` 更高，速度也更高
- **参数之间的相对关系和所有坑是通用的**——这是本文档的价值所在
- 单次测量噪声可达 ±10 t/s，请以中位数为准

### 0.1 哪些数字是单机数据（不要当成通用基准）

- 具体 t/s 绝对值 —— 随显存、内存、功耗墙、驱动版本、并发负载浮动
- 专家在显存的占比 —— 每台机器不同
- 专家数量（10240）、层数（40）、模型大小（33 GB）是模型固有属性，通用

---

## 1. 前置检查

agent 先跑这几条，把结果告诉用户，再决定参数：

```powershell
nvidia-smi --query-gpu=name,memory.total --format=csv
Get-CimInstance Win32_OperatingSystem | Select-Object FreePhysicalMemory,TotalVisibleMemorySize
```

**硬门槛**：
- 显存 ≥ 8 GB（能跑，但专家装不下全部，见 §6 的降级方案）
- 系统内存 **≥ 24 GB 空闲**。这是最关键的一条，见 §3「为什么内存是瓶颈」
- NVIDIA 驱动 ≥ 570（Blackwell / sm_120 需 CUDA ≥ 12.8 运行时）

---

## 2. 安装引擎

下载地址（GitHub release，v0.7.2）：

```
https://github.com/jesdga95/basalt/releases/download/v0.7.2/basalt-v0.7.2-windows-x64.zip
```

```powershell
# 目录结构：所有东西放 D:\basalt（或任意盘）
mkdir D:\basalt\engine -Force
# 解压 zip，把 basalt-v0.7.2-windows-x64 整个目录放到 D:\basalt\engine\ 下
# 目标：D:\basalt\engine\basalt-v0.7.2-windows-x64\bin\basalt.exe
```

验证（**必须带 CUDA DLL 路径**，否则直接崩，报错 `-1073741515` 且无输出）：

```powershell
$env:PATH = "<CUDA_DLL_DIR>;" + $env:PATH
cd D:\basalt\engine\basalt-v0.7.2-windows-x64
.\bin\basalt.exe --version      # 应输出 v0.7.2
```

`<CUDA_DLL_DIR>` 替换成你机器上任意含 CUDA 运行时 DLL 的目录，例如
`<某个python环境>\Lib\site-packages\torch\lib`（装了 torch 就自带）。

> **坑 1**：basalt.exe 不带 CUDA DLL 时是**静默崩溃**（exit code -1073741515），
> 没有任何错误信息。PATH 里必须有 CUDA 运行时 DLL。
> 找不到 CUDA DLL 时可以从任意装了 torch 的环境借：
> `<python环境>\Lib\site-packages\torch\lib`

### 2.1 建 venv 并装服务依赖

**v0.7.2 起，服务端 `tools/tokenizer.py` 在首次请求时才 import**，比 v0.7.0 更早触发依赖检查。
引擎默认用 PATH 里的 `python3`，那个解释器通常缺 `regex`/`numpy`，
于是第一次请求报 `ModuleNotFoundError: No module named 'regex'` 并断开连接。

```powershell
cd D:\basalt
python -m venv .venv
.venv\Scripts\python.exe -m pip install -i https://pypi.org/simple `
    regex numpy jinja2 markupsafe pyyaml tqdm pillow pypdf psutil
```

> **坑 2**：启动时必须用 `--python` 显式指向这个 venv，不要依赖 PATH 里的 python3。
> **坑 3**：不要为了省事往宿主解释器装包，那是别的程序的环境。

---

## 3. 拉取模型

仓库：`https://hf-mirror.com/SC117/Qwen4-35B-A3B-abliterated-Basalt`

仓库里的文件：

```
Qwen4-35B-A3B-abliterated-NVFP4.basalt    33 GB   完整包（直接用这个）
SHA256SUMS.txt                                   校验和
delta/apply_basalt_delta.py + basalt-p3-delta.bin   可选：给已有 base 包打补丁
mtp_patch/apply_mtp_patch.py + basalt-mtp-20261207.bin  可选：MTP 补丁
```

### 方案 A：直接下完整包（推荐）

```powershell
$env:HF_ENDPOINT = "https://hf-mirror.com"
.venv\Scripts\python.exe -m pip install -U "huggingface_hub[hf_transfer]"
$env:HF_HUB_ENABLE_HF_TRANSFER = "1"

.venv\Scripts\python.exe -c @"
from huggingface_hub import hf_hub_download
p = hf_hub_download(
    repo_id='SC117/Qwen4-35B-A3B-abliterated-Basalt',
    filename='Qwen4-35B-A3B-abliterated-NVFP4.basalt',
    local_dir=r'D:\basalt\models',
)
print('OK', p)
"@
```

也把 `SHA256SUMS.txt` 拉下来校验（33 GB 传输，校验别省）。

### 方案 B：已有 `Qwen4-35B-A3B-Uncensored.basalt` / 官方 base 包

用仓库里的 delta 补丁，省 33 GB 下载：

```powershell
# 先下 base 包（jesdga/Qwen4-35B-A3B-Basalt），再下 delta/ 和 mtp_patch/
.venv\Scripts\python.exe delta\apply_basalt_delta.py --help
.venv\Scripts\python.exe mtp_patch\apply_mtp_patch.py --help
```

（脚本参数以仓库 README 为准，本方案未实测，方案 A 才是验证过的路径。）

最终要得到：`D:\basalt\models\Qwen4-35B-A3B-abliterated-NVFP4.basalt`

### 为什么内存是瓶颈（重要，决定了后面所有参数）

这个模型是 MoE：40 层 × 256 个路由专家（top-8），共 10240 个专家。
引擎把专家分三层放：**显存缓存 → 内存常驻 → SSD**。

实测数据：专家全部在内存时 `ram-experts=16.1GB`，零 SSD 读取，长答 70 t/s；
一旦有 6.3 GiB 专家落到 SSD，速度掉到 43 t/s（**-30%**）。

所以调优的第一优先级不是显卡算力，而是**给专家腾内存**。
这就是 §4 里 `ram-reserve-mib` / `checkpoint-pool-mib` / `prompt-cache` 三个参数的作用。

---

## 4. 写配置

`D:\basalt\basalt_config.abliterated-256k.json`：

```json
{
  "version": 2,
  "models": [
    {
      "model": "models/Qwen4-35B-A3B-abliterated-NVFP4.basalt",
      "alias": "qwen4-35b-a3b-abliterated",
      "gpu": "0",
      "kv": "nvfp4",
      "max-context": 262144,
      "max-running": 1,
      "expert-cache": "auto",
      "vram-reserve-mib": 512,
      "expert-profile": "<ENGINE_DIR>/data/profiles/qwen4exp-40x256.prof",
      "expert-profile-save": "D:/basalt/data/profiles/qwen4exp-40x256-5070laptop.prof",
      "resident-experts": true,
      "ram-reserve-mib": 1024,
      "ple-io": "direct",
      "ple-row-cache": 1048576,
      "ple-inflight": 1024,
      "checkpoint-pool-mib": 512,
      "prompt-cache": 2,
      "drafter": "dflash2",
      "spec": 16,
      "adapt-swaps": 192,
      "relaxed-drafting": 0.3,
      "route-tail-skip": 5,
      "route-prior": 1.0,
      "stall-seconds": 300,
      "vision": "dynamic",
      "fit-max-tokens": true
    }
  ],
  "server": { "host": "127.0.0.1", "port": 8090 }
}
```

`<ENGINE_DIR>` 替换成引擎的绝对路径，**必须指向实际存在的引擎目录**：

```
D:/basalt/engine/basalt-v0.7.2-windows-x64/data/profiles/qwen4exp-40x256.prof
```

> **坑 4**：`expert-profile` 是**绝对路径**。升级引擎换目录名时必须同步改这一行，
> 否则删掉旧引擎目录后启动会找不到文件（当时两版文件内容相同所以没暴露）。
> `expert-profile-save` 指向的目录必须**先建好**。

### 4.1 参数作用与实测贡献

| 参数 | 值 | 作用 | 单项实测（长答 t/s） |
|---|---|---|---|
| `ram-reserve-mib` | 1024 | 内存底线从 3072 降到 1024，让引擎肯把专家放进内存 | 45.2 → 50.0 |
| `spec` | 16 | DFlash 2 投机窗口从 8 开到 16 | 50.0 → 56.0 |
| `adapt-swaps` | 192 | 自适应换入专家数翻倍 | 50.0 → 51.9 |
| `relaxed-drafting` | 0.3 | 概率 ≥0.3 的草稿就接受（**改采样分布**） | 50.0 → 59.6 |
| `route-tail-skip` | 5 | 丢弃排名最低的未命中专家（**降精度**） | 50.0 → 59.7 |
| `route-prior` | 1.0 | 偏向显存里已有的专家（**改路由**） | 50.0 → 51.7 |
| `checkpoint-pool-mib` | 512 | 检查点池 4096 → 512，**腾内存给专家，最关键** | 让专家全进内存 |
| `prompt-cache` | 2 | 检查点从 6 个降到 2 个 | — |
| `kv` | nvfp4 | 256K 下 KV 池 1.8 GiB（int8 要 3.0 GiB，会挤掉专家缓存） | — |

基线对照（参考值，8 GB + 32 GB 档位）：出厂默认配置长答约 **43 t/s**；定稿约 **60–71 t/s**。
**实际数值随配置浮动**，不要当验收线——以「专家全进内存、SSD 读取为 0」这个结构状态为判断依据。

> **坑 5**：不要写死 `resident-budget-gib`。引擎按启动瞬间的空闲内存自动算最稳；
> 硬编码会撞上 `too high: 16.4 GiB free ...; max 9.0` 这种拒绝启动。

---

## 5. 启动脚本

`D:\basalt\start.bat`：

```bat
@echo off
chcp 65001 >nul
setlocal
set "HOME_DIR=%~dp0"
set "ENGINE=%HOME_DIR%engine\basalt-v0.7.2-windows-x64"
set "CUDA_LIB=<CUDA_DLL_DIR>"
set "PATH=%CUDA_LIB%;%PATH%"
set "CFG=%HOME_DIR%basalt_config.abliterated-256k.json"
set "PY=%HOME_DIR%.venv\Scripts\python.exe"
cd /d "%ENGINE%"
bin\basalt.exe serve --config "%CFG%" --python "%PY%" %*
```

`<CUDA_DLL_DIR>` 换成你自己机器上任意带 CUDA DLL 的目录（见 §2）。

**启动成功的判据**（看这几行，缺一不可）：

```
[server] auto     ram-experts=15.7GB ...        ← 越大越好，≥15 GB 说明专家全在内存
[server] ram      floor 3.5 GiB ... 0.0 GiB experts on SSD   ← 必须是 0.0
[server] kv       0.1/1.8GiB ... ceiling=262144
[server] weights  loaded, ctx=262144
```

**看到 `experts on SSD` 非 0 → 内存不够，去 §6 降级。**

---

## 6. 停止脚本（有个大坑，必须按这个写）

`D:\basalt\stop.bat` + `stop.ps1`（两个文件要放一起）。

**坑 6：进程树有三层，`taskkill /T` 杀不干净。**

```
basalt.exe              ← taskkill /F /T /IM basalt.exe 只覆盖这一支
└── python.exe          ← serve.server
    └── python.exe      ← 真正监听 8090 的是这个孙进程
```

`POST /v1/unload` 只卸载权重（返回 `status: not loaded`），**不退出进程**。
之后 `taskkill /F /T /IM basalt.exe` 一杀，孙进程变成孤儿继续握着 8090 端口。
而验收如果只查 `basalt.exe` 数量，就会误报"已停止"——服务其实还活着。

正确做法：**按端口找真正监听的那个 PID**。

`stop.ps1`（**必须纯 ASCII**，见坑 7）：

```powershell
$ErrorActionPreference = 'SilentlyContinue'
$Port = 8090
$Url  = "http://127.0.0.1:$Port"

function Count-Left {
    $c = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
    $b = @(Get-Process basalt -ErrorAction SilentlyContinue)
    $s = @(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'serve\.server' })
    return [pscustomobject]@{ Port = $c.Count; Basalt = $b.Count; Serve = $s.Count }
}

$before = Count-Left
if ($before.Port -eq 0 -and $before.Basalt -eq 0 -and $before.Serve -eq 0) {
    Write-Host "[basalt] not running"; exit 0
}

# 1) graceful unload: save learned expert placement
try {
    $r = Invoke-RestMethod -Method Post -Uri "$Url/v1/unload" `
         -ContentType 'application/json' -Body '{}' -TimeoutSec 120
    Write-Host ("unload: " + $r.status)
} catch { Write-Host ("unload skipped: " + $_.Exception.Message) }
Start-Sleep -Seconds 8

# 2) kill whoever holds the port
$pids = @()
1..3 | ForEach-Object {
    $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($c) { $pids += $c.OwningProcess }
    Start-Sleep -Milliseconds 800
}
$pids = $pids | Sort-Object -Unique
foreach ($p in $pids) { Stop-Process -Id $p -Force -ErrorAction SilentlyContinue }

# 3) kill basalt.exe
& taskkill /F /T /IM basalt.exe 2>&1 | Out-Null

# 4) fallback: every serve.server
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -match 'serve\.server' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Start-Sleep -Seconds 2
$after = Count-Left
if ($after.Port -eq 0 -and $after.Basalt -eq 0 -and $after.Serve -eq 0) {
    Write-Host "[basalt] stopped. port released, VRAM released."; exit 0
}
Write-Host "[basalt] WARNING leftovers"; exit 1
```

`stop.bat`：

```bat
@echo off
chcp 65001 >nul
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop.ps1" %*
exit /b %ERRORLEVEL%
```

> **坑 7**：`.ps1` 必须**纯 ASCII**。PowerShell 5.1 把 UTF-8 无 BOM 当 ANSI 读，
> 中文会变乱码进而触发语法错误（`Array index expression is missing`）。
> **坑 8**：不要把多行 PowerShell 用 `^` 续行嵌进 `.bat`。遇到 `|`、`$_.` 会被截断，
> 报 `'ethod' is not recognized`。

---

## 7. 验证

```powershell
# 服务在跑
curl http://127.0.0.1:8090/v1/models

# 发一个请求
curl http://127.0.0.1:8090/v1/chat/completions -H "Content-Type: application/json" -d '{
  "model": "qwen4-35b-a3b-abliterated",
  "messages": [{"role":"user","content":"用一句话说明什么是注意力机制。"}],
  "max_tokens": 200, "temperature": 0.7,
  "chat_template_kwargs": {"enable_thinking": false}
}'
```

接口：OpenAI + Anthropic 双协议，模型名 `qwen4-35b-a3b-abliterated`。

### 测速

看服务端日志每条请求末尾的 `tg=`：

```
[server] sN done ... tg=68.2 t/s acc=... dl=... hit=...
```

- `tg` = 生成速度（tok/s），就是目标指标
- `hit` = 专家缓存命中率，低于 70% 说明专家在来回换
- `dl` = 每窗口接受的草稿 token 数

**中位数才是真实水平，单次峰值会虚高。** 至少跑 6 个请求取中位。

---

## 8. 已知失败模式

| 现象 | 原因 | 修法 |
|---|---|---|
| 启动即崩，exit `-1073741515`，无输出 | 缺 CUDA DLL | PATH 加 `<python环境>\Lib\site-packages\torch\lib` |
| `EXCEPTION_ACCESS_VIOLATION` | 内存不够，引擎按启动瞬间空闲内存算预算，**崩溃而非报错** | 关掉 ComfyUI / SD WebUI / llama-server / 浏览器再启动 |
| `error: capturing the verify windows failed` | `spec 12+` 与 `suffix-draft 2` 同开，显存不够抓验证窗口 | 去掉 `suffix-draft`，`spec` 保持 16 |
| `ModuleNotFoundError: No module named 'regex'` | 服务端首次请求才 import tokenizer | venv 装依赖 + `--python` 指向 venv |
| `too high: X GiB free ...; max Y` | 硬编码了 `resident-budget-gib` | 删掉这个 key，让引擎自动算 |
| 停止脚本报成功但服务还活着 | 只杀了 `basalt.exe`，孙进程握着端口 | 按端口找 PID（§6） |
| `ram-experts` 远小于 15 GB，有 `experts on SSD` | 内存不足 | 关其他程序；或 `max-context` 降到 131072 |

---

## 9. 变体

**无损版**（不要三个有损开关，速度略低于定稿）：删掉 `relaxed-drafting`、
`route-tail-skip`、`route-prior` 三行，其余不动。质量与定稿一致（都是 17/20）。

**128K 上下文**（显存更宽裕）：`max-context` 262144 → 131072。
KV 池 1.8 → 1.0 GiB，省出的显存全给专家缓存。

**显存 < 8 GB**：先降 `max-context` 到 65536，再考虑换更小的包。
33 GB 的 NVFP4 包在 4 GB 显存上跑不动。

---

## 10. 调参纪律（给 agent 的硬约束）

1. **一次只改一个参数**，每组至少跑 6 个请求取中位。单项扫描噪声很大，
   我们踩过：同一配置单样本能差 10 t/s。
2. **不要用单样本下结论**。定稿是 3 轮 × 6 请求复核出来的。
3. **停止服务用 `stop.bat`**。硬杀会让自适应层来不及保存学到的专家摆放
   （`expert-profile-save` 那个文件），下次启动要重新学。
4. 改配置前先备份。`expert-profile` 是绝对路径，**升级引擎必须同步改**。
5. 报告结果时说中位数，并说明峰值和中位的差距。
