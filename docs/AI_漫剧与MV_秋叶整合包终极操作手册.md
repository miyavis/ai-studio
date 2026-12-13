# 零基础全链路全自动 AI 漫剧 & 音乐 MV 傻瓜操作手册（秋叶整合包 + 豆包 Skill 终极版）

> **全自动工作流全景**：
> 在**豆包桌面端**一句话提出脑洞 ➔ 豆包自动写微小说/原创歌词并交互确认 ➔ 豆包自动在本地建目录并写入 `project.json` ➔ 豆包自动调用 **PowerShell 启动器 (`启动漫剧生产.ps1` / `启动MV生产.ps1`)** 拉起秋叶整合包 Python ➔ 自动驱动 ComfyUI 完成 **ACE-Step 1.5 防乱补生歌/配乐 ➔ 清理显存 ➔ 文生图锁定主角外貌绘首帧 ➔ 清理显存 ➔ MiniMax H3 导演台（2步极速 + 高潮二采）按节拍出视频 + 导出本地时间轴歌词** ➔ 自动合成或进剪映成片！

---

## 零、 准备工作（只需配置一次，永久复用）

### 1. 建立标准化工程根目录
在电脑任意盘符新建根目录（例如 `D:\AI_Studio\`），按以下结构建立子文件夹并放入本套装文件：

```text
D:\AI_Studio\
├── workflows\                       <-- 固定工作流模板（配置一次永久复用）
│   ├── acestep_api.json             <-- ACE-Step 1.5 生歌/配乐工作流
│   ├── t2i_comic_api.json           <-- 竖屏漫剧文生图首帧工作流（画布固定 720 × 1280，严格 9:16）
│   ├── t2i_mv_api.json              <-- 横屏 MV 文生图首帧工作流（画布固定 1280 × 720，严格 16:9）
│   ├── h3_api.json                  <-- MiniMax H3 竖屏漫剧视频工作流（480 × 864）
│   ├── h3_api_mv.json               <-- MiniMax H3 横屏 MV 视频工作流（864 × 480）
│   ├── tts_qwen3_api.json           <-- 本地 Qwen3-TTS 声音设计（Qwen3VoiceDesign），工程写了 voice_design 时走这条
│   └── tts_qwen3_custom_api.json    <-- 本地 Qwen3-TTS 固定音色（Qwen3CustomVoice），默认走这条（角色 → 音色映射）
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
├── docs\                            <-- 文档目录（SKILL.md / 操作手册 / 优化计划）
│   ├── SKILL.md                     <-- 豆包桌面端技能配置文件（导入豆包即可全自动对话出片）
│   ├── AI_漫剧与MV_秋叶整合包终极操作手册.md  <-- 本文档
│   └── OPTIMIZATION_PLAN.md         <-- 代码优化落地计划与进度
├── config.json                      <-- 全局配置（自动探测 Python 与输出路径）
├── run_comic.py                     <-- 竖屏漫剧核心脚本
├── run_mv.py                        <-- 横屏 MV 核心脚本
├── 启动漫剧生产.ps1                 <-- PowerShell 启动器（自动扫描盘符，中文路径零乱码）
├── 启动MV生产.ps1                   <-- PowerShell 启动器（自动扫描盘符，中文路径零乱码）
├── 启动漫剧生产.bat                 <-- CMD 批处理启动器（已自动委托给 .ps1，支持拖拽文件夹）
└── 启动MV生产.bat                   <-- CMD 批处理启动器（已自动委托给 .ps1，支持拖拽文件夹）
```

### 2. 秋叶整合包专属配置要点（必看！）
在秋叶绘世启动器中启动 ComfyUI 前，请确认以下 3 项设置：
1. **显存模式保持默认**：秋叶启动器「高级选项」中，显存模式选 **`正常 (normalvram)`**（脚本每阶段结束会自动调 `/free` 释放显存，切勿选 `lowvram` 否则速度极慢）。
2. **路径配置（已改为自动探测，不再手改代码）**：
   在 `D:\AI_Studio\` 下新建/编辑 **`config.json`**，留空即自动探测：

   ```json
   {
     "studio_dir": "D:\\AI_Studio",
     "aki_python": "",
     "comfy_url": "http://127.0.0.1:8188",
     "comfy_output": "",
     "fps": 24,
     "delivery_size": { "comic": [768, 1376], "mv": [1376, 768] },
     "batch_size": 2,
     "max_batch_size": 8,
     "poll_history_limit": 0,
     "task_timeout_sec": 14400,
     "render_cache": { "force_shots": [] },
     "refine": { "enabled": true, "apply_to": "all", "steps": 6, "denoise": 0.5 },
     "h3_audio_driven": { "enabled": true },
     "lint": { "camera_template": "error", "prompt_lint": "warn" }
   }
   ```

   > **`lint` 段不能省**：`lint.camera_template` 管运镜/锁机位校验，`lint.prompt_lint` 管 GPU 前提示词与参数门禁（`off` / `warn` / `error`）。**缺 key 时 `prompt_lint` 默认 `off`，等于把门禁静默关掉**；工程整改完建议改成 `"error"`（违规即阻断，零 GPU 浪费），只有临时兼容未整改老工程才留 `"warn"`。
   > `batch_size`（默认 2，硬上限 `max_batch_size` 8）控制首帧 / 视频 / 本地配音的按镜批量提交；`poll_history_limit` 0 表示不限制；`task_timeout_sec` 是单任务超时；`render_cache.force_shots` 填镜号列表可强制重渲指定镜。

   > 口型在 H3 生成阶段完成，**无需任何后处理嘴型脚本**：**画内角色真的开口的镜**自动走 r2v，首帧作 `<Picture 1>`、`tts/voice_{镜号}.*` 作 `<Audio 1>`，H3 直接产出对口型视频（约 90 秒/镜）。旁白 / 画外音 / 配角 / 背影 / 空镜走 i2v，台词由后期 TTS 轨叠加、不驱动口型。
   > 判定规则：逐镜 `speaker` 等于项目级 `onscreen_speaker`（或该镜没有 `speaker`）**且**该镜不是 `no_anchor`（画面里没有主角）时走 r2v；否则走 i2v。逐镜可用 `lip_sync: true/false` 显式覆盖。
   > r2v 提示词由 `core/h3_prompt.build_r2va_prompt()` 按官方 Ref2VA 格式拼装（`subject_definitions` / `summary` / `retention_analysis` / `detailed_description` + `<d>[Chinese] 台词</d>` + 情绪），完整写入 `project.json` 的角色锚点与画风。模型侧另用 DopeRef LoRA（`models/loras/minimax_h3_DopeRef_lora_diff.safetensors`，3.95GB）经 `LoraLoaderModelOnly@1.0` 锁 `<Picture>` 身份。身份保持仍非像素级一致，需人工检查跨镜一致性。
   > `h3_audio_driven.enabled=false` 时全部退回 i2v（嘴型不再同步）。旧的 LongCat / LatentSync 后处理已移除。

   - `aki_python` 留空时，启动器会按「环境变量 `COMFY_PYTHON` → 扫描 C~G 盘 `ComfyUI-aki*\python\python.exe`」自动找。
   - `comfy_output` 留空时，脚本由 `python.exe` 向上两级反推 `\ComfyUI\output`。
3. **工作流节点规范**：
   - **音频工作流 (`acestep_api.json`)**：末尾接 **`SaveAudio`** 或 **`SaveAudioAdvanced`**，不能用仅能试听不存盘的 `PreviewAudio`。
   - **视频工作流 (`h3_api.json` / `h3_api_mv.json`)**：底模 **`fl2va`** + **`pi_h3_1_5_2step_adapter`**，一采 `steps=2`、`cfg=1.0`、`euler`；二采 `MiniMaxH3DirectorRefine` 用 `mode=latent_upscale`（真正启用 `h3_latent` 放大器）、`sampler=res_multistep`、`skip_fl2v=true`（保护首尾帧）；末尾使用 **`SaveVideo`** 或 **`VHS_VideoCombine`**。
   - `pi-Flow Scheduler` 现为 **pi-H3 1.5** 参数（`max_raw_t=1.0` / `final_step_size_scale=0.5`），与 `pi_h3_1_5_2step_adapter` 配套；1.5 改善 i2v 一致性、减少跨镜身份漂移，但提示词需用官方详细格式（`build_r2va_prompt()` 已自动满足）。旧的 1.0 适配器 `pi_h3_2step_adapter` 可保留作回退。
   - **首帧工作流 (`t2i_mv_api.json` / `t2i_comic_api.json`)**：`TextEncodeQwenImage21` + `KSampler`，`steps=25`、`cfg=2.0`、`euler`、`simple`（官方模板为 `cfg=1`，此时负向提示词不生效；`cfg=2` 是保留负向提示词又不明显损伤画质的取值）。

### 3. 安装豆包桌面端 Skill（实现对话全自动落盘与运行）
1. 打开 **豆包桌面客户端**，进入 **「技能 / Skills」** 管理面板，新建自定义技能目录（例如 `ai-comic-mv-director`），将本套装 `docs\SKILL.md` 放入其中并启用。
2. **授予权限**：在豆包技能权限设置中，允许该技能访问 **`D:\AI_Studio`** 目录的**文件读写权限**以及**本地终端（Shell / PowerShell）命令执行权限**。

---

## 第一步：全自动使用方式（推荐：全程在豆包内对话完成）

确保秋叶 ComfyUI 整合包在后台运行后，直接在豆包里对话即可：

1. **发起竖屏漫剧任务**：
   > *“帮我用 AI 漫剧导演技能做一集漫剧：剧名《冰河末世》，第 1 集。主角是表面病弱实则杀伐果断的银发少年，穿黑色长风衣。脑洞是全球进入冰河末世，所有人都冻成冰雕，只有我觉醒了无限恒温安全屋系统，前女友跪在雪地里求我开门。”*
   - 豆包写出微小说后回复 **“确认生成，直接开跑！”**，豆包会自动建目录、写 `project.json` 并调用 `启动漫剧生产.ps1` 开始全自动渲染。
2. **发起横屏音乐 MV 任务**：
   > *“帮我用 AI 漫剧导演技能做一首 MV：歌名《夏天的光》，温暖治愈系日系流行，清亮女声，新海诚唯美光影风格，讲述夏日傍晚单车与青春回忆的故事。”*
   - 豆包写出完整歌词（350~390字）后回复 **“确认，开始制作 MV！”**，豆包会自动建目录、写 JSON 并调用 `启动MV生产.ps1` 自动演唱生歌、智能去尾、按节拍切镜出视频，并导出 **`字幕.srt`**、**`MV同步歌词.lrc`** 和 **`成片.mp4`**。
3. **对话式单镜返工**：
   - 觉得第 8 镜不够帅，直接在豆包里说：*“把《冰河末世》第 1 集第 8 镜的动作提示词改得更激烈一点，只重新渲染第 8 镜。”*

---

## 第二步：手动备用运行方式

1. **PowerShell 运行**：在 `D:\AI_Studio` 右键打开终端，运行 `.\启动漫剧生产.ps1` 或 `.\启动MV生产.ps1`（自动识别最近刚修改过 `project.json` 的目录），也可在后面加上指定目录路径。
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

1. **ACE-Step 1.5 防乱补与智能去尾（`run_mv.py` / `run_comic.py`）**：
   - **纯器乐锁死**：生成 MV 前奏或漫剧 BGM 时，强制注入 `[Instrumental]` 标签并关闭 `generate_audio_codes=False`（禁用 5Hz LM 语义脑补），彻底杜绝纯器乐阶段突然开口哼唱；器乐时脚本还会把 ACE-Step 文本编码节点的 `language` 自动置 `unknown`（带词演唱保留模板值）。
   - **BGM 可复现**：`project.json` 的 `music.seed` 填整数即固定 seed（同时写入文本编码节点与 KSampler，并打印生效 seed），重跑得到同一首编曲；不填才每次随机。
   - **caption 不堆否定词**：漫剧 BGM 不再自动追加 `instrumental only, no vocals, no singing`（ACE-Step 官方点名的互斥/否定式 caption 会左右互搏），`music.tags` 只写正面风格词；官方建议 5～12 个关键词，超过 512 字符会被 lint 按 `ace_caption_too_long` 拦下。
   - **字数时长防呆**：自动根据歌词纯字数估算合理演唱时长，防止“词少时长长”逼着模型末尾乱哼凑时长。
   - **ASR 智能去尾**：利用 `mediakit-cli` 识别末句人声结束时间，若后方拖有超过 7.5 秒的冗余尾奏，自动在末句后 4.5 秒处截取并做 2.5 秒平滑淡出（输出 `*_trimmed.flac`；阈值 `tail_pad` / `max_intro` / `intro_keep` 可在 `project.json` 的 `music` 中覆盖）。
2. **H3 2 步极速 + 二采动态联动**：
   - 尊重工作流 `pi_h3_1_5_2step_adapter` 的 `steps=2` 设置，单镜渲染速度提升近一倍；模型链路先经 DopeRef LoRA 锁身份，再挂 1.5 adapter（顺序不可反）。
   - `config.json` 中的 `refine.enabled`、`refine.apply_to`、`refine.steps`、`refine.denoise` 已与工作流 `16` 号节点打通：`refine.apply_to="all"`（默认）时每镜都做 latent_upscale 精修（输出约 1376×768），`"climax"` 时仅高潮镜精修；OOM 时先改 `"climax"` 或关闭，再调低 steps/denoise。
   - 画内角色开口的镜自动切到 H3 r2v 音画联合：首帧作 `<Picture 1>`、TTS 作 `<Audio 1>`，H3 在生成时直接产出对口型（实测约 90–95 秒/镜），无需 LongCat / LatentSync 后处理。旁白 / 画外音 / 配角 / 背影 / 空镜走 i2v（台词后期叠加，不驱动口型）。r2v 身份保持接近但不像素级一致，需人工检查跨镜脸/服装。`config.json` 的 `h3_audio_driven.enabled=false` 可关闭。
3. **H3 帧网格、提示词与原生音频（脚本自动处理）**：
   - **帧网格**：官方导演台会把帧数向上吸附到 `17k+5`（5 / 22 / 39 / … / 124 / … / 362）。脚本现在直接按网格请求帧数，合成阶段**截断尾部**而不是变速，慢推镜不会被加速。
   - **时长上限**：单镜超过 15 秒（362 帧，模型训练上限）时按上限渲染并定格补齐，同时打印提示——请把这类镜头拆成两镜或缩短旁白。
   - **提示词**：i2v 镜按官方 I2VA 格式（首行引用句 + `integrated_multimodal_description` / `overall_soundscape` / `non_diegetic_music`，并写入画风、角色锚点与开场构图）；r2v 镜按官方 Ref2VA 格式（含 `<d>[Chinese] 台词</d>` 与 `retention_analysis`）。`h3_motion_prompt` 按官方口径写成**一条连续散文**：不写 `[Shot N]` 标签（脚本自动补），也不写时间戳——官方把 `At 00:0X.000` 留给真正的切镜点，两段动作用 `then` 顺承。旧的 `[0s-2s]` / `[2s-5s]` 区间写法被官方口径否定，脚本会把它们折叠成 `then` 散文以兼容历史工程，但 `core/prompt_lint` 会按 `h3_range_notation` 判为违规——`lint.prompt_lint` 取 `error` 时直接拦停，取 `warn` 时只打印（详见 `docs/SKILL.md` 阶段三 0.2 与下文第 4 条）。
   - **原生环境音**：漫剧合成时会把 H3 生成的音轨作为环境音层混入（默认 `-18dB`，可用 `project.json` 的 `h3_ambience_gain_db` 调整，`"h3_ambience": false` 关闭）；MV 仍只用歌曲。
4. **GPU 前提示词/参数门禁（`core/prompt_lint.py`，28 条规则）**：
   - 工程校验时自动跑在 `validate_project()` 里（`run_comic.py` / `run_mv.py` 启动即校验），覆盖 `project.json` 的提示词与参数口径，每条都带官方依据（Qwen-Image 2.1 / MiniMax H3 含 pi-H3 1.5 / Qwen3-TTS / ACE-Step 1.5）。档位取 `config.json` 的 `lint.prompt_lint`（`off` / `warn` / `error`）。
   - 覆盖的典型问题：`h3_range_notation`（区间写法）、`h3_shot_label_written_in`（手写 `[Shot N]` 或时间戳）、`h3_abstract_adjectives`（`cinematic` 一类抽象画质词）、`h3_thin_prompt` / `t2i_thin_prompt`（提示词过薄）、`tts_speaker_language_mismatch`（中文台词配到英/日原生声线）、`tts_line_overruns_shot`（台词超镜长）、`ace_seed_randomized`（BGM 未固定 seed）等。
   - 手动复检（零 GPU 成本）：`python -m core.prompt_lint <project.json> --workflows t2i=workflows/t2i_comic_api.json,h3=workflows/h3_api.json,acestep=workflows/acestep_api.json --mode error --out lint.txt`；**工作流节点参数（`t2i_steps_low` 这类步数 / cfg / 画布 / seed 规则）只有带 `--workflows` 才查**，且只认 `t2i` / `h3` / `acestep` 三种 kind。
5. **本地 Qwen3-TTS 多角色配音（角色音色已真正生效）**：
   - 默认走 `tts_qwen3_custom_api.json`（`Qwen3CustomVoice`），按 `speaker` 映射到中文原生音色：`旁白` / `老者` → `Uncle_Fu`、`男主` → `Dylan`、`女主` → `Serena`、`反派` → `Eric`、`萝莉` → `Vivian`；工程顶层 `voice_presets` 可覆盖这张表，配音与 lint 读同一张。
   - 查表顺序是先按原标签、再按归一标签（`女机械师` → `女主`、`地底` → `旁白`），自由写的标签不会静默落到默认音色；lint 与配音共用同一张归一表。
   - 工程写了 `voice_design` 时改走 `tts_qwen3_api.json`（`Qwen3VoiceDesign`），此时按声音设计提示词出声、不再套固定音色；`tts_engine: "edge"` 则走云端 Edge-TTS 兜底。
   - **0.1.10 之前渲染的 `output/tts/` 是脏数据**（预设没透传，全片都是模板写死的 `Serena`），重出配音前先把该目录删掉。
6. **画风与标题动态解耦**：
   - 支持在 `project.json` 中自定义 `title`、`style_suffix`、`negative_prompt`，不同题材自动切换专属画风与 LRC 标题。
   - `character_ref_image`（可选）：主角参考图路径，可写绝对路径或相对 `<STUDIO_DIR>` 的路径。首帧渲染会上传该图并接入 Qwen-Image 2.1 的 `image_1`，提示词中以 "Picture 1" 引用，用于跨镜锁定主角长相与服装；不填则按纯文本 `character_anchor` 生成，行为与旧版一致。
7. **剪映会员与积分提醒**：
   - 剪映的「补分辨率」和「AI 补帧」属于 AI Ultra 积分权益，仅会员无积分时不可用；普通 1080p 导出、字幕导入、拼接不受影响。
