# 运行侧脚本（部署副本）

这里保存的是实际部署在 **`C:\Users\38149\`** 下的启动 / 自检 / 维护脚本的源码副本。
把它们放进仓库，是因为这几个文件在调试期被反复修改（换行符、重定向转义、
UTF-8 输出、Ollama 模型目录覆盖…），有版本记录才能回溯。

| 仓库文件 | 线上位置 | 作用 |
| --- | --- | --- |
| `start-lightrag.ps1` | `C:\Users\38149\start-lightrag.ps1` | 主启动器：注入配置 → 查端口 → 拉起 Ollama → 启动服务 |
| `start-lightrag.bat` | `C:\Users\38149\start-lightrag.bat` | 双击入口，带 `-ExecutionPolicy Bypass` 调上面的 ps1 |
| `run-check.bat` | `C:\Users\38149\run-check.bat` | 双击跑模型自检 |
| `lightrag_model_check.py` | `C:\Users\38149\lightrag_model_check.py` | 自检：LLM 抽取质量、向量维度与语义、rerank、baseline 冲突 |
| `reset_lightrag_storage.py` | `C:\Users\38149\reset_lightrag_storage.py` | 重建准备：备份 → 清库 → 归档重复 json，默认只预演 |
| `LIGHTRAG-配置说明.md` | `C:\Users\38149\LIGHTRAG-配置说明.md` | 诊断结论、选型理由、迁移步骤、踩坑记录 |
| `lightrag-models.env.example` | `C:\Users\38149\lightrag-models.env` | 配置模板，**已脱敏**，真钥不入库 |

## 为什么要脱敏

`lightrag-models.env` 里的 `LLM_BINDING_API_KEY` 是真实 key。
入库前已替换为 `sk-REPLACE_WITH_YOUR_KEY`，`.gitignore` 里也加了 `*.env`，
避免以后误提交。恢复实际环境时把 key 填回去即可。

## 修改流程

线上文件才是生效的，改完记得同步回来：

```powershell
# 1) 改线上
notepad C:\Users\38149\start-lightrag.ps1

# 2) 同步进仓库并提交
copy C:\Users\38149\start-lightrag.ps1 deploy\start-lightrag.ps1
git add deploy && git commit -m "fix: 启动器 xxx"
```

## 与「知识库管家」的关系

`lightrag_manager.py`（仓库根目录）是这些脚本的图形化替代：它自己负责
安装、写 `lightrag-models.env`、启动服务，已经包含
「生成 start-lightrag.bat」的功能（第 ⑤ 页）。

所以这套脚本现在的定位是：**不想开 GUI 时的命令行/双击入口**，以及
`lightrag_model_check.py` / `reset_lightrag_storage.py` 这类维护工具
（管家目前只在第 ⑤ 页内置了自检，重建与重建前清理仍走这两个脚本）。
