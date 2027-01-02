# AI Studio 当前项目命令及模型候选

> 适用于 AI Studio 0.16.0

此文件是授权、音乐、声音及后期命令的唯一现行详细参考（仓库 README 仅导览），不包含软件。请使用包内 [制作 SKILL](../SKILL.md) 与实际所装版本 `--help`；旧版信息不代表新功能已部署或模型许可。

## 整片审片与剪辑

- 分镜阶段运行 `python -m ai_studio.cli.production PROJECT audience-review`。只读当前工程，不重建生产计划。时间以秒计，帧窗左闭右开。首尾镜、连续至少四个等长镜、漫剧连续五镜同场或至少十秒的对白窗空档、MV 镜内音乐标记、小短片相邻切点均为复看建议，允许有意重复和静默。对白窗缺失时不推断停顿。
- `findings[].rule_level` 为 `craft_default`，仅建议复看。已有 `production.drama.beats` 时，多段主动作平均不足一秒提示 `dense_beats`，同步反应不额外计数。漫剧末段有 `also` 且最后对白窗后不足半秒提示 `reaction_tail`。两项按保留帧计算，不推断人物实际反应，也不要求延长镜头。
- 整片先独立盲看，再加 `--export-id 完整导出ID`。核对冻结计划、当前工程摘要、选片和母版文件后，用本地 FFmpeg 检查母版第一音轨，标出全声道低于 −50 dBFS 持续至少 0.8 秒的区间。`unavailable` 表示未测成，`advisory` 仅供定位。后期换轨版、预览和平台上传版需按具体文件另行核听。命令不登记 GO、不触发生成，工作台不自动执行。
- 显式启用导演 I2V、FL2VA 或 Pika 工作流时，24 fps 下可安排 1.5–15 秒的剪辑时槽。例：2 秒反应镜留 48 帧，按至少 96 帧请求并对齐至 107 帧。I2V/Pika 把关键动作放在保留段内；FL2VA 保留首尾并在全段取样，复看短切是否过快。对白、口型、演唱、动作节拍必须在实际保留段成立。短切不节约生成成本，不能用超出的生成帧填补对白。修改已冻结的镜长须走既有重新规划和审批流程。

## 统一 Agent 委托生产

新旧工程均从实际状态开始；续作先使用 `python -m ai_studio.cli.workbench_status PROJECT status --summary`（仅观察），再以 `python -m ai_studio.cli.production --help` 查看常用委托和按需低层命令分组；单个命令的参数用 `python -m ai_studio.cli.production PROJECT COMMAND --help`。

通过对话给 Agent 作品需求并明确制作范围，Agent 编写工程；一次作品授权后，运行器在有界预算内驱动现有本机生产阶段。实际审美判断仍由 Agent 观察候选或用户明确核对。工作台是查看窗口，流水线进度与证据来自同一项目，无需额外 LLM API。既有人工确认入口保留，未获委托不自动启动生产。

```shell
python -m ai_studio.cli.production PROJECT authorize --project-revision PROJECT_SHA --spec AUTHORIZATION_JSON
python -m ai_studio.cli.production PROJECT run RUN_ID
python -m ai_studio.cli.production PROJECT run-status RUN_ID
python -m ai_studio.cli.production PROJECT resume RUN_ID
```

授权 JSON 记录作品、用户请求、限定动作、真实权利、路由/许可、预算、到期时间及新输出。由 Agent 根据本次真实用户委托生成，不能从普通 `project.json` 反推出授权。运行器遇创意判断交回结构化证据，Agent 实际审阅后使用 `decide` 再 `resume`；既有人类审批与受委托 Agent 决策明确区分。原作业不确定时只核验原历史、不能盲重投。授权撤销、超预算、证据不足、未经授权的变更或不能安全继续的异常均明确暂停。新的统一入口不构成模型许可证或远端发布授权；既有创意生成、声音来源、模型许可及质量门禁保留。详见 [制作 SKILL](../SKILL.md) 与 `production --help`。

## 导演生产流程

| 项目类型 | 阶段 |
|---|---|
| MV | 原创词曲企划 → 显式音乐路线/候选试听 → 定稿 → 音乐段落/节拍与独立字幕 → 素材与首帧 → 视频 → 质检、成片 |
| 小短片 | `projects/short/<片名>` → 原创器乐或歌曲定稿 → 实测节拍与分镜 → 首帧 → 视频质检 → 合成、封面与终验 |
| 漫剧 | 剧本 → 人物、场景与道具 → 对白音色和实测时长 → 分镜与首帧 → 视频与逐镜质检 → 配乐与合成 |

工程始终保存在原目录，不自动搬迁、擦除或覆盖旧作品。Agent 通过 CLI 读取导演状态及审批证据，工作台只展示已有记录；首次处理未初始化项目时先明确迁移。旧产物可读取核验，但不能被当成新流程已经批准的候选。

### 漫剧局部分层修复

`layer-plan` 冻结原生候选、已批准图层/遮罩和实际帧窗；`layer-apply` 生成独立无损候选和凭据。用 `layer-promote SHOT ORIGINAL_ATTEMPT LAYER_ID --sha256 LAYER_SHA` 登记当期 Pika/I2V 候选，返回供 `episode-qc` 和选片使用的新 `attempt_id`；这不会创建远端作业或视觉 GO。仅审查返回的实际剪辑帧区间，用新 ID 和该文件 SHA 完成双审后才可正式合成。原生底片及历史审核原样保留，旧无合成凭据稿不能登记。

### 漫剧完整编辑替换与整轨混音

局部分层无法自然保留原机位或表现时，明确获得导演创作授权后可以登记独立完整编辑稿。原镜、计划、原生收据和其他镜头保持不变，不冒充原生 GPU 结果或固定遮罩修复。

```shell
python -m ai_studio.cli.production PROJECT editorial-register SHOT ORIGINAL_ATTEMPT PLAN_ID --spec EDITORIAL_JSON
python -m ai_studio.cli.production PROJECT video-visual-review SHOT EDITORIAL_ATTEMPT --sha256 EDITORIAL_SHA --notes MAIN_OBSERVATION --independent-notes INDEPENDENT_OBSERVATION
python -m ai_studio.cli.production PROJECT mix-register PLAN_ID --selection SELECTION_JSON --spec MIX_JSON
python -m ai_studio.cli.production PROJECT compose PLAN_ID --selection SELECTION_JSON --mix-id MIX_ID --destination output/新的正式成片.mp4
```

- `EDITORIAL_JSON` 指明具体改动及偏离原摄影计划之处（reason）、真实创作授权说明（authorization）、独立新视频（artifact: path/sha256）及显式来源（sources，每项 role/path/sha256；role 为 source-media、edit-recipe 或 job-history）。来源均为工程内真实可核对文件；本地留存的原作业记录不等同现行原生作业或远端实时校验。候选精确达到当前镜头保留帧数、画幅和24fps，静音且完整解码；登记后仍待实际逐镜和独立视觉复审，不自动 GO，也不替代口型、连贯或整集质检。
- `MIX_JSON` 记录工程内实际 48kHz 双声道 PCM WAV（mix: path/sha256）、原创/授权音乐与音效时间窗（cues: kind/path/sha256/rights/start_frame/end_frame）、当前逐镜批准对白来源（dialogue: shot_id/sha256/start_sample/pan，start_sample 相对于本镜；pan 为 stereo、left 或 right），以及真实主审核和独立听审（review: listened/reviewer/notes/independent_listener/independent_notes）。须已选齐全部视觉 GO，使用实际批准的器乐（如工程要求），共同核对对白、音效、声像、静默、混音峰值及精确时长；人工来源申明不是机器重新混音的证明，禁止虚构试听。混音登记与当前计划及准确选片绑定，不修改冻结 project.json。
- 合成显式提供返回的 MIX_ID。非草片结果仅使用一次所选完整混音，不重复叠入对白或曲目；已启用原有正式分轨配乐的工程不得绕过原音轨门禁。任何素材、选片或计划改变均须重新核验。旧流程仍可按原入口运行，工作台保持只读。

### 独立终验记录

`workbench_status PROJECT status --summary` 与导演台使用同一份工程快照。`category` 区分 `mv`、`short`、`comic`。小短片保持 `kind=mv`。`delivery.formal_status` 分为 `none`、`historical`、`blocked`、`needs_recompose`、`composed` 和 `accepted`。只有当前正式合成与独立 GO 绑定才为 `accepted`。`preview_status` 只描述样片文件，`independent_status` 描述独立记录核验，两者均不能单独证明当前作品已交付。

MV 和小短片在原有 `creative-manifest.json` 和 `independent-final-acceptance.json` 中沿用逐镜来源、帧区间、回执与质检证据。清单中的 `timeline_id` 必须与当前批准时间轴一致，同一音轨重新剪辑后需重新终验。独立审看后，按实际选片填写 `shot_sample_compare` 和 `all_source_order_and_frame_intervals_verified`。`derivatives` 按实际派生记录填写，新报告每项用整数 `shot` 或 `shot_id` 标明来源镜号，与清单中带有非空 `derivative` 对象的镜头逐一对应。有派生时须核实 `all_derivative_output_manifest_hashes_verified`，无派生时填空数组。旧带数字的核验字段只接受与实际数量一致的记录。

`approved_audio_sha256` 绑定正式导出中批准的 `song` 或 `instrumental` 音轨，`audio_mode` 应与导出一致。歌曲旧字段 `approved_song_flac_sha256` 仍可读取。无歌词时允许空字幕附件集合。逐镜来源核验、音频包比对、附件字节比对、最终文件摘要和独立 GO 仍需真实证据，缺项不得代填。

纯器乐锁画换轨允许单独登记。保留原导出和原音轨，在交付目录保存与成片音频逐包一致的 `remix.m4a`。将用户明确批准的决定写入 `remix-approval.json`，记录 `user_decision=GO`、`export_id`、`timeline_id`、`baseline_sha256`、`baseline_audio_sha256`、`file_sha256` 和 `audio_sha256`。清单用 `remix_approval_sha256` 绑定该决定。报告中 `audio_mode=instrumental`，`approved_audio_sha256` 绑定新音轨。逐包核对母版画面与时间戳、新配乐与成片音频后，才能登记 `video_exact_packet_equality` 和 `audio_exact_packet_equality`。画幅或剪辑变化、存在画面派生时不能使用此路径。保留独立审查的实际范围，用户 GO 不替代独立审查。

### 发布交付清单

1. 使用获准画面或原创设计制作带片名的 3:4 竖封面与 4:3 横封面。漫剧标明集数，有副标题时保持主次清晰。核对两张图中的文字、人物和裁切，避免遮挡脸部或关键动作。
2. 正式独立交付目录中使用 `cover-3x4.png` 和 `cover-4x3.png`。在同目录的 `short-covers.json` 中用 `file_sha256` 绑定终验成片，用 `covers` 对象按上述文件名记录两张图各自的 SHA-256。保留旧版，更新封面时重新核对绑定。样片沿用原有 `short-preview.json`。
3. 抖音交付包附 UTF-8 的 `抖音发布文案.txt`。作品标题写片名和一句看点，按发布页字数限制检查。作品简介用一至三句写成片中真实可见的细节或情绪。另起一行放 3 至 5 个贴合作品的 #话题，用空格分隔。可另列置顶评论。其他平台按对应字段调整。
4. 逐项核对成片版本、双封面和文案，检查打包文件可读，在回复中给出文件路径及可复制的发布文字。发布素材缺失时单独报告，不改动已有的成片终验结论。未经授权不对外发布。

### 音乐候选与定稿

在工程 `music` 字段写入原创歌词/器乐描述、时长、曲风、人声信息等。模型和参数显式选择，不自动下载权重、切换模型、生成或批准。先运行：

```powershell
python -m ai_studio.cli.music <工程> routes
python -m ai_studio.cli.music <工程> preflight ace-step-turbo --mode song --seed 123
python -m ai_studio.cli.music <工程> render ace-step-turbo --mode song --seed 123 --confirm-original --accept-license
python -m ai_studio.cli.music <工程> status
```

试听实际候选后，以其 ID 和 SHA-256 明确批准：`python -m ai_studio.cli.music <工程> approve <candidate_id> <sha256>`。
已有授权工程内 WAV/FLAC/MP3 可用 `import <相对路径> <sha256> --authorized --mode song` 导入；器乐选 instrumental。
换定稿时必须显式 `--replace --expected-approval-id <当前ID>`，旧审批与素材不被删除，但不再满足当前时间轴。未确认的音乐作业应先 recover；确实查过原队列和历史后才能通过 `abandon <candidate_id> <pending_sha256> --checked-queue-history --reason <原因>` 停止本地跟踪，不表示远端取消，也不自动重投。

| 路线 | 使用方向 |
|---|---|
| `ace-step-turbo` | 原有主力歌曲/纯器乐 |
| `ace-step-xl-turbo` / `ace-step-xl-sft` | 高规格候选，显存和速度需实机核验 |
| `ace-music-flash` | 新歌曲/器乐候选，[ACE Music](https://acemusic.ai) 社区许可（[权重与条款](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash)） |
| `minimax-music-3` | 歌曲候选，[MiniMax-Music3](https://huggingface.co/MiniMaxAI/MiniMax-Music3) 社区许可 |
| `stable-audio-3-medium` / `stable-audio-3-small-music` | 器乐配乐 |
| `stable-audio-3-small-sfx` | 独立音效候选 |

节点、实际权重文件与许可链接由 `routes` 显示；`preflight` 检验本机真实签名/权重组合，实现支持不意味着本机已安装或已达到成片质量。
[ACE-Step](https://huggingface.co/ACE-Music/Ace-Step1.5)、[Stable Audio 3](https://github.com/Stability-AI/stable-audio-3) 以及以上所有模型适用各自上游许可；社区许可可能要求收入门槛、用途限制及显著署名/AI 披露。Apache-2.0 仓库许可不替代模型许可。请仅使用本人原创或已获完整授权的音频及歌词。

### 音乐时间轴

`production.timeline.mode = "music"`，工程有固定歌曲定稿后用 `production.flow.sections` 划分歌曲段落；`production.timeline.markers` 用于节拍/小节/乐句标记，`phrases`、`captions` 单独声明，歌词与镜头不强制一对一。按实际定稿的时长编排 shots；24fps、正式导演 H3 剪辑时槽 1.5–15s，其他 H3 入口 4–15s，按半开帧区间统一计算切点，不自动变速或补全音轨。可使用下面的受控本地分析生成待核听的节拍/歌词草案，不自动批准。

```powershell
python -m ai_studio.cli.mv_timeline <工程> plan
python -m ai_studio.cli.mv_timeline <工程> approve <timeline_id>
python -m ai_studio.cli.mv_timeline <工程> status
```

改变所选音轨、音频字节、分镜时槽或字幕后，必须复验并重新批准；重新选回同一旧歌曲也不会自动复活旧审批。

### 自动音乐分析与原生 LoRA

```powershell
python -m ai_studio.cli.music_analysis <工程> analyze
python -m ai_studio.cli.music_analysis <工程> analyze --local-asr-model <已安装模型目录>
python -m ai_studio.cli.music_analysis <工程> show <analysis_id>
python -m ai_studio.cli.music_analysis <工程> apply <analysis_id> <project_revision> --fields sections markers phrases captions
```

真实波形计算 onset/节拍候选和估计 BPM，不虚构缺失拍点；仅在证据充分时输出标记。歌词字幕可选已安装的本地 faster-whisper CTranslate2 模型（先运行 `python -m pip install -r requirements/asr.txt` 安装可选依赖，不自动下载或上传）或 `--transcript <工程内JSON>`，JSON 包含 schema_version:1、audio_sha256、approval_id、segments 的 start_seconds/end_seconds/text。实际重复歌词匹配只采用有证据的识别区间，不编造歌词或语义小节。MediaKit 不自动调用。结果只填空白作者字段，保留人工改稿，需独立试听和 `ai_studio.cli.mv_timeline` 审批；换歌、改变工程修订或来源导致旧分析不能应用。

ACE-Step 三条明确基座可显式设置：

```json
"lora": {
  "name": "original-style.safetensors",
  "sha256": "<真实LoRA文件64位SHA256>",
  "strength": 0.6,
  "base_route": "ace-step-turbo",
  "authorize_original_style": true,
  "accept_adapter_license": true
}
```

将 lora 放在 music 中；仅支持原生 ACE decoder PEFT 浮点 A/B 矩阵，所有目标与实际基座形状匹配。只接受本人原创风格、有权使用训练材料及适用许可的已安装权重，拒绝不明来源、艺人模仿用途、非匹配基座、歧义模型目录及 SHA 错误，不自动下载或静默忽略。强度 (0,1]；删除或设 null 为明确关闭，修改 LoRA 或选择不兼容基座会阻断旧配方候选和批准。不支持跨不同项目配方同时定稿；不要修改同名模型文件后继续使用缓存，改用新文件名并重启 ComfyUI 再验。实际模型输出、显存及听感仍须本机小样验证。

### 漫剧声音导演

在原工程内复用声音素材，不新增全局数据库。系列共用音乐可存入 `projects/comic/<剧名>/audio/`，显式导入复制到具体分集，独立试听批准和固定 SHA：
```powershell
python -m ai_studio.cli.soundtrack <分集> import <asset_id> <工程内授权音频相对路径> <sha256> --confirm-authorized
python -m ai_studio.cli.soundtrack <分集> import <asset_id> audio/theme.flac <sha256> --confirm-authorized --series-source
python -m ai_studio.cli.soundtrack <分集> import-candidate <asset_id> <音乐候选ID> <SHA> --confirm-authorized
python -m ai_studio.cli.soundtrack <分集> approve-asset <asset_id> <sha256>
python -m ai_studio.cli.soundtrack <分集> plan
python -m ai_studio.cli.soundtrack <分集> approve <plan_id>
python -m ai_studio.cli.soundtrack <分集> mix <plan_id>
```

作者设置 `production.soundtrack.enabled:true`，添加 cue 时间窗与经批准源：`op`、`ed`、`theme`、`character`、`bgm`、`ambience`、`sfx`、`silence`。按场次/镜头、原音偏移、增益、淡入淡出与重叠渐变设置；依据已批准对白时窗降低音乐/环境声，静默时保留对白。使用 48kHz 精确采样混音，检查峰值和响度，过载不发布。原声与 Cue 绑定摘要，混音批准后统一导演成片只使用这一混音，避免再混一遍对白或旧通用 BGM。具体字段与例子见 [制作指南](PRODUCTION_GUIDE.md)。仅使用本地原创或已授权源，不能以模型许可代替音源授权。

### 视频后期交付

从正式导演导出记录中选择 export_id，执行：

```powershell
python -m ai_studio.cli.postprocess <工程> plan <export_id> --profile 1080p --fps 60 --method motion --destination output/成片_1080p60.mp4
python -m ai_studio.cli.postprocess <工程> render <export_id> --profile 1080p --fps 60 --method motion --destination output/成片_1080p60.mp4 --plan-id <plan_id>
```

传统 Lanczos 放大（横/竖屏 source、1080p、2k、4k）+ FFmpeg 逐镜运动补帧（48/60fps），显式选择方式；原画幅按比例保留、原音轨逐包复制校验、镜头切点不跨镜插值。CPU 路径并非神经网络超分，补帧有可能出现光流伪影，必须审片。真实 1080p 与 48/60fps 编码已小样验证；2K/4K 配置已验证，真实高分辨率编码、速度和实际 GPU 尚待实机。衍生文件不覆盖正式母版，旧无确定切点成片不自动接入。

#### 实验性神经网络 SeedVR2 视频增强

另有显式、受限的 `ai_studio.cli.video_sr` 原生 SeedVR2 技术候选。使用官方 [ComfyUI SeedVR2 指南](https://github.com/Comfy-Org/docs/blob/main/tutorials/utility/seedvr2.mdx) 和 [官方权重](https://huggingface.co/Comfy-Org/SeedVR2)：`models/diffusion_models/seedvr2_3b_int8_convrot.safetensors`（约3.5GB）与 `models/vae/seedvr2_ema_vae_fp16.safetensors`（约0.5GB），本机节点与权重独立预检，不自动下载。

```powershell
python -m ai_studio.cli.video_sr <工程> preflight <export_id> <shot_id> <width> <height> --offset 0 --frames 48
python -m ai_studio.cli.video_sr <工程> prepare <export_id> <shot_id> <width> <height> --offset 0 --frames 48 --plan-id <ID>
python -m ai_studio.cli.video_sr <工程> import <plan_id> <actual_prompt_id> <output_sha256>
```

单次同一批准镜头的 5～96 帧，保持比例、目标像素及像素帧上限、原帧率；准备原生时间分块 API 图和受控输入，但不自动提交，明确运行原图后仅接受匹配成功 history、原输入、实际文件 SHA/帧数/画幅的候选。原生 H264 无 SAR 标记时仅对精确绑定的静音候选规范方像素元数据，解码像素 SHA 必须保持一致；明确非方像素拒绝。完整短源可保留原 AAC；镜内局部候选静音、记录范围，不能直接当作整片批准的输出。暂不自动批量拼接。官方已有 INT8 黑帧及 [周期性卡顿报告](https://github.com/Comfy-Org/ComfyUI/issues/16591)，因此仍属研究验收路线，必须逐帧、逐镜人工观看，不宣称 RTX5070 12GB 实机已通过。RIFE 等神经补帧需要额外独立工作流和实际权重验收，目前保留已验证的传统逐镜补帧。
