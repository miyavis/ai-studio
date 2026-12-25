# AI 漫剧 & MV 操作手册（秋叶启动示例）

> 本文保留秋叶操作示例。官方 Desktop / Portable / 原生安装请优先参照 [ComfyUI 环境配置](COMFYUI_ENVIRONMENT.md)，节点和模型依赖仍按实际服务检测。

> **全自动工作流全景**：
> 在**豆包桌面端**一句话提出脑洞 ➔ 豆包自动写微小说/原创歌词并交互确认 ➔ 豆包自动在本地建目录并写入 `project.json` ➔ 豆包自动调用 **PowerShell 启动器 (`scripts/启动漫剧生产.ps1` / `scripts/启动MV生产.ps1`)** 拉起秋叶整合包 Python ➔ 自动驱动 ComfyUI 完成 **ACE-Step 1.5 防乱补生歌/配乐 ➔ 清理显存 ➔ 文生图锁定主角外貌绘首帧 ➔ 清理显存 ➔ MiniMax H3 导演台（2步极速 + 高潮二采）按节拍出视频 + 导出本地时间轴歌词** ➔ 自动合成或进剪映成片！

---

## 零、 准备工作（只需配置一次，永久复用）

### 1. 建立标准化工程根目录
在电脑任意盘符新建根目录（例如 `D:\AI_Studio\`），按以下结构建立子文件夹并放入本套装文件：

```text
D:\AI_Studio\
├── workflows/                       <-- 内置工作流模板（按类型分类）
│   ├── image/
│   │   ├── t2i_comic_api.json       <-- 竖屏漫剧参考帧
│   │   ├── t2i_mv_api.json          <-- 横屏 MV 参考帧
│   │   ├── production_qwen_ref_api.json <-- 导演单参考图模板
│   │   ├── production_qwen_ref_2_api.json
│   │   ├── production_qwen_ref_3_api.json
│   │   ├── production_qwen_ref_4_api.json <-- 多参考图
│   │   ├── production_qwen_masked_repair_api.json <-- 参考编辑＋遮罩合成
│   │   ├── production_qwen_fun_inpaint_api.json <-- 原生遮罩修复
│   │   ├── production_control_qwen_fun_api.json <-- 姿态/深度/Canny
│   │   ├── production_qwen_fun_ref_1_api.json <-- 参考+结构（开发版）
│   │   └── production_qwen_fun_ref_2_api.json <-- 双参考+结构（开发版）
│   ├── video/
│   │   ├── h3_pika_ref2va_api.json  <-- 默认 Pika H3 漫剧
│   │   ├── h3_pika_ref2va_mv_api.json <-- 默认 Pika H3 MV
│   │   ├── h3_api.json              <-- 可选 pi-H3 漫剧
│   │   ├── h3_api_mv.json           <-- 可选 pi-H3 MV I2VA
│   │   └── production_mv_fl2va_api.json <-- 显式 MV 首尾帧
│   └── audio/
│       ├── acestep_api.json         <-- ACE-Step 1.5
│       ├── tts_qwen3_api.json       <-- 本地 Qwen3 声音设计
│       └── tts_qwen3_custom_api.json <-- 本地 Qwen3 固定音色
│
├── projects\                        <-- 所有作品总仓库（按剧名、歌名分类存放）
│   ├── comic\                       <-- 【漫剧仓库】
│   │   └── <漫剧名称>\
│   │       └── 第1集\
│   │           ├── project.json     <-- 本集剧本分镜 JSON
│   │           ├── keyframes\       <-- 脚本自动生成
│   │           └── output\          <-- 脚本自动生成（视频、配乐、字幕.srt、成片.mp4）
│   │
│   └── mv\                          <-- 【音乐 MV 仓库】
│       └── <歌曲名称>\
│           ├── project.json         <-- 本歌歌词分镜 JSON
│           ├── keyframes\
│           └── output\              <-- 自动生成（song*.flac、视频、字幕.srt、MV同步歌词.lrc、成片.mp4）
│
├── docs\                            <-- 文档目录（SKILL.md / 操作手册 / 流程与导演指南）
│   ├── SKILL.md                     <-- 豆包桌面端技能配置文件（导入豆包即可全自动对话出片）
│   ├── AI_漫剧与MV_秋叶整合包终极操作手册.md  <-- 本文档
│   ├── PRODUCTION_GUIDE.md          <-- 可选视觉导演工作流与实机验收
│   └── 流程与工作流对照.md              <-- 当前模板路径及后端说明
├── config.json                      <-- 全局配置（自动探测 Python 与输出路径）
├── cli/                             <-- Python 模块化命令入口
│   ├── run_comic.py                 <-- 竖屏漫剧入口
│   ├── run_mv.py                    <-- 横屏 MV 入口
│   ├── production.py                <-- 可选视觉导演入口
│   ├── review_mv.py / review_shots.py <-- 审核工具
│   └── storyboard.py                <-- 分镜预演
├── core/                            <-- 按 comfy、project、production、prompts、review、media、cache 分类
├── scripts/                         <-- PowerShell 启动器
│   ├── 启动漫剧生产.ps1
│   └── 启动MV生产.ps1
├── 启动漫剧生产.bat                 <-- CMD 批处理启动器（已自动委托给 .ps1，支持拖拽文件夹）
└── 启动MV生产.bat                   <-- CMD 批处理启动器（已自动委托给 .ps1，支持拖拽文件夹）
```

### 2. 秋叶整合包配置示例
在秋叶绘世启动器中启动 ComfyUI 前，请确认以下 3 项设置：
1. **显存模式保持默认**：秋叶启动器「高级选项」中，优先保留该版本默认显存模式，根据硬件、模型和实测调整；不要直接将旧整合包参数套用到官方新版本。
2. **路径配置（已改为自动探测，不再手改代码）**：
   在 `D:\AI_Studio\` 下新建/编辑 **`config.json`**，留空即自动探测：

   ```json
   {
     "studio_dir": "D:\\AI_Studio",
     "studio_python": "",
     "aki_python": "",
     "comfy_url": "",
     "comfy_root": "",
     "comfy_input": "",
     "comfy_output": "",
     "fps": 24,
     "delivery_size": { "comic": [768, 1376], "mv": [1376, 768] },
     "batch_size": 2,
     "max_batch_size": 8,
     "poll_history_limit": 0,
     "task_timeout_sec": 14400,
     "render_cache": { "force_shots": [] },
     "refine": { "enabled": true, "apply_to": "all", "steps": 6, "denoise": 0.5 },
     "h3_backend": "pika_h3_ref2va",
     "lint": { "camera_template": "error", "prompt_lint": "error" }
   }
   ```

   > **`lint` 段不能省**：`lint.camera_template` 只检查旧式锁机位模板句；不写运镜是有效选择，不会因缺少运镜词被拦截。`lint.prompt_lint` 管 GPU 前提示词与参数门禁（`off` / `warn` / `error`）。缺少配置时按 `"error"` 校验，制作前修正违规工程。
   > `h3_backend` 同时控制 MV 与漫剧，默认 `pika_h3_ref2va`，可设为 `pi_h3_fl2va` 回退；漫剧回退使用首尾帧 FL2VA，MV 回退默认使用 pi-H3 I2VA。若需 MV 首尾帧，单独在工程顶层设 `mv_frame_mode: "fl2va"`，为每镜填写首尾帧描述并分别审核；选择已有授权音轨 `music.source_file` 或 `compose:false`。`batch_size`（默认 2，硬上限 `max_batch_size` 8）控制关键帧 / 尾帧 / 视频 / 本地配音的按镜批量提交；`poll_history_limit` 0 表示不限制；`task_timeout_sec` 是单任务超时；`render_cache.force_shots` 填镜号列表可强制重渲指定镜。

   > 漫剧默认走 Pika H3 Flex Ref2VA，每镜使用关键帧作角色/场景参考，不生成尾帧。`lip_sync: true` 且画内角色可见时，Qwen3-TTS / Edge-TTS 音频既作为 Ref2VA 口型参考，也作为最终对白混音，因此声线一致。MV 逐镜裁切对应歌曲区间作 Pika 音频参考，成片继续使用完整歌曲。把 `h3_backend` 设为 `pi_h3_fl2va` 可切回回退路径；漫剧画内对白由 H3 原生生成，音色与外部 TTS 不保证一致。

   - Python 路径优先 studio_python / COMFY_PYTHON / aki_python，留空时共享启动器自动检测。
   - 输入、输出路径根据当前服务实际启动参数和安装布局验证；无法确定时填写绝对路径。
3. **工作流节点规范**：
   - **音频工作流 (`workflows/audio/acestep_api.json`)**：末尾接 **`SaveAudio`** 或 **`SaveAudioAdvanced`**，不能用仅能试听不存盘的 `PreviewAudio`。
   - **默认视频工作流 (`workflows/video/h3_pika_ref2va_api.json` / `workflows/video/h3_pika_ref2va_mv_api.json`)**：MiniMax H3 Ref2VA INT8 底模 + `pika_h3_flex_ref2va_v1_bf16` LoRA，`LCM` / 6 步 / CFG 1.0；Director 时间线按镜写入参考图，漫剧画内对白镜写入 TTS，MV 演唱镜写入对应歌曲区间作为音频参考。末尾使用 **`SaveVideo`** 或 **`VHS_VideoCombine`**。
   - **可选 pi-H3 工作流 (`workflows/video/h3_api.json`)**：底模 **`fl2va`** + **`pi_h3_1_5_2step_adapter`**，一采 `steps=2`、`cfg=1.0`、`euler`；`first_frame` 与 `last_frame` 都必须接入图片节点。`pi-Flow Scheduler` 使用 `max_raw_t=1.0` / `final_step_size_scale=0.5`。
   - **关键帧工作流 (`workflows/image/t2i_mv_api.json` / `workflows/image/t2i_comic_api.json`)**：`TextEncodeQwenImage21` + `KSampler`。Pika 每镜只需角色/场景参考关键帧；切换 pi-H3 FL2VA 时再按首帧参考绘制尾帧，显式 MV FL2VA 必须为每镜填写 `keyframe_end_t2i_prompt`。
   - **视觉导演可选工作流**：0.7.1 新增 2/3/4 参考图、两类遮罩修复、Fun ControlNet 姿态/深度/Canny 与 MV 独立首尾帧模板。通过 `python -m cli.production <项目> plan` 启动视觉规划，按 [视觉导演指南](PRODUCTION_GUIDE.md#6-071-减少抽卡有序参考遮罩修复controlnet) 复制、登记真实 SHA-256、审核、批准及渲染。Fun 权重放在 ComfyUI 的 `models/model_patches`（研究许可，商用前查授权）；当前图像路线已进行 GPU 小样验证，MV FL2VA 仅通过节点预检，不代表完整视频画质验收。

   - **开发版导演**：镜头结构化意图、CPU 构图预演、连续性组与参考+结构控制，以及 `repair-plan` 只读定向修复，参见 [视觉导演指南](PRODUCTION_GUIDE.md)。真实候选 QC 后由人选择缺陷、批准对应控制图或遮罩，方案需重新审核，不自动重抽。Qwen 2.1 基座和 Fun 权重均需分别核验商业许可。

   - **开发版口型和视频质检**：`cli.director ... dialogue`、`cli.production ... lip-qc` / `video-qc` 与 `mouth-repair-plan` / `mouth-repair-apply`。检查已有授权录音的时间窗、固定嘴部证据和视频候选，只把时序测量当代理；批准补片、遮罩和帧范围后无损局部合成，不自动生成音频或替换原候选。详见 [视觉导演指南](PRODUCTION_GUIDE.md)。

   - **开发版素材任务及双流程**：先用 `cli.asset_tasks <项目> plan/status/flow` 检查角色、场景、道具、风格、批准依赖；再按批准的独立渲染计划与候选审批命令登记素材。MV 要有已有授权音轨，动画要按场次与对白规划；看板不自动渲染或合成。详见 [素材任务指南](ASSET_TASKS_PLAN.md)。

### 3. 安装豆包桌面端 Skill（实现对话全自动落盘与运行）
1. 打开 **豆包桌面客户端**，进入 **「技能 / Skills」** 管理面板，新建自定义技能目录（例如 `ai-comic-mv-director`），将本套装 `docs\SKILL.md` 放入其中并启用。
2. **授予权限**：在豆包技能权限设置中，允许该技能访问 **`D:\AI_Studio`** 目录的**文件读写权限**以及**本地终端（Shell / PowerShell）命令执行权限**。

---

## 第一步：全自动使用方式（推荐：全程在豆包内对话完成）

确保所选 ComfyUI 实例在后台运行并通过依赖检测后，直接在豆包里对话即可：

1. **发起竖屏漫剧任务**：
   > *“帮我用 AI 漫剧导演技能做一集漫剧：剧名《冰河末世》，第 1 集。主角是表面病弱实则杀伐果断的银发少年，穿黑色长风衣。脑洞是全球进入冰河末世，所有人都冻成冰雕，只有我觉醒了无限恒温安全屋系统，前女友跪在雪地里求我开门。”*
   - 豆包写出微小说后回复 **“确认生成，直接开跑！”**，豆包会自动建目录、写 `project.json` 并调用 `scripts/启动漫剧生产.ps1` 开始全自动渲染。
2. **发起横屏音乐 MV 任务**：
   > *“帮我用 AI 漫剧导演技能做一首 MV：歌名《夏天的光》，温暖治愈系日系流行，清亮女声，新海诚唯美光影风格，讲述夏日傍晚单车与青春回忆的故事。”*
   - 豆包写出完整歌词（350~390字）后回复 **“确认，开始制作 MV！”**，豆包会自动建目录、写 JSON 并调用 `scripts/启动MV生产.ps1` 自动演唱生歌、智能去尾、按节拍切镜出视频，并导出 **`字幕.srt`**、**`MV同步歌词.lrc`** 和 **`成片.mp4`**。
3. **对话式单镜返工**：
   - 觉得第 8 镜不够帅，直接在豆包里说：*“把《冰河末世》第 1 集第 8 镜的动作提示词改得更激烈一点，只重新渲染第 8 镜。”*

---

## 第二步：手动备用运行方式

1. **PowerShell 运行**：在 `D:\AI_Studio` 右键打开终端，运行 `.\scripts\启动漫剧生产.ps1` 或 `.\scripts\启动MV生产.ps1`（无参数时列出可选工程供交互选择），也可在后面加上指定目录路径。
2. **拖拽 `.bat` 运行**：直接把某个 `第X集` 或 `歌曲名` 文件夹拖到对应的 `.bat` 图标上松开（已自动关联 `.ps1`，无需改路径）。
3. **单镜局部重做**：删掉对应目录下的 `keyframes\008.png` 和 `output\shot_008.mp4`，重跑启动器即可只补齐第 8 镜并重新合成。

---

## 第三步：打开【剪映专业版】精修包装（可选）

脚本现在已默认输出对齐好音画的 **`output\成片.mp4`**（若 `project.json` 中设 `"compose": false` 则只输出分段素材），如需在剪映加转场、配音和花字字幕：

1. **导入成片或分段素材**：将 `output\成片.mp4`（或 `shot_001.mp4` ～ `shot_040.mp4` + 对应音频轨）拖入剪映。
2. **一键导入时间轴字幕**：在剪映顶部点击 **「文本」->「本地字幕」**，直接导入 **`output\字幕.srt`**（漫剧与 MV 均已自动生成精确时间轴 SRT），所有台词/歌词会自动吸附到对应画面。
3. **漫剧一键配音**：复制 `字幕台词.txt` 文字，在剪映点击 **「文本」->「文本朗读」** 选择配音音色即可（成片里的 BGM 已自动压低：带配音轨时 `-20dB`，没有配音轨的分支 `-16dB`）。

---

## 第四步：核心升级特性说明

1. **ACE-Step 1.5 防乱补与智能去尾（`cli/run_mv.py` / `cli/run_comic.py`）**：
   - **纯器乐锁死**：生成 MV 前奏或漫剧 BGM 时，强制注入 `[Instrumental]` 标签并关闭 `generate_audio_codes=False`（禁用 5Hz LM 语义脑补），彻底杜绝纯器乐阶段突然开口哼唱；器乐时脚本还会把 ACE-Step 文本编码节点的 `language` 自动置 `unknown`（带词演唱保留模板值）。
   - **BGM 可复现**：`project.json` 的 `music.seed` 填整数即固定 seed（同时写入文本编码节点与 KSampler，并打印生效 seed），重跑得到同一首编曲；不填才每次随机。
   - **caption 不堆否定词**：漫剧 BGM 不再自动追加 `instrumental only, no vocals, no singing`（ACE-Step 官方点名的互斥/否定式 caption 会左右互搏），`music.tags` 只写正面风格词；官方建议 5～12 个关键词，超过 512 字符会被 lint 按 `ace_caption_too_long` 拦下。
   - **字数时长防呆**：自动根据歌词纯字数估算合理演唱时长，防止“词少时长长”逼着模型末尾乱哼凑时长。
   - **ASR 智能去尾**：利用 `mediakit-cli` 识别末句人声结束时间，若后方拖有超过 7.5 秒的冗余尾奏，自动在末句后 4.5 秒处截取并做 2.5 秒平滑淡出（输出 `*_trimmed.flac`；阈值 `tail_pad` / `max_intro` / `intro_keep` 可在 `project.json` 的 `music` 中覆盖）。
2. **H3 后端与采样配置**：
   - 默认 Pika H3 Flex Ref2VA 使用 INT8 底模、Pika Ref2VA LoRA、LCM / 6 步 / CFG 1.0；设置 `h3_backend="pi_h3_fl2va"` 后使用 pi-H3 的 2 步采样和回退路径。
   - `refine` 配置只作用于包含 `MiniMaxH3DirectorRefine` 的工作流；Pika 的 6 步 Ref2VA 路径不套用 pi-H3 latent_upscale 精修。
   - 默认 Pika 每镜绘制一张参考帧；画内对白 TTS 作为 Ref2VA 音频参考驱动口型，并在成片中复用。MV 有歌词的镜头按镜裁切歌曲音频作参考，包括画外演唱，成片继续使用完整歌曲。可将 `h3_backend` 改为 `pi_h3_fl2va` 使用 pi-H3 回退路径。
3. **H3 帧网格、提示词与原生音频（脚本自动处理）**：
   - **帧网格**：官方导演台会把帧数向上吸附到 `17k+5`（5 / 22 / 39 / … / 124 / … / 362）。默认路线按网格请求帧数，合成按常规时间窗裁剪。显式 MV FL2VA 路线会按实际时槽重定时并保留首尾画面，不直接截掉批准的尾帧。
   - **时长上限**：单镜超过 15 秒（362 帧，模型训练上限）时按上限渲染并定格补齐，同时打印提示——请把这类镜头拆成两镜或缩短旁白。
   - **提示词**：默认 Pika 严格使用 MiniMax H3 Ref2VA 六段结构：`subject_definitions`、`summary`、`retention_analysis`、`detailed_description`、`overall_soundscape`、`non_diegetic_music`。配置角色定妆图且启用 `pika_use_identity_reference` 时，`<Picture 1>` 定义角色身份，`<Picture 2>` 作为本镜场景与构图参考；单图时 `<Picture 1>` 作为本镜参考，不代表固定开场帧。画内 TTS 对白以 `<Audio 1>` 作为声音和时间参考。`detailed_description` 先写画风再写 `[Shot 1]`；对白/歌词逐字放在 `<d>[Chinese] ...</d>`，`retention_analysis` 只写参考保留关系。完整 `detailed_description` 通常以 350–500 个英文词为目标，这不是 `h3_motion_prompt` 单字段的字数要求。`h3_motion_prompt` 只提供动作与运镜：一个连贯主动作、物理过程和可见结果；FL2VA 还要逐步接近尾帧。运镜可省略，只有跟随、揭示或强调构图时才写；不要按情绪套模板，也不要每镜自动添加眨眼、呼吸、头发飘动或结尾停顿。
   - **H3 音轨混合**：普通环境音默认 `-18dB`（可用 `project.json` 的 `h3_ambience_gain_db` 调整）；Pika 的 TTS 镜头静音 H3 生成音轨，再混入同一段参考 TTS，避免重复对白。pi-H3 漫剧 FL2VA 保留原生对白音轨，并跳过该镜 TTS；显式 MV FL2VA 独立视觉路径则要求无音轨视频输出，并在合成前核验已有授权源音轨的身份与时长。
4. **GPU 前提示词/参数门禁（`core/prompts/lint/`，34 条规则）**：
   - 工程校验时自动跑在 `validate_project()` 里（`cli/run_comic.py` / `cli/run_mv.py` 启动即校验），覆盖 `project.json` 的提示词与参数口径，每条都带官方依据（Qwen-Image 2.1 / MiniMax H3 含 pi-H3 1.5 / Qwen3-TTS / ACE-Step 1.5）。档位取 `config.json` 的 `lint.prompt_lint`（`off` / `warn` / `error`）。
   - 覆盖的典型问题：`h3_range_notation`（区间写法）、`h3_shot_label_written_in`（手写 `[Shot N]` 或时间戳）、`h3_abstract_adjectives`（`cinematic` 一类抽象画质词）、`h3_thin_prompt` / `t2i_thin_prompt`（提示词过薄）、`tts_speaker_language_mismatch`（中文台词配到英/日原生声线）、`tts_line_overruns_shot`（台词超镜长）、`ace_seed_randomized`（BGM 未固定 seed）等。
   - 从仓库根目录手动复检（零 GPU 成本，默认 Pika）：`python -m core.prompts.lint <project.json> --video-mode pika_ref2va --workflows t2i=workflows/image/t2i_comic_api.json,h3=workflows/video/h3_pika_ref2va_api.json,acestep=workflows/audio/acestep_api.json --mode error --out lint.txt`；pi-H3 回退时改为 `--video-mode fl2va` 和 `h3=workflows/video/h3_api.json`。
5. **本地 Qwen3-TTS 多角色配音（角色音色已真正生效）**：
   - 默认走 `workflows/audio/tts_qwen3_custom_api.json`（`Qwen3CustomVoice`），按 `speaker` 映射到中文原生音色：`旁白` / `老者` → `Uncle_Fu`、`男主` → `Dylan`、`女主` → `Serena`、`反派` → `Eric`、`萝莉` → `Vivian`；工程顶层 `voice_presets` 可覆盖这张表，配音与 lint 读同一张。
   - 查表顺序是先按原标签、再按归一标签（`女机械师` → `女主`、`地底` → `旁白`），自由写的标签不会静默落到默认音色；lint 与配音共用同一张归一表。
   - 工程写了 `voice_design` 时改走 `workflows/audio/tts_qwen3_api.json`（`Qwen3VoiceDesign`），此时按声音设计提示词出声、不再套固定音色；`tts_engine: "edge"` 则走云端 Edge-TTS 兜底。
   - **0.1.10 之前渲染的 `output/tts/` 是脏数据**（预设没透传，全片都是模板写死的 `Serena`），重出配音前先把该目录删掉。
6. **画风与标题动态解耦**：
   - 支持在 `project.json` 中自定义 `title`、`style_suffix`、`negative_prompt`，不同题材自动切换专属画风与 LRC 标题。
   - `character_ref_image`（可选）：主角参考图路径，可写绝对路径或相对 `<STUDIO_DIR>` 的路径。首帧渲染会上传该图并接入 Qwen-Image 2.1 的 `image_1`，提示词中以 `<image1>` 引用，用于跨镜锁定主角长相与服装；不填则按纯文本 `character_anchor` 生成，行为与旧版一致。
7. **剪映会员与积分提醒**：
   - 剪映的「补分辨率」和「AI 补帧」属于 AI Ultra 积分权益，仅会员无积分时不可用；普通 1080p 导出、字幕导入、拼接不受影响。
