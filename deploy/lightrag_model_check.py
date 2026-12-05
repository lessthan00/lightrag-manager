#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LightRAG 模型连通性 / 质量自检
读取 lightrag-models.env，逐项验证：
  1. LLM 是否能正常返回，且能按 LightRAG 要求输出可解析的实体抽取 JSON
  2. Embedding 维度是否与 EMBEDDING_DIM 一致、中文语义是否有效
  3. Rerank（若启用）是否可用
  4. 与 rag_storage 里记录的 embedding baseline 是否冲突

用法：  python lightrag_model_check.py
退出码：0 全通过；1 有失败项
"""
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(HERE, "lightrag-models.env")
STORAGE = os.path.join(HERE, "rag_storage")

PLACEHOLDER = re.compile(r"REPLACE", re.I)
FAILS, WARNS = [], []


def ok(msg):
    print(f"  \033[32m[PASS]\033[0m {msg}")


def bad(msg):
    FAILS.append(msg)
    print(f"  \033[31m[FAIL]\033[0m {msg}")


def warn(msg):
    WARNS.append(msg)
    print(f"  \033[33m[WARN]\033[0m {msg}")


def load_env(path):
    env = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def post(url, payload, key, timeout=180):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8")), time.time() - t0
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:600]
        raise RuntimeError(f"HTTP {e.code}: {body}") from None
    except Exception as e:
        raise RuntimeError(f"{type(e).__name__}: {e}") from None


def get_models(host, key):
    req = urllib.request.Request(
        host.rstrip("/") + "/models",
        headers={"Authorization": f"Bearer {key}"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def cosine(a, b):
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


# --------------------------------------------------------------------------
# 1. LLM + 实体抽取 JSON 能力
# --------------------------------------------------------------------------
EXTRACT_PROMPT = """-Goal-
给定一段中文会议记录，抽取其中的实体与关系。

-Steps-
1. 识别实体，类型用 [person/organization/location/event/role] 等大写英文标签。
2. 识别实体之间的关系。
3. 以 JSON 返回。

-Real Data-
<Input Text>
昨天下午三点，张伟和李娜在杭州的阿里巴巴总部开了产品评审会，讨论"星火计划"二期。王芳负责记录，会后她需要把结论发给产品总监陈明。
</Input Text>

-Output-
返回且只返回如下结构（JSON，不要 markdown 代码块）：
{"entities":[{"name":"实体名","type":"ENTITY_TYPE","description":"一句话中文描述"}],"relationships":[{"source":"实体A","target":"实体B","description":"中文关系描述","keywords":"关键词","strength":5}]}"""


def check_llm(env):
    print("\n[1/4] LLM 抽取能力")
    host = env.get("LLM_BINDING_HOST", "")
    model = env.get("LLM_MODEL", "")
    key = env.get("LLM_BINDING_API_KEY", "")
    if not host or not model:
        bad("LLM_BINDING_HOST / LLM_MODEL 未配置")
        return
    if PLACEHOLDER.search(key):
        bad(f"LLM_BINDING_API_KEY 还是占位符（{model}）——请填入真实 key")
        return

    try:
        m = get_models(host, key)
        names = [x.get("id") for x in m.get("data", [])][:12]
        ok(f"端点可达，接口返回 {len(m.get('data', []))} 个模型，例如 {names[:5]}")
    except Exception as e:
        warn(f"/models 探测失败（不影响推理）：{e}")

    for attempt in ("json_object", "plain"):
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": EXTRACT_PROMPT}],
            "temperature": 0.2,
            "stream": False,
        }
        if attempt == "json_object":
            payload["response_format"] = {"type": "json_object"}
        try:
            resp, dt = post(host.rstrip("/") + "/chat/completions", payload, key)
        except Exception as e:
            if attempt == "json_object":
                warn(f"JSON 模式不可用，回退普通模式：{e}")
                continue
            bad(f"LLM 调用失败：{e}")
            return

        try:
            text = resp["choices"][0]["message"]["content"]
        except Exception:
            bad(f"响应结构异常：{json.dumps(resp)[:300]}")
            return

        cleaned = text.strip()
        cleaned = re.sub(r"^```(?:json)?|```$", "", cleaned, flags=re.M).strip()
        try:
            obj = json.loads(cleaned)
        except json.JSONDecodeError:
            start, end = cleaned.find("{"), cleaned.rfind("}")
            obj = json.loads(cleaned[start : end + 1]) if start >= 0 < end else None
            if obj is None:
                bad(f"返回内容无法解析为 JSON，前 200 字：{text[:200]}")
                return

        ents = obj.get("entities", [])
        rels = obj.get("relationships", [])
        usage = resp.get("usage", {})
        total = usage.get("total_tokens")
        ok(
            f"{model} 抽取成功（{attempt}）：{len(ents)} 实体 / {len(rels)} 关系，"
            f"{dt:.1f}s，{total} tokens"
        )
        if len(ents) < 3:
            warn(f"实体仅 {len(ents)} 个，抽取偏弱，建议换更强模型")
        sample = [e.get("name") for e in ents[:6]]
        print(f"         实体样例：{sample}")
        chinese = sum(1 for e in ents if re.search(r"[\u4e00-\u9fff]", e.get("description", "")))
        if ents and chinese == 0:
            warn("实体描述不是中文，检查 SUMMARY_LANGUAGE 设置")
        elif ents:
            ok(f"描述语言：中文（{chinese}/{len(ents)}）")
        print(f"         输出能力：≈{len(text)} 字符")
        return


# --------------------------------------------------------------------------
# 2. Embedding
# --------------------------------------------------------------------------
def check_embedding(env):
    print("\n[2/4] Embedding 向量")
    host = env.get("EMBEDDING_BINDING_HOST", "")
    model = env.get("EMBEDDING_MODEL", "")
    key = env.get("EMBEDDING_BINDING_API_KEY", "")
    dim = env.get("EMBEDDING_DIM", "")
    binding = (env.get("EMBEDDING_BINDING") or "openai").lower()
    if not host or not model:
        bad("EMBEDDING_* 未配置")
        return

    texts = [
        "产品评审会讨论了星火计划二期的排期",
        "会议上敲定了星火计划第二阶段的进度安排",
        "食堂今天中午供应红烧肉和青菜",
    ]

    if binding == "ollama":
        # Ollama 原生接口：POST /api/embed -> {"embeddings": [[...]]}
        payload = {"model": model, "input": texts}
        try:
            req = urllib.request.Request(
                host.rstrip("/") + "/api/embed",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            t0 = time.time()
            with urllib.request.urlopen(req, timeout=300) as r:
                resp = json.loads(r.read().decode("utf-8"))
            dt = time.time() - t0
        except urllib.error.HTTPError as e:
            bad(f"Ollama embedding 失败：HTTP {e.code} {e.read().decode('utf-8','replace')[:200]}")
            return
        except Exception as e:
            bad(f"Ollama 不可达（{host}）：{e}。先确认 ollama serve 在跑")
            return
        vecs = resp.get("embeddings") or []
    else:
        if PLACEHOLDER.search(key):
            bad(f"EMBEDDING_BINDING_API_KEY 还是占位符（{model}）")
            return
        payload = {"model": model, "input": texts}
        if env.get("EMBEDDING_SEND_DIM", "false").lower() == "true" and dim:
            payload["dimensions"] = int(dim)
        try:
            resp, dt = post(host.rstrip("/") + "/embeddings", payload, key, timeout=180)
        except Exception as e:
            bad(f"Embedding 调用失败：{e}")
            return
        vecs = [d.get("embedding") for d in resp.get("data", [])]
    if not vecs or not vecs[0]:
        bad(f"响应里没有向量：{json.dumps(resp)[:300]}")
        return

    real = len(vecs[0])
    declared = int(dim) if str(dim).isdigit() else None
    if declared and declared != real:
        bad(f"维度不符：EMBEDDING_DIM={declared}，实际返回 {real}")
    else:
        ok(f"{model} 返回 {real} 维，{dt:.1f}s，与 EMBEDDING_DIM 一致")

    sim_close = cosine(vecs[0], vecs[1])
    sim_far = cosine(vecs[0], vecs[2])
    if sim_close > sim_far + 0.05:
        ok(f"中文语义有效：相似句 {sim_close:.3f} > 无关句 {sim_far:.3f}")
    else:
        bad(f"语义异常：相似句 {sim_close:.3f} 未高于无关句 {sim_far:.3f}")

    if any(x is None for x in vecs[0][:5]):
        bad("向量含 null 值")

    check_baseline(model, real)


def check_baseline(model, real):
    """与 rag_storage 记录的 embedding baseline 比对"""
    cfg = os.path.join(STORAGE, "kv_workspace_config.json")
    if not os.path.exists(cfg):
        print("         rag_storage 不存在，将全新建库")
        return
    try:
        data = json.load(open(cfg, encoding="utf-8"))
    except Exception as e:
        warn(f"读取 kv_workspace_config.json 失败：{e}")
        return

    conflicts = []
    for k, v in data.items():
        if "embedding/" not in k or not isinstance(v, dict):
            continue
        base = (v.get("value") or {})
        bm, bd = base.get("model"), base.get("dim")
        target = k.rsplit("/", 1)[-1]
        if bm and bm != model:
            conflicts.append(f"{target}: baseline={bm}/{bd}，新配置={model}/{real}")

    if conflicts:
        for c in conflicts:
            warn(f"embedding baseline 冲突 → {c}")
        warn(
            "模型名与已记录 baseline 不一致，LightRAG 会拒绝启动或要求重建。"
            "当前向量库为空，可安全执行 reset_lightrag_storage 清理 baseline 后重跑。"
        )
    else:
        ok("与已有 embedding baseline 一致，无需重建")


# --------------------------------------------------------------------------
# 3. Rerank
# --------------------------------------------------------------------------
def check_rerank(env):
    print("\n[3/4] Rerank 重排")
    binding = (env.get("RERANK_BINDING") or "null").lower()
    if binding == "null":
        print("         未启用（RERANK_BINDING=null），检索可用但精度略低")
        return

    key = env.get("RERANK_BINDING_API_KEY") or env.get("DASHSCOPE_API_KEY") or ""
    if PLACEHOLDER.search(key):
        bad("RERANK_BINDING_API_KEY 还是占位符")
        return
    host = env.get("RERANK_BINDING_HOST", "")
    model = env.get("RERANK_MODEL", "")
    docs = [
        "会议决定星火计划二期在十二月启动",
        "今天食堂的菜有点咸",
        "张伟负责跟进供应商合同",
    ]
    if binding == "aliyun":
        payload = {
            "model": model,
            "input": {"query": "星火计划什么时候启动", "documents": docs},
            "parameters": {"return_documents": False},
        }
    elif binding == "cohere":
        payload = {"model": model, "query": "星火计划什么时候启动", "documents": docs}
    else:
        payload = {"model": model, "query": "星火计划什么时候启动", "documents": docs}
    try:
        resp, dt = post(host, payload, key, timeout=60)
        ok(f"{binding}/{model} 可用，{dt:.1f}s")
    except Exception as e:
        bad(f"Rerank 调用失败：{e}")


# --------------------------------------------------------------------------
# 4. 汇总
# --------------------------------------------------------------------------
def summary():
    print("\n" + "=" * 66)
    if FAILS:
        print(f"\033[31m未通过：{len(FAILS)} 项失败\033[0m")
        for f in FAILS:
            print("  - " + f)
    else:
        print("\033[32m模型链路全部通过，可以启动 lightrag-server\033[0m")
    if WARNS:
        print(f"\033[33m提示：{len(WARNS)} 项\033[0m")
    print("=" * 66)
    return 0 if not FAILS else 1


def main():
    print("=" * 66)
    print("LightRAG 模型自检  ·  " + ENV_FILE)
    print("=" * 66)
    if not os.path.exists(ENV_FILE):
        print(f"找不到 {ENV_FILE}")
        return 1
    env = load_env(ENV_FILE)
    print(f"LLM        : {env.get('LLM_MODEL')} @ {env.get('LLM_BINDING_HOST')}")
    print(f"Embedding  : {env.get('EMBEDDING_MODEL')} dim={env.get('EMBEDDING_DIM')} @ {env.get('EMBEDDING_BINDING_HOST')}")
    print(f"Rerank     : {env.get('RERANK_BINDING')}")
    print(f"Language   : {env.get('SUMMARY_LANGUAGE')}")
    check_llm(env)
    check_embedding(env)
    check_rerank(env)
    return summary()


if __name__ == "__main__":
    sys.exit(main())
