"""linkkeeper.py - warm the PCIe link before the engine probes it

Why this exists (measured, see TUNING-stage3-90tps.md):

    An idle GPU drops to P8 / PCIe gen1. The first few host->device copies then
    run at ~1.8 GB/s and only climb to ~14.2 GB/s after several transfers:

        idle 60 s, then 12 successive H2D copies of 64 MiB
        1.8  1.8  8.0  14.2  13.6  14.2  14.2  14.2  14.3  14.3  14.3  14.3  GB/s

    The engine probes the link about one second after start and bakes the
    result into pcie_frac (0.30 vs 0.39), which sizes the prompt chunks for the
    whole run (stream every expert from 10240 vs 8192 tokens). A cold probe
    measured 78.5 t/s against 92.5 t/s warm on the same config.

Usage:
    python linkkeeper.py [max_seconds]

This process holds 64 MiB of VRAM. It must exit BEFORE the engine allocates
its expert cache, otherwise `expert-cache auto` computes ~105 slots less
(2265 -> 2160). start.bat runs it for 8 s and waits, so it is gone by then.
"""
import sys
import time

import torch

MAX_S = float(sys.argv[1]) if len(sys.argv) > 1 else 90.0
SIZE = 64 * 1024 * 1024

dev = torch.device("cuda")
host = torch.empty(SIZE, dtype=torch.uint8, pin_memory=True)
devbuf = torch.empty(SIZE, dtype=torch.uint8, device=dev)

t0 = time.time()
n = 0
while time.time() - t0 < MAX_S:
    devbuf.copy_(host, non_blocking=False)
    torch.cuda.synchronize()
    n += 1
    time.sleep(0.02)

print(f"linkkeeper done, {n} transfers in {time.time() - t0:.1f}s", flush=True)
