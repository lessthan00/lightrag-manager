# LightRAG 知识库管家 v1.0.0

一个 Windows 图形化工具：**装环境 → 下模型 → 配 key → 启动服务**，全在一个窗口里点完。
给同事一台干净电脑，把这个 exe 发过去就能直接用，不需要预装 Python、不需要管理员权限、不需要手动拷模型。

![界面](gui-shot.png)

---

## 一、给别人用：4 步

### 1. 运行 exe

双击 `LightRAG-Manager.exe`。

> 如果双击没反应，用同目录的 `启动（备用）.bat`——它会先给程序准备一个可写的临时目录，
> 再拉起 exe。少数机器的 `%TEMP%` 被安全软件锁住时需要这个。

### 2. 装组件（第 ② 页）

按顺序点，已经装过的会自动跳过：

| 按钮 | 装什么 | 大小 |
| --- | --- | --- |
| 1. 安装 uv | Python 包管理器 | 15 MB |
| 2. 安装 LightRAG | `lightrag-hku[api]` | ~120 MB |
| 3. 安装 Ollama | 便携版，解压即用，**不写系统目录** | 1.7 GB |
| 4. 下载向量模型 | `bge-m3`（FP16 或 Q8 可选） | 1.2 GB / 0.6 GB |

全部自动下载，底部有进度条和实时速度。**断了可以重来，支持断点续传。**

### 3. 配模型（第 ③ 页）

**大模型**——下拉选服务商，模型名自动填好：

| 服务商 | 特点 | 拿 key 的地方 |
| --- | --- | --- |
| DeepSeek | 便宜、快、中文抽取最强 | platform.deepseek.com |
| 阿里云百炼 | 一个 key 全包（对话+向量+重排） | bailian.console.aliyun.com |
| 硅基流动 | 有免费额度 | cloud.siliconflow.cn |
| 智谱 GLM | glm-4-flash 有免费档 | bigmodel.cn |
| Kimi | 长上下文 | platform.moonshot.cn |
| 自定义 | 任意 OpenAI 兼容端点 | — |

填完 key 点**「测试」**，它会真的发一次实体抽取请求，验证：
返回是不是合法 JSON、抽出几个实体、耗时、token 数、描述是不是中文。

**向量模型**——默认本地 `bge-m3`（免费、正文不出本机）。也可以换成硅基流动或阿里云的云端向量。

> ⚠️ 关键点：**DeepSeek 没有 embedding 接口**，只用 DeepSeek 建不了库，必须配向量来源。
> 这个工具默认就用本地 Ollama，不额外要 key。

都填好点「保存并测试全部」。

### 4. 启动（第 ④ 页）

点「启动服务」，好了会自动打开 WebUI。

---

## 二、界面五页在干什么

| 页 | 作用 |
| --- | --- |
| ① 环境检测 | 9 项体检：uv / lightrag / Ollama / 向量模型 / 配置 / 磁盘 / 两个网络源。绿色就绪，红色给出该点哪个按钮 |
| ② 安装部署 | 上面那 4 个安装按钮 + 取消 + 进度条 |
| ③ 模型配置 | 大模型、向量模型、重排、语言、分块大小 |
| ④ 启动运行 | 启动/停止、打开 WebUI、打开日志、实时健康状态 |
| ⑤ 高级/维护 | 自检、重建向量库、导出诊断报告、清空知识库（自动备份）、生成给同事的启动脚本、监听地址 |

---

## 三、下载源：都是多来源自动回退

每个产物都有候选列表，按顺序试，**成功的源会被记住**，下次优先用它。

| 产物 | 来源 |
| --- | --- |
| uv | GitHub 直连 → gitproxy.click → gh-proxy.com → ghfast.top |
| Ollama | GitHub 便携 zip（主）→ 官方安装包（备） |
| 向量模型 | hf-mirror → ModelScope → HuggingFace |
| LightRAG | 清华 PyPI → 阿里云 PyPI → 官方 PyPI |

实测（本机 2026-12-05）：从空目录开始，三样全下载完共 **151 秒**
（uv 15MB / 2.3s，Ollama 1.6GB / 139s，向量模型 605MB / 9.5s）。

---

## 四、东西都装在哪

默认工作目录 `%USERPROFILE%\LightRAG-KB`（已有 LightRAG 配置的话会自动用现有目录）：

```
LightRAG-KB\
├── lightrag-models.env      ← 模型配置（key 在这里）
├── rag_storage\             ← 知识库数据（图谱、向量、文档状态）
├── inputs\                  ← 待入库的原始文档
├── logs\                    ← 服务日志、诊断报告
├── tools\uv\                ← uv 便携版
├── tools\ollama\            ← Ollama 便携版
└── models\                  ← GGUF 向量模型 + Ollama 模型库
```

**不写系统目录、不改系统 PATH、不需要管理员权限。** 删掉整个文件夹就等于卸载干净。

---

## 五、常见问题

**Q：双击没反应 / 一闪就没？**
用 `启动（备用）.bat`。它会把临时目录指到程序自己旁边，绕开 `%TEMP%` 被锁的情况。

**Q：Ollama 下载很慢？**
1.7GB，取决于带宽。它支持断点续传——断了重点一次，会从断点续。

**Q：检测页显示「网络 · LightRAG 依赖」红色？**
PyPI 镜像不通。可以先换网络环境，或者手动装：
`pip install "lightrag-hku[api]" -i https://pypi.tuna.tsinghua.edu.cn/simple`

**Q：换了向量模型，启动报 `EmbeddingBaselineMismatchError`？**
向量空间变了。第 ⑤ 页点「重建向量库」，或命令行 `lightrag-rebuild-vdb --workspace ""` 然后选 `[4]`。
它只重算向量，不删文档。

**Q：知识库文档一直 `failed`？**
通常是 key 或模型没配对。先在第 ③ 页点两个「测试」——都绿了再去「Reprocess failed」。

**Q：资料敏感，不想让正文上云？**
向量是本地算的（bge-m3），但实体抽取和问答会把正文发给大模型服务商。
这台机器 4G 显存跑不动能胜任抽取的本地模型，所以这是取舍。介意的话换更强的本地显卡再全本地化。

**Q：服务监听 `0.0.0.0` 没鉴权，安全吗？**
不安全。第 ⑤ 页把监听地址改成 `127.0.0.1` 就只允许本机访问。

---

## 六、开发/打包

```powershell
# 构建环境（Python 3.12）
uv venv --python 3.12
uv pip install pyinstaller --index-url https://pypi.tuna.tsinghua.edu.cn/simple

# 自检（不开界面）
.venv\Scripts\python.exe lightrag_manager.py --selftest

# 打包单文件 exe
.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --windowed `
    --name "LightRAG-Manager" --icon app.ico lightrag_manager.py
```

调试用参数：`--selftest`（无界面自检）、`--tab 0..4`（直接打开指定页）。

技术栈：Python 3.12 标准库（tkinter / urllib / subprocess / threading），**零第三方依赖**，
所以 exe 只有 12 MB，也不会和目标机上的 Python 环境打架。
