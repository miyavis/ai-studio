# AI 漫剧 / 音乐 MV 导演生产工作室

> 适用于 AI Studio 0.15.0

> 工作台仅供查看。MV、小短片和漫剧均由 Agent 按制作 Skill 调用本地 CLI 推进。用户在对话中指定范围、暂停、选片或返工，无需打开网页。网页和 HTTP 接口均不接受修改、审批、重试或作业提交。旧工作台写入及派发执行兼容已退役；历史工程及回执仅供读取，续作通过正式 CLI 核对并迁移原有证据，不重投未确认作业。

本地 ComfyUI（官方 Desktop / Portable / 原生安装或秋叶整合包）驱动的 MV、小短片与漫剧生产。Agent 负责创意、歌词、剧本和分镜；制作工作台负责查看实际记录；统一导演流程负责项目状态、素材、首帧、视频、质检和交付。

MV、小短片和漫剧共用[表演和跨镜状态](docs/ai-studio-director/references/PRODUCTION_GUIDE.md#表演和跨镜状态)。关键镜可对齐歌曲标记、安排同一时刻的主动作与听者反应。续作直接核对已有质检凭据里的剪出帧观察，不增加制作阶段。

MV 与漫剧共享带节拍标记的表演和跨镜状态；漫剧正式视觉与交付、跨计划复用、字幕和中断恢复仍须真实证据。历史版本、测试数量及未实测范围见 [CHANGELOG.md](CHANGELOG.md)，不把旧版本实测当成当前成片验收。

先读 [制作 SKILL](docs/ai-studio-director/SKILL.md)（[安装说明](docs/ai-studio-director/README.md)）。常用授权及各领域命令只在 [项目命令参考](docs/ai-studio-director/references/PROJECT_COMMANDS.md) 维护；详细审批、模型和恢复门禁参见 [生产指南](docs/ai-studio-director/references/PRODUCTION_GUIDE.md)，参数见 [导演参考](docs/ai-studio-director/references/DIRECTOR_REFERENCE.md)。

## 前置条件

1. **已启动的本机 ComfyUI**：支持官方 Desktop、Portable、原生安装和秋叶布局的自动检测；实际所需节点、模型必须另外安装，部分视频/音频图仍使用自定义节点。
2. **Python 3.10+（推荐 3.12）**：可使用独立 Python，或启动器自动查找。优先级为 studio_python → COMFY_PYTHON → aki_python → 当前监听的 Python → 明确安装目录 → PATH → 有界安装目录探测。
3. **FFmpeg**：在 PATH 中，或安装 `imageio-ffmpeg`（脚本会自动使用其内置二进制）；`ffprobe` 可选，缺失时回退用 FFmpeg 解析媒体时长。
4. **可选本地 ASR**：按实际音乐分析路线明确配置 `requirements/asr.txt` 与本机 faster-whisper 权重，或导入授权时间字幕；不自动下载、联网安装或切换模型。旧 `mediakit-cli` 掐头去尾及 `edge-tts` 云端兜底属于历史脚本行为，不是当前正式导演默认；缺节点、权重或声音权利时报告缺项，不擅自安装或走云端。

5. **可选视觉质检**：`requirements/visual-qc.txt`（CPU 无界面版 OpenCV 与 NumPy）用于镜头位移分析。仅装入独立 AI Studio 测试环境或专用 `--target` 目录，按需通过进程级 `PYTHONPATH` 启用；不要安装到 ComfyUI/Torch 环境。不安装时继续使用原有 FFmpeg 采样和独立审片。

## 环境检测

先双击 `scripts/检测ComfyUI.bat`（或运行 `python -m ai_studio.cli.comfy_doctor --json`）。只读检查实际路径、硬件、已识别启动参数和工作流依赖，不安装、不上传、不入队；`ready` 只是依赖预检，并非 GPU 成功或质量验收。详见 [ComfyUI 环境配置与实测方案](docs/ai-studio-director/references/COMFYUI_ENVIRONMENT.md)。

## 快速开始

首次使用 CLI：在仓库根目录用实际运行 AI Studio 的 Python 执行 `python -m pip install -e . --no-deps`（仅安装本工程的可编辑包，不安装模型或可选依赖）。Windows 的 scripts 启动器会自动设置源码路径，无需安装。工作台或测试依赖分别见 requirements/。本项目依赖仓库根目录的 workflows、config.json 和 projects，使用源码检出，不支持脱离仓库的独立 wheel 部署。

从项目实际目录状态入手；续作不要先初始化或重跑。下面三条是日常入口（以已获授权的实际工程替换 `<工程>`）：

```powershell
python -m ai_studio.cli.workbench_status <工程> status --summary  # 续作先看真实进度
python -m ai_studio.cli.production --help                         # 常用委托与按需低层命令
python -m ai_studio.cli.production <工程> status                # 正式导演状态，核对初始化/迁移
```

逐命令的精确参数用 `python -m ai_studio.cli.production <工程> <COMMAND> --help`。不启动新作业即可获取这些帮助和状态；完整作品委托由 Agent 根据真实授权调用 `authorize`、`run`、`run-status`、`decide`、`resume`，不需要用户亲自逐镜执行。低层接口仍可按需查看，完整命令见 [项目命令参考](docs/ai-studio-director/references/PROJECT_COMMANDS.md)。

1. 创建/继续实际工程 `projects/mv/<歌曲名>/project.json`、`projects/short/<片名>/project.json` 或 `projects/comic/<剧名>/<集>/project.json`，由 Agent 根据创意、剧本/原创音乐企划和已知素材写入；禁止猜测已批准状态。参见文首制作 SKILL。
2. 通过 `python -m ai_studio.cli.production <工程> init --kind mv`（漫剧 `comic`）只读预览，确认后以返回 revision 增加 `--project-revision <SHA>` 初始化。保留原工程、旧素材和备份，不自动批准。
3. 按文首制作 SKILL 策划音乐定稿、时间轴或台本与对白、素材依赖、创作分镜。完整作品获得真实有限授权后，由 Agent 使用 `production authorize --project-revision <SHA> --spec <完整授权JSON对象>`、`run <run_id>`、`run-status <run_id>`，按实际候选和证据 `decide`、`resume`。在授权与预算内连续推进，不需要用户逐镜操作；已提交但未确认的作业只由 `recover` 查询原 ID/确切历史，不盲重投，合格候选保留。
4. `plan/review/approve/render/advance/compose` 及 `take-*` 是现有正式低层接口或明确的原作业核验手段；仅在实际 `--help`、计划与批准素材、音频 SHA/窗口、候选选择和授权满足时使用，不能绕过统一运行器的决策/身份门禁。目标为新文件。Pika H3 按实际批准图和明确声画条件生成，画内对白需绑定批准同源音频与发音窗口；MV 完整选定歌曲用于合成，镜头音频参考仅在确切批准的对应路线上有效，不默认注入全部歌曲切片。pi-H3 I2V/FL2VA 需显式选择，FL2VA 绑定批准真实尾帧；口型、画质仍须实机验收。
   - 漫剧正式成片需要当前候选实际双审、剪辑窗末态与冻结计划一致，并完成所需后期；未通过只能显式 `compose --draft` 产出无声草片，不记正式成片。MV 不强制新增双审。正式导出的字幕随精确选片绑定摘要；中断恢复只接纳原决策、选片、成片和字幕均可核验的证据，不重复渲染。

5. 已退役历史 MV/漫剧批处理及重复启动入口；新作和续作统一使用 `ai_studio.cli.production`，历史项目状态使用 `ai_studio.cli.workbench_status`。动画本地 Qwen3-TTS 或授权录音核听绑定见 [生产指南](docs/ai-studio-director/references/PRODUCTION_GUIDE.md#漫剧配音预阶段本地逐镜)，可选只读工作台见 [WORKBENCH](docs/ai-studio-director/references/WORKBENCH.md)。

`projects/`、模型权重、生成媒体和私人配置不纳入版本管理。保留所有历史候选；只在明确选择新候选时启动新作业，未确认作业先查原服务，不盲目重发。

MV、漫剧、小短片共用[美术风格库与运镜卡](docs/ai-studio-director/references/VISUAL_LIBRARY.md)，按作品选择画风。25–30 秒治愈、超梦及雨后微剧情短片复用 MV 流程；可按需查看 [短片预设与 Frame Atlas 参考](docs/ai-studio-director/references/SHORT_FILM_PRESETS.md)。正式状态与已登记的独立样片预览分别显示。

## 按需功能与历史工程说明

### 原生静帧派生与研究路线（0.9.0）

正式单镜 `render` 重复调用复用候选或报告已提交状态，明确 `new-take` 才重抽；`recover` 只查已记录的原作业 ID。新静帧超分通过 `upscale-plan → upscale-render → upscale-qc → upscale-finish` 派生候选，显式 Kandinsky 2× 原生图（INT8 ConvRot + FLUX VAE，先安装并核对官方权重），不改变已批准的源帧或三模型默认。ForecastCache 仅提供 `forecast-benchmark` Qwen 研究对照计划，不接入正式路由，不保证提速。详见 [生产指南](docs/ai-studio-director/references/PRODUCTION_GUIDE.md)。

### 生图模型策略

新建正式视觉项目默认采用 **Z-Image-Turbo + Fun 2602**，优先使用已安装的 Lite 8 步权重（12GB 显存）；文生图、已批准 pose/depth/canny 控制和原生遮罩修复都使用 Z-Image。新项目从 [主力模板](examples/production-zimage/project.json) 起步，素材任务示例的独立任务亦采用该文生图。多参考图/身份锁定尚无等效 Z-Image 路由，Qwen Image 2.1 + Fun 明确作为研究备用，需独立注册和批准；不得因为主力失败自动回退或牺牲已批准的参考图。 Qwen 身份参考研究优先每位角色单张原始参考，C 多视图仅作疑难候选；影视侧角与严格正交标准、真实 A/B/C 试点结论见正式[导演参考](docs/ai-studio-director/references/DIRECTOR_REFERENCE.md#图片提示词与首帧示例)。**Krea 2 Turbo FP8 美术路线已接入**：新工程的示例镜头 5 明确选 `krea-art`；MV/动画独立素材任务可以选择 `asset-art`，用于概念、封面、氛围和风格探索。Krea 不替换主力，不自动回退，不支持未验证的多参考图或结构控制；商业使用须满足社区许可条件。旧项目数据及已固定 SHA 的历史凭据保留，正式生产统一使用当前导演入口；旧工作流不静默替代新路线。Z-Image 和 Fun 2602 官方标注 Apache-2.0；Qwen 2.1 研究许可不自动允许商用，实际使用的全部权重、素材和模型另核验。**实机（RTX 5070 12GB，432×768）**：三模型文生图均成功，Z-Image 12.0s、Krea 8.0s、Qwen 38.6s；Fun 控制和遮罩修复均能输出，但高强度深度/姿态出现人脸缺陷，需逐镜视觉验收。精准遮罩修复黑区像素完全不变。参见 [模型接入说明及实测记录](docs/ai-studio-director/references/PRODUCTION_GUIDE.md)。

### 镜头导演、构图预演与跨镜质检

显式 production.camera 可以规划景别、机位、视角、焦距、主体位置和轴线；运行 python -m ai_studio.cli.director <项目目录> previs <镜号> 从三维代理场景导出布局、姿态、深度控制图和审核清单。见 [导演预演示例](examples/director-previs/project.json) 和 [导演指南](docs/ai-studio-director/references/PRODUCTION_GUIDE.md)。改机位或场景后的旧图不得继续作为已批准控制图。第 3/4 项新增跨镜参考锁、1/2 张参考与结构控制同图、人工分镜质检清单，以及 `python -m ai_studio.cli.production <项目目录> repair-plan <镜号> <attempt_id> <缺陷>` 只读修复规划。需要实际素材、审核与新计划批准，不能自动保证角色一致性，也不会自动重抽。0.8.0 第 5–8 项增加 `python -m ai_studio.cli.director <项目> dialogue <镜号>` 的对白导演预检，以及 `ai_studio.cli.production` 的 `lip-qc`、`video-qc`、`mouth-repair-plan` / `mouth-repair-apply`。仅分析已批准的现有素材；没有可信嘴部证据时须人工查看；定向合成仅处理已存在的静音修复图像序列，不自动生成口型、音轨或覆盖原候选。H3 原生音画路线仍需实际验收，不能用参考音频宣称原声逐采样复现。本节能力已随 0.8.0 提供，0.11.0 统一入口后仍需明确选用可证明的实际路线。

### 已有对白音轨的独立镜头闭环

`python -m ai_studio.cli.dialogue_take <项目> plan <镜号>` 可从已批准 PCM WAV、明确台词时间窗及参考图准备 Pika Ref2VA 的具体 API 图，按镜头绑定原音频，不将旁白送入口型参考。准备素材、检查所选实例的输入、人工执行既有图、校验实际 history 和静音视频、审片及原音轨无损后配为独立步骤。不会自行提交推理或生成声音，不替代已启用正式质量/DAG 闸门的项目。正式镜头的口型修复须绑定实际质检证据和人工缺陷确认；不得自动晋升。详见 [生产指南：对白严格绑定与口型修复](docs/ai-studio-director/references/PRODUCTION_GUIDE.md#10-对白与口型导演)。

### 素材任务与 MV / 动画双流程

`python -m ai_studio.cli.asset_tasks <项目> plan/status/flow` 规划共享资产库、独立任务依赖、批准引用和两种生产流程。明确 `render-plan` ID 后逐任务生成静帧，独立候选审核与批准，`promote --apply` 显式登记并保留原项目备份。未批准或失效的必要素材阻断正式镜头，MV 还须验证已授权现有音轨，动画核对场次及对白意图。看板只建议下一步，绝不自动批准、渲染、合成或上传发布。详见 [素材任务指南](docs/ai-studio-director/references/ASSET_TASKS_PLAN.md)、[MV 示例](examples/asset-flow-mv/project.json)、[动画示例](examples/asset-flow-animation/project.json)。

### 可选本地制作控制台

```powershell
python -m pip install -e . -r requirements/web.txt
python -m ai_studio.cli.workbench
```

在本机浏览器打开终端显示的 `http://127.0.0.1:8765`，或用 Windows 的 `scripts/启动制作控制台.bat`。可查看项目、素材、提示词、候选与队列。制作时间线仅查看不同阶段；候选对比和生产监控可随时打开，不自动运行作业或批准。Agent 用 `python -m ai_studio.cli.workbench_status <工程> status` 读取项目状态，用导演 CLI 运行和恢复任务。关闭浏览器不会取消作业。

## 仓库目录结构

```text
AI_Studio/
├── src/
│   └── ai_studio/            # 唯一应用源码包
│       ├── cli/              # 命令入口
│       ├── core/             # 生产、模型、审核与媒体业务
│       └── web/              # 工作台及静态前端
├── workflows/
│   ├── image/                # Z-Image、Krea、Qwen、控制与修复
│   ├── video/                # Pika Ref2VA 与 pi-H3
│   └── audio/                # ACE-Step 与 Qwen3-TTS
├── requirements/             # 按能力分离的 web、asr、test 依赖
├── scripts/                  # 工作台启动、环境检测、测试与版本同步
├── tests/
│   ├── unit/                 # 单元测试
│   ├── integration/          # 集成与流程回归
│   └── fixtures/             # 测试样例及历史回归夹具（非生产代码）
├── docs/                     # 操作、创作规范和导演指南
│   └── ai-studio-director/   # 可独立复制安装的 Agent Skill（唯一主技能）
├── examples/                 # 纯视觉基准示例
├── projects/                 # 本地工程、素材及输出（Git 忽略）
├── pyproject.toml            # Python 项目与包配置
├── config.json               # 全局配置
├── README.md
└── CHANGELOG.md
```

## 配置 `config.json`

| 字段 | 说明 |
|---|---|
| `studio_python` / `aki_python` | AI Studio 的 Python 绝对路径；后者为已有配置兼容，留空自动检测 |
| `comfy_url` | 留空时 Windows 检测本机 8188 和已监听的 ComfyUI 进程端口；多个服务必须明确选择；环境变量 COMFY_URL 优先 |
| `comfy_root` / `comfy_input` / `comfy_output` | 本机实际安装、输入、输出绝对路径；留空按选定服务的启动参数和安装位置验证，不从 AI Studio Python 推导 |
| `fps` | 出片帧率，默认 24 |
| `delivery_size` | 最终交付尺寸：`comic` / `mv` 各一组 `[宽, 高]`，默认 `768×1376` / `1376×768`（即精修后的物理像素）。可用 `project.json` 的 `delivery_size` 覆盖；要 1080p 需另加最终超分，插值补不了细节 |
| `batch_size` / `max_batch_size` | 批量提交大小与硬上限（默认 2 / 8）；只减少提交与轮询开销，不并发执行 GPU 作业 |
| `poll_history_limit` | 批量轮询时 `/history` 的历史条数上限；0 表示不限制 |
| `task_timeout_sec` / `render_cache.force_shots` | 批量任务等待上限（默认 14400s）；`force_shots` 里的镜号跳过指纹缓存强制重渲（如 `[26, 28]`），其余镜头仍严格按指纹判断，避免全局旁路导致改了提示词却不重渲 |
| `refine.enabled` / `apply_to` / `steps` / `denoise` | 含 `MiniMaxH3DirectorRefine` 节点的工作流的二采精修开关、范围（`all` 全部 / `climax` 仅高潮）、步数与重绘强度；默认 Pika Ref2VA 六步路径不使用 pi-H3 latent_upscale 精修 |
| `h3_backend` | 历史兼容选择项；当前正式 MV 与漫剧以批准 `production` 路线和实际工作流图为准，不由该配置自动换模型或灌入音频。Pika Ref2VA 使用实际批准参考图；画内对白仅在对应正式路线绑定批准同源音频和发音窗口时可尝试口型引导，MV 只在明确选择、实际图已证实的声画路线绑定歌曲区间，普通静音视觉不自动注入音频。pi-H3 I2V/FL2VA 需显式选择和适用的批准帧；不保证真实原声或口型，也不默默回退。 |
| 工程级 `mv_frame_mode` | 可选 `fl2va`，启用 MV 独立批准首尾图与静音视觉路径；每镜须明确 `keyframe_end_t2i_prompt`，合成时只使用已有授权 `music.source_file` 或 `compose:false`。未设置时不改变默认后端；H3 实际生成尚未验收 |
| 模型侧：DopeRef LoRA | `models/loras/minimax_h3_DopeRef_lora_diff.safetensors`（3.95 GB）只用于可选的 pi-H3 1.5 FL2VA 工作流，帮助参考锁定；Pika 使用独立的 Ref2VA INT8 + `pika_h3_flex_ref2va_v1_bf16.safetensors` 配置，不加载 DopeRef |
| `studio_dir` | 预留字段，当前脚本未使用；路径由脚本所在目录推导 |

批量配置的上限由 `MAX_BATCH_SIZE` 硬编码为 8，`batch_size` 超过上限时自动收敛到 8。批量提交只减少请求开销，不并发执行 GPU 作业；ComfyUI 仍按自身队列串行渲染。

## 常见问题

- **工程版本冲突**：先核对原工程、最新生产记录和备份，再决定是否重试。工作台仅供查看。

- **连不上服务或检测到多个实例**：先启动所需 ComfyUI，在配置中填写其实际地址（若只有一个实例可留空），运行检测后再生产。
- **缺节点/模型**：先运行 `scripts/检测ComfyUI.bat` 或 `python -m ai_studio.cli.comfy_doctor --workflow <API_JSON>`；按照报告和实际实例共用模型目录检查。不会自动下载或切换模型。
- **二采 OOM**：先把 `refine.apply_to` 改为 `climax`（只精修高潮镜）或把 `refine.enabled` 设为 `false`，再把 `batch_size` 降到 1、降低 `refine.steps` / `refine.denoise`。
- **制作中断或部分失败**：用 `python -m ai_studio.cli.workbench_status PROJECT status --summary` 查进度，再用 `python -m ai_studio.cli.production PROJECT run-status RUN_ID` 查原作业。先恢复已有任务，避免重复提交。

## 测试与文档

```powershell
# 全量离线回归（无需 GPU / ComfyUI）
python -m pip install -e . -r requirements/test.txt
python -m unittest discover -s tests
# 单独运行单元 / 集成测试
python -m unittest discover -s tests/unit
python -m unittest discover -s tests/integration
```

日常开发可使用同一 Python 的四档离线测试入口，不新增第三方依赖：

```powershell
python scripts/test_suite.py smoke                 # 关键生产、交付及选择器冒烟
python scripts/test_suite.py changed --base HEAD  # 当前暂存、未暂存、未跟踪变化
python scripts/test_suite.py changed --base <祖先提交> --list # 先看候选模块及原因
python scripts/test_suite.py unit                  # 全部单元测试（部分含 CPU 媒体处理）
python scripts/test_suite.py full --timings        # 全部测试与模块耗时，与发布 CI 发现范围一致
```

`changed` 默认基准为 HEAD，另合并基准到 HEAD 的已提交变更以及暂存、工作区、未跟踪（非忽略）文件。独立人物一致性研究、工作台 CSS/浏览器替身测试、明确普通测试模块、Markdown 文档分别选择对应测试或冒烟；共享测试夹具、删除/改名、基础/安全/配置或未知路径、未解决合并冲突或 Git 分析失败一律提示并回退 full。没有高置信的变更映射时不猜测。每次先列出实际基准、变更、选择原因、模块与测试数；运行后输出分层/耗时较长模块，`--timings` 逐模块输出完成数和耗时（含逐测试 setUp/tearDown，不含发现及类级初始化）；`--list` 只列出、不运行。日常专项不能替代正式版本全量回归，GitHub 发布工作流仍保留原始全量命令。


无 GPU / ComfyUI 的环境会跳过依赖真实服务的用例。

- 制作 SKILL（文首）：`docs/ai-studio-director/` 是完整可安装目录，涵盖 MV 与漫剧主线、用户授权、验收与交付、按需 references/examples 及许可。现行主技能及按需参考只在该目录中维护。
- [技能安装与使用](docs/ai-studio-director/README.md)：独立技能安装、真实运行前提及按需参考。
- [后续方案](docs/ROADMAP.md)：仓库唯一权威研发规划；技能中的后续方案是便携节选。
- [视觉导演工作流](docs/ai-studio-director/references/PRODUCTION_GUIDE.md)：正式导演环境、对白、资产、路由、审批、质检、恢复、超分及实机验收范围。
- `CHANGELOG.md`：本分支全部变更记录

## 流程与工作流核对

详见 [生产指南](docs/ai-studio-director/references/PRODUCTION_GUIDE.md)。在当前授权与计划下保留已通过候选，按原作业 ID 恢复或显式返工失败镜头。下方带旧版本号的章节仅供查阅历史实现。

## 0.4.0：低抽卡制作（可选质量模式）

现有工程默认保持原行为。对希望人工控制定妆、候选图和视频质量的工程，在 `project.json` 增加：

```json
{
  "quality": {
    "enabled": true,
    "preview_scale": 0.5,
    "preview_steps": 20,
    "storyboard_review": true
  }
}
```

以上为增量配置，不替换现有工程的 `shots` / 其他字段。预览仅为成本较低的构图探索（模型实机效果仍需确认）；高清重绘仍须复核，不能保证像素级复制。

### 先做图，不必启动完整生产

```powershell
python -m ai_studio.cli.review_shots <项目目录> render-images --mode mv
python -m ai_studio.cli.review_shots <项目目录> gallery
python -m ai_studio.cli.review_shots <项目目录> status
python -m ai_studio.cli.review_shots <项目目录> select preview 1 <当前候选ID>
python -m ai_studio.cli.review_shots <项目目录> render-images --mode mv
python -m ai_studio.cli.review_shots <项目目录> select image 1 <当前候选ID>
```

漫剧将 `--mode` 改为 `comic`。打开 `output/review/quality/gallery.html` 对照候选，状态输出含真实候选编号。定妆候选阶段用 `select anchor 0 <ID>`；已有外部指定 `character_ref_image` 或工程内 `character_ref.png` 时先用 `approve-reference` 批准，不会覆盖外部参考图。完整流程需要每个当前阶段的产出明确选择后续跑，等待审核退出码为 2，不是生成失败。正式图片选中后再次运行才晋升；尾帧回退模式同样需要选择。视频支持 `video` 阶段选片，`quality_critical:true`、高潮或口型镜优先。

只对需要改善的镜头登记重试，不删除旧图、视频或已选结果：

```powershell
python -m ai_studio.cli.review_shots <项目目录> retry image 2 --reason composition --count 2
python -m ai_studio.cli.review_shots <项目目录> retry video 5 --reason motion --seed 14327
```

同输入的历史候选也可显式重新选择（无需重新耗费算力）：

```powershell
python -m ai_studio.cli.review_shots <项目目录> select image 2 <历史候选ID> --from-history
```

输入已变化或文件内容校验失败的历史候选不能晋升。支持阶段 `anchor/preview/image/tail/video`、原因 `identity/composition/motion/lip_sync/artifact/other`。原因仅记录，不自动猜测如何改提示词；必要时先人工改 `project.json`。单镜 1–3 个候选，指定 seed 时仅一个；可在镜头设置 `quality_seeds: {"preview": 123, "image": 123, "video": 456}`。候选记录与内容哈希绑定，旧候选保存在独立目录；重试使依赖的下游审核失效，已有正式素材归档而非直接销毁。质量模式下不使用旧的全阶段 `force_shots` 抽卡方式。

### 角色与场景资产、预演

```json
{
  "visual_assets": {
    "characters": {
      "hero": {
        "name": "主角",
        "references": [{"path":"refs/hero.png", "approved":true, "view":"front"}]
      }
    },
    "scenes": {
      "room": {
        "references": [{"path":"refs/room.png", "approved":true}]
      }
    }
  },
  "shots": [
    {
      "shot_id": 1,
      "cast": ["hero"],
      "scene_id": "room",
      "continuity_group": "scene-a",
      "duration": 4,
      "keyframe_t2i_prompt": "...",
      "h3_motion_prompt": "..."
    }
  ]
}
```

已批准图片必须是工程内相对路径；每镜最多三张资产图，正式首帧还加已选构图预览作为主参考。 每张参考图也支持可选的 `sha256`，绑定批准时的内容；文件改变即需要复核。指定 `continuity_reset:true` 表示有意切换。参考图片和模型节点实际兼容性需在真实 ComfyUI 验证。显式 `cast: []` 表示空镜，不注入默认主角；显式角色列表统一用于首尾帧及视频提示词，只有未声明 cast 时才沿用原工程默认角色。

```powershell
python -m ai_studio.cli.storyboard <项目目录>
python -m ai_studio.cli.storyboard <项目目录> --report-only
python -m ai_studio.cli.storyboard <项目目录> --audio <已授权的已有音频文件>
python -m ai_studio.cli.review_shots <项目目录> approve-storyboard <正式审批页显示的版本ID>
```

预演输出 `output/storyboard/index.html`（可离线播放、拖动时间轴）、`timeline.json`、`continuity.json`，优先读取实际镜头时长文件；可指定授权已有音频做预演，默认不会合成音频。开启 `storyboard_review` 时，正式视频生成前会把正式审批稿单独保存到 `output/review/storyboards/<64位版本ID>/index.html` 并等待批准。请打开待审提示给出的正式稿，核对画面、镜长及页面上的版本 ID 后按上述命令批准；草稿、空版本或过期版本不能获批。正式审查产物及素材内容有变更时需重新审核，普通预演不会覆盖正式稿。普通 MV 旧项目的歌词校验及音频处理规则保持不变。可先确认所有低成本预览后打开预演，再决定哪些图进入正式生成。

### 已有素材与故障恢复

- MV 时间轴按实际带词镜头进行匹配，允许无前奏；对齐失败时不输出缺镜或总时长不符的切点。音频质检失败不会删除已有原文件或上次有效音轨。
- 漫剧旧项目的未绑定配音不会自动混入成片。通过当前 `ai_studio.cli.director_voice` 的 `import-audio` 导入已有授权录音，核听并用 `approve` 绑定当前台词与发声窗口；见[生产指南](docs/ai-studio-director/references/PRODUCTION_GUIDE.md#漫剧配音预阶段本地逐镜)。旧 `--confirm-voice` 不属于当前导演入口。
- ComfyUI 历史记录截断时会按未完成任务 ID 限频补查，不重复提交；允许在仓库外使用项目路径。


### Pika Ref2VA：已有音轨与嘴型

- **漫剧画内对白**：相应角色跟随已绑定录音的音节、停顿和收尾，其他人闭嘴聆听。该录音是最终混音里的一层，提示标为 `partially_copy`。**后配旁白**不上传音频，提示只要求画内人物自然反应、保持闭嘴，不虚构 `<Audio 1>`。
- **MV** 的每镜输入是原曲的对应切片。仅当它与成片该镜的唯一完整音轨窗口一致时标 `fully_copy`；模型帧格吸附、片尾截断/补齐或累计舍入导致窗口不一致时标 `partially_copy`。成片继续独立使用原音轨。有画内演唱者时只让该角色对词；只听原曲、画内人不唱时，把 `lip_sync` 设为 `false`，不另指定画外歌手，歌词仅是时间点，不新建说话人。若确实是一个独立画外歌手，则通过 `speaker` 指明不在画面中的歌手；画内人物不跟唱。无词片段也不会虚构台词。
- 仅借音色时标 `reference`，不要求复制原台词、信号或音节时序。关闭口型时，也请避免在 `h3_motion_prompt` 中同时指挥画内人物开口说话或唱歌。这些标记仅表达意图，不保证模型逐帧对齐或无损复制音频。离线预检可指定 `python -m ai_studio.core.prompts.lint project.json --video-mode pika_ref2va --production-kind mv`（或 `comic`）。
- 规范：[Pika 官方 Ref2VA 指南](https://github.com/Pika-Labs/Pika-H3-Flex/blob/main/docs/prompt-guidance.md)、[MiniMax 完整参考指南](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/docs/VIDEO_PROMPT_WRITING_GUIDE_ref_en.md)。

## 0.9.0：可选视觉导演流程

配置 `project.production.enabled: true` 及明确的本地视觉工作流后：

```powershell
python -m ai_studio.cli.production <项目目录> plan
python -m ai_studio.cli.production <项目目录> review <plan_id>
python -m ai_studio.cli.production <项目目录> approve <plan_id>
python -m ai_studio.cli.production <项目目录> render 1 <plan_id>
python -m ai_studio.cli.production <项目目录> qc --shot 1
python -m ai_studio.cli.production <项目目录> report
```

审批与当前项目、素材和模板版本绑定；技术失败不能跳过，候选与原素材不会被覆盖。控制图和遮罩需实际连接受支持的 ComfyUI 图。本机 ComfyUI 0.50.0 已完成常规图、单/双/三/四参考图、两类遮罩修复、姿态/深度/边缘控制小样及静态视频兼容验证；[60 秒纯视觉基准](examples/production-benchmark/project.json) 不代表已生成完整成片，H3 演出与口型未验收。详见 [导演指南](docs/ai-studio-director/references/PRODUCTION_GUIDE.md)。

## 版本发布

`pyproject.toml` 的 `[project].version` 是唯一版本源。发布时更新它，并在 `CHANGELOG.md` 写同版本的 `## [x.y.z]` 及发布说明。普通提交无需升版。运行 `python scripts/sync_versions.py --write` 同步说明文档、导演 Skill、各角色及清单，再用 `python scripts/sync_versions.py --check` 只读校验。历史记录、模型和协议各自保留原版本。

推送到 `main` 后，GitHub Actions 自动同步并运行离线回归。若有遗漏，发布任务会核对测试过的文件树并提交同步结果，需要允许 Actions 写入主分支。只有新版本才创建标签与 Release。已有标签只校验，不改写。可手动指定已有标签补发缺失的 Release。

## 开源协议 / License

本仓库由 AI Studio 作者有权授权的自有代码、文档和工作流配置采用 [Apache License 2.0](LICENSE)，版权与第三方许可说明见 [NOTICE](NOTICE)。

Apache-2.0 允许在遵守协议条款的前提下使用、修改、分发及商用项目代码。ComfyUI、第三方节点、模型及权重、依赖和外部工作流组件仍遵循其各自许可；例如 Qwen-Image-2.1 研究许可及 Krea 2 社区许可的使用限制不会因本仓库采用 Apache-2.0 而改变。模型和素材的授权需单独核验，用户项目及生成的媒体不因使用 AI Studio 而自动适用本协议。

Project-authored code, documentation and workflow configuration that the project authors have rights to license are available under Apache-2.0. Third-party components, models, weights and assets retain their own licenses; this repository's software license does not grant rights to user projects or generated media.
