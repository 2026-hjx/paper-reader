# README — paper-reader（离线单篇论文阅读助手）

一个装在 DeepSeek Harness 里的本地插件：把一篇论文变成**可读的结构化 Markdown**、**中文导览摘要**、
**一段能听的 wav**，并且随时能用本地 7B 模型**翻译段落**、**解释术语**。

除了 DSH 的对话本身，管线的每一环都跑在这台机器上：文档解析（omnilector）、推理（Ollama）、语音（Piper）。

---

## 0. 三十秒上手

```powershell
# 1) 确认三个本地服务就绪（都起来后浏览器/终端都能用）
ollama list                                   # 应能看到 qwen2.5:7b
Test-Path D:\piper_windows_amd64\piper\piper.exe
D:\python\python.exe -c "import omnilector; print(omnilector.__version__)"

# 2) 在 DSH 聊天框里说（新建一个会话，确保工具可见）
#    「读一下 D:\papers\xxx.pdf，给我 300 字导览摘要并生成朗读」
```

---

## 1. 能力边界

| 工具 | 做什么 | 入口 |
|---|---|---|
| `ingest_document` | `.docx` / 文字版 PDF / 扫描版 PDF / `.jpg` `.png` → 带结构标记的 Markdown + 段落数组 | 本机 Python + omnilector（离线 OCR） |
| `translate_to_zh` | 一段英文 → 学术中文 | 本地 `qwen2.5:7b` |
| `explain_term` | 解释一个术语（可带上下文） | 本地 `qwen2.5:7b` |
| `summarize_for_reading` | 300–500 字导览摘要 + 3–5 个关键句（带段号）+ Piper 朗读 | 本地模型 + `piper.exe` |

**不做**：RAG、向量库、跨文档检索、全文朗读、词级高亮对齐。一次一篇。

---

## 2. 目录结构

```
paper-reader/
├── README.md                 ← 本文件
├── AUDIT.md                  ← 冻结版安全审计
├── .gitignore                ← 排除 venv/pycache/logs/wav 等
├── plugin/                   ← 插件本体（已装进 desktop profile）
│   ├── index.js              ← apply(ctx)：注册 4 个工具
│   ├── cordis.patch.yml      ← 配置（路径用 ${PAPER_READER_*} 占位符）
│   ├── lib/bridge.js         ← spawn Python、超时、错误码
│   ├── lib/ollama.js         ← 回环校验 + token 预算 + 串行队列
│   ├── lib/summarize.js      ← 分段 map-reduce 摘要
│   ├── lib/piper.js          ← Piper 合成
│   ├── lib/tts-text.js       ← 朗读前文本预处理（术语中文化 / 断句）
│   ├── lib/doc-cache.js      ← docId → 全文（进程内，最多 8 篇）
│   ├── python/omnilector_bridge.py
│   └── locale/ docs/ icon.svg
├── gui/                      ← 独立本地 WebUI（不依赖 DSH）
│   ├── app.py                ← Gradio 界面：上传 / 一键总结 / 文本 / 音频
│   └── pipeline.py           ← 纯标准库管线（解析→摘要→朗读）
├── scripts/
│   ├── phase0_check.ps1      ← 全环境体检
│   ├── install_omnilector.ps1← 安装 Python 依赖（已跑过）
│   ├── check_omnilector.py   ← omnilector 专项探针
│   ├── run_offline_test.ps1  ← 断网演练（包装）
│   ├── offline_e2e.mjs       ← 断网演练（管线本体）
│   ├── tts_preview.mjs       ← 单独试听某个音色
│   ├── preview_windows_tts.ps1 ← Windows SAPI 对照
│   ├── fetch_voices.py       ← 下载中文音色
│   ├── verify_token_budget.mjs ← 用真实 usage 校验 2000 token 上限
│   ├── inspect_paragraphs.py ← 看某篇论文的段落切分
│   └── inspect_audio.py      ← 看 wav 格式与时长
├── samples/                  ← 自测样例（docx / 文字 PDF / 扫描 PDF / png / txt）
├── docs/                     ← PHASE0..5、TTS_UPGRADE、GIT_SETUP
└── logs/                     ← 安装与演练日志（不入库）
```

---

## 3. 三个本地依赖

### 3.1 Python + omnilector

- 解释器：`D:\python\python.exe`（3.14.7）
- 包：`omnilector 1.1.0`，含 `[office,layout]` extras
- 离线 OCR 模型：已随包落在 `D:\python\Lib\site-packages\{rapidocr,rapid_layout,rapid_table}\models\`
- 检查：

```powershell
D:\python\python.exe -c "import omnilector; print(omnilector.__version__)"
D:\python\python.exe scripts\check_omnilector.py
```

> 不需要 venv。之前脚本建过一个空的 `.venv`，已删除；插件配置里写死了 `D:\python\python.exe`。

### 3.2 Ollama

- 服务：`http://127.0.0.1:11434`（只用回环地址）
- 模型：`qwen2.5:7b`（7.6B / Q4_K_M / 4.8 GB 显存 / ctx 4096 / **100% GPU**）
- 模型目录：**`D:\Ollama`**（不是默认的 `%USERPROFILE%\.ollama\models`）
- 检查：

```powershell
$env:OLLAMA_MODELS="D:\Ollama"
& "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" list
& "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" ps     # 看 CONTEXT / PROCESSOR
```

> **重启电脑后如果连不上**：从开始菜单打开 Ollama，或手动起一次：
>
> ```powershell
> $env:OLLAMA_MODELS="D:\Ollama"
> & "$env:LOCALAPPDATA\Programs\Ollama\ollama app.exe"
> ```
>
> 起好后 `ps` 应显示 `100% GPU`。`CONTEXT` 可能显示 8192（Ollama 会按显存自动选），
> 只要不是 32768、`PROCESSOR` 不是 `CPU/GPU` 混合即可。

### 3.3 语音（两条引擎，可切换）

| 引擎 | 音色 | 依赖 | 特点 |
|---|---|---|---|
| **SAPI（默认）** | Microsoft Huihui（zh-CN）/ Zira（en-US） | `pip install pyttsx3` | 中英混读准确、合成 0.3 s、零下载；韵律较平 |
| Piper | `zh_CN-huayan-medium` | 本地 `piper.exe` + onnx | 中文更自然；念不了英文（会丢弃） |

- 可执行/模型：`D:\piper_windows_amd64\piper\`（`piper.exe`、`zh_CN-huayan-medium.onnx`，同目录还有 chaowen/xiao_ya 备选）
- 输出目录：`D:\paper-reader-audio\`（可在 patch 里改）
- **朗读前会做文本预处理**（`plugin/lib/tts-text.js` 与 `gui/pipeline.py`）：去 Markdown、术语中文化、公式与单位口语化（`O(n)→线性复杂度`、`7B→7十亿`）、按句切分、上限 900 字；SAPI 保留英文原词，Piper 丢弃
- WebUI 左侧有「朗读引擎 / 音色」下拉框，可当场 A/B
- 单独试听：

```powershell
python gui\sapi_tts.py          # 列出系统语音 + 自检
python scripts\ab_tts.py        # 同一段文字，SAPI vs Piper 各一份
node scripts\tts_preview.mjs --file samples\summary_sample.txt --voices huayan
```

> 「晓晓 / 云希」是在线神经音色，本机没有且需要联网，离线前提下用不了；详见 `docs/TTS_UPGRADE.md` §7。

---

## 4. 环境变量（已持久化到 `HKCU\Environment`）

| 变量 | 值 | 作用 |
|---|---|---|
| `OLLAMA_MODELS` | `D:\Ollama` | 模型实际存放位置；**不设就会找不到模型**（`/api/tags` 为空） |
| `OLLAMA_CONTEXT_LENGTH` | `4096` | 把 KV cache 从 32K 降到 4K：显存 6.8 GB→4.8 GB，计算从 9%CPU/91%GPU 变成 100% GPU |
| `OLLAMA_NO_CLOUD` | `1` | 关闭云端模型路由 |
| `PAPER_READER_PYTHON` | 可选 | 装了 omnilector 的解释器；不设则用 `D:\python\python.exe` |
| `PAPER_READER_PIPER_EXE` | 可选 | `piper.exe` 路径；不设则用默认 |
| `PAPER_READER_PIPER_VOICE` | 可选 | `.onnx` 音色路径；不设则用 `huayan` |
| `PAPER_READER_AUDIO_DIR` | 可选 | wav 输出目录；不设则用 `D:\paper-reader-audio` |
| `PAPER_READER_TTS_ENGINE` | 可选 | `sapi`（默认）或 `piper` |
| `PAPER_READER_SAPI_VOICE` | 可选 | `huihui`（默认）或 `zira` |

改完 Ollama 相关变量后必须**重启 Ollama 进程**才生效。
`PAPER_READER_*` 在插件激活时读取，改完要在 Plugins 里重载插件。

### 换一台电脑怎么办

`plugin/cordis.patch.yml` 里的路径全是 `${VAR}` 占位符，`index.js` 负责展开：

1. 展开规则：`${VAR}`、`%VAR%` 都从环境变量取值，开头的 `~` 展开成用户目录；
2. **变量没设就回落到代码里的默认值**（`D:\python\python.exe` 等），所以这台机器不设也能跑；
3. 新机器上二选一：
   - 设上面四个 `PAPER_READER_*` 变量（`setx PAPER_READER_PYTHON "C:\Python312\python.exe"`），或
   - 直接把 `cordis.patch.yml` 里的占位符换成实际路径（改动只在一处，不会散落）。

> 注意：DSH 进程启动时继承环境变量，`setx` 之后要重启一次 DSH 才生效。

> 当前监听 11434 的是手动起的 `ollama serve`（托盘应用当时没自动拉起）。
> 托盘图标可能显示离线，不影响使用；重启电脑后托盘应用会用上面三个变量自己起服务。

---

## 5. 在 DSH 聊天框里怎么用

### 5.1 前提

1. Ollama 在跑、`qwen2.5:7b` 在列表里；
2. 插件行是启用状态（`Plugins` 里 `paper-reader`）；
3. **工具在会话开始时注入**——如果当前会话看不到这些工具，**新建一个会话**。

### 5.2 直接说人话就行

模型会自动选工具，不需要记工具名。复制这些句子即可：

```
读一下 D:\papers\attention.pdf，告诉我标题、页数、段落数
```

```
给这篇论文写一份 300–500 字的中文导览摘要，挑 3 个关键句，并生成朗读
```

```
把第 37 段翻译成中文
```

```
解释一下 multi-head attention 在这篇论文里的作用，原文在下面：
<粘贴一段英文>
```

```
这篇论文里 BLEU 28.4 是怎么达到的？先读第 120–140 段再回答
```

### 5.3 一个完整工作流

1. `ingest_document` → 拿到 `docId`（形如 `c813af7a6c33`）、标题、段落数组；
2. `summarize_for_reading` 传 `docId` → 摘要 + 关键句 + wav 路径；
3. 边读边用 `translate_to_zh` / `explain_term` 解决看不懂的段落。

> 摘要工具接受 `docId` **或** `markdown`。优先用 `docId`：全文已经在内存里，不用把 4 万字再贴一遍。

### 5.4 三个必须知道的点

- **`docId` 是进程内缓存**：插件重载、DSH 重启后失效（最多保留 8 篇）。失效会报
  `DOC_NOT_CACHED`，重新 `ingest_document` 即可。
- **聊天本身仍然走云端**：DSH 的对话回合需要联网；断网时聊天框用不了，请改用第 6 节的离线脚本。
  只有"解析 / 翻译 / 摘要 / 语音"这些**工具调用**是本地的。
- **一次一篇**：不做跨文档对比；要读第二篇就再 `ingest_document` 一次（旧的仍可凭 `docId` 访问，直到被淘汰）。

---

## 5.5 独立 WebUI（不依赖 DSH）

不想开 DSH 时，用本地网页版：

```powershell
# 一次性安装（直连 PyPI 会很慢，用镜像）
python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn gradio

cd C:\Users\skk\Documents\deepseek-harness\default-workspace\paper-reader
python gui\app.py                 # 自动打开 http://127.0.0.1:7860
```

界面：流萤春日配色（薄荷绿→鹅黄→淡粉渐变 + 半透明毛玻璃卡片），右上角「🌗 日夜模式」一键切换深蓝夜色；顶部 hero 卡片 → 检索 / 问答 Tabs → 左栏（上传、朗读引擎、一键总结、状态、音频）占 1/3，右栏（摘要、结构大纲、关键句、原文、划词面板）占 2/3 → 底部导出卡片。

| 白天（流萤春日） | 夜晚（深蓝毛玻璃） |
|---|---|
| ![day](docs/screenshots/ui-day.png) | ![night](docs/screenshots/ui-night.png) |

功能：关键词检索（高亮）、基于原文的智能问答（带段号引用）、结构大纲、划词翻译/解释、Markdown 笔记导出。

- 只监听 `127.0.0.1`，`share=False`，Gradio 遥测已关闭，`ssr_mode=False`（不需要 Node）；
- 解析直接调用插件自己的 `plugin/python/omnilector_bridge.py`，摘要/朗读逻辑移植在 `gui/pipeline.py`；
- **注意**：`plugin/lib/*.js` 与 `gui/pipeline.py` 是同一套 prompt 的两份实现，改一处要同步另一处；
- 详见 [docs/PHASE5.md](docs/PHASE5.md)。

---

## 6. 离线演练（不经过 DSH）

```powershell
cd paper-reader\scripts
# 断开 Wi-Fi / 拔网线后：
powershell -ExecutionPolicy Bypass -File .\run_offline_test.ps1
```

依次验证：解析 → 翻译 → 术语 → 摘要 → 语音，并统计非回环 TCP 连接。

退出码：`0` 通过且确实断网；`2` 管线通过但还有外网（无效演练）；`1` 失败。

最近一次断网实测：**44.9 s 全绿**，wav 3409 KB，日志在 `logs\offline_20261203_220851.log`。

---

## 7. 配置项（`plugin/cordis.patch.yml`）

| 键 | 默认 | 说明 |
|---|---|---|
| `python` | `D:\python\python.exe` | 装了 omnilector 的解释器 |
| `languages` | `zh` | OCR 语言包 |
| `layout` | `true` | 版面/表格分析 |
| `maxPages` | `80` | 超过就只处理前 80 页 |
| `timeoutMs` | `600000` | 单次解析超时 |
| `previewHead` / `previewTail` | `6000` / `1200` | 模型可见 Markdown 的头尾长度 |
| `ollama.baseUrl` | `http://127.0.0.1:11434/v1` | 只允许回环，否则直接报错 |
| `ollama.model` | `qwen2.5:7b` | 唯一模型 |
| `ollama.maxPromptTokens` | `2000` | 硬上限，超了就压缩或报错 |
| `ollama.timeoutMs` | `180000` | 单次推理超时 |
| `piper.exe` / `piper.voice` | 见上 | 本地 TTS |
| `piper.outputDir` | `D:\paper-reader-audio` | wav 输出目录 |
| `piper.lengthScale` | `1.02` | >1 更慢；句内节奏 |
| `piper.sentenceSilence` | `0.35` | 句间停顿秒数 |
| `piper.latinPolicy` | `skip` | 未收录英文的处理：`skip` 丢弃 / `keep` 保留 |
| `piper.maxChars` | `900` | 朗读长度上限 |
| `piper.glossary` | `{}` | 追加/覆盖术语读音表，如 `{ "qwen": "通义千问" }` |

改完 `cordis.patch.yml` 需要在 Plugins 里重载插件（或让 DSH 重启）才生效。

---

## 8. 故障排查

| 现象 / 错误码 | 原因 | 处理 |
|---|---|---|
| `OLLAMA_UNREACHABLE` | Ollama 没起 / 端口不对 | `ollama serve` 或重开应用 |
| `/api/tags` 为空但 `ollama list` 有模型 | 起服务时没带 `OLLAMA_MODELS` | 确认该变量存在后重启 Ollama |
| `OLLAMA_HTTP_404` | 模型名不对（例如多打了 tag） | 用 `ollama list` 里的完整名字 |
| `DOC_NOT_CACHED` | 插件重载或超过 8 篇被淘汰 | 重新 `ingest_document` |
| `PROMPT_TOO_LARGE` | 单段太长，压不到 2000 token | 按段落拆开调用 |
| `FILE_NOT_FOUND` / `UNSUPPORTED_FORMAT` | 路径不是绝对路径 / 扩展名不支持 | 用绝对路径；支持 `.docx .pdf .png .jpg .webp .tif` |
| `OMNILECTOR_MISSING` | 解释器里没装 omnilector | 用 `D:\python\python.exe -m pip install "omnilector[office,layout]"` |
| `PIPER_UNAVAILABLE` / `PIPER_TIMEOUT` | 路径错 / 被杀毒拦 | 检查 `piper.exe` 与 `.onnx` 路径 |
| `PIPER_FAILED` 且退出码 `3221226505` | 音色太新，旧引擎不支持多字符音素 | 换回 `huayan`，或按 `docs/TTS_UPGRADE.md` §4 升级引擎 |
| 朗读里英文被吞了 | 默认 `latinPolicy: skip` | 往 `piper.glossary` 加词，或改成 `keep` |
| 摘要只有几十个字 | 模型跑偏时会退化 | 重跑一次；仍不行就换更短的论文试 |
| 扫描件很慢 | CPU OCR，约 7–8 s/页 | 调小 `maxPages`，或先转成文字版 PDF |

---

## 9. 已知局限

- 段落切分是**文本流启发式**，不是出版方版面边界：多栏论文按 OCR 阅读序，首页作者区可能被合并成一段。
- 摘要 7B 有时会写成"逐节罗列"，而不是"问题→方法→结果→意义"；500 字硬上限会用「……」截断。
- 关键句取的是段落首句（模型只选段号），所以不会编造，但可能不是最漂亮的那一句。
- 不朗读全文，只读摘要；没有词级高亮。
- 语音是单说话人 VITS，**音色偏播报**；词表外的英文默认丢弃（见 §3.3 与 `docs/TTS_UPGRADE.md`）。

---

## 10. 改代码之后怎么生效

```powershell
# 只改 JS/Python 逻辑：
#   在 DSH 的 Plugins 里对 paper-reader 执行一次重载（本会话用 set_bundle 也能触发）
# 改了 package.json / 新增文件：
#   删除插件后重新安装：
#     Plugins → paper-reader → Remove，再 Add plugin 指向
#     <你克隆下来的仓库路径>\plugin
```

重载会清空 `docId` 缓存，属预期行为。

---

## 11. 版本管理

仓库：`https://github.com/2026-hjx/paper-reader`（Private）

```powershell
cd <你的本地仓库目录>
git init
git add .
git status          # 确认没有 logs/、*.wav、__pycache__、pip-*
git commit -m "feat: offline single-paper reader (Phase 0-4)"
git branch -M main
git remote add origin https://github.com/2026-hjx/paper-reader.git
git push -u origin main
```

首次推送用 **Personal Access Token** 当密码（不是 GitHub 登录密码）。
完整步骤、Token 与 SSH 两种方式、常见报错处理：见 [docs/GIT_SETUP.md](docs/GIT_SETUP.md)。
