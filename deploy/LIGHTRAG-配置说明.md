# LightRAG 知识库模型配置说明

> 版本：LightRAG `1.5.8` / API `0355`　配置日期：2026-12-05
> 服务地址：<http://127.0.0.1:9621/webui/>

---

## 一、原来到底哪里不行（有证据）

不是"模型不够强"，是**整条链路从来没成功跑通过一次**。

| 证据 | 来源 |
| --- | --- |
| 28 篇文档 100% `failed` | `rag_storage/kv_store_doc_status.json` |
| 报错 `401 Incorrect API key provided: your_api_key` | 同上 + `lightrag.log` |
| 模型 `openai/gpt-6-luna`，端点 `https://api.openai.com/v1` | `lightrag.log` 启动行 |
| 本机访问 `api.openai.com` 超时（HTTP 000）、`generativelanguage.googleapis.com` 也不通 | 实测 curl |
| 知识图谱 **0 实体 / 0 关系**，向量库 **0 条向量** | `graph_chunk_entity_relation.graphml`、`vdb_*.json` |
| embedding 记为 `text-embedding-3-large` / 3072 维 | `kv_workspace_config.json` |

三处硬伤叠在一起：

1. `.env` 里 `LLM_BINDING_API_KEY=your_api_key` 是模板占位符，没填过真 key → 401；
2. 端点指向 OpenAI 官方，这台机器**根本连不上**；
3. 模型名 `gpt-6-luna` 不存在。

结果就是 584 个 chunk 的文本切好了、向量一个没写进去、实体一个没抽出来。

---

## 二、LightRAG 需要哪些模型

LightRAG 不是一个模型，是 **4 个 LLM 角色 + 1 个向量模型 + 可选重排**，缺一个都建不出图谱：

| 角色 | 干什么 | 关键要求 | 现在用的 |
| --- | --- | --- | --- |
| `extract` | 从每个 chunk 抽实体和关系 | **结构化 JSON 稳定**、中文好、能吞 1200 token 长段、并发够 | `deepseek-flash` |
| `keyword` | 从提问里抽关键词做检索 | 快、便宜、中文分词感好 | `deepseek-flash` |
| `query` | 拿到子图后组织最终答案 | 长上下文、中文表达好 | `deepseek-v4-pro` |
| `vlm` | 解析图片/扫描件（你的资料没有，但会加载） | 能读图 | `deepseek-flash`（支持图像） |
| **embedding** | 把 chunk/实体/关系转成向量 | **中文语义强**、维度固定 | 本地 `bge-m3`（1024 维） |
| rerank（可选） | 检索结果重排 | — | 未启用 |

**最容易漏的一点**：DeepSeek 只有对话接口，**没有 embedding**。光有 DeepSeek key 建不了库，必须再有一个向量来源（本地或另一家）。

---

## 三、为什么选这套

### LLM：DeepSeek V4.1-Flash

- 你的账号实测可用型号：`deepseek-flash`（1M 上下文 / 393K 输出 / 支持图像）、`deepseek-v4-pro`（1M 上下文）。
- 实测抽取同一个会议片段：**4.1 秒、1376 tokens，9 个实体 / 10 条关系，描述全中文**，JSON 直接可解析。
- 393K 的输出去掉了长文档被截断的风险（旧配置抽不完会静默丢实体）。
- 拆分角色：抽取量大用便宜的 flash，问答调用少用更强的 v4-pro。

### Embedding：本地 bge-m3（Ollama）

- 你的资料是**个人谈话、家长谈话、生活记录**这类高度敏感内容，向量化留在本机，正文不出门。
- 中文检索第一梯队，开源免费，1024 维。
- 实测：相似句余弦 **0.784**、无关句 **0.419**，区分度正常；输出 L2 归一化。
- GTX 1650 4G 跑得动：加载后显存占 1.6G/4G，批量 8 条 2.1 秒。

### 没选的路

- **OpenAI / Google**：这台机器端点不通，直接排除。
- **本地 LLM**：4G 显存放不下能胜任实体抽取的模型，硬上会把抽取质量拉到比现在还差。
- **阿里云百炼 text-embedding-v4（3072 维）**：其实是最省事的备选——维度和旧 baseline 完全一致、免迁移，还带 rerank。留在 `lightrag-models.env` 注释里，随时可切。

---

## 四、已完成的验证

```
[PASS] deepseek-flash 抽取成功（json_object）：9 实体 / 10 关系，4.1s，1376 tokens
[PASS] 描述语言：中文（9/9）
[PASS] bge-m3 返回 1024 维，与 EMBEDDING_DIM 一致
[PASS] 中文语义有效：相似句 0.784 > 无关句 0.419
[PASS] 与已有 embedding baseline 一致，无需重建
```

服务侧：

- `/health` → `{"status":"healthy", ...}`，`llm_model=deepseek-flash`，`embedding_binding=ollama`
- 四个角色正确加载：extract / keyword / vlm = `deepseek-flash`，query = `deepseek-v4-pro`
- 端到端查询实测通过：`naive` 模式检索 20 个 chunk → 生成带 `[1][4]` 引用的中文答案
- 584 个 chunk 已用 bge-m3 重算完毕，baseline 刷新为 `bge-m3 / 1024`

---

## 五、文件清单

| 文件 | 作用 |
| --- | --- |
| `start-lightrag.bat` | **双击这个**。它带 `-ExecutionPolicy Bypass` 去调 ps1，绕开执行策略限制 |
| `start-lightrag.ps1` | **主启动器（PowerShell）**：注入配置 → 查端口 → 拉起 Ollama → 启动服务 |
| `lightrag`（命令） | `.local\bin\lightrag.cmd` 别名。终端里敲 `lightrag` 等价于走启动器，**别直接敲 `lightrag-server`** |
| `run-check.bat` | 双击跑模型自检（UTF-8 输出） |
| `lightrag-models.env` | **模型配置总入口**。改模型/换 key 只动这里 |
| `lightrag_model_check.py` | 自检：测 LLM 抽取质量、向量维度与语义、rerank、baseline 冲突 |
| `reset_lightrag_storage.py` | 重建准备（备份→清库→归档重复 json），默认只预演 |
| `C:\Users\38149\.env` | **没有动过**（108KB 全局配置，含你的其它 key） |

> ⚠️ **不要直接敲 `lightrag-server`**。它只读同目录的 `.env`，不读 `lightrag-models.env`，
> 会退回那套坏的 OpenAI 配置继续 401。要用 `lightrag` 或双击 `start-lightrag.bat`。

配置注入方式：`load_dotenv(override=False)` 意味着**进程环境优先于 `.env`**，所以启动器设置的变量会盖掉 `.env` 里的旧值，不用去改那个大文件。

---

## 六、日常怎么用

```powershell
# 最省事：双击 start-lightrag.bat

# 命令行（等价）
powershell -NoProfile -ExecutionPolicy Bypass -File .\start-lightrag.ps1

# 只做模型自检，不启动服务
.\start-lightrag.ps1 -Check

# 只允许本机访问（更安全）
.\start-lightrag.ps1 -HostAddress 127.0.0.1

# 换 embedding 模型后必须迁移（官方工具，不删文档）
lightrag-rebuild-vdb --workspace ""
```

> 若 PowerShell 报「禁止运行脚本」，是因为执行策略；用上面带
> `-ExecutionPolicy Bypass` 的命令即可，不必改系统设置。
> 或者直接双击 `start-lightrag.bat`，效果一样。

界面：<http://127.0.0.1:9621/webui/>

---

## 七、还有两件事没做（等你确认）

### 1. 28 篇文档还是 `failed`，需要重新抽取

模型修好了，但失败任务是**不会自己重跑**的。二选一：

- 界面里点 Reprocess failed；
- 或者调接口：`POST /documents/reprocess_failed`

成本量级：584 个 chunk，输入约 70 万 tokens、输出约 50 万 tokens，DeepSeek 下大概**几元到十几元**，以 <https://platform.deepseek.com> 账单为准。

### 2. 14 份 `.json` 是重复数据，建议先去掉再抽取

`inputs/__parsed__/` 里每场录音都有 `.json` 和 `.txt` 两份，**同一份内容**：

- `.json`：原始 ASR，带逐词时间戳，体积是 `.txt` 的 **4～6 倍**（例：33.7K 字符 vs 158.8K 字符）；
- `.txt`：干净转写，带 `[时:分:秒] A/B` 说话人标记。

28 篇入库 = 14 场录音各算两遍。后果：多烧约 **65%** 的抽取 token，图谱里同一实体出现两套描述、关系重复，检索时互相打架。

按建议重建（**原文不删**，`.json` 移到 `inputs/_raw-json-archive/`）：

```bat
python reset_lightrag_storage.py          :: 先看要做什么
python reset_lightrag_storage.py --yes    :: 确认执行（会先整库备份）
```

---

## 八、两个注意事项

1. **没有鉴权**。服务监听 `0.0.0.0:9621` 且未设 API key，同一网络内谁都能读写你的知识库。资料是私人谈话记录，建议要么改 `HOST=127.0.0.1` 只本机访问，要么在 `lightrag-models.env` 里加 `LIGHTRAG_API_KEY=随便一串强密码`。
2. **正文会出境**。向量化在本地，但实体抽取和问答是把 chunk 正文发给 DeepSeek 云端。这是本机 4G 显卡跑不动 LLM 的代价，介意的话只能换更强的本地显卡。

---

## 九、踩过的坑（留档）

| 现象 | 原因 | 解法 |
| --- | --- | --- |
| 双击 `.ps1` 没反应 | 这台机器 **`.ps1` 没有文件关联**（`File association not found`），双击不执行 | 双击 `START-LightRAG.bat`，或命令行 `powershell -ExecutionPolicy Bypass -File .\start-lightrag.ps1` |
| 双击 `.ps1` 提示「禁止运行脚本」 | 执行策略是 `RemoteSigned` | 用 `START-LightRAG.bat`（已带 Bypass），不要改系统策略 |
| 提示端口 9621 被占用 | 上一实例没退干净 | 启动器会直接显示 PID；`Stop-Process -Id <PID> -Force` |
| 双击 `.bat` 闪退 / 直接没反应 | 文件是 **LF 换行**（`0 CRLF`），cmd.exe 解析多行 `if (...)` 块和 `for /f` 会崩 | 批处理必须存成 **CRLF**；或改用 `.ps1`（PowerShell 认 LF） |
| bat 输出 `文件名、目录名或卷标语法不正确` | `echo ... -> ...` 里的 `>` 被当成重定向，去写了非法文件名 | 写成 `^>` 或换成 `--` |
| 界面查询一直报 401 / 文档全 failed | 用了 `lightrag-server` 直接启动，只读了坏的 `.env` | 用 `lightrag` 或 `START-LightRAG.bat`；后者保证注入正确配置 |
| `ollama pull bge-m3` 报 `dial tcp [2606:...]: i/o timeout` | registry.ollama.ai 走 IPv6，国内路由不通 | 从 `hf-mirror.com` 下 GGUF，`ollama create` 导入 |
| `lightrag-rebuild-vdb` 报 `UnicodeEncodeError: 'gbk' codec` | Windows 控制台 GBK 编不出 emoji | `set PYTHONUTF8=1` + `chcp 65001`（启动器已内置） |
| 启动抛 `EmbeddingBaselineMismatchError` | 换了 embedding 模型名/维度，旧 baseline 记录不一致 | 跑 `lightrag-rebuild-vdb` 选 `[4]` 重建全部向量 |
| 每次查询告警 `Rerank is enabled but no rerank model` | `RERANK_BY_DEFAULT` 默认 true 但 binding 是 null | 加 `RERANK_BY_DEFAULT=false` |
| Ollama 空闲 5 分钟卸载模型，下次嵌入卡 100 秒 | 默认 `keep_alive=5m` | `OLLAMA_KEEP_ALIVE=-1`（启动器已设置） |
| 启动报端口 9621 被占用 | 上一个实例没退干净 | `Get-NetTCPConnection -LocalPort 9621 -State Listen` 查 PID，`Stop-Process -Id <PID> -Force` |
