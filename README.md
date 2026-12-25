# AI 漫剧 / 音乐 MV 全自动生产线

本地 ComfyUI（官方 Desktop / Portable / 原生安装或秋叶整合包）驱动的批量出片脚本：从 `project.json` 分镜出发，自动完成配乐/编曲、配音、关键帧绘制、H3 视频渲染、字幕与成片合成。

> **0.9.1 基线**：官方 Desktop / Portable / 原生 / 秋叶环境检测、已批准对白音轨独立镜头绑定与口型质检修复凭据、Apache-2.0 许可。云端 771 项离线回归（770 通过、1 可选依赖跳过），Astra Ultra 独立终审 73/73 通过。Windows 启动器、真实 H3/MuseTalk 口型与性能仍待实机验收，正式 DAG 自动提交保持原有审批边界。

> **当前版本 0.10.0**：可选本机 SKILL 制作控制台。原始 MV/comic 工程、审批账本与 CLI 保持唯一业务来源；无需 LLM API，无云服务或重复数据库。不自动开始渲染或审批。842 项云端离线回归（841 通过、1 项可选依赖跳过），独立高推理终审 GO；Windows/GPU/真实浏览器尚待实机验收。见 [工作台使用指南](docs/WORKBENCH.md)。

> **0.8.0 基线**：素材 DAG 与 MV/动画双流程、镜头导演和连续性质检、定向修复、Z-Image + Fun 2602 主力、Krea 2 Turbo 美术、Qwen 2.1 研究备用。原有入口和既有项目审批保持不变；使用方法见 [视觉导演工作流](docs/PRODUCTION_GUIDE.md)。

> **0.9.0 可靠性修复**（整合原计划 0.8.1，未独立发布）：静帧候选按实际批准画布验收，错尺寸不入库；所有局部修复按原图/遮罩逐像素核验；实际应用锁定画风和可用负词。素材任务保存提交作业凭据、支持显式恢复，并复用同配方已成功的候选。看板显示可核验的下一步，规划仅在当次调用复用 DAG。详细使用见 [素材指南](docs/ASSET_TASKS_PLAN.md) 与 [视觉导演指南](docs/PRODUCTION_GUIDE.md)。

## 0.9.0 新增能力（尚未 Windows GPU 实测）

正式单镜 `render` 重复调用复用候选或报告已提交状态，明确 `new-take` 才重抽；`recover` 只查已记录的原作业 ID。新静帧超分通过 `upscale-plan → upscale-render → upscale-qc → upscale-finish` 派生候选，显式 Kandinsky 2× 原生图（INT8 ConvRot + FLUX VAE，先安装并核对官方权重），不改变已批准的源帧、三模型默认或旧 MV/漫剧入口。ForecastCache 仅提供 `forecast-benchmark` Qwen 研究对照计划，不接入正式路由，不保证提速。详见 [生产指南](docs/PRODUCTION_GUIDE.md)。

## 生图模型策略（0.8.0）

新建正式视觉项目默认采用 **Z-Image-Turbo + Fun 2602**，优先使用已安装的 Lite 8 步权重（12GB 显存）；文生图、已批准 pose/depth/canny 控制和原生遮罩修复都使用 Z-Image。新项目从 [主力模板](examples/production-zimage/project.json) 起步，素材任务示例的独立任务亦采用该文生图。多参考图/身份锁定尚无等效 Z-Image 路由，Qwen Image 2.1 + Fun 明确作为研究备用，需独立注册和批准；不得因为主力失败自动回退或牺牲已批准的参考图。**Krea 2 Turbo FP8 美术路线已接入**：新工程的示例镜头 5 明确选 `krea-art`；MV/动画独立素材任务可以选择 `asset-art`，用于概念、封面、氛围和风格探索。Krea 不替换主力，不自动回退，不支持未验证的多参考图或结构控制；商业使用须满足社区许可条件。旧项目及已固定 SHA 的旧入口保持不变。Z-Image 和 Fun 2602 官方标注 Apache-2.0；Qwen 2.1 研究许可不自动允许商用，实际使用的全部权重、素材和模型另核验。**实机（RTX 5070 12GB，432×768）**：三模型文生图均成功，Z-Image 12.0s、Krea 8.0s、Qwen 38.6s；Fun 控制和遮罩修复均能输出，但高强度深度/姿态出现人脸缺陷，需逐镜视觉验收。精准遮罩修复黑区像素完全不变。参见 [模型接入说明及实测记录](docs/PRODUCTION_GUIDE.md)。

## 镜头导演、构图预演与跨镜质检（0.8.0）

显式 production.camera 可以规划景别、机位、视角、焦距、主体位置和轴线；运行 python -m cli.director <项目目录> previs <镜号> 从三维代理场景导出布局、姿态、深度控制图和审核清单。见 [导演预演示例](examples/director-previs/project.json) 和 [导演指南](docs/PRODUCTION_GUIDE.md)。改机位或场景后的旧图不得继续作为已批准控制图。第 3/4 项新增跨镜参考锁、1/2 张参考与结构控制同图、人工分镜质检清单，以及 `python -m cli.production <项目目录> repair-plan <镜号> <attempt_id> <缺陷>` 只读修复规划。需要实际素材、审核与新计划批准，不能自动保证角色一致性，也不会自动重抽。0.8.0 第 5–8 项增加 `python -m cli.director <项目> dialogue <镜号>` 的对白导演预检，以及 `cli.production` 的 `lip-qc`、`video-qc`、`mouth-repair-plan` / `mouth-repair-apply`。仅分析已批准的现有素材；没有可信嘴部证据时须人工查看；定向合成仅处理已存在的静音修复图像序列，不自动生成口型、音轨或覆盖原候选。H3 原生音画路线仍需实际验收，不能用参考音频宣称原声逐采样复现。本节能力已随 0.8.0 提供，需明确启用，不替代已有项目的默认入口。

## 已有对白音轨的独立镜头闭环（0.9.1）

`python -m cli.dialogue_take <项目> plan <镜号>` 可从已批准 PCM WAV、明确台词时间窗及参考图准备 Pika Ref2VA 的具体 API 图，按镜头绑定原音频，不将旁白送入口型参考。准备素材、检查所选实例的输入、人工执行既有图、校验实际 history 和静音视频、审片及原音轨无损后配为独立步骤。不会自行提交推理或生成声音，不替代已启用正式质量/DAG 闸门的项目。正式镜头的口型修复须绑定实际质检证据和人工缺陷确认；不得自动晋升。详见 [生产指南：对白严格绑定与口型修复](docs/PRODUCTION_GUIDE.md#10-对白与口型导演)。

## 素材任务与 MV / 动画双流程（0.8.0）

`python -m cli.asset_tasks <项目> plan/status/flow` 规划共享资产库、独立任务依赖、批准引用和两种生产流程。明确 `render-plan` ID 后逐任务生成静帧，独立候选审核与批准，`promote --apply` 显式登记并保留原项目备份。未批准或失效的必要素材阻断正式镜头，MV 还须验证已授权现有音轨，动画核对场次及对白意图。看板只建议下一步，绝不自动批准、渲染、合成或上传发布。详见 [素材任务指南](docs/ASSET_TASKS_PLAN.md)、[MV 示例](examples/asset-flow-mv/project.json)、[动画示例](examples/asset-flow-animation/project.json)。

## 可选本地制作控制台（0.10.0）

```powershell
python -m pip install -r requirements-web.txt
python -m cli.workbench
```

在本机浏览器打开终端显示的 `http://127.0.0.1:8765`，或用 Windows 的 `启动制作控制台.bat`。项目发现、图片/音视频预览、提示词编辑、已有候选审核与显式登记、真实队列及工作台任务状态共用原有业务层。Agent 使用 `python -m cli.workbench_status <工程> status/next/wait` 查询共享持久状态，不需要记住之前聊天里的选片结果。界面只处理受支持的显式动作，专业工作流保留 CLI；不支持公网暴露，不自动唤醒已退出的 Agent，也不构造虚假采样进度。

## 功能一览

| 流水线 | 入口 | 主要阶段 |
|---|---|---|
| 横屏音乐 MV | `cli/run_mv.py` | 原生编曲一次直出 → ASR 智能掐头去尾 + 音画对轴 → 首帧 → Pika H3 Ref2VA（按镜裁切歌曲音频作口型参考）→ SRT/LRC/切点表 → 合成 `成片.mp4`；可选 pi-H3 |
| 竖屏漫剧 | `cli/run_comic.py` | 器乐 BGM → Qwen3-TTS / Edge-TTS 配音 → 参考帧 → Pika H3 Ref2VA（TTS 参考驱动画内口型）→ 台词/字幕 → 混音 + 硬字幕烧录成片；可选 pi-H3 FL2VA |

两条流水线都支持**断点续跑**：已存在的 `song.*` / `bgm.*`、`keyframes\*.png`、`output\shot_*.mp4` 会自动跳过；已有漫剧配音只有在台词、说话人、声线配置与文件内容绑定一致时才能复用。关键帧、pi-H3 尾帧与视频按**内容指纹**续跑（提示词、时长、seed、参考图或工作流变化后会自动重做该镜），指纹记录在输出目录的 `.render_fingerprints.json`；删掉单镜素材后重跑只补该镜再重新合成。关键帧、尾帧、视频与本地 Qwen3-TTS 按镜**批量提交**（大小见 `config.json` 的 `batch_size`），结果按镜号映射回对应文件，单镜失败不影响其他镜；Edge-TTS 仍逐镜串行作为兜底。二采精修范围由 `config.json` 的 `refine.apply_to` 控制：`all` 为全部镜头，`climax` 为仅高潮镜。Pika 后端只需关键帧，不生成 pi-H3 FL2VA 尾帧。

## 前置条件

1. **已启动的本机 ComfyUI**：支持官方 Desktop、Portable、原生安装和秋叶布局的自动检测；实际所需节点、模型必须另外安装，部分视频/音频图仍使用自定义节点。
2. **Python 3.10+（推荐 3.12）**：可使用独立 Python，或启动器自动查找。优先级为 studio_python → COMFY_PYTHON → aki_python → 当前监听的 Python → 明确安装目录 → PATH → 有界安装目录探测。
3. **FFmpeg**：在 PATH 中，或安装 `imageio-ffmpeg`（脚本会自动使用其内置二进制）；`ffprobe` 可选，缺失时回退用 FFmpeg 解析媒体时长。
4. 可选：`mediakit-cli`（提供 ASR 掐头去尾，缺失时跳过）、`edge-tts`（Qwen3-TTS 失败时的兜底，缺失时脚本会尝试自动安装）。

## 环境检测

先双击 `检测ComfyUI.bat`（或运行 `python -m cli.comfy_doctor --json`）。只读检查实际路径、硬件、已识别启动参数和工作流依赖，不安装、不上传、不入队；`ready` 只是依赖预检，并非 GPU 成功或质量验收。详见 [ComfyUI 环境配置与实测方案](docs/COMFYUI_ENVIRONMENT.md)。

## 快速开始

1. 建立工程目录与 `project.json`：

   ```text
   projects/
     mv/<歌曲名>/project.json
     comic/<漫剧名>/<第1集>/project.json
   ```

   字段规范、创作铁律与示例见 `docs/SKILL.md`。脚本会在渲染前校验工程结构：`shot_id` 正整数且唯一、每个镜头 `h3_motion_prompt` 非空、`music.duration` 与镜头 `duration` 为有限正数；对含真实歌词的 MV 还会校验带词镜头数等于歌词行数、镜头时长总和等于 `music.duration`（漫剧 `lyrics: "[Instrumental]"` 跳过后两项）。

2. 双击对应启动器（`.bat` 自动设置 UTF-8 并调用 `.ps1`）：

   - `启动MV生产.bat`
   - `启动漫剧生产.bat`

   没有参数时，若根目录只有一个 `project.json` 直接使用；有多个则在终端中选择序号（非交互环境必须传入 `project.json` 或目录）。也可把 `project.json` 或其所在目录拖到 `.bat` 上，或传参给 `.ps1`：

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\启动MV生产.ps1 "D:\ai-studio\projects\mv\示例歌曲\project.json"
   ```

3. 在仓库根目录用 Python 模块运行：`python -m cli.run_mv <project.json 或目录>`、`python -m cli.run_comic <project.json 或目录>`。

   0.7.1 起，原来的根目录 Python 脚本移至 `cli/`，请把旧的 `python <入口>.py` 改为 `python -m cli.<入口>`；PowerShell 启动器移至 `scripts/`，根目录两个 `.bat` 文件仍可双击或拖拽绝对工程路径，用户的 `projects/` 及现有素材和配置不迁移。

   0.7.1 起，内置 ComfyUI 模板按图像、视频、音频分类，提示词离线预检改为 `python -m core.prompts.lint`。仓库旧路径不再提供兼容副本。工程自定义工作流仍按工程相对路径注册，已有工程无需搬迁。

   继续旧工程时，如正式分镜审批或视觉计划提示过期，按新入口重新审核即可；Pika 模板指纹变化也可能要求重新选择或生成该镜候选。既有成片和素材不会因代码迁移被删除。

产物在工程的 `output\`：`成片.mp4`、`shot_*.mp4`、`字幕.srt`，MV 另有 `MV同步歌词.lrc` / `分镜切点表.txt`，漫剧另有 `tts\voice_*`。重出成片时旧版自动归档为 `成片_旧版_HHMMSS.mp4`；合成临时目录 `_compose\_run_*` 只在成功时清理、失败时保留供诊断，用户素材与成片永不清理。完整保留与单镜重做规则见 `docs/SKILL.md`「素材保留硬规矩」。

## 仓库目录结构

```text
AI_Studio/
├── cli/                      # 漫剧、MV、导演、审核、分镜与工作台命令入口
├── web/                      # 可选本机制作控制台（无内置 LLM）
├── core/
│   ├── comfy/                # ComfyUI 客户端、模板、H3 后端与帧网格
│   │   └── runner/           # 工作流执行、节点绑定及批量任务
│   ├── project/              # 工程 schema 与公共流水线
│   ├── production/           # 资产、导演流程、路由、质检与交付
│   ├── prompts/
│   │   ├── h3/               # H3 提示词构造
│   │   └── lint/             # 提示词规则与参数门禁
│   ├── review/               # 质量审批、Storyboard 与 MV 审核
│   ├── media/                # 媒体工具与标签
│   └── cache/                # 渲染和声线缓存
├── workflows/
│   ├── image/                # Qwen 横屏、竖屏与单参考图
│   ├── video/                # Pika Ref2VA 与 pi-H3
│   └── audio/                # ACE-Step 与 Qwen3-TTS
├── scripts/                  # PowerShell 启动器
├── tests/
│   ├── unit/                 # 单元测试
│   ├── integration/          # 集成与流程回归
│   └── fixtures/             # 测试样例
├── docs/                     # 操作、创作规范和导演指南
├── examples/                 # 纯视觉基准示例
├── projects/                 # 本地工程、素材及输出（Git 忽略）
├── config.json               # 全局配置
├── 启动漫剧生产.bat
├── 启动MV生产.bat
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
| `h3_backend` | 同时控制 MV 与漫剧，默认 `pika_h3_ref2va`：关键帧作为角色/场景参考；漫剧画内对白使用 TTS 作 Ref2VA 口型参考，MV 逐镜裁切歌曲音频作参考。设为 `pi_h3_fl2va` 可回退；漫剧使用 pi-H3 FL2VA 首尾帧，MV 默认使用 pi-H3 I2V。pi-H3 漫剧对白由 H3 原生生成，声线不保证与 TTS 一致 |
| 工程级 `mv_frame_mode` | 可选 `fl2va`，启用 MV 独立批准首尾图与静音视觉路径；每镜须明确 `keyframe_end_t2i_prompt`，合成时只使用已有授权 `music.source_file` 或 `compose:false`。未设置时不改变默认后端；H3 实际生成尚未验收 |
| 模型侧：DopeRef LoRA | `models/loras/minimax_h3_DopeRef_lora_diff.safetensors`（3.95 GB）只用于可选的 pi-H3 1.5 FL2VA 工作流，帮助参考锁定；Pika 使用独立的 Ref2VA INT8 + `pika_h3_flex_ref2va_v1_bf16.safetensors` 配置，不加载 DopeRef |
| `studio_dir` | 预留字段，当前脚本未使用；路径由脚本所在目录推导 |

批量配置的上限由 `MAX_BATCH_SIZE` 硬编码为 8，`batch_size` 超过上限时自动收敛到 8。批量提交只减少请求开销，不并发执行 GPU 作业；ComfyUI 仍按自身队列串行渲染。

## 常见问题

- **连不上服务或检测到多个实例**：先启动所需 ComfyUI，在配置中填写其实际地址（若只有一个实例可留空），运行检测后再生产。
- **缺节点/模型**：先运行 `检测ComfyUI.bat` 或 `python -m cli.comfy_doctor --workflow <API_JSON>`；按照报告和实际实例共用模型目录检查。不会自动下载或切换模型。
- **二采 OOM**：先把 `refine.apply_to` 改为 `climax`（只精修高潮镜）或把 `refine.enabled` 设为 `false`，再把 `batch_size` 降到 1、降低 `refine.steps` / `refine.denoise`。
- **运行中断 / 部分失败**：脚本会打印逐镜状态汇总（`success` / `failed` / `skipped` / `fallback`）；任一阶段或镜头失败时以退出码 1 结束，启动器（`.bat` / `.ps1`）会把该退出码传给调用方。成功文案只在零失败时打印。详见 [流程与工作流对照](docs/流程与工作流对照.md)。

## 测试与文档

```powershell
# 全量离线回归（无需 GPU / ComfyUI）
python -m unittest discover -s tests
# 单独运行单元 / 集成测试
python -m unittest discover -s tests/unit
python -m unittest discover -s tests/integration
```

无 GPU / ComfyUI 的环境会跳过依赖真实服务的用例。

- `docs/SKILL.md`：创作阶段契约、`project.json` 字段规范与素材保留规则
- `docs/AI_漫剧与MV_秋叶整合包终极操作手册.md`：面向创作者的图文操作手册
- [视觉导演工作流](docs/PRODUCTION_GUIDE.md)：0.9.1 环境、对白、资产、路由、审批、质检、恢复、超分及实机验收范围。
- `CHANGELOG.md`：本分支全部变更记录

## 流程与工作流核对

详见 [流程与工作流对照](docs/流程与工作流对照.md)。逐镜失败会在当前批次结束后阻止后续阶段，修复失败镜头后可续跑。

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
python -m cli.review_shots <项目目录> render-images --mode mv
python -m cli.review_shots <项目目录> gallery
python -m cli.review_shots <项目目录> status
python -m cli.review_shots <项目目录> select preview 1 <当前候选ID>
python -m cli.review_shots <项目目录> render-images --mode mv
python -m cli.review_shots <项目目录> select image 1 <当前候选ID>
```

漫剧将 `--mode` 改为 `comic`。打开 `output/review/quality/gallery.html` 对照候选，状态输出含真实候选编号。定妆候选阶段用 `select anchor 0 <ID>`；已有外部指定 `character_ref_image` 或工程内 `character_ref.png` 时先用 `approve-reference` 批准，不会覆盖外部参考图。完整流程需要每个当前阶段的产出明确选择后续跑，等待审核退出码为 2，不是生成失败。正式图片选中后再次运行才晋升；尾帧回退模式同样需要选择。视频支持 `video` 阶段选片，`quality_critical:true`、高潮或口型镜优先。

只对需要改善的镜头登记重试，不删除旧图、视频或已选结果：

```powershell
python -m cli.review_shots <项目目录> retry image 2 --reason composition --count 2
python -m cli.review_shots <项目目录> retry video 5 --reason motion --seed 14327
```

同输入的历史候选也可显式重新选择（无需重新耗费算力）：

```powershell
python -m cli.review_shots <项目目录> select image 2 <历史候选ID> --from-history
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
python -m cli.storyboard <项目目录>
python -m cli.storyboard <项目目录> --report-only
python -m cli.storyboard <项目目录> --audio <已授权的已有音频文件>
python -m cli.review_shots <项目目录> approve-storyboard <正式审批页显示的版本ID>
```

预演输出 `output/storyboard/index.html`（可离线播放、拖动时间轴）、`timeline.json`、`continuity.json`，优先读取实际镜头时长文件；可指定授权已有音频做预演，默认不会合成音频。开启 `storyboard_review` 时，正式视频生成前会把正式审批稿单独保存到 `output/review/storyboards/<64位版本ID>/index.html` 并等待批准。请打开待审提示给出的正式稿，核对画面、镜长及页面上的版本 ID 后按上述命令批准；草稿、空版本或过期版本不能获批。正式审查产物及素材内容有变更时需重新审核，普通预演不会覆盖正式稿。普通 MV 旧项目的歌词校验及音频处理规则保持不变。可先确认所有低成本预览后打开预演，再决定哪些图进入正式生成。

### 已有素材与故障恢复

- MV 时间轴按实际带词镜头进行匹配，允许无前奏；对齐失败时不输出缺镜或总时长不符的切点。音频质检失败不会删除已有原文件或上次有效音轨。
- 漫剧旧项目的未绑定配音不会自动混入成片。请先核听该镜的已有授权录音，确认台词和说话人一致后执行：

```powershell
python -m cli.run_comic <项目目录> --confirm-voice 1
```

  该命令仅记录已有素材与当前台词的绑定，不会创建、上传或改写音轨；需要该镜恰好存在一个可读、有效时长的 `output/tts/voice_001.flac`（也支持 wav、mp3）。换台词、说话人、声线设置或录音内容后旧绑定会失效，原素材保留；先确认当前正确素材，再继续。
- ComfyUI 历史记录截断时会按未完成任务 ID 限频补查，不重复提交；允许在仓库外使用项目路径。


### Pika Ref2VA：已有音轨与嘴型

- **漫剧画内对白**：相应角色跟随已绑定录音的音节、停顿和收尾，其他人闭嘴聆听。该录音是最终混音里的一层，提示标为 `partially_copy`。**后配旁白**不上传音频，提示只要求画内人物自然反应、保持闭嘴，不虚构 `<Audio 1>`。
- **MV** 的每镜输入是原曲的对应切片。仅当它与成片该镜的唯一完整音轨窗口一致时标 `fully_copy`；模型帧格吸附、片尾截断/补齐或累计舍入导致窗口不一致时标 `partially_copy`。成片继续独立使用原音轨。有画内演唱者时只让该角色对词；只听原曲、画内人不唱时，把 `lip_sync` 设为 `false`，不另指定画外歌手，歌词仅是时间点，不新建说话人。若确实是一个独立画外歌手，则通过 `speaker` 指明不在画面中的歌手；画内人物不跟唱。无词片段也不会虚构台词。
- 仅借音色时标 `reference`，不要求复制原台词、信号或音节时序。关闭口型时，也请避免在 `h3_motion_prompt` 中同时指挥画内人物开口说话或唱歌。这些标记仅表达意图，不保证模型逐帧对齐或无损复制音频。离线预检可指定 `python -m core.prompts.lint project.json --video-mode pika_ref2va --production-kind mv`（或 `comic`）。
- 规范：[Pika 官方 Ref2VA 指南](https://github.com/Pika-Labs/Pika-H3-Flex/blob/main/docs/prompt-guidance.md)、[MiniMax 完整参考指南](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/docs/VIDEO_PROMPT_WRITING_GUIDE_ref_en.md)。

## 0.9.0：可选视觉导演流程

配置 `project.production.enabled: true` 及明确的本地视觉工作流后：

```powershell
python -m cli.production <项目目录> plan
python -m cli.production <项目目录> review <plan_id>
python -m cli.production <项目目录> approve <plan_id>
python -m cli.production <项目目录> render 1 <plan_id>
python -m cli.production <项目目录> qc --shot 1
python -m cli.production <项目目录> report
```

审批与当前项目、素材和模板版本绑定；技术失败不能跳过，候选与原素材不会被覆盖。控制图和遮罩需实际连接受支持的 ComfyUI 图。本机 ComfyUI 0.50.0 已完成常规图、单/双/三/四参考图、两类遮罩修复、姿态/深度/边缘控制小样及静态视频兼容验证；[60 秒纯视觉基准](examples/production-benchmark/project.json) 不代表已生成完整成片，H3 演出与口型未验收。详见 [导演指南](docs/PRODUCTION_GUIDE.md)。

## 版本发布

主分支 `main` 的提交会先运行离线测试。只有 CHANGELOG 最新稳定版本比所有现有版本标签更新，GitHub Actions 才会自动创建同一经过测试提交的版本 Tag 和 Release；版本已存在则跳过，不重复发布、不覆盖旧标签。发布新版本时调整 CHANGELOG 顶部的 `## [x.y.z]` 标题并写清版本说明，普通提交无需改版本号。已有标签若尚无 Release，可使用 Actions 的手动执行指定标签恢复；已发布的 Release 不修改。

## 开源协议 / License

本仓库由 AI Studio 作者有权授权的自有代码、文档和工作流配置采用 [Apache License 2.0](LICENSE)，版权与第三方许可说明见 [NOTICE](NOTICE)。

Apache-2.0 允许在遵守协议条款的前提下使用、修改、分发及商用项目代码。ComfyUI、第三方节点、模型及权重、依赖和外部工作流组件仍遵循其各自许可；例如 Qwen-Image-2.1 研究许可及 Krea 2 社区许可的使用限制不会因本仓库采用 Apache-2.0 而改变。模型和素材的授权需单独核验，用户项目及生成的媒体不因使用 AI Studio 而自动适用本协议。

Project-authored code, documentation and workflow configuration that the project authors have rights to license are available under Apache-2.0. Third-party components, models, weights and assets retain their own licenses; this repository's software license does not grant rights to user projects or generated media.
