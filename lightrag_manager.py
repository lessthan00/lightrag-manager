#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LightRAG 知识库管家
===================

一个独立的 Windows 图形化安装 / 配置 / 启动工具。目标：换一台干净电脑，
双击一个 exe 就能把「uv + lightrag-hku + Ollama + 向量模型」装好、配好、跑起来。

设计原则
--------
1. 零依赖：只用 Python 标准库（tkinter / urllib / subprocess / threading），
   打包成单文件 exe 后不需要目标机预装任何东西。
2. 多来源：每个需要下载的产物都有一组候选 URL，按顺序尝试，成功源会被缓存，
   下次优先用它。支持断点续传。
3. 不污染系统：Ollama 用便携 zip，模型和配置全部落在工作目录内。
4. 可脱离 GUI 自检：`--selftest` 直接跑一遍诊断并输出 JSON，便于排查。

用法
----
    python lightrag_manager.py              # 图形界面
    python lightrag_manager.py --selftest   # 无界面自检
"""

from __future__ import annotations

import json
import os
import platform
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

APP_NAME = "LightRAG 知识库管家"
APP_VER = "1.0.0"

# 便于在 --noconsole 打包后仍能吞掉子进程窗口
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# ---------------------------------------------------------------------------
# 下载源
# ---------------------------------------------------------------------------

# GitHub 资源的加速前缀（按实测可用性排序，空串 = 直连）
GITHUB_PREFIXES = [
    "",
    "https://gitproxy.click/",
    "https://gh-proxy.com/",
    "https://ghfast.top/",
]

UV_ZIP = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
PYPI_MIRRORS = [
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple",
    "https://pypi.org/simple",
]

OLLAMA_ASSETS = [
    # 便携版优先：不需要管理员权限，不写系统目录
    ("ollama-windows-amd64.zip",
     "https://github.com/ollama/ollama/releases/latest/download/ollama-windows-amd64.zip"),
    ("OllamaSetup.exe",
     "https://github.com/ollama/ollama/releases/latest/download/OllamaSetup.exe"),
]

GGUF_MODELS = {
    "bge-m3 FP16（1.16GB，精度最高，推荐）": {
        "model_name": "bge-m3",
        "dim": 1024,
        "file": "bge-m3-FP16.gguf",
        "size": 1157671200,
        "urls": [
            "https://hf-mirror.com/gpustack/bge-m3-GGUF/resolve/main/bge-m3-FP16.gguf",
            "https://www.modelscope.cn/api/v1/models/gpustack/bge-m3-GGUF/repo"
            "?Revision=master&FilePath=bge-m3-FP16.gguf",
            "https://huggingface.co/gpustack/bge-m3-GGUF/resolve/main/bge-m3-FP16.gguf",
        ],
    },
    "bge-m3 Q8_0（634MB，几乎无损，更快）": {
        "model_name": "bge-m3",
        "dim": 1024,
        "file": "bge-m3-Q8_0.gguf",
        "size": 634553760,
        "urls": [
            "https://hf-mirror.com/gpustack/bge-m3-GGUF/resolve/main/bge-m3-Q8_0.gguf",
            "https://www.modelscope.cn/api/v1/models/gpustack/bge-m3-GGUF/repo"
            "?Revision=master&FilePath=bge-m3-Q8_0.gguf",
            "https://huggingface.co/gpustack/bge-m3-GGUF/resolve/main/bge-m3-Q8_0.gguf",
        ],
    },
}

# ---------------------------------------------------------------------------
# 模型预设
# ---------------------------------------------------------------------------

LLM_PRESETS = {
    "DeepSeek（国内直连，中文抽取最强）": {
        "binding": "openai",
        "base": "https://api.deepseek.com/v1",
        "models": ["deepseek-flash", "deepseek-v4-pro"],
        "key_url": "https://platform.deepseek.com/api_keys",
        "note": "便宜、快、JSON 输出稳。注意：DeepSeek 没有 embedding 接口，向量必须另配。",
    },
    "阿里云百炼 / DashScope（一个 key 全包）": {
        "binding": "openai",
        "base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen-plus", "qwen-max", "qwen-turbo"],
        "key_url": "https://bailian.console.aliyun.com/",
        "note": "问答 + 向量 + 重排同一家，配置最简单。",
    },
    "硅基流动 SiliconFlow（有免费额度）": {
        "binding": "openai",
        "base": "https://api.siliconflow.cn/v1",
        "models": [
            "deepseek-ai/DeepSeek-V3",
            "Qwen/Qwen2.5-72B-Instruct",
            "Qwen/Qwen3-235B-A22B",
        ],
        "key_url": "https://cloud.siliconflow.cn/account/ak",
        "note": "注册送额度，既能给 LLM 也能给 bge-m3 向量。",
    },
    "智谱 GLM": {
        "binding": "openai",
        "base": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["glm-4.6", "glm-4-plus", "glm-4-flash"],
        "key_url": "https://bigmodel.cn/usercenter/apikeys",
        "note": "glm-4-flash 有免费档。",
    },
    "Kimi / Moonshot": {
        "binding": "openai",
        "base": "https://api.moonshot.cn/v1",
        "models": ["moonshot-v1-32k", "moonshot-v1-128k", "kimi-k2-0905-preview"],
        "key_url": "https://platform.moonshot.cn/console/api-keys",
        "note": "长上下文，适合超长会议记录。",
    },
    "自定义（任意 OpenAI 兼容端点）": {
        "binding": "openai",
        "base": "",
        "models": [],
        "key_url": "",
        "note": "填 base_url，形如 https://your-host/v1（要带 /v1）。",
    },
}

EMBED_PRESETS = {
    "本地 Ollama · bge-m3（免费，正文不出本机）": {
        "binding": "ollama",
        "model": "bge-m3",
        "dim": 1024,
        "host": "http://127.0.0.1:11434",
        "send_dim": "false",
        "local": True,
    },
    "硅基流动 · BAAI/bge-m3（云端，注册免费）": {
        "binding": "openai",
        "model": "BAAI/bge-m3",
        "dim": 1024,
        "host": "https://api.siliconflow.cn/v1",
        "send_dim": "false",
        "local": False,
    },
    "阿里云 · text-embedding-v4（3072 维，配 gte-rerank 最好）": {
        "binding": "openai",
        "model": "text-embedding-v4",
        "dim": 3072,
        "host": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "send_dim": "true",
        "local": False,
    },
    "自定义（任意 OpenAI 兼容向量端点）": {
        "binding": "openai",
        "model": "",
        "dim": 1024,
        "host": "",
        "send_dim": "false",
        "local": False,
    },
}

RERANK_PRESETS = {
    "不启用": {"binding": "null"},
    "阿里云 gte-rerank-v2": {
        "binding": "aliyun",
        "model": "gte-rerank-v2",
        "host": "https://dashscope.aliyuncs.com/api/v1/services/rerank/"
                "text-rerank/text-rerank",
    },
}

ENV_FILENAME = "lightrag-models.env"
SERVER_PORT = 9621

EXTRACT_PROBE_PROMPT = """-Goal-
从下面这段中文里抽取实体和关系。

-Real Data-
<Input Text>
昨天下午三点，张伟和李娜在杭州的阿里巴巴总部开了产品评审会，讨论"星火计划"二期。王芳负责记录，会后她需要把结论发给产品总监陈明。
</Input Text>

-Output-
只返回 JSON，结构：
{"entities":[{"name":"实体名","type":"PERSON|ORGANIZATION|LOCATION|EVENT|PRODUCT","description":"一句话中文描述"}],"relationships":[{"source":"实体A","target":"实体B","description":"中文关系","keywords":"关键词","strength":5}]}"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def is_windows() -> bool:
    return os.name == "nt"


def enable_dpi_awareness() -> float:
    """开启 DPI 感知并返回缩放因子。

    不做这一步的话，125%/150% 缩放的笔记本上 Tk 会把窗口按逻辑像素缩放，
    而控件尺寸按物理像素，结果就是列被挤出可视区、字体发虚。
    """
    if not is_windows():
        return 1.0
    scale = 1.0
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
        hdc = ctypes.windll.user32.GetDC(0)
        try:
            dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)  # LOGPIXELSX
        finally:
            ctypes.windll.user32.ReleaseDC(0, hdc)
        if dpi and 72 <= dpi <= 480:
            scale = dpi / 96.0
    except Exception:
        pass
    return scale


SCALE = 1.0


def px(n: float) -> int:
    """把设计稿里的像素值按 DPI 缩放。"""
    return max(1, int(round(n * SCALE)))


def run_capture(cmd: list[str] | str, timeout: int = 60, env: dict | None = None,
                cwd: str | None = None) -> tuple[int, str]:
    """跑一条命令，返回 (returncode, 合并输出)。不抛异常。"""
    try:
        shell = isinstance(cmd, str)
        p = subprocess.run(
            cmd, shell=shell, capture_output=True, timeout=timeout,
            creationflags=CREATE_NO_WINDOW, env=env, cwd=cwd,
        )
        out = (p.stdout or b"") + (p.stderr or b"")
        return p.returncode, out.decode("utf-8", "replace").strip()
    except subprocess.TimeoutExpired:
        return -1, "命令超时"
    except FileNotFoundError:
        return -2, "命令不存在"
    except Exception as e:  # pragma: no cover
        return -3, f"{type(e).__name__}: {e}"


def which(name: str) -> Optional[str]:
    return shutil.which(name)


def refresh_path() -> None:
    """把 uv / lightrag 常见的安装位置补进本进程 PATH。

    刚装完东西时，当前进程继承的 PATH 还是旧的，必须自己补，否则
    装完立刻点「启动」会找不到 lightrag-server。
    """
    home = Path.home()
    cands = [
        home / ".local" / "bin",
        home / "AppData" / "Roaming" / "uv" / "tools" / "lightrag-hku" / "Scripts",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama",
    ]
    cur = os.environ.get("PATH", "")
    low = cur.lower()
    add = [str(c) for c in cands if c.exists() and str(c).lower() not in low]
    if add:
        os.environ["PATH"] = os.pathsep.join(add + [cur])


def http_json(url: str, payload: dict | None = None, api_key: str = "",
              timeout: int = 60, method: str | None = None) -> dict:
    """极简 JSON HTTP，返回解析后的 dict；失败抛 RuntimeError（带可读原因）。"""
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json", "User-Agent": f"LRM/{APP_VER}"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method=method or ("POST" if data else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"HTTP {e.code}：{body}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"连不上（{e.reason}）") from None
    except socket.timeout:
        raise RuntimeError("请求超时") from None
    except json.JSONDecodeError:
        raise RuntimeError("返回不是合法 JSON") from None


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}PB"


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def open_in_explorer(path: Path) -> None:
    try:
        if path.is_dir():
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["explorer", "/select,", str(path)],
                             creationflags=CREATE_NO_WINDOW)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 多来源下载器
# ---------------------------------------------------------------------------

@dataclass
class DownloadResult:
    ok: bool
    path: Optional[Path]
    source: str
    message: str = ""


class Downloader:
    """按候选列表逐个尝试，支持断点续传，成功后缓存可用源。"""

    def __init__(self, cache_file: Path, log: Callable[[str], None]):
        self.cache_file = cache_file
        self.log = log
        self._cache: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        try:
            if self.cache_file.exists():
                self._cache = json.loads(self.cache_file.read_text("utf-8"))
        except Exception:
            self._cache = {}

    def _save(self) -> None:
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            self.cache_file.write_text(json.dumps(self._cache, indent=2), "utf-8")
        except Exception:
            pass

    def ordered(self, key: str, urls: Iterable[str]) -> list[str]:
        """把上次成功的源提到最前面。"""
        urls = list(urls)
        good = self._cache.get(key)
        if good and good in urls:
            return [good] + [u for u in urls if u != good]
        return urls

    def download(self, key: str, urls: Iterable[str], dest: Path,
                 expected_size: int | None = None,
                 progress: Optional[Callable[[int, int], None]] = None,
                 should_stop: Callable[[], bool] = lambda: False,
                 timeout: int = 60) -> DownloadResult:
        dest.parent.mkdir(parents=True, exist_ok=True)

        # 已存在且大小对得上，直接用
        if dest.exists() and expected_size and abs(dest.stat().st_size - expected_size) <= 4096:
            self.log(f"已存在，跳过下载：{dest.name}（{human_size(dest.stat().st_size)}）")
            return DownloadResult(True, dest, "已存在", "本地文件已完整")

        part = dest.with_suffix(dest.suffix + ".part")
        errors: list[str] = []

        for url in self.ordered(key, urls):
            if should_stop():
                return DownloadResult(False, None, url, "已取消")
            try:
                self.log(f"尝试来源：{url}")
                ok, total = self._fetch(url, part, expected_size, progress,
                                        should_stop, timeout)
                if not ok:
                    errors.append(f"{url} → 中断")
                    continue
                if expected_size and total and abs(total - expected_size) > 4096:
                    errors.append(f"{url} → 大小不符（{human_size(total)}）")
                    part.unlink(missing_ok=True)
                    continue
                part.replace(dest)
                self._cache[key] = url
                self._save()
                self.log(f"下载完成：{dest.name}（{human_size(dest.stat().st_size)}）")
                return DownloadResult(True, dest, url, "")
            except Exception as e:
                errors.append(f"{url} → {e}")
                self.log(f"  该来源失败：{e}")
                continue

        return DownloadResult(False, None, "", "全部来源失败：" + "；".join(errors))

    def _fetch(self, url: str, part: Path, expected_size: int | None,
               progress: Optional[Callable[[int, int], None]],
               should_stop: Callable[[], bool],
               timeout: int) -> tuple[bool, int]:
        have = part.stat().st_size if part.exists() else 0
        headers = {"User-Agent": f"LRM/{APP_VER}"}
        if have:
            headers["Range"] = f"bytes={have}-"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            total = expected_size or 0
            cl = r.headers.get("Content-Length")
            if cl and cl.isdigit():
                total = have + int(cl) if r.status == 206 else int(cl)
                if expected_size is None:
                    total = int(cl)
            mode = "ab" if (have and r.status == 206) else "wb"
            if mode == "wb":
                have = 0
            done = have
            with open(part, mode) as f:
                while True:
                    if should_stop():
                        return False, done
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
            return True, total or done


# ---------------------------------------------------------------------------
# 配置读写
# ---------------------------------------------------------------------------

@dataclass
class Config:
    work_dir: Path
    llm_binding: str = "openai"
    llm_model: str = "deepseek-flash"
    llm_host: str = "https://api.deepseek.com/v1"
    llm_key: str = ""
    llm_timeout: int = 300
    max_async: int = 4
    query_model: str = ""
    emb_binding: str = "ollama"
    emb_model: str = "bge-m3"
    emb_dim: int = 1024
    emb_host: str = "http://127.0.0.1:11434"
    emb_key: str = ""
    emb_send_dim: str = "false"
    emb_timeout: int = 180
    rerank_binding: str = "null"
    rerank_model: str = ""
    rerank_host: str = ""
    rerank_key: str = ""
    summary_language: str = "Chinese"
    chunk_size: int = 1200
    chunk_overlap: int = 100

    @property
    def env_path(self) -> Path:
        return self.work_dir / ENV_FILENAME

    @property
    def storage_dir(self) -> Path:
        return self.work_dir / "rag_storage"

    @property
    def inputs_dir(self) -> Path:
        return self.work_dir / "inputs"

    @property
    def log_dir(self) -> Path:
        return self.work_dir / "logs"

    @property
    def tools_dir(self) -> Path:
        return self.work_dir / "tools"

    @property
    def ollama_dir(self) -> Path:
        return self.tools_dir / "ollama"

    @property
    def models_dir(self) -> Path:
        return self.work_dir / "models"

    def to_env(self) -> str:
        lines = [
            "# ============================================================",
            f"# LightRAG 模型配置（由 {APP_NAME} v{APP_VER} 生成）",
            f"# 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"# 工作目录：{self.work_dir}",
            "# ============================================================",
            "",
            "# ---- LLM ----",
            f"LLM_BINDING={self.llm_binding}",
            f"LLM_MODEL={self.llm_model}",
            f"LLM_BINDING_HOST={self.llm_host}",
            f"LLM_BINDING_API_KEY={self.llm_key}",
            f"LLM_TIMEOUT={self.llm_timeout}",
            f"MAX_ASYNC={self.max_async}",
        ]
        if self.query_model and self.query_model != self.llm_model:
            lines.append(f"QUERY_LLM_MODEL={self.query_model}")

        lines += [
            "",
            "# ---- Embedding ----",
            f"EMBEDDING_BINDING={self.emb_binding}",
            f"EMBEDDING_MODEL={self.emb_model}",
            f"EMBEDDING_DIM={self.emb_dim}",
            f"EMBEDDING_BINDING_HOST={self.emb_host}",
        ]
        if self.emb_key:
            lines.append(f"EMBEDDING_BINDING_API_KEY={self.emb_key}")
        lines += [
            f"EMBEDDING_SEND_DIM={self.emb_send_dim}",
            "EMBEDDING_TOKEN_LIMIT=8192",
            "EMBEDDING_BATCH_NUM=16",
            "EMBEDDING_FUNC_MAX_ASYNC=4",
            f"EMBEDDING_TIMEOUT={self.emb_timeout}",
            "",
            "# ---- Rerank ----",
            f"RERANK_BINDING={self.rerank_binding}",
        ]
        if self.rerank_binding != "null":
            lines += [
                f"RERANK_MODEL={self.rerank_model}",
                f"RERANK_BINDING_HOST={self.rerank_host}",
                f"RERANK_BINDING_API_KEY={self.rerank_key}",
            ]
        else:
            lines.append("RERANK_BY_DEFAULT=false")

        lines += [
            "",
            "# ---- 知识库语义 ----",
            f"SUMMARY_LANGUAGE={self.summary_language}",
            f"CHUNK_SIZE={self.chunk_size}",
            f"CHUNK_OVERLAP_SIZE={self.chunk_overlap}",
            "ENABLE_LLM_CACHE_FOR_EXTRACT=true",
            "",
        ]
        return "\n".join(lines)

    def save(self) -> Path:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        for d in (self.storage_dir, self.inputs_dir, self.log_dir, self.tools_dir,
                  self.models_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.env_path.write_text(self.to_env(), "utf-8")
        return self.env_path

    @classmethod
    def load_or_default(cls, work_dir: Path) -> "Config":
        cfg = cls(work_dir=work_dir)
        env = work_dir / ENV_FILENAME
        if not env.exists():
            return cfg
        try:
            kv: dict[str, str] = {}
            for line in env.read_text("utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                kv[k.strip()] = v.strip().strip('"').strip("'")
        except Exception:
            return cfg

        def s(key: str, default: str) -> str:
            return kv.get(key, default)

        def i(key: str, default: int) -> int:
            try:
                return int(kv.get(key, default))
            except (TypeError, ValueError):
                return default

        cfg.llm_binding = s("LLM_BINDING", cfg.llm_binding)
        cfg.llm_model = s("LLM_MODEL", cfg.llm_model)
        cfg.llm_host = s("LLM_BINDING_HOST", cfg.llm_host)
        cfg.llm_key = s("LLM_BINDING_API_KEY", "")
        cfg.llm_timeout = i("LLM_TIMEOUT", cfg.llm_timeout)
        cfg.max_async = i("MAX_ASYNC", cfg.max_async)
        cfg.query_model = s("QUERY_LLM_MODEL", "")
        cfg.emb_binding = s("EMBEDDING_BINDING", cfg.emb_binding)
        cfg.emb_model = s("EMBEDDING_MODEL", cfg.emb_model)
        cfg.emb_dim = i("EMBEDDING_DIM", cfg.emb_dim)
        cfg.emb_host = s("EMBEDDING_BINDING_HOST", cfg.emb_host)
        cfg.emb_key = s("EMBEDDING_BINDING_API_KEY", "")
        cfg.emb_send_dim = s("EMBEDDING_SEND_DIM", cfg.emb_send_dim)
        cfg.emb_timeout = i("EMBEDDING_TIMEOUT", cfg.emb_timeout)
        cfg.rerank_binding = s("RERANK_BINDING", cfg.rerank_binding)
        cfg.rerank_model = s("RERANK_MODEL", "")
        cfg.rerank_host = s("RERANK_BINDING_HOST", "")
        cfg.rerank_key = s("RERANK_BINDING_API_KEY", "")
        cfg.summary_language = s("SUMMARY_LANGUAGE", cfg.summary_language)
        cfg.chunk_size = i("CHUNK_SIZE", cfg.chunk_size)
        cfg.chunk_overlap = i("CHUNK_OVERLAP_SIZE", cfg.chunk_overlap)
        return cfg

    def ollama_models_override(self) -> Optional[str]:
        """只有在「本程序自己的模型目录里确实有模型」时，才覆盖 OLLAMA_MODELS。

        无条件覆盖的后果：目标机 Ollama 默认位置（%USERPROFILE%\\.ollama\\models）
        里已有的模型会被藏起来，界面表现为「向量模型未找到」——空目录等于新模型库。
        """
        d = self.models_dir / "ollama"
        try:
            if d.is_dir() and any(d.iterdir()):
                return str(d)
        except OSError:
            pass
        return None

    def server_env(self) -> dict:
        """启动 lightrag-server 用的进程环境（进程环境优先于 .env）。"""
        env = os.environ.copy()
        for line in self.to_env().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["OLLAMA_KEEP_ALIVE"] = "-1"
        env["OLLAMA_HOST"] = "http://127.0.0.1:11434"
        override = self.ollama_models_override()
        if override:
            env["OLLAMA_MODELS"] = override
        else:
            env.pop("OLLAMA_MODELS", None)   # 用 Ollama 默认目录，别遮住已有模型
        return env


# ---------------------------------------------------------------------------
# 环境诊断
# ---------------------------------------------------------------------------

@dataclass
class CheckItem:
    name: str
    ok: bool
    detail: str
    hint: str = ""


def diagnose(cfg: Config) -> list[CheckItem]:
    items: list[CheckItem] = []

    # uv
    uv = which("uv")
    if uv:
        rc, out = run_capture([uv, "--version"], timeout=20)
        items.append(CheckItem("uv 包管理器", rc == 0, out or uv))
    else:
        items.append(CheckItem("uv 包管理器", False, "未安装",
                               "到「安装部署」页点「安装 uv」"))

    # lightrag
    lr = which("lightrag-server")
    if lr:
        rc, out = run_capture([lr, "--help"], timeout=40)
        items.append(CheckItem("lightrag-server", rc == 0, lr,
                               "" if rc == 0 else "命令存在但执行失败"))
    else:
        items.append(CheckItem("lightrag-server", False, "未安装",
                               "到「安装部署」页安装 LightRAG"))

    # 服务进程
    port_busy = _port_open("127.0.0.1", SERVER_PORT)
    items.append(CheckItem(
        "服务进程", True,
        f"运行中（{SERVER_PORT} 有响应）" if port_busy else "未运行（还没启动，属正常）"))

    # Ollama
    ollama_exe = find_ollama(cfg)
    if ollama_exe:
        try:
            v = http_json("http://127.0.0.1:11434/api/version", timeout=3)
            items.append(CheckItem("Ollama", True, f"运行中 v{v.get('version')}"))
        except Exception:
            items.append(CheckItem("Ollama", False, "已安装但没启动",
                                   "点「启动 Ollama」"))
    else:
        items.append(CheckItem("Ollama", False, "未安装", "点「安装 Ollama（便携版）」"))

    # 向量模型
    if ollama_exe:
        try:
            tags = http_json("http://127.0.0.1:11434/api/tags", timeout=5)
            names = [m.get("name", "") for m in tags.get("models", [])]
            hit = any(n.startswith(cfg.emb_model) for n in names)
            items.append(CheckItem(
                "向量模型 " + cfg.emb_model, hit,
                "已就绪" if hit else f"未找到（现有：{', '.join(names) or '无'}）",
                "" if hit else ("点「下载向量模型」；若确认下过，"
                                "检查 Ollama 是否跑在别的 OLLAMA_MODELS 目录")))
        except Exception:
            items.append(CheckItem("向量模型", False, "Ollama 未响应"))

    # 配置文件
    exists = cfg.env_path.exists()
    items.append(CheckItem(
        "模型配置文件", exists,
        str(cfg.env_path) if exists else "尚未生成",
        "" if exists else "到「模型配置」页填好并保存"))

    # 磁盘
    try:
        free = shutil.disk_usage(str(cfg.work_dir if cfg.work_dir.exists() else Path.home())).free
        items.append(CheckItem("磁盘空间", free > 5 * 1024**3,
                               f"可用 {human_size(free)}"))
    except Exception:
        items.append(CheckItem("磁盘空间", True, "未知"))

    # 网络
    for label, url in (("网络 · 模型下载源", "https://hf-mirror.com"),
                       ("网络 · LightRAG 依赖", "https://pypi.tuna.tsinghua.edu.cn/simple/pip/")):
        ok, detail = _reachable(url)
        items.append(CheckItem(label, ok, detail))

    return items


def _reachable(url: str, timeout: int = 8) -> tuple[bool, str]:
    """只判断网络是否通。收到任何 HTTP 响应都算通（4xx 也可能是镜像限流）。"""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 LRM"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return True, f"可达（HTTP {r.status}）"
    except urllib.error.HTTPError as e:
        return True, f"可达（HTTP {e.code}）"
    except Exception as e:
        return False, f"不可达（{type(e).__name__}）"


def _port_open(host: str, port: int) -> bool:
    s = socket.socket()
    s.settimeout(0.6)
    try:
        return s.connect_ex((host, port)) == 0
    finally:
        s.close()


def find_ollama(cfg: Config) -> Optional[str]:
    """优先找便携版，再找系统安装版。"""
    cand = [
        cfg.ollama_dir / "ollama.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
    ]
    for p in cand:
        if p.exists():
            return str(p)
    w = which("ollama")
    return w


# ---------------------------------------------------------------------------
# 安装 / 运行
# ---------------------------------------------------------------------------

class Installer:
    def __init__(self, cfg: Config, log: Callable[[str], None],
                 progress: Callable[[int, int], None] | None = None):
        self.cfg = cfg
        self.log = log
        self.progress = progress
        self.dl = Downloader(cfg.work_dir / ".download-cache.json", log)
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    # ---- uv ----
    def install_uv(self) -> bool:
        if which("uv"):
            self.log("uv 已安装，跳过")
            return True
        self.log("下载 uv ……")
        zpath = self.cfg.tools_dir / "uv.zip"
        urls = [pre + UV_ZIP for pre in GITHUB_PREFIXES]
        res = self.dl.download("uv", urls, zpath, progress=self.progress,
                               should_stop=self._stop.is_set)
        if not res.ok:
            self.log(res.message)
            return False
        with zipfile.ZipFile(zpath) as z:
            z.extractall(self.cfg.tools_dir / "uv")
        self.log(f"uv 已解压到 {self.cfg.tools_dir / 'uv'}")
        exe = next((self.cfg.tools_dir / "uv").rglob("uv.exe"), None)
        if exe:
            self.log(f"uv 路径：{exe}")
            self.log("提示：本程序会自动用绝对路径调用 uv，无需改系统 PATH")
        return True

    def _uv_exe(self) -> Optional[str]:
        w = which("uv")
        if w:
            return w
        exe = next((self.cfg.tools_dir / "uv").rglob("uv.exe"), None)
        return str(exe) if exe else None

    # ---- lightrag ----
    def install_lightrag(self) -> bool:
        if which("lightrag-server"):
            self.log("lightrag-server 已存在，跳过（要升级请先卸载）")
            return True
        uv = self._uv_exe()
        if not uv:
            self.log("没有 uv，先安装 uv")
            if not self.install_uv():
                return False
            uv = self._uv_exe()
        if not uv:
            self.log("找不到 uv.exe")
            return False

        for mirror in PYPI_MIRRORS:
            if self._stop.is_set():
                return False
            self.log(f"用镜像安装 lightrag-hku[api]：{mirror}")
            rc, out = run_capture(
                [uv, "tool", "install", "lightrag-hku[api]",
                 "--index-url", mirror, "--default-index", mirror],
                timeout=1800, env={**os.environ, "UV_HTTP_TIMEOUT": "120"},
            )
            if rc == 0:
                self.log("LightRAG 安装完成")
                refresh_path()
                return True
            self.log(f"该镜像失败：{out[-500:]}")
        self.log("所有 PyPI 镜像都失败")
        return False

    # ---- ollama ----
    def install_ollama(self) -> bool:
        if find_ollama(self.cfg):
            self.log("Ollama 已安装，跳过")
            return True

        # 1) 便携版 zip
        name, url = OLLAMA_ASSETS[0]
        zpath = self.cfg.tools_dir / name
        urls = [pre + url for pre in GITHUB_PREFIXES]
        self.log("下载 Ollama 便携版（约 1.7GB，耗时取决于带宽）……")
        res = self.dl.download("ollama-zip", urls, zpath, progress=self.progress,
                               should_stop=self._stop.is_set, timeout=120)
        if res.ok:
            self.log("解压中 ……")
            try:
                with zipfile.ZipFile(zpath) as z:
                    z.extractall(self.cfg.ollama_dir)
                if find_ollama(self.cfg):
                    self.log("Ollama 便携版就绪")
                    return True
            except Exception as e:
                self.log(f"解压失败：{e}")

        # 2) 官方安装包（需要管理员，最后手段）
        self.log("便携版失败，改用官方安装包（会弹 UAC）……")
        name2, url2 = OLLAMA_ASSETS[1]
        epath = self.cfg.tools_dir / name2
        urls2 = [pre + url2 for pre in GITHUB_PREFIXES] + [
            "https://ollama.com/download/OllamaSetup.exe"]
        res = self.dl.download("ollama-setup", urls2, epath,
                               progress=self.progress, should_stop=self._stop.is_set,
                               timeout=120)
        if not res.ok:
            self.log(res.message)
            return False
        rc, out = run_capture([str(epath), "/S"], timeout=900)
        self.log(f"安装包返回码 {rc}")
        return find_ollama(self.cfg) is not None

    def start_ollama(self) -> bool:
        if _port_open("127.0.0.1", 11434):
            self.log("Ollama 已在运行")
            return True
        exe = find_ollama(self.cfg)
        if not exe:
            self.log("找不到 ollama.exe")
            return False
        env = os.environ.copy()
        override = self.cfg.ollama_models_override()
        if override:
            env["OLLAMA_MODELS"] = override
        else:
            env.pop("OLLAMA_MODELS", None)
        env["OLLAMA_KEEP_ALIVE"] = "-1"
        self.log("启动 Ollama ……")
        subprocess.Popen([exe, "serve"], env=env, creationflags=CREATE_NO_WINDOW,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(40):
            time.sleep(0.5)
            if _port_open("127.0.0.1", 11434):
                self.log("Ollama 已就绪")
                return True
        self.log("Ollama 启动超时")
        return False

    # ---- 向量模型 ----
    def download_embed_model(self, choice: str) -> bool:
        spec = GGUF_MODELS.get(choice)
        if not spec:
            self.log(f"未知模型：{choice}")
            return False
        exe = find_ollama(self.cfg)
        if not exe:
            self.log("需要先安装 Ollama")
            return False
        if not self.start_ollama():
            return False

        gguf = self.cfg.models_dir / spec["file"]
        self.log(f"下载 {spec['file']}（{human_size(spec['size'])}）……")
        res = self.dl.download(f"gguf:{spec['file']}", spec["urls"], gguf,
                               expected_size=spec["size"], progress=self.progress,
                               should_stop=self._stop.is_set, timeout=120)
        if not res.ok:
            self.log(res.message)
            return False

        modelfile = gguf.with_suffix(".Modelfile")
        modelfile.write_text(f"FROM ./{spec['file']}\n", "utf-8")
        env = os.environ.copy()
        override = self.cfg.ollama_models_override()
        if override:
            env["OLLAMA_MODELS"] = override
        else:
            env.pop("OLLAMA_MODELS", None)
        self.log("导入 Ollama ……")
        rc, out = run_capture(
            [exe, "create", spec["model_name"], "-f", str(modelfile)],
            timeout=1800, env=env, cwd=str(self.cfg.models_dir))
        if rc != 0:
            self.log(f"导入失败：{out[-500:]}")
            return False
        self.log(f"向量模型 {spec['model_name']} 就绪")
        return True


# ---------------------------------------------------------------------------
# 连通性测试
# ---------------------------------------------------------------------------

def test_llm(cfg: Config) -> tuple[bool, str]:
    if not cfg.llm_host or not cfg.llm_model:
        return False, "base_url 或模型名没填"
    if not cfg.llm_key or "REPLACE" in cfg.llm_key.upper():
        return False, "API Key 没填"
    url = cfg.llm_host.rstrip("/") + "/chat/completions"
    payload = {
        "model": cfg.llm_model,
        "messages": [{"role": "user", "content": EXTRACT_PROBE_PROMPT}],
        "temperature": 0.2,
        "stream": False,
    }
    t0 = time.time()
    try:
        resp = http_json(url, payload, cfg.llm_key, timeout=180)
    except RuntimeError as e:
        return False, str(e)
    try:
        text = resp["choices"][0]["message"]["content"]
    except (KeyError, IndexError):
        return False, f"返回结构异常：{json.dumps(resp)[:200]}"
    dt = time.time() - t0
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        obj = json.loads(cleaned)
    except json.JSONDecodeError:
        a, b = cleaned.find("{"), cleaned.rfind("}")
        try:
            obj = json.loads(cleaned[a:b + 1])
        except Exception:
            return False, f"模型返回的不是 JSON（前 120 字）：{text[:120]}"
    ents = obj.get("entities", [])
    rels = obj.get("relationships", [])
    if not ents:
        return False, "JSON 能解析但没有 entities，抽取能力可疑"
    usage = resp.get("usage", {}).get("total_tokens")
    zh = sum(1 for e in ents if re.search(r"[\u4e00-\u9fff]", e.get("description", "")))
    msg = (f"OK · {len(ents)} 实体 / {len(rels)} 关系 · {dt:.1f}s · {usage} tokens"
           f" · 中文描述 {zh}/{len(ents)}")
    if zh == 0:
        msg += "（建议把摘要语言设为 Chinese）"
    return True, msg


def test_embedding(cfg: Config) -> tuple[bool, str]:
    if not cfg.emb_host or not cfg.emb_model:
        return False, "向量服务地址或模型名没填"
    texts = ["产品评审会讨论了星火计划二期的排期",
             "会议上敲定了星火计划第二阶段的进度安排",
             "食堂今天中午供应红烧肉和青菜"]
    t0 = time.time()
    try:
        if cfg.emb_binding == "ollama":
            resp = http_json(cfg.emb_host.rstrip("/") + "/api/embed",
                             {"model": cfg.emb_model, "input": texts}, timeout=300)
            vecs = resp.get("embeddings") or []
        else:
            payload: dict = {"model": cfg.emb_model, "input": texts}
            if cfg.emb_send_dim == "true":
                payload["dimensions"] = cfg.emb_dim
            resp = http_json(cfg.emb_host.rstrip("/") + "/embeddings", payload,
                             cfg.emb_key, timeout=300)
            vecs = [d.get("embedding") for d in resp.get("data", [])]
    except RuntimeError as e:
        return False, str(e)
    if not vecs or not vecs[0]:
        return False, "接口没返回向量"
    dt = time.time() - t0
    dim = len(vecs[0])
    if cfg.emb_dim and dim != cfg.emb_dim:
        return False, f"维度不符：配置 {cfg.emb_dim}，实际 {dim}"
    close, far = cosine(vecs[0], vecs[1]), cosine(vecs[0], vecs[2])
    if close <= far:
        return False, f"语义异常：相似句 {close:.3f} 未高于无关句 {far:.3f}"
    return True, f"OK · {dim} 维 · {dt:.1f}s · 相似 {close:.3f} / 无关 {far:.3f}"


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    HAS_TK = True
except Exception:  # pragma: no cover
    HAS_TK = False


class App:
    """图形界面。所有耗时操作走线程，结果回到队列由主线程消费。"""

    def __init__(self, root: "tk.Tk", cfg: Config):
        self.root = root
        self.cfg = cfg
        self.q: queue.Queue = queue.Queue()
        self.server_proc: Optional[subprocess.Popen] = None
        self.installer: Optional[Installer] = None
        self.health_thread: Optional[threading.Thread] = None

        root.title(f"{APP_NAME} v{APP_VER}")
        root.geometry(f"{px(1060)}x{px(840)}")
        root.minsize(px(940), px(720))

        self._build_header()
        # 先占住底部：日志和进度条用 side=bottom，保证不会被笔记本内容挤出窗口
        self._build_bottom()
        self._build_notebook()
        self._pump()

        self.refresh_checks()
        self.refresh_status()

    # ---------------- 布局 ----------------
    def _build_header(self) -> None:
        frm = ttk.Frame(self.root, padding=(12, 10, 12, 4))
        frm.pack(fill="x")

        ttk.Label(frm, text=APP_NAME,
                  font=("Microsoft YaHei UI", 15, "bold")).grid(row=0, column=0, sticky="w")
        self.lbl_status = ttk.Label(frm, text="● 检查中", foreground="#888")
        self.lbl_status.grid(row=0, column=1, padx=(14, 0), sticky="w")

        ttk.Label(frm, text="工作目录：").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.var_dir = tk.StringVar(value=str(self.cfg.work_dir))
        ent = ttk.Entry(frm, textvariable=self.var_dir, width=62)
        ent.grid(row=1, column=1, sticky="w", padx=(0, 6), pady=(8, 0))
        ttk.Button(frm, text="浏览…", width=8,
                   command=self.choose_dir).grid(row=1, column=2, pady=(8, 0))
        ttk.Button(frm, text="打开", width=8,
                   command=lambda: open_in_explorer(self.cfg.work_dir)
                   ).grid(row=1, column=3, padx=(6, 0), pady=(8, 0))
        frm.columnconfigure(1, weight=1)

    def _build_notebook(self) -> None:
        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=12, pady=6)
        self.tab_check = ttk.Frame(self.nb, padding=10)
        self.tab_install = ttk.Frame(self.nb, padding=10)
        self.tab_model = ttk.Frame(self.nb, padding=10)
        self.tab_run = ttk.Frame(self.nb, padding=10)
        self.tab_gear = ttk.Frame(self.nb, padding=10)
        self.nb.add(self.tab_check, text="① 环境检测")
        self.nb.add(self.tab_install, text="② 安装部署")
        self.nb.add(self.tab_model, text="③ 模型配置")
        self.nb.add(self.tab_run, text="④ 启动运行")
        self.nb.add(self.tab_gear, text="⑤ 高级/维护")
        self._build_tab_check()
        self._build_tab_install()
        self._build_tab_model()
        self._build_tab_run()
        self._build_tab_gear()

    def _build_bottom(self) -> None:
        """底部区：进度条在最下，日志在其上。两者都用 side=bottom 先占位，
        这样中间的笔记本不管内容多高都不会把它们挤出窗口。"""
        bar = ttk.Frame(self.root, padding=(12, 0, 12, 8))
        bar.pack(side="bottom", fill="x")
        self.pb = ttk.Progressbar(bar, mode="determinate", maximum=100)
        self.pb.pack(side="left", fill="x", expand=True)
        self.lbl_prog = ttk.Label(bar, text="", width=24, anchor="e")
        self.lbl_prog.pack(side="right", padx=(8, 0))

        frm = ttk.LabelFrame(self.root, text="日志", padding=6)
        frm.pack(side="bottom", fill="x", padx=12, pady=(0, 6))
        self.txt_log = tk.Text(frm, height=8, wrap="none", state="disabled",
                               font=("Consolas", 9), background="#1f1f1f",
                               foreground="#d6d6d6", insertbackground="#d6d6d6")
        sb = ttk.Scrollbar(frm, orient="vertical", command=self.txt_log.yview)
        self.txt_log.configure(yscrollcommand=sb.set)
        self.txt_log.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    # ---------------- ① 环境检测 ----------------
    def _build_tab_check(self) -> None:
        t = self.tab_check
        top = ttk.Frame(t)
        top.pack(fill="x")
        ttk.Button(top, text="重新检测", command=self.refresh_checks).pack(side="left")
        ttk.Label(top, text="  绿色 = 就绪，红色 = 需要处理",
                  foreground="#666").pack(side="left")

        # 表格放进独立容器，容器内统一用 grid（父容器 t 一直是 pack，不能混用）
        wrap = ttk.Frame(t)
        wrap.pack(fill="both", expand=True, pady=(8, 0))

        cols = ("检查项", "状态", "详情", "建议")
        self.tree = ttk.Treeview(wrap, columns=cols, show="headings", height=12)
        for c, w, st in zip(cols, (140, 58, 420, 296), (False, False, True, False)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=px(w), minwidth=px(w // 2), anchor="w", stretch=st)
        self.tree.tag_configure("ok", foreground="#177245")
        self.tree.tag_configure("bad", foreground="#b3261e")

        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(wrap, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)

    def refresh_checks(self) -> None:
        def work() -> None:
            items = diagnose(self.cfg)
            self.q.put(("checks", items))
        self.log("开始环境检测 ……")
        threading.Thread(target=work, daemon=True).start()

    # ---------------- ② 安装部署 ----------------
    def _build_tab_install(self) -> None:
        t = self.tab_install
        box = ttk.LabelFrame(t, text="按顺序点即可，已装的会自动跳过", padding=10)
        box.pack(fill="x")

        self.btn_uv = ttk.Button(box, text="1. 安装 uv（包管理器）",
                                 command=lambda: self._install("uv"))
        self.btn_lr = ttk.Button(box, text="2. 安装 LightRAG",
                                 command=lambda: self._install("lightrag"))
        self.btn_ol = ttk.Button(box, text="3. 安装 Ollama（便携版，约 1.7GB）",
                                 command=lambda: self._install("ollama"))
        for i, b in enumerate((self.btn_uv, self.btn_lr, self.btn_ol)):
            b.grid(row=i, column=0, sticky="w", pady=4, padx=(0, 10))

        ttk.Separator(box, orient="horizontal").grid(
            row=3, column=0, columnspan=3, sticky="ew", pady=8)

        ttk.Label(box, text="4. 下载向量模型").grid(row=4, column=0, sticky="w")
        self.var_gguf = tk.StringVar(value=list(GGUF_MODELS)[0])
        cb = ttk.Combobox(box, textvariable=self.var_gguf, width=46, state="readonly",
                          values=list(GGUF_MODELS))
        cb.grid(row=4, column=1, sticky="w", pady=4)
        self.btn_gguf = ttk.Button(box, text="下载并导入",
                                   command=lambda: self._install("gguf"))
        self.btn_gguf.grid(row=4, column=2, sticky="w", padx=8)

        self.btn_olstart = ttk.Button(box, text="启动 Ollama",
                                      command=lambda: self._install("ollama-start"))
        self.btn_olstart.grid(row=5, column=2, sticky="w", padx=8)

        self.btn_cancel = ttk.Button(box, text="取消当前任务",
                                     command=self._cancel_install, state="disabled")
        self.btn_cancel.grid(row=6, column=0, sticky="w", pady=(10, 0))

        tip = ("说明：全部离线资产都会落到「工作目录」里（tools/ 与 models/），"
               "不写系统目录、不需要管理员权限。\n"
               "Ollama 用便携 zip；如果下载失败会自动回退到官方安装包。\n"
               "向量模型从 hf-mirror / ModelScope / HuggingFace 三选一，失败自动换源。")
        ttk.Label(t, text=tip, justify="left", foreground="#555").pack(
            anchor="w", pady=(10, 0))

    def _install(self, kind: str) -> None:
        self._set_install_buttons(False)
        self.installer = Installer(self.cfg, self.log, self.set_progress)

        def work() -> None:
            ok = False
            try:
                inst = self.installer
                assert inst is not None
                if kind == "uv":
                    ok = inst.install_uv()
                elif kind == "lightrag":
                    ok = inst.install_lightrag()
                elif kind == "ollama":
                    ok = inst.install_ollama()
                elif kind == "ollama-start":
                    ok = inst.start_ollama()
                elif kind == "gguf":
                    ok = inst.download_embed_model(self.var_gguf.get())
            except Exception:
                self.log("异常：\n" + traceback.format_exc())
            finally:
                self.q.put(("done", (kind, ok)))

        threading.Thread(target=work, daemon=True).start()

    def _cancel_install(self) -> None:
        if self.installer:
            self.installer.stop()
            self.log("已请求取消 ……")

    def _set_install_buttons(self, enabled: bool) -> None:
        st = "normal" if enabled else "disabled"
        for b in (self.btn_uv, self.btn_lr, self.btn_ol, self.btn_gguf, self.btn_olstart):
            b.configure(state=st)
        self.btn_cancel.configure(state="disabled" if enabled else "normal")

    # ---------------- ③ 模型配置 ----------------
    def _build_tab_model(self) -> None:
        t = self.tab_model
        pad = {"padx": 6, "pady": 4}

        # --- LLM ---
        g1 = ttk.LabelFrame(t, text="大模型（抽取 + 问答）", padding=10)
        g1.pack(fill="x")

        ttk.Label(g1, text="服务商").grid(row=0, column=0, sticky="w", **pad)
        self.var_llm_preset = tk.StringVar(value=list(LLM_PRESETS)[0])
        cb = ttk.Combobox(g1, textvariable=self.var_llm_preset, width=32,
                          state="readonly", values=list(LLM_PRESETS))
        cb.grid(row=0, column=1, sticky="w", **pad)
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_llm_preset())

        ttk.Label(g1, text="模型").grid(row=0, column=2, sticky="e", **pad)
        self.var_llm_model = tk.StringVar(value=self.cfg.llm_model)
        self.cb_llm_model = ttk.Combobox(g1, textvariable=self.var_llm_model, width=26)
        self.cb_llm_model.grid(row=0, column=3, sticky="w", **pad)

        ttk.Label(g1, text="Base URL").grid(row=1, column=0, sticky="w", **pad)
        self.var_llm_host = tk.StringVar(value=self.cfg.llm_host)
        ttk.Entry(g1, textvariable=self.var_llm_host, width=42).grid(
            row=1, column=1, columnspan=3, sticky="w", **pad)

        ttk.Label(g1, text="API Key").grid(row=2, column=0, sticky="w", **pad)
        self.var_llm_key = tk.StringVar(value=self.cfg.llm_key)
        ttk.Entry(g1, textvariable=self.var_llm_key, width=42, show="•").grid(
            row=2, column=1, columnspan=2, sticky="w", **pad)
        ttk.Button(g1, text="测试", width=8,
                   command=self.on_test_llm).grid(row=2, column=3, sticky="w", **pad)

        self.lbl_llm_note = ttk.Label(g1, text="", foreground="#555", wraplength=680,
                                      justify="left")
        self.lbl_llm_note.grid(row=3, column=0, columnspan=4, sticky="w", **pad)
        self.lbl_llm_test = ttk.Label(g1, text="", wraplength=680, justify="left")
        self.lbl_llm_test.grid(row=4, column=0, columnspan=4, sticky="w", **pad)

        # --- Embedding ---
        g2 = ttk.LabelFrame(t, text="向量模型（建库必需，DeepSeek 不提供 embedding）",
                            padding=10)
        g2.pack(fill="x", pady=(10, 0))

        ttk.Label(g2, text="来源").grid(row=0, column=0, sticky="w", **pad)
        self.var_emb_preset = tk.StringVar(value=list(EMBED_PRESETS)[0])
        cb2 = ttk.Combobox(g2, textvariable=self.var_emb_preset, width=40,
                           state="readonly", values=list(EMBED_PRESETS))
        cb2.grid(row=0, column=1, sticky="w", **pad)
        cb2.bind("<<ComboboxSelected>>", lambda e: self.on_emb_preset())

        ttk.Label(g2, text="模型名").grid(row=0, column=2, sticky="e", **pad)
        self.var_emb_model = tk.StringVar(value=self.cfg.emb_model)
        ttk.Entry(g2, textvariable=self.var_emb_model, width=22).grid(
            row=0, column=3, sticky="w", **pad)

        ttk.Label(g2, text="维度").grid(row=1, column=0, sticky="w", **pad)
        self.var_emb_dim = tk.StringVar(value=str(self.cfg.emb_dim))
        ttk.Entry(g2, textvariable=self.var_emb_dim, width=10).grid(
            row=1, column=1, sticky="w", **pad)

        ttk.Label(g2, text="服务地址").grid(row=1, column=2, sticky="e", **pad)
        self.var_emb_host = tk.StringVar(value=self.cfg.emb_host)
        ttk.Entry(g2, textvariable=self.var_emb_host, width=34).grid(
            row=1, column=3, sticky="w", **pad)

        ttk.Label(g2, text="API Key").grid(row=2, column=0, sticky="w", **pad)
        self.var_emb_key = tk.StringVar(value=self.cfg.emb_key)
        ttk.Entry(g2, textvariable=self.var_emb_key, width=34, show="•").grid(
            row=2, column=1, columnspan=2, sticky="w", **pad)
        ttk.Button(g2, text="测试", width=8,
                   command=self.on_test_emb).grid(row=2, column=3, sticky="w", **pad)

        self.lbl_emb_test = ttk.Label(g2, text="", wraplength=680, justify="left")
        self.lbl_emb_test.grid(row=3, column=0, columnspan=4, sticky="w", **pad)

        # --- Rerank + 语言 ---
        g3 = ttk.LabelFrame(t, text="重排与语言", padding=10)
        g3.pack(fill="x", pady=(10, 0))

        ttk.Label(g3, text="Rerank").grid(row=0, column=0, sticky="w", **pad)
        self.var_rerank = tk.StringVar(value=list(RERANK_PRESETS)[0])
        cb3 = ttk.Combobox(g3, textvariable=self.var_rerank, width=26,
                           state="readonly", values=list(RERANK_PRESETS))
        cb3.grid(row=0, column=1, sticky="w", **pad)
        cb3.bind("<<ComboboxSelected>>", lambda e: self.on_rerank_preset())

        ttk.Label(g3, text="摘要语言").grid(row=0, column=2, sticky="e", **pad)
        self.var_lang = tk.StringVar(value=self.cfg.summary_language)
        ttk.Combobox(g3, textvariable=self.var_lang, width=14, state="readonly",
                     values=["Chinese", "English"]).grid(row=0, column=3,
                                                         sticky="w", **pad)

        ttk.Label(g3, text="分块大小").grid(row=1, column=0, sticky="w", **pad)
        self.var_chunk = tk.StringVar(value=str(self.cfg.chunk_size))
        ttk.Entry(g3, textvariable=self.var_chunk, width=10).grid(
            row=1, column=1, sticky="w", **pad)

        ttk.Label(g3, text="重叠").grid(row=1, column=2, sticky="e", **pad)
        self.var_ovl = tk.StringVar(value=str(self.cfg.chunk_overlap))
        ttk.Entry(g3, textvariable=self.var_ovl, width=10).grid(
            row=1, column=3, sticky="w", **pad)

        # --- 保存 ---
        bar = ttk.Frame(t)
        bar.pack(fill="x", pady=(12, 0))
        ttk.Button(bar, text="保存配置", command=self.on_save,
                   width=16).pack(side="left")
        ttk.Button(bar, text="保存并测试全部", command=self.on_save_test_all,
                   width=18).pack(side="left", padx=8)
        self.lbl_save = ttk.Label(bar, text="", foreground="#177245")
        self.lbl_save.pack(side="left", padx=10)

        self.on_llm_preset(initial=True)

    def on_llm_preset(self, initial: bool = False) -> None:
        p = LLM_PRESETS[self.var_llm_preset.get()]
        self.cb_llm_model.configure(values=p["models"])
        if not initial:
            if p["models"]:
                self.var_llm_model.set(p["models"][0])
            if p["base"]:
                self.var_llm_host.set(p["base"])
        self.lbl_llm_note.configure(
            text=f"{p['note']}　取 key：{p['key_url']}" if p["key_url"] else p["note"])

    def on_emb_preset(self) -> None:
        p = EMBED_PRESETS[self.var_emb_preset.get()]
        self.var_emb_model.set(p["model"])
        self.var_emb_dim.set(str(p["dim"]))
        self.var_emb_host.set(p["host"])
        if p["local"]:
            self.var_emb_key.set("")

    def on_rerank_preset(self) -> None:
        pass  # 重排只需选类型，其余字段在保存时按预设补齐

    def collect(self) -> Config:
        c = self.cfg
        c.work_dir = Path(self.var_dir.get()).expanduser()
        c.llm_binding = LLM_PRESETS[self.var_llm_preset.get()]["binding"]
        c.llm_model = self.var_llm_model.get().strip()
        c.llm_host = self.var_llm_host.get().strip()
        c.llm_key = self.var_llm_key.get().strip()
        c.emb_binding = EMBED_PRESETS[self.var_emb_preset.get()]["binding"]
        c.emb_model = self.var_emb_model.get().strip()
        c.emb_host = self.var_emb_host.get().strip()
        c.emb_key = self.var_emb_key.get().strip()
        try:
            c.emb_dim = int(self.var_emb_dim.get())
        except ValueError:
            c.emb_dim = 1024
        c.emb_send_dim = EMBED_PRESETS[self.var_emb_preset.get()]["send_dim"]
        rp = RERANK_PRESETS[self.var_rerank.get()]
        c.rerank_binding = rp["binding"]
        if rp["binding"] != "null":
            c.rerank_model = rp["model"]
            c.rerank_host = rp["host"]
            c.rerank_key = c.emb_key or c.llm_key
        c.summary_language = self.var_lang.get()
        try:
            c.chunk_size = int(self.var_chunk.get())
        except ValueError:
            c.chunk_size = 1200
        try:
            c.chunk_overlap = int(self.var_ovl.get())
        except ValueError:
            c.chunk_overlap = 100
        return c

    def on_save(self) -> None:
        try:
            cfg = self.collect()
            path = cfg.save()
            self.cfg = cfg
            self.lbl_save.configure(text=f"已保存：{path}")
            self.log(f"配置已写入 {path}")
            self.refresh_checks()
        except Exception as e:
            messagebox.showerror(APP_NAME, f"保存失败：{e}")

    def on_save_test_all(self) -> None:
        self.on_save()
        self.on_test_llm()
        self.on_test_emb()

    def on_test_llm(self) -> None:
        cfg = self.collect()
        self.lbl_llm_test.configure(text="测试中 ……", foreground="#666")

        def work() -> None:
            ok, msg = test_llm(cfg)
            self.q.put(("llm_test", (ok, msg)))

        threading.Thread(target=work, daemon=True).start()

    def on_test_emb(self) -> None:
        cfg = self.collect()
        self.lbl_emb_test.configure(text="测试中 ……", foreground="#666")

        def work() -> None:
            ok, msg = test_embedding(cfg)
            self.q.put(("emb_test", (ok, msg)))

        threading.Thread(target=work, daemon=True).start()

    # ---------------- ④ 启动运行 ----------------
    def _build_tab_run(self) -> None:
        t = self.tab_run
        bar = ttk.Frame(t)
        bar.pack(fill="x")

        self.btn_start = ttk.Button(bar, text="启动服务", width=14,
                                    command=self.on_start)
        self.btn_start.pack(side="left")
        self.btn_stop = ttk.Button(bar, text="停止服务", width=14, command=self.on_stop,
                                   state="disabled")
        self.btn_stop.pack(side="left", padx=8)
        ttk.Button(bar, text="打开 WebUI", width=14,
                   command=lambda: self.open_url(f"http://127.0.0.1:{SERVER_PORT}/webui/")
                   ).pack(side="left")
        ttk.Button(bar, text="打开日志文件", width=14,
                   command=lambda: open_in_explorer(self.cfg.log_dir)).pack(
            side="left", padx=8)

        self.lbl_run = ttk.Label(t, text="未启动", font=("Microsoft YaHei UI", 11))
        self.lbl_run.pack(anchor="w", pady=(14, 4))

        self.txt_health = tk.Text(t, height=16, wrap="word", font=("Consolas", 9),
                                  state="disabled")
        self.txt_health.pack(fill="both", expand=True, pady=(6, 0))

        ttk.Label(
            t,
            text=("提示：服务默认监听 0.0.0.0:9621 且无鉴权。资料敏感的话，"
                  "建议在「高级/维护」里把监听地址改成 127.0.0.1，或设置访问密钥。"),
            foreground="#b3261e", wraplength=900, justify="left",
        ).pack(anchor="w", pady=(8, 0))

    def refresh_status(self) -> None:
        try:
            h = http_json(f"http://127.0.0.1:{SERVER_PORT}/health", timeout=2)
            ok = h.get("status") == "healthy"
            ver = h.get("core_version", "?")
            self.lbl_status.configure(
                text=f"● 服务运行中 v{ver}" if ok else "● 异常",
                foreground="#177245" if ok else "#b3261e")
            self._set_health_text(json.dumps(h, ensure_ascii=False, indent=2)[:4000])
        except Exception:
            self.lbl_status.configure(text="● 服务未运行", foreground="#b3261e")
            self._set_health_text("服务未运行。到「④ 启动运行」点「启动服务」。")

    def _set_health_text(self, s: str) -> None:
        self.txt_health.configure(state="normal")
        self.txt_health.delete("1.0", "end")
        self.txt_health.insert("1.0", s)
        self.txt_health.configure(state="disabled")

    def on_start(self) -> None:
        if _port_open("127.0.0.1", SERVER_PORT):
            self.log("端口已占用，可能已有实例在跑")
            self.open_url(f"http://127.0.0.1:{SERVER_PORT}/webui/")
            return
        if not which("lightrag-server"):
            messagebox.showwarning(APP_NAME, "还没装 LightRAG，请先到「② 安装部署」安装")
            return
        refresh_path()
        server_exe = which("lightrag-server")
        if not server_exe:
            messagebox.showwarning(APP_NAME, "还是找不到 lightrag-server，试重点一次，或重启本程序")
            return
        if self.cfg.emb_binding == "ollama" and not _port_open("127.0.0.1", 11434):
            self.log("Ollama 没启动，先拉起 ……")
            inst = Installer(self.cfg, self.log)
            if not inst.start_ollama():
                messagebox.showerror(APP_NAME, "Ollama 启动失败")
                return

        self.cfg.log_dir.mkdir(parents=True, exist_ok=True)
        logfile = self.cfg.log_dir / "server.log"
        env = self.cfg.server_env()

        self.log(f"启动服务，日志：{logfile}")
        try:
            with open(logfile, "ab") as f:
                self.server_proc = subprocess.Popen(
                    [server_exe, "--host", "0.0.0.0", "--port",
                     str(SERVER_PORT), "--log-level", "INFO"],
                    cwd=str(self.cfg.work_dir), env=env,
                    stdout=f, stderr=subprocess.STDOUT,
                    creationflags=CREATE_NO_WINDOW,
                )
        except Exception as e:
            messagebox.showerror(APP_NAME, f"启动失败：{e}")
            return

        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.lbl_run.configure(text="启动中 ……")
        self._wait_health()

    def _wait_health(self) -> None:
        def work() -> None:
            for _ in range(60):
                time.sleep(1)
                try:
                    http_json(f"http://127.0.0.1:{SERVER_PORT}/health", timeout=2)
                    self.q.put(("started", True))
                    return
                except Exception:
                    if self.server_proc and self.server_proc.poll() is not None:
                        self.q.put(("started", False))
                        return
            self.q.put(("started", False))

        threading.Thread(target=work, daemon=True).start()

    def on_stop(self) -> None:
        p = self.server_proc
        if not p:
            self.log("没有本程序启动的实例")
            return
        self.log("正在停止服务 ……")
        try:
            if is_windows():
                run_capture(["taskkill", "/T", "/F", "/PID", str(p.pid)], timeout=20)
            else:
                p.terminate()
        except Exception as e:
            self.log(f"停止失败：{e}")
        self.server_proc = None
        self.btn_start.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        self.lbl_run.configure(text="已停止")
        self.refresh_status()

    def open_url(self, url: str) -> None:
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass

    # ---------------- ⑤ 高级 / 维护 ----------------
    def _build_tab_gear(self) -> None:
        t = self.tab_gear

        g1 = ttk.LabelFrame(t, text="维护操作", padding=10)
        g1.pack(fill="x")
        ttk.Button(g1, text="跑模型自检",
                   command=lambda: self._run_script("check")).grid(row=0, column=0,
                                                                   sticky="w", pady=4)
        ttk.Button(g1, text="重建向量库（换向量模型后用）",
                   command=lambda: self._run_script("rebuild")).grid(
            row=0, column=1, sticky="w", padx=10, pady=4)
        ttk.Button(g1, text="导出诊断报告",
                   command=self.on_export_diag).grid(row=0, column=2, sticky="w", pady=4)
        ttk.Button(g1, text="清空知识库（危险，先备份）",
                   command=self.on_wipe).grid(row=1, column=0, sticky="w", pady=4)

        g2 = ttk.LabelFrame(t, text="生成启动脚本 / 环境包", padding=10)
        g2.pack(fill="x", pady=(10, 0))
        ttk.Button(g2, text="生成 start-lightrag.bat",
                   command=self.on_write_launcher).grid(row=0, column=0, sticky="w")
        ttk.Label(g2, text="给不想开 GUI 的同事用，双击即可启动",
                  foreground="#555").grid(row=0, column=1, sticky="w", padx=10)

        g3 = ttk.LabelFrame(t, text="安全", padding=10)
        g3.pack(fill="x", pady=(10, 0))
        ttk.Label(g3, text="监听地址").grid(row=0, column=0, sticky="w")
        self.var_bind = tk.StringVar(value="0.0.0.0")
        ttk.Combobox(g3, textvariable=self.var_bind, width=16, state="readonly",
                     values=["0.0.0.0", "127.0.0.1"]).grid(row=0, column=1, sticky="w",
                                                          padx=8)
        ttk.Label(g3, text="127.0.0.1 = 只有本机能访问，更安全",
                  foreground="#555").grid(row=0, column=2, sticky="w")

    def _run_script(self, kind: str) -> None:
        if kind == "rebuild":
            exe = which("lightrag-rebuild-vdb")
            if not exe:
                messagebox.showwarning(APP_NAME, "找不到 lightrag-rebuild-vdb，请先安装 LightRAG")
                return
            self.log("重建向量库：请在命令行运行")
            self.log(f'  "{exe}" --workspace ""')
            self.log("  然后在弹出的菜单里选 [4] 重建全部向量（不删文档）")
            messagebox.showinfo(
                APP_NAME,
                "重建向量库是交互式命令，需要你在终端里操作：\n\n"
                f'  "{exe}" --workspace ""\n\n'
                "选 [4] = 重建全部向量存储（换向量模型后必须做一次）。\n"
                "它不会删除文档，只是重新算向量。")
            return

        # 自检：直接在进程内跑，不依赖外部 .py（打包成 exe 后 sys.executable 是 exe 本身）
        def work() -> None:
            self.log("=" * 50)
            self.log("开始自检 ……")
            try:
                cfg = self.cfg
                for it in diagnose(cfg):
                    self.log(f"[{'OK ' if it.ok else 'BAD'}] {it.name}: {it.detail}"
                             + (f"  → {it.hint}" if it.hint else ""))
                self.log("-" * 50)
                ok, msg = test_llm(cfg)
                self.log(("LLM   PASS: " if ok else "LLM   FAIL: ") + msg)
                ok2, msg2 = test_embedding(cfg)
                self.log(("向量  PASS: " if ok2 else "向量  FAIL: ") + msg2)
                self.log("=" * 50)
                self.q.put(("script", ok and ok2))
            except Exception:
                self.log(traceback.format_exc())
                self.q.put(("script", False))

        threading.Thread(target=work, daemon=True).start()

    def on_export_diag(self) -> None:
        def work() -> None:
            try:
                items = diagnose(self.cfg)
                path = self.cfg.log_dir / f"diag-{time.strftime('%Y%m%d-%H%M%S')}.txt"
                self.cfg.log_dir.mkdir(parents=True, exist_ok=True)
                lines = [f"{APP_NAME} v{APP_VER} 诊断报告",
                         f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
                         f"系统：{platform.platform()}",
                         f"Python：{sys.version.split()[0]}",
                         f"工作目录：{self.cfg.work_dir}", ""]
                for it in items:
                    lines.append(f"[{'OK ' if it.ok else 'BAD'}] {it.name}: "
                                 f"{it.detail}" + (f" → {it.hint}" if it.hint else ""))
                lines += ["", "配置内容：", self.cfg.to_env()]
                path.write_text("\n".join(lines), "utf-8")
                self.q.put(("diag", path))
            except Exception:
                self.log(traceback.format_exc())

        threading.Thread(target=work, daemon=True).start()

    def on_wipe(self) -> None:
        if not messagebox.askyesno(APP_NAME,
                                   "确认清空 rag_storage？\n会先自动备份成 "
                                   "rag_storage.backup-<时间戳>。\n原文在 inputs/ 里不会动。"):
            return
        sd = self.cfg.storage_dir
        if not sd.exists():
            messagebox.showinfo(APP_NAME, "还没有知识库数据")
            return
        try:
            backup = sd.with_name(f"rag_storage.backup-{time.strftime('%Y%m%d-%H%M%S')}")
            shutil.copytree(sd, backup)
            for item in sd.iterdir():
                if item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
                else:
                    item.unlink(missing_ok=True)
            self.log(f"已备份到 {backup}，并清空知识库")
            self.refresh_checks()
        except Exception as e:
            messagebox.showerror(APP_NAME, f"清空失败：{e}")

    def on_write_launcher(self) -> None:
        bat = self.cfg.work_dir / "start-lightrag.bat"
        content = f"""@echo off
setlocal
cd /d "%~dp0"
for /f "usebackq eol=# tokens=1,* delims==" %%a in ("{ENV_FILENAME}") do (
  if not "%%~a"=="" set "%%~a=%%~b"
)
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "OLLAMA_KEEP_ALIVE=-1"
set "OLLAMA_MODELS=%~dp0models\\ollama"
lightrag-server --host {self.var_bind.get()} --port {SERVER_PORT} --log-level INFO
echo.
echo server exited: %ERRORLEVEL%
pause
"""
        bat.write_text(content.replace("\n", "\r\n"), "ascii")
        self.log(f"已生成 {bat}")
        messagebox.showinfo(APP_NAME, f"已生成：\n{bat}")

    # ---------------- 日志 / 队列 ----------------
    def log(self, msg: str) -> None:
        self.q.put(("log", msg))

    def set_progress(self, done: int, total: int) -> None:
        self.q.put(("progress", (done, total)))

    def _append_log(self, msg: str) -> None:
        self.txt_log.configure(state="normal")
        self.txt_log.insert("end", msg.rstrip() + "\n")
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")

    def _pump(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "progress":
                    done, total = payload
                    if total:
                        pct = done * 100 / total
                        self.pb.configure(value=pct)
                        self.lbl_prog.configure(
                            text=f"{human_size(done)} / {human_size(total)}  {pct:.0f}%")
                    else:
                        self.pb.configure(value=0)
                        self.lbl_prog.configure(text=human_size(done))
                elif kind == "checks":
                    self._fill_checks(payload)
                elif kind == "done":
                    task, ok = payload
                    self._set_install_buttons(True)
                    self.pb.configure(value=0)
                    self.lbl_prog.configure(text="")
                    self.log(f"任务 {task} {'完成' if ok else '失败'}")
                    self.refresh_checks()
                elif kind == "llm_test":
                    ok, msg = payload
                    self.lbl_llm_test.configure(
                        text=("✔ " if ok else "✘ ") + msg,
                        foreground="#177245" if ok else "#b3261e")
                    self.log(("LLM 测试通过：" if ok else "LLM 测试失败：") + msg)
                elif kind == "emb_test":
                    ok, msg = payload
                    self.lbl_emb_test.configure(
                        text=("✔ " if ok else "✘ ") + msg,
                        foreground="#177245" if ok else "#b3261e")
                    self.log(("向量测试通过：" if ok else "向量测试失败：") + msg)
                elif kind == "started":
                    if payload:
                        self.lbl_run.configure(text="运行中 · http://127.0.0.1:9621/webui/")
                        self.log("服务已就绪")
                        self.refresh_status()
                        self.open_url(f"http://127.0.0.1:{SERVER_PORT}/webui/")
                    else:
                        self.lbl_run.configure(text="启动失败，看日志文件")
                        self.btn_start.configure(state="normal")
                        self.btn_stop.configure(state="disabled")
                elif kind == "diag":
                    self.log(f"诊断报告：{payload}")
                    open_in_explorer(Path(payload))
                elif kind == "script":
                    self.log("脚本执行完成" if payload else "脚本执行失败")
        except queue.Empty:
            pass
        self.root.after(150, self._pump)

    def _fill_checks(self, items: list[CheckItem]) -> None:
        for row in self.tree.get_children():
            self.tree.delete(row)
        for it in items:
            self.tree.insert("", "end",
                             values=(it.name, "就绪" if it.ok else "待处理",
                                     it.detail, it.hint),
                             tags=("ok" if it.ok else "bad",))
        bad = sum(1 for i in items if not i.ok)
        self.log(f"环境检测完成：{len(items) - bad}/{len(items)} 项就绪")

    def choose_dir(self) -> None:
        d = filedialog.askdirectory(initialdir=str(self.cfg.work_dir))
        if d:
            self.var_dir.set(d)
            self.cfg = Config.load_or_default(Path(d))
            self.refresh_checks()


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def default_work_dir() -> Path:
    """已有配置就用现成的，否则新建一个独立目录。"""
    home = Path.home()
    for cand in (home, home / "LightRAG-KB"):
        if (cand / ENV_FILENAME).exists():
            return cand
    return home / "LightRAG-KB"


def selftest() -> int:
    work = default_work_dir()
    cfg = Config.load_or_default(work)
    print(f"{APP_NAME} v{APP_VER} 自检")
    print(f"工作目录：{cfg.work_dir}")
    print(f"配置文件：{cfg.env_path}  存在={cfg.env_path.exists()}")
    print("-" * 60)
    items = diagnose(cfg)
    for it in items:
        print(f"[{'OK ' if it.ok else 'BAD'}] {it.name:<26} {it.detail}"
              + (f"  → {it.hint}" if it.hint else ""))
    bad = sum(1 for i in items if not i.ok)
    print("-" * 60)
    print(f"{len(items) - bad}/{len(items)} 项就绪")

    print("\n下载源探测（GET + Range，与真实下载一致）：")
    for label, urls in (("uv", [p + UV_ZIP for p in GITHUB_PREFIXES][:2]),):
        for u in urls:
            try:
                req = urllib.request.Request(u, headers={"Range": "bytes=0-0",
                                                         "User-Agent": f"LRM/{APP_VER}"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    print(f"  [{r.status}] {u}")
            except Exception as e:
                print(f"  [ERR] {u} ({type(e).__name__})")
    return 0 if bad == 0 else 1


def main() -> int:
    # 控制台模式下强制 UTF-8，避免 GBK 代码页把中文打成乱码
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

    if "--selftest" in sys.argv:
        return selftest()
    if not HAS_TK:
        print("当前环境没有 tkinter，无法启动图形界面。")
        print("（这是 Windows 官方 Python 的标配；若用精简发行版请另装。）")
        return 2

    work = default_work_dir()
    cfg = Config.load_or_default(work)
    refresh_path()

    global SCALE
    SCALE = enable_dpi_awareness()

    root = tk.Tk()
    try:
        # 让 Tk 的“点”按实际 DPI 换算，字体才不会在 150% 屏上发虚/过小
        root.tk.call("tk", "scaling", SCALE * 96.0 / 72.0)
    except Exception:
        pass
    try:
        style = ttk.Style()
        if "vista" in style.theme_names():
            style.theme_use("vista")
    except Exception:
        pass
    app = App(root, cfg)

    # 便于验证/演示：--tab 0..4 启动后直接切到指定标签页
    for i, a in enumerate(sys.argv):
        if a == "--tab" and i + 1 < len(sys.argv):
            try:
                tabs = app.nb.tabs()
                idx = int(sys.argv[i + 1])
                if 0 <= idx < len(tabs):
                    app.nb.select(tabs[idx])
            except Exception:
                pass

    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
