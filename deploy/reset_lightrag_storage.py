#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LightRAG 知识库重建准备

背景：当前工作区 28 篇文档全部 failed，知识图谱为空（0 实体 / 0 关系），
      向量库 0 条向量 —— 没有任何成功的成果，因此重建不会丢数据。
      原文完整保留在 inputs/__parsed__/。

本脚本做三件事：
  1. 把 rag_storage 整体备份成 rag_storage.backup-<时间戳>（可回滚）
  2. 清空 rag_storage，让 LightRAG 用新 embedding 模型重新记录 baseline
     （模型名变了必须清 baseline，否则启动抛 EmbeddingBaselineMismatchError）
  3. 把 ASR 原始 .json 移到 _raw-json-archive/，只保留 .txt 入库
     .json 与 .txt 是同一场录音的两种格式，重复入库会生成重复实体，
     且 .json 体积是 .txt 的 4~6 倍，白烧 65% 的抽取 token

用法：
  python reset_lightrag_storage.py            # 预演，只打印要做什么
  python reset_lightrag_storage.py --yes      # 真正执行
"""
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
STORAGE = os.path.join(HERE, "rag_storage")
PARSED = os.path.join(HERE, "inputs", "__parsed__")
ARCHIVE = os.path.join(HERE, "inputs", "_raw-json-archive")


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def dirsize(p):
    total = 0
    for root, _, files in os.walk(p):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def server_running():
    import socket

    s = socket.socket()
    s.settimeout(1)
    try:
        return s.connect_ex(("127.0.0.1", 9621)) == 0
    finally:
        s.close()


def main():
    yes = "--yes" in sys.argv
    print("=" * 66)
    print("LightRAG 重建准备" + ("（执行模式）" if yes else "（预演，加 --yes 才执行）"))
    print("=" * 66)

    if server_running():
        print("[停止] 9621 端口仍有 lightrag-server 在跑，先关掉再执行。")
        return 1

    txts = []
    jsons = []
    if os.path.isdir(PARSED):
        for name in sorted(os.listdir(PARSED)):
            p = os.path.join(PARSED, name)
            if not os.path.isfile(p):
                continue
            (jsons if name.lower().endswith(".json") else txts).append(name)

    print(f"\n入库源文件：{len(txts)} 个 .txt")
    for t in txts:
        print("   + " + t)
    print(f"\n归档的重复文件：{len(jsons)} 个 .json（同一场录音的原始 ASR，含逐词时间戳）")
    for j in jsons:
        print("   → " + j)

    if os.path.isdir(STORAGE):
        print(f"\n现有 rag_storage：{human(dirsize(STORAGE))}，将整体备份后清空")
    else:
        print("\nrag_storage 不存在，跳过备份")

    if not yes:
        print("\n预演结束。确认无误后执行：")
        print("  python reset_lightrag_storage.py --yes")
        return 0

    stamp = time.strftime("%Y%m%d-%H%M%S")

    if os.path.isdir(STORAGE):
        backup = os.path.join(HERE, f"rag_storage.backup-{stamp}")
        print(f"\n[1/3] 备份 → {backup}")
        shutil.copytree(STORAGE, backup)
        print("      备份完成")
    else:
        print("\n[1/3] 无 rag_storage，跳过")

    if os.path.isdir(STORAGE):
        print("[2/3] 清空 rag_storage")
        for name in os.listdir(STORAGE):
            p = os.path.join(STORAGE, name)
            try:
                shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
            except OSError as e:
                print(f"      跳过 {name}: {e}")
        print("      已清空（LightRAG 启动时会重建）")
    else:
        os.makedirs(STORAGE, exist_ok=True)
        print("[2/3] 已创建空 rag_storage")

    print("[3/3] 归档重复的 .json")
    os.makedirs(ARCHIVE, exist_ok=True)
    moved = 0
    for j in jsons:
        src, dst = os.path.join(PARSED, j), os.path.join(ARCHIVE, j)
        if os.path.exists(dst):
            print(f"      已存在，跳过 {j}")
            continue
        shutil.move(src, dst)
        moved += 1
    print(f"      moved {moved} files -> {ARCHIVE}")

    print("\n完成。下一步：")
    print("  1. python lightrag_model_check.py")
    print("  2. start-lightrag.bat")
    print("  3. 浏览器 http://127.0.0.1:9621/webui/ 上传 14 个 .txt，或把 .txt 放回 inputs/ 让它自动扫描")
    return 0


if __name__ == "__main__":
    sys.exit(main())
