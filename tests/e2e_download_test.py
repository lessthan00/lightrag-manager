# -*- coding: utf-8 -*-
"""端到端验证：从空目录开始，让软件自己把 uv / Ollama / 向量模型 下载下来。"""
import shutil, sys, time, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import lightrag_manager as m

WORK = Path(__file__).parent / "_e2e"
if WORK.exists():
    shutil.rmtree(WORK)
cfg = m.Config(work_dir=WORK)
cfg.save()
print(f"工作目录：{WORK}", flush=True)

def log(s): print(s, flush=True)
def prog(d, t):
    if t and d == t: print(f"     {m.human_size(d)}", flush=True)

inst = m.Installer(cfg, log, prog)
t_all = time.time()

# ---- 1. uv ----
print("\n[1/3] uv", flush=True)
t = time.time()
res = inst.dl.download("uv", [p + m.UV_ZIP for p in m.GITHUB_PREFIXES],
                       cfg.tools_dir / "uv.zip", progress=prog)
if res.ok:
    with zipfile.ZipFile(res.path) as z:
        z.extractall(cfg.tools_dir / "uv")
    exe = next((cfg.tools_dir / "uv").rglob("uv.exe"), None)
    print(f"  {'PASS' if exe else 'FAIL'} 来源={res.source[:60]}  uv.exe={'有' if exe else '无'}  {time.time()-t:.1f}s", flush=True)
else:
    print(f"  FAIL {res.message}", flush=True)

# ---- 2. Ollama 便携版 ----
print("\n[2/3] Ollama 便携版（1.74GB）", flush=True)
t = time.time()
name, url = m.OLLAMA_ASSETS[0]
res = inst.dl.download("ollama-zip", [p + url for p in m.GITHUB_PREFIXES],
                       cfg.tools_dir / name, progress=prog, timeout=120)
if res.ok:
    with zipfile.ZipFile(res.path) as z:
        z.extractall(cfg.ollama_dir)
    exe = cfg.ollama_dir / "ollama.exe"
    size = res.path.stat().st_size
    print(f"  {'PASS' if exe.exists() else 'FAIL'} 来源={res.source[:60]}  ollama.exe={'有' if exe.exists() else '无'}  {m.human_size(size)}  {time.time()-t:.1f}s", flush=True)
else:
    print(f"  FAIL {res.message}", flush=True)

# ---- 3. 向量模型 GGUF（用 Q8 版，634MB）----
print("\n[3/3] 向量模型 bge-m3 Q8_0（634MB）", flush=True)
choice = [k for k in m.GGUF_MODELS if "Q8" in k][0]
spec = m.GGUF_MODELS[choice]
t = time.time()
res = inst.dl.download(f"gguf:{spec['file']}", spec["urls"],
                       cfg.models_dir / spec["file"],
                       expected_size=spec["size"], progress=prog, timeout=120)
if res.ok:
    got = res.path.stat().st_size
    print(f"  {'PASS' if abs(got-spec['size'])<4096 else 'FAIL'} 来源={res.source[:60]}  {m.human_size(got)}  {time.time()-t:.1f}s", flush=True)
else:
    print(f"  FAIL {res.message}", flush=True)

print(f"\n总计 {time.time()-t_all:.0f} 秒", flush=True)
print("目录内容：", flush=True)
for p in sorted(WORK.rglob("*")):
    if p.is_file():
        print(f"  {m.human_size(p.stat().st_size):>9}  {p.relative_to(WORK)}", flush=True)
