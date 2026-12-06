# Phase 5 — 独立本地 WebUI（Gradio）

状态：**已跑通**。不经过 DSH，不联网，只监听 `127.0.0.1:7860`。

## 1. 交付物

```
gui/
├── app.py        # Gradio 界面：上传、一键总结、文本区、音频播放
└── pipeline.py   # 纯标准库管线：ingest → summarize → speak
```

启动：

```powershell
cd C:\Users\skk\Documents\deepseek-harness\default-workspace\paper-reader
python gui\app.py                 # 自动打开 http://127.0.0.1:7860
python gui\app.py --port 7861     # 换端口
python gui\app.py --no-browser    # 不自动开浏览器
```

## 2. 架构：为什么是"Python 重写"而不是"调用 JS"

插件是 JS 写的（跑在 DSH 宿主里）。独立 GUI 有两条路：

| 方案 | 优点 | 缺点 |
|---|---|---|
| 用 Node 跑 `plugin/lib/*.js` | 真正同一份代码 | 依赖 Node 运行时（本机只有 DSH 自带的那份），PyInstaller 打包会非常痛苦 |
| Python 重写管线 | 零外部运行时、可直接 PyInstaller | 逻辑重复一份 |

选了后者，并且**把重复面压到最小**：

- **解析**：直接 `subprocess` 调用插件自己的 `plugin/python/omnilector_bridge.py`，零重复；
- **摘要 / 朗读**：`gui/pipeline.py` 按 `lib/summarize.js`、`lib/tts-text.js` 逐条移植，
  **prompt 文案、token 预算（2000）、切块阈值（1200）、关键句规则、术语表全部保持一致**；
- 差异只在实现语言，行为对齐由两边各自的实测数据保证。

> 维护提醒：以后改 prompt 或术语表时，`plugin/lib/*.js` 与 `gui/pipeline.py` 要同步改。
> 如果后期想彻底消除重复，可以把 prompt 抽成 `shared/prompts.json` 两边读取。

## 3. UI 四个要素与实现

| 需求 | 实现 |
|---|---|
| 上传文件（PDF/Word/图片） | `gr.File(file_types=[...], type="filepath")` |
| 一键总结 | `gr.Button("一键总结")`，一次跑完 解析→摘要→语音 |
| 文本展示区 | 两个 `gr.Textbox`：**导览摘要** 与 **Markdown 原文**（都可复制） |
| 音频播放 | `gr.Audio(type="filepath")`，直接把 wav 路径交给浏览器 `<audio>` |

额外：进度区逐条显示「解析完成 1 页 · 637 字 · 6 段」「分段 1/1」「语音完成 35.5 秒」，
关键句区带段号，底部显示模型 / 端点 / 音色 / 音频目录。

进度不是假的：`run_pipeline` 在工作线程里跑，通过 `queue.Queue` 把消息推给 Gradio 生成器，
所以长任务期间界面每 0.4 s 刷新一次。

## 4. 离线与安全

- `GRADIO_ANALYTICS_ENABLED=False`、`HF_HUB_DISABLE_TELEMETRY=1` 在 import 之前设好；
- `launch(share=False)`，`ssr_mode=False`（Gradio 6 的 SSR 需要 Node，关掉）；
- 只绑定 `127.0.0.1`，实测 `Get-NetTCPConnection -LocalPort 7860` 只有回环监听，
  Python 进程没有任何非回环连接；
- 模型端点仍强制回环（`assert_loopback()`），写错地址会直接报错。

## 5. 本机实测

| 用例 | 结果 |
|---|---|
| 构建 Blocks | 正常（Gradio **6.33.0**） |
| 服务启动 | `http://127.0.0.1:7860/` 返回 200，页面含 `paper-reader` |
| 处理函数直跑（`sample_paper_text.pdf`） | 解析 637 字 / 6 段 → 摘要 213 字 → wav 35.5 s / 1527 KB，全流程 9 秒 |
| 监听地址 | `127.0.0.1`（非 `0.0.0.0`） |
| 外连 | 无 |
| **浏览器等价 API 全链路**（上传 + 触发 + SSE） | `RESULT: PASS`，返回 `✅ 完成` + Markdown + 221 字摘要 + 关键句 + wav(1600 KB) + 统计 |

### 5.1 网页点「一键总结」全红「错误」的原因（已修）

症状：终端里 `run_pipeline()` 一切正常（15 页 / 4 万字 / 49.9 秒语音），但网页点按钮后
每个输出框都显示红色 **错误**，终端也没有明显报错。

真正原因**不是** queue + yield 的线程问题，而是 Gradio 的**后处理安全检查**：

```
gradio.exceptions.InvalidPathError: Cannot move D:\paper-reader-audio\paper-reader-gui-....wav
to the gradio cache dir because it was not created by the application
or it is not located in either the current working directory or your system's temp directory.
```

`gr.Audio(type="filepath")` 要返回 wav 路径，而 wav 写在 `D:\paper-reader-audio`（既不在
cwd 也不在 `%TEMP%`），Gradio 拒绝把它发给浏览器，于是**整个事件**失败 —— 表现为所有输出
组件一起变红。管线本身是跑完的（日志里有 `done: summary ... audio ...`），所以"终端能跑、
网页报错"。

修法：`launch(..., allowed_paths=[cfg.audio_dir])`，把这个输出目录显式列入白名单。

同时按"更简单粗暴"的要求重写了 handler：

- 去掉 `queue.Queue` + 生成器 + 工作线程，改成**普通同步函数**，一次返回 7 个输出；
- 进度用 Gradio 自带的 `gr.Progress()`（在 `on_progress` 回调里 `progress(...)`）；
- `except Exception` 里 `traceback.print_exc()` 打印完整堆栈到终端，界面只显示最后一行；
- 上传值兼容 `str` / `Path` / `NamedString` / dict（Gradio 6 实际给的是 `NamedString`）。

回归脚本：`python scripts/probe_gui_api.py --port 7860`
（走 `/gradio_api/upload` → `/gradio_api/call/summarize` → SSE，和浏览器同一条路径）。

## 5.2 论文内搜索（关键词 + 高亮）

界面顶部新增一行：`论文内搜索` 输入框 + `搜索` 按钮，结果显示在独立的 HTML 面板里
（不碰摘要区，`max-height:340px` 可滚动）。

实现要点：

| 点 | 做法 |
|---|---|
| 数据来源 | `run_pipeline` 现在把 `paragraphs` 一并返回，存在 `gr.State` 里；搜索**不重新解析**、不调模型 |
| 匹配 | `casefold()` 子串匹配，大小写不敏感；每篇最多 30 条 |
| 高亮 | 先用 `re.finditer` 记录命中区间，再逐段 `html.escape` 后包 `<mark>`（先转义再拼接，不会注入） |
| 片段窗口 | 命中点前 80 字 / 后 160 字，超出部分加省略号 |
| 空态 | 未解析 → 红字提示先点「一键总结」；无命中 → 显示"没有找到…（全文 N 段）" |
| 回车 | `query.submit` 与按钮共用同一个 handler |

代码：`gui/search.py`（纯字符串处理，无依赖）+ `gui/app.py` 里的 `make_search_handler`。

实测（`sample_paper_text.pdf`，6 段）：

```
/summarize → ✅ 完成，摘要 255 字
/search "Transformer" → 找到 2 段包含「Transformer」… <mark> 已注入
```

验证方式：`python scripts/probe_gui_client.py <port>` —— 用 `gradio_client` 在**同一个会话**里
先 `/summarize` 再 `/search`，证明 `gr.State` 里的段落确实被后续事件读到。

单元测试：`python scripts/test_search.py`（highlight / snippet / 空结果 / 真实文档）。

## 5.3 智能问答（基于原文，带段号引用）

入口：搜索框旁边的 **「智能问答」** 按钮；或者直接在搜索框里输入问题按回车 ——
回车走一个路由器，`looks_like_question()` 判定是问题就问答、否则关键词搜索
（判定规则：以 `？/?` 结尾，或含 为什么/怎么/如何/哪些/是否/有没有/能否/是什么/多少/区别/吗）。

结果输出在**独立的 Markdown 区**（`### 🤖 智能问答` 开头的那个块），不覆盖搜索面板和摘要。

### 检索（不建向量库）

| 步 | 做法 |
|---|---|
| 切词 | 英文词（≥3 字符）+ 中文 2-gram / 3-gram，去掉"的/了/是/什么"这类虚词 |
| 同义词扩展 | 30 组中文提问词 → 论文里可能的说法：`优化器→optimizer/adam`、`模型→model/architecture`、`局限→limitation/缺点`… 中文提问、英文正文时这是召回的关键 |
| 打分 | `Σ min(出现次数,3) × 词长`，取 top 6；长段落不会靠体量取胜 |
| 兜底 | 补充"摘要/Introduction"附近段落（几乎总能回答"这篇做了什么"）；若一个词都没命中，只给摘要区，并提示"可能答不了" |
| 预算 | 段落标注 `[第 N 段]`，按 2000 token 预算装填，实测 407–1264 token |

### 防编造的三条硬规则（写在 system prompt 里）

```
1. 只能依据给出的段落回答，不得使用段落之外的知识；
2. 每条结论后面用（第 N 段）标注依据的段号；
3. 如果段落里找不到答案，只输出：根据提供的段落无法回答该问题。
   不得编造、不得猜测、不得用常识补充。
```

### 实测（真实 15 页论文 / 189 段）

| 问题 | 结果 |
|---|---|
| Transformer 相比循环网络有什么优势？ | 4 条优势，引用（第 3 段）（第 19 段）（第 94 段），1264 token |
| 这篇论文用了什么优化器？ | "这篇论文使用了 Adam 优化器。（第 83 段）"，554 token |
| 作者的午饭吃了什么？ | "根据提供的段落无法回答该问题。" —— **没有编造** |

`scripts/test_qa.py`（样例文档，含"可回答/不可回答"两类断言）、
`scripts/test_qa_paper.py`（真实论文）、`scripts/probe_gui_client.py`
（同一会话里 summarize → search → qa 全链路，`RESULT: PASS`）。

### 已知局限

- 检索是**关键词 + 同义词**，不是语义向量检索：同义改写特别刁钻的问题可能召回不到段落，
  此时会诚实地说"无法回答"，而不是乱答。
- 答案长度上限 200 字（`qa.answer` 里另有 600 字硬截断），长答案会被截断。
- 单篇论文、单轮问答：不保留对话历史，追问需要带上上下文。
  （历史只用于导出笔记，不参与下一轮 prompt。）

## 5.4 导出 Markdown 笔记

界面底部：「导出 Markdown 笔记」→ 生成后出现「下载 .md」按钮。

`gui/export.py` 负责拼装（纯字符串，无依赖）：

```
# 标题
## 元信息      页数 / 类型 / 字数 / 朗读引擎 / 导出时间
## 导览摘要
## 关键句      带段号
## 问答记录    本次会话的所有 Q&A（来自 gr.State）
## 原文 Markdown （>20 万字符时不内嵌，只留提示）
```

- 问答历史存在 `qa_history = gr.State([])`，每次 `/qa` 追加 `{question, answer}`；
  点「一键总结」会重置它；
- 落盘目录：`%TEMP%\paper-reader-notes\`，文件名 `<标题清洗后>-<时间戳>.md`；
- 文件放在 temp 是有意的：Gradio 只允许把 temp / cwd / `allowed_paths` 里的文件交给浏览器。

实测：`/export_note` 返回 `✅ 已生成 ...（1,375 字符）`，下载值被 Gradio 收进 cache，
导出文件里标题、元信息、摘要、关键句、`### Q1. 这篇论文提出了什么模型？` 及其带段号的答案、原文都在。

## 5.5 划词翻译 / 解释

Gradio **没有**"选中文本"事件（`gr.Textbox.select` 是组件获得焦点，不是划词），所以做了两层：

1. **可靠层**：右栏「划词翻译 / 解释」折叠面板里有一个输入框 + 「翻译」「解释」两个按钮，
   手动粘贴也能用；后端是 `gui/assist.py`（`translate()` / `explain()`，prompt 与插件里的
   `translate_to_zh` / `explain_term` 一致，同样受 2000 token 预算约束）。
2. **顺手层**：`demo.load(js=SELECTION_JS)` 注入一段脚本 —— 在原文 `textarea` 里 `mouseup` 时取
   `window.getSelection()`，在鼠标位置浮出两个按钮；点击后把文字写进隐藏输入框
   （原生 value setter + `input` 事件），再 `click()` 对应的 Gradio 按钮，结果回到同一个结果框。

如果 Gradio 升级改了 DOM，浮层会失效，但第一层仍然可用；脚本找不到元素只在浏览器 console 报警。

> 说明：本环境没有浏览器自动化，浮层只做了 **JS 语法校验（node --check）+ 页面 200 加载**，
> 真实点击行为未做人工确认。粘贴层与后端已用真实模型验证。

## 5.6 结构大纲（未实现，评估见交付说明）

## 5.6 结构大纲

在摘要下方用 `gr.Accordion("结构大纲", open=True)` 展示，来源是 `pipeline._outline_from_notes()`：
摘要那次 map-reduce 已经算出了每段的要点，**大纲复用这些要点**，只多花**一次**模型调用（约 5 秒），不再重跑文档。

- prompt 要求：一级 4–6 项、每项最多 3 个二级、总行数 ≤ 20、只输出大纲；
- 输出后按 `^\s*\d+(\.\d+)*[.、)]?\s+\S` 过滤，最多 20 行；
- 模型跑偏时用分段要点兜底生成编号列表；
- 大纲失败不影响摘要（`try/except` 包住，失败留空字符串）。

真实 15 页论文实测：

```
1. 研究背景
   1.1 现有方法的局限
   1.2 研究动机
2. Transformer模型
   2.1 模型结构
   2.2 优势
3. 自注意力机制
   3.1 机制原理
   3.2 多头注意力机制
...
7. 结论
   7.1 技术贡献
```

`prompt_max_tokens` 仍是 1228（< 2000）。大纲也会写进导出的 Markdown 笔记（`## 结构大纲`）。

## 5.7 划词浮层的第二个版本（修正）

第一次实现挂在 `demo.load(js=...)` 上、用 `window.getSelection()` 取文字 —— **两个原因导致浮层没出来**：

1. `<textarea>` 里的选中内容，`window.getSelection().toString()` 在 Chromium 里是空的，
   必须用 `textarea.selectionStart/selectionEnd` + `value.slice()`；
2. `demo.load(fn=None, js=...)` 只挂 JS 的监听在 Gradio 6 里不一定会执行。

修正版：

- 脚本改为 `launch(head=SELECTION_HTML)` 注入 `<head>`，用 500 ms 重试等待 `#md_box textarea` 出现后再绑定；
- 取词优先 `selectionStart/End`，拿不到再退回 `window.getSelection()`；
- 菜单节点用 `id="pr-sel-menu"`，滚动/点击外部自动关闭；
- 安装成功会打印 `[paper-reader] selection menu installed`，可在浏览器 Console 里确认。

已验证：脚本语法 `node --check` 通过、页面 200 且响应里包含该脚本与 `md_box`、服务端 stderr 为空。
真实鼠标划选仍需要你在浏览器里点一次确认（本环境没有浏览器自动化）。

## 5.8 UI 改版（Phase 7：视觉与排版）

| 改动 | 说明 |
|---|---|
| 顶部 hero 卡片 | `gr.HTML` 渲染：`LOCAL · OFFLINE` 胶囊 + 标题 + 一句话说明 + 模型/端点/引擎小字 |
| 两栏比例 | 左 `#pr_left` 固定 360px（scale=1），右 `#pr_right` 自适应（scale=2）→ 实测 360 : 954 |
| 检索 / 问答 | 合并为同一张卡片里的 `gr.Tabs`，各自有输入框和按钮，回车即提交 |
| 主题 | `gr.themes.Soft(primary_hue=blue, neutral_hue=slate, radius_size=lg, spacing_size=lg)` |
| 自定义 CSS | `gui/styles.css`，通过 `launch(css_paths=[...])` 引入 |
| 按钮 | 「一键总结」深蓝渐变 + 悬浮阴影；「提问」同色系；「搜索」为描边次要按钮 |
| 状态 / 音频 | 状态栏透明无边框；音频块用浅色卡片底 + 圆角 |

配色用 CSS 变量定义了两套（`:root` / `.dark`），跟随系统深色模式；Gradio 的原生灰色容器
（`main.contain`、`.styler`）都被覆写成透明，避免"卡片里套卡片"。

截图（真实页面，无头 Edge 1600×1250 拍摄）：

| 浅色 | 深色 |
|---|---|
| ![light](screenshots/ui-light.png) | ![dark](screenshots/ui-dark.png) |

> 这两张图是改版后的实际渲染结果，不是设计稿。改完后 `RESULT: PASS`（摘要 / 检索 / 问答 / 导出全部正常）。

## 5.9 流萤春日主题 + 日夜切换（Phase 8）

- 白日背景：`linear-gradient(135deg, #e0f2e9 0%, #fcf4e3 50%, #f8e6e8 100%)`（薄荷 → 鹅黄 → 淡粉）；
- 夜间背景：`linear-gradient(135deg, #0c1a24, #101a25, #16202c)`；
- 卡片：`rgba(255,255,255,.6)` + `backdrop-filter: blur(16px) saturate(120%)` + 薄荷色柔和阴影；夜间 `rgba(28,40,54,.55)`；
- 文字：深墨绿 `#1f3d33`（夜间 `#e3efe9`）；
- 右上角固定「🌗 日夜模式」按钮，JS 切换 `body.dark` 并写入 `localStorage.theme`；刷新后用注入脚本恢复。

**关键发现**：Gradio 6 会把 `css_paths` 里的选择器做容器作用域重写（`body.dark` 会变成 `.dark .gradio-container ... body`，永远不匹配），
所以最终把样式以 `<style>` 直接注入 `head`（`_head_html()`），全局生效——`body` 背景渐变、`body.dark` 变量切换才work。

组件细节修复：

| 问题 | 处理 |
|---|---|
| 上传框文字/图标被裁 | 去掉 Gradio 自带浮动标签，改用上方小标题（`.pr-field`）；虚线框压缩到 118px，图标 24px，内容居中 |
| 音色名太长被截断 | 下拉显示短名（慧慧 (SAPI) / Zira (English) / Piper · 花言），值仍是 `sapi:huihui` 等 |
| 音频掉在最下面 | 顺序固定为 上传 → 引擎 → 一键总结 → 状态 → 音频 → 统计；音频同样改为上方小标题 + 紧凑 60px 框 |
| 结构大纲占满首屏 | `open=False` 默认折叠 |

最终截图见 `docs/screenshots/ui-day.png` / `ui-night.png`（真实渲染）。

## 6. Gradio 6 的坑（已适配）

本机装的是 Gradio **6.33.0**，与网上多数 4/5 版教程有出入：

1. `gr.Textbox(show_copy_button=True)` → **已移除**，传了会 `TypeError`；
2. `gr.Blocks(theme=...)` → `theme` 移到 `launch()`（否则只给警告）；
3. `launch(show_api=...)` → 参数已不存在；
4. `launch(ssr_mode=...)` 默认可能是 True，会去找 Node 运行时 → 显式设 False。

## 7. 安装记录
```powershell
python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn gradio
```

直连 PyPI 在本机下载 30+ 依赖时会卡住（十分钟以上无进展），换清华镜像后 2 分钟内完成。

## 8. 下一步（打包成 exe）

GUI 已经只依赖 `python + gradio + 本地二进制（piper / ollama）`，PyInstaller 的可行路径：

1. `pyinstaller --noconfirm --name paper-reader --add-data "plugin/python/omnilector_bridge.py;plugin/python" gui/app.py`
2. **不要**把 omnilector / Piper / 模型打进去（太大）；启动时检测路径，缺失就提示用户配置 `PAPER_READER_*`；
3. Ollama 作为外部服务，安装包只负责提示"请先启动 Ollama"；
4. 若嫌 Gradio 打包臃肿，可换 PyWebView + 同一份 `pipeline.py`（UI 层重写，管线不动）。
