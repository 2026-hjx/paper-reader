# paper-reader 打包与部署说明（Windows）

本文档对应 `build.bat`，描述如何把本地 WebUI 打成可分发的 Windows 程序，以及运行时的依赖与常见问题。

- 程序类型：Gradio 本地 WebUI，打包为 **GUI 程序**（无黑框）
- 打包工具：PyInstaller
- 默认模式：**文件夹模式（--onedir）**，启动快、不被杀软拦、不吃临时目录权限

---

## 一、一键打包

```bat
cd /d D:\Projects\paper-reader
build.bat
```

或直接双击 `build.bat`。

脚本会自动：

1. 定位 Python（优先 `py -3`，其次 PATH 里的 `python`）
2. 检查并安装 PyInstaller（`pyinstaller>=6.16` + `pyinstaller-hooks-contrib`）
3. 清理 `build\`、`dist\` 和旧 spec
4. 把图标复制成 `app.ico`（保证打包后 favicon 名称稳定）
5. 调用 PyInstaller，产物在 `dist\paper-reader\`

> 打包前请先在任务管理器结束残留的 `paper-reader.exe`，否则 `dist\` 删不掉，脚本会直接报错退出。

### 打包命令核心参数

| 参数 | 作用 |
|---|---|
| `--onedir` | 文件夹模式（默认，`ONEFILE=0`） |
| `--windowed` | 不弹控制台黑框 |
| `--icon` | exe 图标 |
| `--paths gui` | 让 `import assist / pipeline` 在分析期可解析 |
| `--add-data "gui\*.py;gui"` | 把 gui 下所有 Python 文件带进包 |
| `--add-data "gui\styles.css;gui"` | 毛玻璃主题样式 |
| `--add-data "plugin\python\omnilector_bridge.py;plugin\python"` | PDF 解析桥 |
| `--add-data "app.ico;."` | 浏览器标签页 favicon |
| `--collect-all gradio` 等 | Gradio 的模板/主题/前端资源必须全量收集 |
| `--copy-metadata` | Gradio/FastAPI 等运行时需要读取包版本 |
| `--exclude-module torch` 等 | 瘦身，排除未使用的重型依赖 |

单文件模式（不推荐）：把 `build.bat` 里的 `set "ONEFILE=0"` 改成 `1`。
单文件每次启动都要把约 200MB 解压到 `%TEMP%`，容易触发
`Could not create temporary directory!`，且启动明显更慢。

---

## 二、产物与分发

```
dist\paper-reader\
├── paper-reader.exe        （约 25 MB）
└── _internal\              （约 175 MB，必须和 exe 一起分发）
    ├── app.ico
    ├── gui\app.py / styles.css / ...
    └── plugin\python\omnilector_bridge.py
```

- 分发时把**整个 `dist\paper-reader` 文件夹**压缩成 zip 即可（例如 `paper-reader-windows.zip`）。
- 不要只发 exe，缺 `_internal` 会直接启动失败。
- 建议解压到**非中文路径**（如 `D:\paper-reader`），避免少数组件对中文路径处理异常。

---

## 三、运行环境（用户侧）

程序本身自带 Python 与 Gradio，但以下外部依赖仍需用户自行准备：

1. **Ollama**：`ollama serve` 保持运行，并已 `ollama pull qwen2.5:7b`
   - 未启动时界面正常打开，顶部会显示友好提示，不会崩溃。
2. **系统 Python + omnilector**：PDF/Word 解析由 `omnilector_bridge.py` 调用**系统 Python**完成。
   - 安装参考 README：`pip install omnilector[office,layout]`、`omnilector download --lang zh`
   - 可执行文件会自动寻找 `py -3` 或 PATH 中的 python，并优先选择能 `import omnilector` 的那个。
   - 如需指定：设置环境变量 `PAPER_READER_PYTHON=<python.exe 绝对路径>`。
3. **PyMuPDF**：用于图表提取与极速纯文本模式（随 omnilector 环境安装即可）。
4. **语音**：Windows SAPI 开箱可用；Piper 需要本机 `piper.exe` 与音色模型。

---

## 四、运行机制（排查问题时看这里）

- **`_MEIPASS` 路径**：onedir 下数据在 `_internal\`，程序通过 `resource_file()` 定位
  `styles.css`、`omnilector_bridge.py`、`app.ico`，不依赖当前工作目录。
- **无控制台**：launcher 把 `stdout/stderr` 重定向到日志文件；未捕获异常会弹 Windows 消息框。
- **TEMP 重定向**：启动时把 `TEMP/TMP` 指到 exe 所在目录（可用 `PAPER_READER_TEMP` 覆盖），
  避免系统临时目录权限/杀软问题。注意：单文件模式的解压发生在 Python 启动之前，
  这里管不到，所以推荐 onedir。
- **子进程静默**：调用 python / piper / powershell 时都加了 `CREATE_NO_WINDOW`，不会闪黑框。
- **自动开浏览器**：服务真正起来后由后台线程调用系统默认浏览器打开 `http://127.0.0.1:7860`。
  端口被占用会自动顺延到 7861、7862……；`PAPER_READER_NO_BROWSER=1` 可禁用。

### 目录与环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `PAPER_READER_AUDIO_DIR` | `D:\paper-reader-audio` | 朗读 wav 输出目录 |
| `PAPER_READER_IMAGES_DIR` | `D:\paper-reader-audio\images` | 图表缓存目录（按文档 hash 分子目录） |
| `PAPER_READER_PYTHON` | 自动探测 | 解析用系统 Python |
| `PAPER_READER_TEMP` | exe 所在目录 | 运行时临时目录 |
| `PAPER_READER_NO_BROWSER` | 未设置 | `1` = 不自动开浏览器 |
| `PAPER_READER_TTS_ENGINE` | `sapi` | `sapi` 或 `piper` |

日志：`%LOCALAPPDATA%\paper-reader\logs\paper-reader.log`

---

## 五、内置的安全与保护默认值

| 项目 | 默认 | 位置 |
|---|---|---|
| 上传大小上限 | 50 MB（`max_file_size` + handler + bridge 三层） | `gui/app.py`、`omnilector_bridge.py` |
| 正文截断 | 50,000 字，状态栏提示 | `gui/pipeline.py` |
| 解析超时 | 90 秒，超时杀子进程 | `gui/pipeline.py` |
| 监听地址 | 强制 `127.0.0.1`，拒绝 `0.0.0.0` | `gui/app.py` |
| 缓存清理 | 启动时清理 24 小时前的 Gradio 上传与图表 | `gui/app.py` |
| 图表提取 | 默认关闭，按需勾选 | UI 复选框 |
| 极速纯文本 | 默认关闭；勾选后绕过 omnilector | `omnilector_bridge.py` |

> 极速模式会丢失排版，长文本容易产生 AI 幻觉；界面底部已有全局免责声明。

---

## 六、常见问题

| 现象 | 原因 / 处理 |
|---|---|
| 双击 exe 没反应 | 看 `%LOCALAPPDATA%\paper-reader\logs\paper-reader.log`；启动失败会弹消息框 |
| 报 `Could not create temporary directory!` | 单文件模式临时目录问题。改 `ONEFILE=0` 重新打包，或加 `--runtime-tmpdir` |
| 浏览器没自动打开 | 手动访问 `http://127.0.0.1:7860`；检查 `PAPER_READER_NO_BROWSER` |
| 顶部提示 Ollama 不可用 | 启动 `ollama serve`，确认 `ollama pull qwen2.5:7b`，刷新页面 |
| 上传后解析报 `OMNILECTOR_MISSING` | 系统 Python 没装 omnilector，或 `PAPER_READER_PYTHON` 指错 |
| 解析卡在版面分析 | 勾选「极速纯文本提取（长文/乱码时必选）」 |
| 图表是倒的/镜像的 | 已自动按 PDF 矩阵摆正；仍有问题可用画廊上方旋转/镜像按钮手动修正 |
| 没有图表 | 纯矢量绘制的图不在 `get_images()` 里；或未勾选图表提取 |
| 杀软误报 | 文件夹模式 + 把整个目录加入白名单；exe 无签名，属正常现象 |
| 端口被占用 | 自动顺延；也可 `--port 7870` 指定 |

---

## 七、重新打包的触发条件

| 改动 | 是否需要重新打包 |
|---|---|
| `gui/app.py`、`gui/pipeline.py` 等 | 是（编译进 exe） |
| `plugin/python/omnilector_bridge.py` | 是（`--add-data` 的静态副本） |
| `gui/styles.css`、`app.ico` | 是 |
| 只改 `build.bat` | 是（重新执行） |
| 只改本 README/BUILD 文档 | 否 |

---

## 八、快速自检清单

- [ ] `dist\paper-reader\_internal\gui\app.py` 存在
- [ ] `dist\paper-reader\_internal\gui\styles.css` 存在
- [ ] `dist\paper-reader\_internal\plugin\python\omnilector_bridge.py` 存在
- [ ] `dist\paper-reader\_internal\app.ico` 存在
- [ ] 双击 exe 无黑框，浏览器自动打开
- [ ] 上传示例 PDF 能出摘要、大纲、图表
- [ ] 断网后（本地 Ollama 正常运行）功能不受影响
