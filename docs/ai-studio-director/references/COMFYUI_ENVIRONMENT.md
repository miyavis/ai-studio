# ComfyUI 多环境检测与启动参数实测

> 适用于 AI Studio 0.16.0

在实际 AI Studio Python 中先从仓库根目录执行 `python -m pip install -e . --no-deps`；Windows scripts 启动器自动定位源码。

## 安装和诊断

可选择官方 Desktop（建议独立稳定与测试实例、共用模型）、官方 Portable、手动安装或已有秋叶整合包。不同安装方式不代表自定义节点或模型已具备；保留既有环境作为回退，避免重复复制权重。

在 AI Studio 目录中双击 `scripts/检测ComfyUI.bat`，或使用独立 Python：

```powershell
python -m ai_studio.cli.comfy_doctor --json
python -m ai_studio.cli.comfy_doctor --workflow workflows/image/production_zimage_t2i_api.json
```

默认展示所有 API 图；指定图时，只要有未验证依赖或缺失项就返回退出码 2。检测仅查询所选服务的 `/system_stats` / `/object_info`，不运行工作流或安装依赖。若某项为 `needs_check`，例如无法枚举的模型加载器，仍需单独核验。

配置文件字段：`studio_python`（独立解释器）、`comfy_url`（所选实例地址）、`comfy_root`（实际含 main.py 的目录）、`comfy_input`、`comfy_output`（输入输出独立绝对路径）。当前 Windows 探测以实际监听进程为证据，多个服务时要求明确地址，不自动选择另一套安装。相对启动目录无法安全推断时请明确路径。已有 `aki_python` 继续有效。Desktop 允许共享模型但输入与输出可以分别指定，不应由模型目录或解释器反推。

H3 工作流使用 `MiniMaxH3MemoryEfficientSageAttentionPatch` 时，节点出现在 `/object_info` 不等于 SageAttention 可运行。用 `comfy_doctor --workflow <待用 API 图>` 检查。当前本机实例的有限原作业历史若证实该节点初始化失败，正式生产会在写入提交意图和发送 GPU 作业前停止；无证据（例如重启后）报未知、当前本机工作流需检查（`needs_check`），自动 Runner 同样不派发 Sage，允许明确授权的单镜 `production render` 验证未知路线，不猜测包是否可用，也不会自动安装。已在实机验证 `lowvram-8` 的实例上，新竖屏 Pika 静音/画外旁白镜头应在审批前按[适配规则](DIRECTOR_REFERENCE.md)显式选 `pika_attention_backend: lowvram-8` 并预检实际图；冻结计划不静默改写，口型/其他路线不盲切。

如果 Runner 报 SageAttention 预检拦截且无原作业，先核实实例：当前实例已明确失败则先修复环境并重新预检；仅未知时经明确授权可显式 `python -m ai_studio.cli.production <项目> render <镜号> <已审批计划 ID>`，再恢复 Runner。只写了本地预算预留的拦截不等于有 GPU 作业，核对 `job_id` 及原作业凭据。尚有已提交或未确认的原作业则先核对/恢复原作业，不能重发。

## FFmpeg：质检复现与成片编码分离

不同 FFmpeg/ffprobe 构建即使读取同一视频，取样亮度等数值也可能不同。不要通过全局更换 PATH、修改历史记录或放宽 QC 来让旧采用记录通过。导演台支持以下可选的进程环境变量，值为本机可信且存在的绝对可执行文件路径（不写入工程 JSON）：

- `AI_STUDIO_QC_FFMPEG`：生产 QC 取样解码器。
- `AI_STUDIO_QC_FFPROBE`：生产 QC 视频流探测器。
- `AI_STUDIO_ENCODE_FFMPEG`：导演台正式合成的 FFmpeg 编码器；需要具备实际使用的编码器（如 libx264 和 AAC）。未设置这些变量时保持原有工具发现方式。

新视频采用记录固定实际 QC 两个可执行文件的 SHA-256，并继续核验完整客观 QC 指纹；换工具或结果变化都应阻断。旧记录没有工具 SHA 时，只能用实际原工具链重算并证明完整历史 QC 指纹完全相同。找不到原工具或不能精确重现时保持阻断，不假定任一版本等价，也不修改旧证据；仅更换成片编码器不会改变 QC 工具。

Windows PowerShell 示例（在真实仓库根目录运行，将示例路径替换为本机实际工具；对旧工程使用原先实际质检工具）：

```powershell
$env:AI_STUDIO_QC_FFMPEG = 'C:\Tools\OriginalQC\bin\ffmpeg.exe'
$env:AI_STUDIO_QC_FFPROBE = 'C:\Tools\OriginalQC\bin\ffprobe.exe'
$env:AI_STUDIO_ENCODE_FFMPEG = 'C:\Tools\FullFFmpeg\bin\ffmpeg.exe'
& $env:AI_STUDIO_QC_FFMPEG -version
& $env:AI_STUDIO_QC_FFPROBE -version
& $env:AI_STUDIO_ENCODE_FFMPEG -encoders
.\scripts\启动制作控制台.bat
```

这些赋值仅对当前 PowerShell 会话及它启动的子进程有效；工作台/生产 CLI 在同一进程环境内继承。已有工作台服务不会自动获得设置，需要在安全的空闲状态下用此环境重新启动。无需写入系统或用户级环境变量或改写私人配置；若缺少合适工具，先核验安装选择，不在启动时自动下载安装。

## 启动参数配置原则

诊断会报告实际 ComfyUI/PyTorch 版本、显存/RAM 与识别的启动参数，并给出建议；**不改写启动设置**。以下是实测方案，不是已经验证的最优组合。

- 首先用官方默认动态显存、异步卸载与默认注意力跑基准。
- 注意力后端分别比较 PyTorch SDPA、SageAttention、FlashAttention、Comfy Kitchen（仅当前构建实际支持时）；不要叠加互斥参数。自定义 H3/KJ 节点可能使用独立后端，需要另行验证。
- 12GB 显卡不要直接套用 `--gpu-only` / `--highvram`；对于视频大模型，比较保留显存、动态内存、异步卸载以及缓存设置。动态显存开启时某些传统模式无效；以实例实际 --help 为准。
- 不直接启用所有实验性 `--fast` 特性。先验证型号、PyTorch/CUDA 兼容及单个参数效果，保留可复现的官方默认配置。
- 每轮只更改一种因素，固定工作流、输入、模型、seed、分辨率。分别记录冷启动/热缓存耗时、峰值显存、系统内存、OOM、视觉差异；为生图、静音视频、超分确定各自配置。此处未做 GPU A/B 测试。

官方参考：[Desktop 安装](https://docs.comfy.org/installation/desktop/overview)、[实例设置](https://docs.comfy.org/installation/desktop/usage/settings)、[Portable 安装](https://docs.comfy.org/installation/comfyui_portable_windows)、[启动参数](https://github.com/Comfy-Org/docs/blob/main/development/comfyui-server/startup-flags.mdx)。
