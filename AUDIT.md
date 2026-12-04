# AUDIT — paper-reader（冻结版 v1.0）

- 冻结时间：2026-12-03
- 审计对象：`paper-reader/plugin/`（`@local/paper-reader@0.1.0`，已装入 `desktop` profile）
- 审计方式：静态扫描 + 断网实测（用户物理断开 Wi-Fi 后独立运行）
- 结论：**符合「零云端 / 8GB 边界 / 范围克制 / 四类输入」四项不可协商约束**

---

## 1. 合规矩阵

| 约束 | 落地证据 | 判定 |
|---|---|---|
| 零云端：推理只走 `http://127.0.0.1:11434/v1` | `assertLoopback()` 在发请求前校验主机名；断网演练中解析/翻译/术语/摘要/语音全部 PASS | ✅ |
| 不注册会外联的工具 | 只有 4 个工具，无 search / crawl / fetch / browser / MCP | ✅ |
| 7B 级别、Q4_K_M | `qwen2.5:7b` 7.6B Q4_K_M，`ollama ps` 显示 4.8 GB / 100% GPU | ✅ |
| 不拉取 ≥14B | 代码不含 `ollama pull`、不含其它模型名 | ✅ |
| 单次提示 ≤2000 token | 估算器 + 裁剪；真实 `usage.prompt_tokens` 实测 176 / 162，摘要单次最大 1228 | ✅ |
| 只做单篇、无 RAG / 向量库 / 跨文档 | 插件无存储后端，`doc-cache` 仅进程内 8 篇 LRU | ✅ |
| 不做全文 TTS / 词级对齐 | `synthesize()` 只接收 `summary`（300–500 字） | ✅ |
| 支持 docx / 文字 PDF / 扫描 PDF / 图片 | 统一走 omnilector；四类各有一次实测记录（见 §7） | ✅ |

---

## 2. 出站网络面

### 2.1 静态扫描

```powershell
Select-String -Path .\plugin\*.js,.\plugin\lib\*.js,.\plugin\python\*.py `
  -Pattern 'https?://|fetch\(|http\.request|net\.connect|requests\.get|urllib|socket'
```

结果（全部命中项）：

| 文件 | 命中 | 性质 |
|---|---|---|
| `lib/ollama.js` | 1 处 `fetch(` | **唯一**出站调用，URL 由 `assertLoopback()` 强制为回环 |
| `lib/ollama.js` | 注释里的 `http://127.0.0.1:11434/v1` | 文档 |
| `index.js` | `DEFAULTS.ollama.baseUrl` | 配置默认值 |
| `cordis.patch.yml` | `baseUrl: 'http://127.0.0.1:11434/v1'` | 配置 |
| `icon.svg` | `xmlns="http://www.w3.org/2000/svg"` | SVG 命名空间，不产生请求 |
| `docs/DETAIL.md` | 文字说明 | 文档 |

Python bridge 只 import `json / re / sys / time / traceback / pathlib / omnilector`，无网络库。

`node:child_process` 出现 2 处（`lib/bridge.js`、`lib/piper.js`），只用于启动本机 `python.exe` 与 `piper.exe`。

### 2.2 动态证据（断网实测）

用户物理断网后运行 `scripts/run_offline_test.ps1`：

- 步骤 1 打印「**外网不可达：断网演练前提成立**」
- 步骤 2–6 全部 PASS（解析 / 翻译 / 术语 / 摘要 / 语音）
- 步骤 3 统计非回环的已建立 TCP 连接，只看到 `wpscloudsvr`（WPS 云同步，与管线无关）
- 结论行：`OFFLINE DRILL: PASS — 断网状态下，解析 / 翻译 / 术语 / 摘要 / 朗读 全部完成`

**没有任何一次 DNS 查询或 TLS 外连参与管线。**

---

## 3. 工具面

| 工具 | 副作用 | 外呼 |
|---|---|---|
| `ingest_document` | 起 Python 子进程读文件；写进程内缓存 | 无 |
| `explain_term` | 无 | `POST 127.0.0.1:11434/v1/chat/completions` |
| `translate_to_zh` | 无 | 同上 |
| `summarize_for_reading` | 调模型；文本预处理后起 Piper 写一个 wav | 同上 + 本机 `piper.exe` |

- 未注册任何 `web_*` / `browser_*` / `mcp_*` 工具；
- 未导入 `@deepseek-ai/dsh-web`、`dsh-tool-web`、`dsh-mcp-client`；
- 不修改其它插件的注册，不用 `tools/pre-execute` / `post-execute` 干预他人。

---

## 4. 数据流与落盘

| 数据 | 位置 | 生命周期 |
|---|---|---|
| 论文正文（Markdown + 段落） | 进程内存 `lib/doc-cache.js` | 最多 8 篇，LRU；插件重载即清空 |
| 论文路径 | 工具返回值 + UI 卡片参数 | 随会话日志 |
| 摘要音频 | `D:\paper-reader-audio\paper-reader-<id>-<时间戳>.wav` | 永久，需手动清理 |
| 日志 | `paper-reader\logs\`（安装、演练） | 永久 |
| 其它 | **不写 `$DSH_HOME`，不上传任何内容** | — |

---

## 5. 资源约束取证

### 5.1 模型与显存

```
qwen2.5:7b  845dbda0ea48  4.8 GB  100% GPU  CONTEXT 4096
nvidia-smi: 6053 MiB / 8151 MiB
```

调优前为 `6.8 GB / 9% CPU + 91% GPU / CONTEXT 32768 / 7610 MiB`——即在 8 GB 卡上部分计算落到 CPU。
`OLLAMA_CONTEXT_LENGTH=4096` 后全部在 GPU 上。

### 5.2 Token 预算

估算器（英文≈5 字符/token，中文≈0.75 token/字）是**保守**的，用真实 usage 对过账：

| 语料 | 估算 | 实际 `prompt_tokens` | 上限 |
|---|---|---|---|
| 英文学术段 5004 字符 | 1336 | 1004 | 2000 |
| 中文段落 1080 字 | 1222 | 847 | 2000 |
| 断网演练·翻译 | 239 | 176 | 2000 |
| 断网演练·术语 | — | 162 | 2000 |
| 断网演练·摘要（单次最大） | 1228 | — | 2000 |

### 5.3 并发

`serialized()` 保证同一时刻只有一个请求打到 7B 模型（8 GB 显存不允许并发）。

### 5.4 单篇调用次数上界

摘要按 ≤1200 token 切块，最多 16 块 + 1 次合并；实测 15 页论文 8 块 + 1 次合并，12.5 s。

---

## 6. 依赖清单

| 组件 | 版本 / 路径 | 说明 |
|---|---|---|
| Python | `D:\python\python.exe` 3.14.7 | 无 venv |
| omnilector | 1.1.0（`[office,layout]`） | OCR/版面模型随包落在 site-packages |
| onnxruntime | 1.32.0 | cp314 wheel |
| Ollama | 0.40.19 | `http://127.0.0.1:11434` |
| 模型 | `qwen2.5:7b` Q4_K_M（digest `845dbda0ea48`） | `D:\Ollama` |
| Piper | `D:\piper_windows_amd64\piper\piper.exe` | 0.0.x，zh_CN-huayan-medium |
| Node | DSH 自带 `~\.dsh\dsh-runtimes\...\node.exe` v24.21.0 | 仅演练脚本使用 |
| DSH | desktop profile，bundle `@local/paper-reader` 0.1.0 | — |

---

## 7. 验证证据（逐阶段）

| 阶段 | 验证内容 | 结果 |
|---|---|---|
| Phase 0 | Python/omnilector/Ollama/Piper/GPU 体检 | 全绿；omnilector 1.1.0 可用 |
| Phase 1 | `ingest_document` | docx 877 字/0.3 s；扫描 PDF 653 字/7.6 s；png 7.2 s；真实论文 15 页/40364 字/189 段/21.6 s；不存在文件返回 `FILE_NOT_FOUND` |
| Phase 2 | `explain_term` / `translate_to_zh` | 真实论文段落翻译 2.0 s；术语解释 1.3 s；真实 token 176 / 162 |
| Phase 3 | `summarize_for_reading` + Piper | 8 段、439 字、关键句 5 条（段 13/30/70/104/118）；wav 22050 Hz/单声道/61.2 s |
| Phase 4 | 断网端到端 | **44.9 s 全绿**；wav 3409 KB；非回环连接仅有 `wpscloudsvr` |
| 语音层改造 | TTS 文本预处理 + 语速/停顿参数 | 同一段 339 字摘要：朗读文本变成纯中文（`变换器`/`布鲁分数`/`线性复杂度`），70.4 s 音频；预处理为纯本地字符串处理，**不新增任何端点** |

---

## 8. 已知偏离与残留风险

### 8.1 故意偏离（需知情）

1. **没有注册 DSH 的 LLM 路由 `local-ollama`**。DSH 随包只有 `dsh-llm-deepseek` / `dsh-llm-pi-ai`，
   没有 OpenAI-compatible provider；注册需要自写 `LlmAdapter`，且会让会话"选模型"有能力切到本地 7B，
   反而影响当前 agent 循环。因此 `id / baseUrl / protocol / model` 以**插件行配置**给出，由插件工具直连。
2. **未使用 `defineTool`**。profile 内的链接包无法解析 `@deepseek-ai/dsh-tools`（`ERR_MODULE_NOT_FOUND`），
   改用原生 JSON Schema 注册（与官方 `dsh-mcp-client` 同路径），零 DSH 依赖。
3. **段落切分是启发式**（去折行 + 节标题识别），不是版面还原；多栏论文按 OCR 阅读序。

### 8.2 残留风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 7B 摘要偶发"逐节罗列"或过短 | 导览质量下降 | 有长度校验与要点回退；重跑可改善 |
| 摘要 500 字硬截断 | 可能截在句中断 | 截断处加「……」；关键句仍完整 |
| 扫描件 OCR 依赖 CPU | 7–8 s/页 | `maxPages` 默认 80，可调 |
| `docId` 缓存易失 | 重载后失效 | 报 `DOC_NOT_CACHED`，重新 ingest |
| Ollama 托盘应用未自动拉起服务 | 重启后可能没有服务 | 三个环境变量已持久化；必要时 `ollama serve` |
| 音频目录无限增长 | 占磁盘 | 手动清理 `D:\paper-reader-audio` |

---

## 9. 复验命令

```powershell
# 静态出站面
Select-String -Path .\plugin\*.js,.\plugin\lib\*.js,.\plugin\python\*.py `
  -Pattern 'https?://|fetch\(|http\.request|net\.connect|requests\.get|urllib|socket'

# token 预算（需联网/本机 Ollama 任一，只访问 127.0.0.1）
& "$env:USERPROFILE\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\node\bin\node.exe" `
  .\scripts\verify_token_budget.mjs

# 全环境体检
powershell -ExecutionPolicy Bypass -File .\scripts\phase0_check.ps1

# 断网端到端（先断网）
powershell -ExecutionPolicy Bypass -File .\scripts\run_offline_test.ps1
```

---

## 10. 冻结范围与变更控制

本审计冻结以下文件的当前内容：

```
plugin/index.js  plugin/cordis.patch.yml
plugin/lib/{bridge,ollama,summarize,piper,doc-cache,tts-text}.js
plugin/python/omnilector_bridge.py
plugin/{package.json,locale/*,docs/DETAIL.md,icon.svg}
```

下列改动**必须重新跑一次断网演练并更新本文件**：

- 新增任何工具、或任何新的 `fetch` / HTTP 客户端；
- 修改 `ollama.baseUrl`、`model`、`maxPromptTokens`；
- 新增子进程、或把 Piper 换成在线 TTS；
- 引入任何 npm / pip 依赖（尤其是会联网的）。

仅修改文案、注释、README、`docs/PHASE*.md` 不触发重审。
