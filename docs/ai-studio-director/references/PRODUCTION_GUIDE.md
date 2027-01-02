# AI Studio 统一导演生产指南

> 适用于 AI Studio 0.16.0

在实际 AI Studio Python 中先从仓库根目录执行 `python -m pip install -e . --no-deps`；Windows scripts 启动器自动定位源码。

MV 和漫剧均由 Agent 按 [制作 Skill](../SKILL.md) 调用统一导演 CLI，读取原工程的素材和审批账本。工作台只展示进度与结果。暂停、返工、确认和续作均在对话中提出。续作用 `workbench_status PROJECT status --summary` 查询原工程，旧工程先明确初始化/迁移，不进入旧隐式 Qwen 渲染；原作品和审批记录保留供历史查看，不继承为新路线的自动批准。参见 [项目命令参考](PROJECT_COMMANDS.md)、[SKILL 现行规范](../SKILL.md) 与 [工作台](WORKBENCH.md)。

- 首次 `python -m ai_studio.cli.production <项目> init --kind mv|comic` 只读预览；确认后再加该项目 `--project-revision <SHA>`。未填写的作者素材、场次、音乐段落和对白审批必须由作者补齐。默认 Z-Image 主力、Krea 显式美术候选，Qwen-Image 2.1 只在明确研究路线及 `production.director.qwen_research_only:true` 下工作。
- MV：`ai_studio.cli.music` 生成明确授权的原创候选或导入已有授权音轨，试听批准，`ai_studio.cli.mv_timeline` 冻结真实音轨时长、镜头帧窗、段落、节拍/乐句及独立字幕。选曲变更或原文件改变必须重新确认。
- 漫剧：剧本与场次 → 人物、场景与道具定稿 → 对白音色核听和实测时长 → 分镜与首帧 → 视频 → 配乐与合成。已有录音或本地 Qwen3-TTS 均需核听批准，按实测时长确定对白窗口。
- 双流程：`ai_studio.cli.asset_tasks` 真实素材审批 → `ai_studio.cli.production plan/review/approve` → 每镜 `render/recover` → `advance <plan_id> --selection <镜号到首帧候选ID的JSON>` → 重新 plan/review/approve → 视频候选 → `compose <plan_id> --selection <镜号到视频候选ID的JSON> --destination output/<新成片.mp4>`。
- 显式保留 Pika Ref2VA、pi-H3 I2V 与已声明的 FL2VA（`shots[].production.tail_frame:{path,sha256,approved:true}`，尾帧须与首帧不同且同画幅）。Pika 指定发声意图时固定原音频片段与实际首帧；MV 演唱片段必须引用当前定稿并起于对应镜头帧切点。正式 render/recover 可提交/恢复原图，take-* 手工历史核验仍可用。未核验本机真实节点权重、口型或生产画质不能宣称通过。原选后端的冲突明确阻断，不自动换图。

- 漫剧正式合成必须逐镜真实双审，且没有待后期标记或冻结计划的已观察末态冲突；工作台、自动运行和手动正式合成共享这一门禁。独立草片命令 `compose --draft` 仅写 `output/drafts/` 的无声预览，不能冒充交付。MV 不新增强制视觉双审。
- 正式选片在合成前绑定字幕内容摘要，原决策下恢复只在已发布成片、清单、全部应有侧件的准确路径与字节一致时补回执，不能重渲染或采信缺失/篡改/改址的字幕。旧无侧件摘要的历史成片仍可查阅，但缺少新绑定的中断记录不自动补成功回执。离线验证不证明 GPU 实测通过。

## 整片创作与观感验收

在创意简报、剧本和分镜阶段确定整段情绪、人物关系或歌曲表达如何变化，使用现有工程记录和角色交接，不另设字段或台账。逐镜美观、动作完整和技术 GO 是基础，整片还需要达到作品的真实表达与观众体验目标。

| 环节 | 商业漫剧 | 音乐 MV | 小短片 |
|---|---|---|---|
| 编剧与段落 | 开场给出观众想知道的问题；每场人物欲望、阻力、冲突、转折或新信息清楚，场尾推动下一场或下一集 | 按实际歌曲段落安排情绪曲线和视觉母题，明确呼应、变化和回收 | 明确主题、主体与环境关系，以简洁事件或情绪变化组织开头、发展、尾声 |
| 美术与摄影 | 关键人物关系、视线、道具、剧情证据和反应可读；按剧情重要性决定景别和机位，避免全程同样的覆盖镜头 | 视觉风格统一，构图、光色和动作随乐句变化，母题重复有情绪差异 | 光向、色调和空间连贯，主体、环境和景深保留自然微动空间 |
| 表演与剪辑 | 欲望和潜台词通过手、视线、呼吸、语气、迟疑和听者反应体现；动作中切、反应切、证据插镜和有意停顿推动信息释放 | 歌曲主导，动作和关键视觉变化与实际乐句、节拍、强弱呼应；允许跨句镜和安静段落 | 微动自然，长短镜与留白服务主题，结尾让前设意象或情绪得到回应 |
| 声音 | 角色配音有情绪、力度和空间层次，环境底声与必要拟音跨镜连续，音乐疏密与静默配合冲突 | 保持定稿歌曲完整性，动作节拍服从真实音轨，附加声音须符合创作委托并经试听 | 音乐、自然底声、微小动作声及静默支持主题和光色变化 |

### 制作中的论证与取舍

- 分镜逐场或逐乐段核对每镜传递的变化和前后镜关系，用预演、实测台词或定稿歌曲检查叙事节奏。由成片信息量、动作及声音决定实际保留帧窗；生成长度依据模型支持范围和需要的动作余量确定，分别核对，不能为了填满生成段落拖慢剪辑。现行保留帧合同、冻结镜长、已批准音轨和口型窗照常执行；调整影响绑定时，按已有授权重新规划、审批和复核，不改历史证据。
- 漫剧重点检查角色对话后有没有可读反应、关键证据是否留足阅读时间、冲突是否进一步改变局势、节奏高点之后有没有合理的停顿。紧张追逐、悬念、情感对峙等场次的快慢取决于观众理解和期待，不限定镜头长度、镜数、钩子间隔或切镜频率。MV 也不要求每拍切镜，短片允许静镜和安静段落。
- 漫剧同场环境底声在切点两侧应保持空间连续性；随场景变化或动作需要安排脚步、布料、门锁、物件接触等适当拟音，核对动作与发声位置。对白先入画面（J cut）或切出后延续（L cut）可作为转场设计，前提是批准原声、发声窗、口型条件及当前混音/选片合同支持。可优先用环境声或其他已授权非对白声音跨切点衔接；改变锁定对白或音轨须重新核对并按原流程审批。仅在确有授权及现有实现支持时执行，别把剪辑建议写成已完成操作。

### 独立整片审片

正式成片和已有成片的明确观感复审可用 `python -m ai_studio.cli.production <工程> audience-review [--export-id ...]` 只读定位审片材料和建议。实际参数以当前 `--help` 为准。该入口不替代真实播放和核听，也不作为新的自动批准条件。

1. **首遍普通观众观看。** 独立质检获得确切成片、作品类型及必要的受众和创作目标；无需先读详细剧本解说、镜头意图、创作者自评或单镜 GO。正常速度从头到尾观看并核听，包括字幕、片头片尾，先记录能否理解、情绪是否投入、兴趣在哪一处减弱或增强、结尾是否有满足感或下一集期待。漫剧按实际内容复述当前人物目标、冲突以及新信息；MV 描述歌曲和视觉怎样共同推进情绪；小短片描述感受到的主题和尾声。无实际观看或核听则相应结论待核验。
2. **有目的地回看。** 依据首遍感受定位至时间码或镜号，对照实际画面声音、相邻切点、批准台本/定稿曲、现有技术报告及分镜。检查平淡究竟来自信息停滞、反应不足、表演不自然、声画重音偏离、证据不可读、音轨层次不足还是其他已观察问题。保持首次观感原样记录，创作解释仅帮助定位。不同作品无需同样的节奏密度；技术指标、镜头数和模型结果不能自动推出观感结论。
3. **汇报与修复。** 使用实际 export ID、成片摘要、观看/核听范围、时间码和原有质检备注回传观感结论、观察事实、影响及最小可行建议。例如漫剧 `00:12.4–00:14.1，观众还没看清信件就切走，缺少决定人物反应的证据；优先评估延长证据镜或换用现有清晰画面`，MV `副歌入口画面动作延迟，情绪未同步抬升；在真实乐句附近复核现有切点`。时间和例子仅说明回传形式。先评估剪辑、现有合格素材和混音即可解决的部分，需要补拍再定向返工；已批准绑定、原候选和成片文件保留。按受影响范围定点复审，成片改版后再完整播放检查整体效果。

观感结论与现有技术、视觉 GO 和正式交付绑定各司其职。只读浏览、暂停或未委托复审的历史工程无需补写记录或开新任务。

### 漫剧配音预阶段（本地、逐镜）

剧本与人物、场景、道具确定后，先锁定角色音色并实测对白时长，再定分镜和首帧。可提前声明单曲配乐或分段声音设计，单曲定稿在合成时绑定。逐镜视频质检完成后再试听选曲或完成分段混音。只更换单曲定稿时无需重做画面，合成前仍需确认当前音轨，合成期间音轨变更会阻止交付。

在工程声明说话人、中文台词、情绪、voice_design 或中文 voice_presets，以及明确 production.dialogue 草稿。使用本机完整 Qwen3-TTS 1.7B 模型目录（包括 speech_tokenizer），预检节点及权重文件，不自动下载、云端回退或自动克隆声音。

```text
python -m ai_studio.cli.director_voice <工程> plan <镜号> --model-dir <完整本地模型目录> --voice-model design|custom
python -m ai_studio.cli.director_voice <工程> prepare <镜号> --model-dir <目录> --voice-model design|custom --project-revision <SHA> --plan-id <ID> --confirm-authorized
python -m ai_studio.cli.director_voice <工程> import-history <plan_id> <prompt_id>
python -m ai_studio.cli.director_voice <工程> import-audio <镜号> <工程相对音频路径> <SHA> --project-revision <SHA> --confirm-authorized
python -m ai_studio.cli.director_voice <工程> approve <candidate_id> <SHA> --project-revision <当前SHA> --offset 0 --duration <秒数> --windows '[{"start_seconds":0,"end_seconds":0.5}]' --confirm-listened
```

示例发声窗口的秒值仅为说明，须换成每句真实核听后的时间。prepare 只保存确切 API 图，不自动提交；用户明确运行该图后使用实际 history 导入，或者直接导入已授权既有音频。已有批准要明确 --replace，逐镜候选绑定本镜声音相关作者字段，其他镜头核听不会要求重新生成不相关候选。批准写入实际对白 audio/windows，修改本镜台词、声线或时间窗需重新核验；人工导入不意味着模型已验证台词准确。工作台仍以真实工程状态为准，特殊配音此版本使用该 CLI。实际本机节点、模型和人声质量待验收。

### 声音素材库与 Cue 编排

仅动画分集使用 `production.soundtrack.enabled:true`，音乐模型候选经显式 import-candidate/试听批准，或导入当前分集及同剧名父目录 `audio/theme.flac`（亦支持 assets/audio/）中的已有授权源。系列源经确认后复制到分集，原源改变不会静默覆盖已经批准的副本。例（时间、源摘要与增益均为说明，实际依据审批文件和镜头时槽）：

```json
{
  "enabled": true,
  "duck_db": -12,
  "dialogue_gain_db": 0,
  "master_gain_db": -3,
  "cues": [
    {
      "id": "scene-intro",
      "role": "theme",
      "source": {"asset_id": "series-theme", "sha256": "<approved SHA-256>"},
      "start_seconds": 0,
      "end_seconds": 8,
      "offset_seconds": 0,
      "gain_db": -16,
      "fade_in_seconds": 0.5,
      "fade_out_seconds": 1
    },
    {"id": "dramatic-pause", "role": "silence", "start_seconds": 5.5, "end_seconds": 6}
  ]
}
```

将上述对象置于 production.soundtrack，源音频必须覆盖指定区间。允许 role op/ed/theme/character/bgm/ambience/sfx/silence；场景 cue 可显式 scene_id，镜头 SFX 需 shot_id，时间窗必须落在声明的范围内。source 也可写 {"selected":true}，须为当前已定稿并经授权音轨。跨 cue 的 fade-out 和 fade-in 重叠形成交叉渐变。silence 不接受来源/增益/淡入淡出，只在对应时槽静音非对白声部，与已批准对白可同时存在。依据批准发声窗口，以 20ms 渐变压低配乐与环境声；每个 cue 和对白的帧/样本范围可核验。混音 48kHz 双声道输出，正常响度和峰值真实检测，过载拒绝不自动压限。先 `ai_studio.cli.soundtrack ... plan`、试听批准资产、`approve <plan_id>`、`mix <plan_id>`，审听实际混音后才能继续导演成片。修改相关源或时槽需重新批准混音，未启用该模式保持已有单曲 BGM 生产路径。

### 音乐节拍、歌词草案与视频后期

`ai_studio.cli.music_analysis` 分析当前定稿的真实波形，支持显式本地 faster-whisper CTranslate2 模型（先运行 `python -m pip install -r requirements/asr.txt`，并准备完整本地权重目录）或经授权已识别的 JSON 时间字幕，不调用远端 ASR/MediaKit，也不补造未检测节拍或识别文字。按 `show` 查看实际分析结果，再 `apply` 明确把选中空白字段填入工程，保持原作者输入；独立音乐时间轴审批仍必需。ACE-Step LoRA 权重名、SHA、基座与授权强度必须通过原生兼容性预检，不能把不同配方的历史候选当当前批准。

`ai_studio.cli.postprocess` 从正式 export_id 及批准的切点生成独立成片：传统 FFmpeg Lanczos 1080p/2K/4K 和 motion 48/60fps，先 plan 再用 plan_id render。只处理每个真实镜头的时间范围，不跨切点插值，AAC 音轨包数据/时间戳匹配，母片不覆盖。实际 1080p、48/60fps 合成测试通过；2K/4K 真实编码、Windows 性能和运动伪影需实机核对。神经网络超分与传统方式不同，不可把普通缩放当成 AI 恢复细节。命令详见 [项目命令参考](PROJECT_COMMANDS.md)。原生 SeedVR2 的实验技术候选 `ai_studio.cli.video_sr` 限批准同镜 5–96 帧、比例/像素帧上限、原始帧率，明确预检和准备后手工运行确切图，再按真实 history/输出 SHA 导入；不自动 GPU 提交、跨镜拼接或批准。已知 INT8 黑帧、周期卡顿风险，详见项目命令参考中的官方链接。

以下为 0.9.x–0.8.x 历史技术说明与组件参考；遇到入口、审批和时间轴描述不一致，以现行 Skill 和导演 CLI 为准。

## 0.9.0：正式镜头恢复和静帧超分

本版已通过云端离线 733 项回归（732 通过、1 项可选 OpenCV 跳过）与独立终审；本次未安装新增超分权重、本机 GPU 尚未验证，不代表真实渲染性能或画质通过。

### 1. 原作业恢复（本地视觉单镜）

```text
python -m ai_studio.cli.production <项目> render <镜号> <plan_id>
python -m ai_studio.cli.production <项目> report
python -m ai_studio.cli.production <项目> recover <镜号> <attempt_id> <plan_id>
python -m ai_studio.cli.production <项目> new-take <镜号> <plan_id>
```

`render` 在实际 POST 前持久化精确图摘要、输出节点/前缀与原批准计划；服务返回 ID 当即落盘。中断后 `submitted` 使用 **原 attempt_id 和 plan_id** 恢复，通过 GET 验证原图、原 job、原输出和当前有效批准，不重投。没有确认 ID 的 `unconfirmed`（含旧版本未完成收据）必须人工核对本机 ComfyUI 队列、历史、输出；只有确认后才可明确 `new-take ... --acknowledge-unconfirmed <该尝试 ID>`，原收据不会覆盖。正常重抽用 new-take，获得新独立候选；同镜锁防并发提交。批准/素材/图发生改变，旧尝试不得晋升。仅改标题等全局属性造成新 plan_id、但同镜实际 route_id 未变时，也不会重复 POST；report 列出原尝试。过期批准可用 `inspect-job <镜号> <原 attempt_id> <原 plan_id>` 只 GET 核验原作业状态，不取回/发表产物；确认后端终态后，确实想另起候选才使用 `new-take <镜号> <当前 plan_id> --acknowledge-prior-job <原 attempt_id>`（再次核验终态）。旧 MV/漫剧入口不迁移到此协议。

### 2. Kandinsky 原生静帧 2×

先在 [ComfyUI 0.50.0 原生支持](https://github.com/Comfy-Org/ComfyUI/pull/18511) 的本机环境安装（不自动下载）：

- [官方 4B INT8 ConvRot](https://huggingface.co/kandinskylab/Kandinsky-ImageSR-2.0-INT8-ConvRot)，`models/diffusion_models/Kandinsky-ImageSR-2.0-INT8-ConvRot.safetensors`，SHA256 `0235bdb16fa3c6c1169975b247f70f52127ceecae76b58399955a2172ddaf084`（官方 SHA256SUMS，磁盘约3.73 GiB）。
- FLUX.1 Schnell AE（[Comfy-Org 同字节发布](https://huggingface.co/Comfy-Org/Z-Image-Turbo/tree/main/split_files/vae)），`models/vae/ae.safetensors`，SHA256 `afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38`。检查文件内容，不按同名推定。使用与实际本机 ComfyUI output 同级的 models 目录；外部额外模型目录暂不支持，缺失则安全阻断。替换权重后重启 ComfyUI，避免旧内存缓存。
- 模型卡标注 transformer/pipeline MIT，FLUX.1-Schnell VAE Apache-2.0；原始图及原模型许可不因超分改变。未在本机 RTX 5070 12GB 测试该模型，不保证 VRAM/速度/画质。

原生 [固定 API 图](../examples/reference-workflow/production_kandinsky_imagesr_2x_api.json) 是 bicubic 2× → 1024px 分块/256px overlap → FLUX VAE encode → 单步 Euler/空 conditioning/DisableNoise → VAE decode → 合片。不是作者第三方节点或文字重绘流程；不增加普通 route 的白名单。对同一来源和同一配方只生成一个派生，独立审批和质检：

```text
python -m ai_studio.cli.production <项目> upscale-plan <镜号> <原候选 attempt_id> --creativity 2
python -m ai_studio.cli.production <项目> upscale-render <镜号> <原候选 attempt_id> <upscale_id> --creativity 2 --accept-source-review
python -m ai_studio.cli.production <项目> upscale-recover <镜号> <原候选 attempt_id> <upscale_id>
python -m ai_studio.cli.production <项目> upscale-qc <镜号> <原候选 attempt_id> <upscale_id>
python -m ai_studio.cli.production <项目> upscale-finish <镜号> <原候选 attempt_id> <upscale_id> delivery/shot.png --accept-review --width 1080 --height 1920
```

仅已批准、技术 QC 通过的 upright RGB 单帧，每边 512–1024 且是 16 倍数，创造度整数 0–4；建议 576×1024 → 1152×2048 → 等比交付 1080×1920。无需文本或随机噪声，不能用超分挽救错误构图或坏脸。请先检查原帧再批准，派生候选复查脸、眼睛/手、道具、文字、分块缝、色彩和构图。错误尺寸、权重或节点缺失、批准撤回均不能交付；不可覆盖原图。已提交后仅恢复原作业，ID 不明需人工核验，绝不盲重投。真实样片以相同镜头、参数对比普通 Lanczos、原生高清、Kandinsky，记录冷热时间、峰值 VRAM、OOM、画质通过率。此路线不是视频超分/补帧；现有 video finish 仅常规缩放，未来视频后期应按镜头和原时间线/授权原声独立实施。

### 3. ForecastCache 研究预览（默认关闭）

`python -m ai_studio.cli.production <项目> forecast-benchmark <镜号>` 只读返回成对基准/实验 API 图，限明确 `*-research` 的 Qwen 2.1 基座 40 步单图 256–1024 预览、无参考/控制/遮罩。实验节点采用官方 [ForecastCache](https://github.com/Comfy-Org/ComfyUI/pull/18626) 参数：threshold 0.1、start 0.15/end 0.9、max_skip 1。两图固定同模型/画幅/提示/种子；仅供独立人工研究环境验证，不可通过正式 production render，默认 Z/Krea 8 步不变。多镜头/多种子热跑中位数至少快 20% 且人工验收通过率不下降才考虑接入；实际收益未知。H3 0.50.0 仅 T=1 解码优化，无需替换 H3 图，不代表口型/视频推理加速。

## 0.9.0 可靠性修复：静帧交付和提示词合同（整合原计划 0.8.1）

- 候选尺寸从已编译的实际 SaveImage 像素链推断，不把成片缩放目标误当采样尺寸。可证明画布时，图像尺寸不一致立即拒绝；历史错误候选即便有旧收据也不能借缩放通过正式交付。不能证明输出尺寸的旧自定义图按人工复核处理；明确指定的后期缩放仍支持。
- 所有声明 source+mask 的静态局部修复使用原图同尺寸单通道灰度 PNG 遮罩，黑区与编辑区都必须存在。最终无损 PNG 必须与原图同尺寸，黑区 RGB 逐像素一致；自定义后处理同样受保护。
- 正向提示词按显式镜头 production.prompt（否则 keyframe_t2i_prompt）为正文，后接非空项目 style_suffix，随后拼接相机/连续性/参考上下文；修改实际提示需要重新规划审批。不将独立素材任务自动染上全局镜头风格。
- 负向词优先级：镜头 production.negative_prompt > 镜头 negative_prompt > 项目 negative_prompt。Qwen 备用官方文生图已登记其实际独立 CFG>1 的 4.negative_prompt；其他自定义路线明确负词（含清空）必须可证明真实绑定，否则阻断。未填使用图原默认，显式空串清除，Z-Image/Krea CFG1 不接受非空负词。官方示例 descriptor 改动需重新审批，图本体摘要不变。

## 0. 主力模型：Z-Image-Turbo + Fun 2602（0.8.0）

- 新项目从 [Z-Image 主力示例](../examples/production-zimage/project.json) 复制；将其中实际登记的图从仓库 `workflows/image/` 复制到项目 `workflows/`，重新核验 SHA-256；默认 `production.routes.default: "zimage-still"`，姿态、深度、边缘按镜指定 `zimage-fun-pose/depth/canny`。局部修复选择 `zimage-fun-repair`，绑定同尺寸批准原图与灰度遮罩，坚持遮罩黑区保留原始像素；需要审批，不能以模板代替真实素材审核。
- 本地图：`production_zimage_t2i_api.json`、`production_control_zimage_fun_api.json`、`production_zimage_fun_inpaint_api.json`。UNET `z_image_turbo_bf16.safetensors`，编码器 `qwen_3_4b.safetensors` / Lumina2，VAE `ae.safetensors`，8 steps / CFG 1 / res_multistep / simple / AuraFlow shift 3。单张画布为 16 的倍数且每边不超过 2048；超大画幅明确阻断。CFG 1 不使用负面词，正向描述具体需要的内容；不要注册 negative_prompt 绑定；项目或单镜提供非空负面词时，Z-Image 路由会明确阻断而不是假装生效。
- 本机 RTX 5070 12GB 先用 `Z-Image-Turbo-Fun-Controlnet-Union-2.1-lite-2602-8steps.safetensors`（2.02 GB）放入 ComfyUI `models/model_patches/`；[官方 Fun 权重](https://huggingface.co/alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1)；SHA256 `3ea098db9bd145be525c7e2366920b6d76c5ffd46b3d7aa8169bbc943fdaee35`。全尺寸 2602 也有对应模型族校验，但未实机安装/验证。禁止混用 Qwen Fun、VAE 或编码器。
- 本机已下载并核对 Lite 权重官方 SHA，真实节点预检及 432×768 实机对照、控制和遮罩重绘已验证（详见下方实测）。并不宣称模型已实现角色一致性或任意高分辨率可用。
- Z-Image-Turbo 与 Fun 2602 官方模型卡为 Apache-2.0；Qwen Image 2.1 + Fun 为研究备用，多参考图/依赖资产的路径只在明确选择且非商业研究时使用，商用须另行取得许可。不存在隐式失败回退。已有项目、旧 Qwen 图及其审核摘要不变。主力示例已登记 `*-research` 的 Qwen 备用图，按镜显式选择后重新规划审批。以下第 1 节起的 Qwen 例子均为原有研究备用示例，而非新项目主力。正式商业项目中缺少等效参考约束时停止并人工选择可商用的经过验证的替代路线。

### Qwen 六步研究路线

MV、漫剧和小短片共用静帧工作流。小短片沿用 MV 类型。仅在明确选择研究用途后启用 `production.director.qwen_research_only=true`，对每个镜头指定 `shots[].production.workflow`，素材任务用该任务的 `workflow`。Z-Image 仍是默认路线，缺权重或能力不符时停止，不自动切换。

| 已批准参考图数 | PrunaAI v0.2 标准六步 | 原版 40 步 |
|---|---|---|
| 0 | `qwen-still-6step-research` | `qwen-still-research` |
| 1 | `qwen-ref-1-6step-research` | `qwen-ref-1-research` |
| 2 | `qwen-ref-2-6step-research` | `qwen-ref-2-research` |
| 3 | `qwen-ref-3-6step-research` | `qwen-ref-3-research` |
| 4 | 不支持 | `qwen-ref-4-research` |

1. 从 [PrunaAI ComfyUI 发布页](https://huggingface.co/PrunaAI/P-Q-Image-2.1-Comfy) 核对许可和权重，将 `p_q_image_2.1_6_steps_v0.2_comfyui_bf16.safetensors` 放入 ComfyUI 的 `models/loras/` 根目录。使用普通版，不混用 upsampled 或旧版。沿用原 Qwen 2.1 BF16、Qwen3VL 8B INT8 ConvRot 与 Qwen 2.1 VAE。程序不下载模型，运行时按服务器节点和文件名列表检查，未验证磁盘权重内容。
2. 新工程由导演 `init` 一并登记。已有工程先预览 `init` 差异，确认未冻结且获准后按原修订号应用。不要在视频阶段改写已冻结计划。保留旧图及收据，换工作流后重新计划和审批。镜头已有角色和场景选择器时只改工作流字段，保留原图顺序。例如双人加场景用 `qwen-ref-3-6step-research`。
3. 采用 `LoraLoaderModelOnly` 权重 1.0，`SamplerCustom` 的 `noise_seed` 绑定镜头种子，Euler、CFG 1、空负面词。若项目有负面词，显式将本镜 `production.negative_prompt` 设为空字符串。ManualSigmas 固定为 `1.0, 0.961054, 0.918949, 0.769302, 0.545554, 0.222292, 0`。仅放行内置图和对应绑定，不用普通 Simple 调度近似。Fun 控制、遮罩修复和 ForecastCache 不叠加。
4. [模型卡](https://huggingface.co/PrunaAI/P-Q-Image-2.1)的训练覆盖为 1K、最多三张参考。不得删掉第四张图来迁就六步。后续实机对照固定输入、种子、尺寸和正向提示，分别记录冷启动与热运行，核对脸、手、服饰、环境及镜间连续性。六步通过离线编译不代表实机质量或加速倍数。

### Krea 2 Turbo 美术分支

新工程同一注册表内的 `krea-art` 是独立本地文生图选择：例 5 镜使用 `"production": {"workflow": "krea-art"}`。基础美术资产在 MV/动画的素材任务要求中显式指定 `"workflow": "asset-art"`，先规划、候选审查及批准后才登记，不能将未审批概念图直接作为正式镜头。默认仍是 Z-Image；不支持在 Krea 路线上直接绑定身份图、姿态、深度、边缘图、遮罩或依赖参考，必要时阻断并选明确的支持路线。

- API 模板：`workflows/image/production_krea2_turbo_api.json`；按常规复制到项目内并核验 SHA。
- 本地官方 Comfy-Org [Krea 2 FP8](https://huggingface.co/Comfy-Org/Krea-2) 配方：`krea2_turbo_fp8_scaled.safetensors`（13.1 GB）、`qwen3vl_4b_fp8_scaled.safetensors`（5.24 GB，CLIPLoader type=krea2）、`qwen_image_vae.safetensors`。8 步 / CFG 1 / euler / simple / EmptyLatentImage、单张画布 16 倍数且不超过 2048；非空负面词明确阻断。三份本机文件的 SHA256 均与官方一致。
- 12GB 显存本地 432×768 单图真实输出成功，文生图 8.04s，独立素材账本候选 8.1s；模型权重 FP8 并不代表全管线可驻留显存，未验证高分辨率或批量生产。
- [Krea 2 社区许可 §2.3、§4](https://www.krea.ai/krea-2-licensing)：适用范围内个人/机构连同关联方最近 12 个月全部营收需低于 100 万美元方可在满足条款后商用，达到门槛需另行企业许可；内容审核、使用政策和合法标注同样适用。不要将网页付费方案许可或网页参考图功能视作本地权重许可或能力。未接入未核验 LoRA 或第三方模型。

### 三模型本机小样验收（2026-12-24）

RTX 5070 12GB、432×768、相同文生图提示词和数值 seed 314159（不同网络噪声/调度不可视作严格相同），共 14 次真实静帧候选输出成功，包括一次 Krea 独立素材任务渲染。时间为本机实际调用端到端，模型加载状态与缓存不同，显存为每秒整卡抽样峰值、包含其他进程；非峰值模型专用显存或通用排名。

| 研究文生图 | 步数 | 秒 | 采样峰值 MiB | 单样本观察 |
|---|---:|---:|---:|---|
| Z-Image-Turbo | 8 | 11.97 | 11086 | 较明显的 3D 动画画风，左右钟杯及围巾齐全，伤疤不在目标眉部 |
| Krea 2 Turbo FP8 | 8 | 8.04 | 11182 | 偏电影写实、材质和光影强，伤疤不明确 |
| Qwen Image 2.1 | 40 | 38.58 | 11151 | 偏写实，钟杯及围巾齐全，人物眉部细节仍须核对 |

Fun 相同双人深度代理图：Z-Image 0.9 约 12.03s，Qwen 0.9 约 54.59s；前者角度更近代理但男脸发黑，后者保留人物和斜侧结构较好。Z 深度 0.7 仍黑脸、0.55 五官恢复但透视转正；姿态强度 1.0 黑脸、0.55 和 0.7 五官恢复；建议从低/中等强度开始，不将高强度默认模板当作交付参数。Canny 0.8（8.03s）保留原片构图和服装轮廓；粗遮罩重绘未完全替换围巾，精准颜色区域遮罩 + 0.65（8.05s）把黄色变成暗红，12,374 个遮罩白区像素变化，黑区 RGB 变化为 0。Krea 真实 asset-art 独立风格任务 8.1s，候选已落账但未批准、未晋升。整体本次抽样峰值 11,490 MiB，全部保持静帧独立测试；视角、面部、身份/服装一致性仍需按镜人工质检，未测 1080p 或真实动画视频。

## 1. 起步：使用已有 Qwen 工作流

在工程目录内创建 `workflows/`，将仓库的 `workflows/image/t2i_comic_api.json` 原样复制为工程内的 `workflows/t2i_comic_api.json`。注册表的 `path` 始终是相对工程目录的文件路径，与新仓库模板目录无关。然后在 `project.json` 中配置：

下面的 SHA-256 为原 LF 版模板的示例值。Windows Git 检出可能转换为 CRLF；复制模板后在工程目录执行 `(Get-FileHash -LiteralPath workflows/t2i_comic_api.json -Algorithm SHA256).Hash.ToLowerInvariant()`，将实际文件哈希填到注册表的 `sha256`。不要因此重写模板文件或跳过哈希校验。

```json
{
  "title": "导演测试",
  "production": {
    "enabled": true,
    "kind": "comic",
    "fps": 24,
    "routes": {"default": "qwen-still"},
    "workflows": {
      "qwen-still": {
        "version": "1",
        "path": "workflows/t2i_comic_api.json",
        "sha256": "b9c0d570cac775816af80ce42df436c0e672c8c0111129b4e972b9e948a0df5b",
        "bindings": {"prompt":{"node":"4","input":"prompt"},"seed":{"node":"6","input":"seed"}},
        "output": {"node":"8","key":"images","media_type":"image"}
      }
    }
  },
  "shots": [
    {"shot_id":1,"duration":5,"production":{"shot_type":"establishing"},"keyframe_t2i_prompt":"Vertical cinematic illustrated street, morning light, empty frame."}
  ]
}
```

此模板只支持无参考资产的文生图；需要已安装 Qwen Image 2.1 模型、编码器、VAE 和 TextEncodeQwenImage21 节点。使用现有 `config.json`，留空自动检测唯一的本机服务，也可明确 `comfy_url`（loopback）及实际 `comfy_output`；详情见 [环境检测](COMFYUI_ENVIRONMENT.md)。规划时不会连接或入队，render 时检查服务报告的节点、模型、输入、输出类型与图结构；不支持或缺失即阻断，而非改用其他模型。

## 2. 0.5：多视角资产、结构控制与局部修复

单一参考图示例：将仓库的 `workflows/image/production_qwen_ref_api.json` 原样复制为工程内的 `workflows/production_qwen_ref_api.json`，按第 1 节计算复制后文件的实际 SHA-256 并注册一个新工作流。该图来自原 Qwen 工作流并增加一个实际连接的参考图槽，静态结构与 mock 提交已验，未做 GPU 验收。

```json
{
  "version":"1",
  "path":"workflows/production_qwen_ref_api.json",
  "sha256":"6138b50a9e2f5e74201d5f13a218d617e9b7ff5b27683ac644d6f930aadefea0",
  "bindings":{"prompt":{"node":"4","input":"prompt"},"seed":{"node":"6","input":"seed"},"ref_1":{"node":"9","input":"image"}},
  "output":{"node":"8","key":"images","media_type":"image"}
}
```

以镜头中的单个角色或场景为实际参考，保持 assets 的批准记录。参考图也可固定 `sha256`：

```json
{
  "visual_assets": {
    "characters": {"hero":{"references":[
      {"path":"refs/hero-front.png","approved":true,"view":"front","outfit":"coat","expression":"neutral","version":"v1"},
      {"path":"refs/hero-side.png","approved":true,"view":"side","outfit":"coat","expression":"neutral","version":"v1"}
    ]}}
  },
  "shots":[{"shot_id":1,"duration":5,"cast":["hero"],"keyframe_t2i_prompt":"Keep the identity in <image1>, medium close-up.","production":{"workflow":"qwen-ref","assets":{"camera_angle":"side","characters":{"hero":{"view":"side","outfit":"coat","expression":"neutral","version":"v1"}}}}}]
}
```

设 `production.workflows.qwen-ref` 为上一段注册配置，然后补齐实际本地图片。多角色/场景需使用实际接好对应数量参考图槽的 graph，不能把第二张参考偷偷丢掉。支持 `shot.production.assets.scene`（view、version）、`controls.pose/depth/canny`（工程内图像路径或含 path/sha256 的对象），以及 `repair:{source,mask}`。维修遮罩是单通道灰度 PNG，白色编辑区、黑色保留区，须与源图同尺寸。0.7.1 已新增经过本机 GPU 小样验证的 2/3/4 图参考、Fun ControlNet 三类控制、参考遮罩修复和原生遮罩重绘模板；按第 6 节复制并注册。自定义图必须把批准素材绑定到真实有效节点并核对实际模型能力。MV 首尾帧图已通过只读能力预检，尚未验证真实 H3 生成。

## 3. 0.6：镜头路由与导演时间轴

`shot.production.shot_type` 可选 dialogue / action / establishing / climax / mv / standard。显式值优先，否则根据镜头元数据透明推断，不使用付费模型自动判断。通过 `production.routes` 按类型映射已登记工作流，或以 `shot.production.workflow` 显式指定。工作流注册必须指明版本、相对路径、SHA-256、每个输入绑定和输出；遗漏素材槽、控制槽或节点能力会阻断。

`production.timeline.markers` 可填已经人工确认的时间点，例如 `[{"time":12.5,"label":"节奏切点"}]`，系统只映射到实际帧窗，不猜拍点、不读取或生成歌曲。视频路由需要已审核的 `shot.production.assets.storyboard_frame`，已有 0.4 正式分镜关卡启用时仍需匹配本镜已批准的首帧与时长。仅允许能从输出反向证明首帧确实来自已审源帧的图；无法证明的图须阻断。

```powershell
python -m ai_studio.cli.production <项目目录> plan
python -m ai_studio.cli.production <项目目录> review <plan_id>
# 打开 review 输出的 HTML，核对素材、镜长、选定工作流、成本估算。
python -m ai_studio.cli.production <项目目录> approve <plan_id>
python -m ai_studio.cli.production <项目目录> render 1 <plan_id>
```

`plan` 完全只读，`review` 冻结审核稿，`approve` 必须使用已查看的完整版本 ID；素材、项目或工作流改变均需重新审批。正式单镜初次 `render` 提交任务；重复调用复用旧候选或显示尚未确认的提交状态，`new-take` 才明确新候选；`recover` 只查询原作业。旧素材不覆盖。不要用 `src/ai_studio/cli/production.py` 代替已有 MV/漫剧整片合成入口。

## 4. 0.7：质检、后期与成本统计

```powershell
python -m ai_studio.cli.production <项目目录> qc --shot 1
python -m ai_studio.cli.production <项目目录> qc --shot 1 --attempt <attempt_id>
python -m ai_studio.cli.production <项目目录> report
python -m ai_studio.cli.production <项目目录> report --finished-seconds 60
python -m ai_studio.cli.production <项目目录> finish 1 <attempt_id> deliver/shot01.png --accept-review --width 1080 --height 1920 --look neutral
```

质检检查文件内容、尺寸、时长和帧率、近黑/重复帧、闪烁及跨镜亮度差等；帧抽样只是代理指标，脸部身份、手部结构、嘴型、演出和审美始终需要人工复核，无模型评分不虚构。失败回报具体修复建议，不自动覆盖。收尾提供 neutral / contrast / muted 调色与等比留边；默认静音，不增添新音轨。只有确认源中已有音轨获授权时才可显式选择 `--preserve-audio`，输出到新文件。对于技术性失败，不能以人工接受跳过。

耗时、GPU/费用按实际可得数据与显式估算分开，未知不填零；有已确认实际成片秒数时才报告每分钟指标。质量通过率、重试次数和导出数用于比较方案，不等同于主观画质。

## 5. 实机验收与复盘要点

- 环境：检查本机 ComfyUI 可达，所需模型节点与工作流版本正确。先单镜静态图，再运行批准的参考图及控制图，最后测试真实视频；确认失败不会覆写候选或重复入队。
- 角色、服装、构图：逐镜看脸、手、道具、场景布局和色彩。特写提示词只描述镜头内能看到的内容；避免把部分物体泛化成整个物体。
- 视频：比较首尾帧、画面闪烁、人物漂移、口型与动作、镜长度及剪辑连接。长镜头未覆盖预定时间时，设计意图明确的停顿或拆镜，不盲目补帧。
- 现有授权音轨：核对实际剪辑窗、字幕和声音是否一致，不重建缺失内容。
- 商业漫剧基准：[纸鹤信使 60 秒、12 镜纯视觉测试剧本](../examples/production-benchmark/project.json)（复制为工程的 project.json，并按第 1 节从仓库 image 目录复制工作流 JSON、核对工程内实际 SHA-256；静态文生图基线，未生成图片或视频）。用同一个镜头脚本，对相同镜头比较首轮通过率、重试数、每镜实际耗时、交付规格、角色/动作连续性和人工口型验收。先验证低成本工作流，再决定哪些镜头需要高质量流程。

旧版本开发计划、实机测试记录和单次复盘仍可从 Git 历史查看，不能作为 0.7 的 GPU 出片证明。


## 6. 0.7.1 减少抽卡：有序参考、遮罩修复、ControlNet

### 有序多参考图

将 [有序参考和遮罩示例](../examples/production-visual/project.json) 复制为独立测试工程的 project.json，按示例工程相对路径准备已批准的参考图/原图/灰度遮罩，并将仓库 `workflows/image/` 下对应 JSON 文件原样复制到工程的 `workflows/`。在 Windows 中用 `Get-FileHash -Algorithm SHA256` 核对每份工程实际文件并更新注册表中的 sha256（换行方式不同也会改变摘要）。不要把仓库相对路径直接当成用户工程路径。

- `production_qwen_ref_2_api.json` / `_3_api.json` / `_4_api.json`：分别绑定 2、3、4 张已批准图。通过 `shot.production.assets.reference_slots` 明确按顺序选择素材，例：`[{"role":"identity","asset_id":"hero","view":"front"},{"role":"identity","asset_id":"hero","view":"side"},{"role":"wardrobe","asset_id":"hero","outfit":"coat"},{"role":"scene","asset_id":"street"}]`。角色必须列于本镜 cast，场景必须匹配 scene_id；每项精确匹配唯一批准素材，禁止重复内容、缺槽或交换槽。提示词自动带出 Image N 到用途的对应关系。
- 工作流绑定：prompt=4.prompt、seed=6.seed、width/height=5.width/height；ref_1…ref_4 依次绑定 9…12 的 image，输出 8.images，固定实际 SHA；按有序槽数选择模板。无显式槽的旧工程保留原选择方式。
- 走 `python -m ai_studio.cli.production <项目> plan → review → approve → render → qc`，不要把示例占位引用直接放进正式生产。

### 两类局部修复

- `production_qwen_masked_repair_api.json`：使用批准原图作为参考编辑，最后按白色编辑区合成。不是原生掩膜采样。外部像素保持不变，便于修脸、手和道具。
- `production_qwen_fun_inpaint_api.json`：额外使用原生 Qwen 2.1 Fun patch 的原图和遮罩条件，最后仍按同一遮罩合成、检查黑区 RGB 原样。要求工程 production.width/height 与源图、遮罩尺寸严格相同且为 16 的倍数。
- 两种都绑定 source=9.image、mask=10.image、prompt/seed=4.prompt/6.seed、width/height=5.width/height、output=8.images。工程 `shot.production.assets` 设置 `reference_slots: []`、`repair: {"source":{"path":"refs/source.png","approved":true},"mask":{"path":"refs/mask.png","approved":true}}`。灰度 PNG 黑色保留、白色编辑，谨慎使用灰度过渡边；输入需已转正、展平且尺寸一致。实际输出无损源尺寸 PNG，若任意黑区 RGB 像素变化直接失败，候选不晋升。

### 姿态 / 深度 / 边缘控制

使用 [ControlNet 示例](../examples/production-control/project.json) 中三路注册表，共用 `production_control_qwen_fun_api.json`。分别准备与输出尺寸完全一致的 RGB 姿态图、深度图或 Canny 边缘图。每镜显式选择一个控制图；不是用文字猜测姿态。图节点通过批准素材 → Fun patch → 实际 sampler → SaveImage 的完整信号链检查。不支持 SD1.5 权重加载到 Qwen，缺节点/模型/编码器、尺寸不匹配或非法参数均阻断。

- 必需 patch：`qwen_image_2.1_fun_controlnet_union_int8_convrot.safetensors`（3.78 GB），[发布文件页](https://huggingface.co/Kijai/QwenImage_experimental/blob/main/model_patches/qwen_image_2.1_fun_controlnet_union_int8_convrot.safetensors)，放 ComfyUI 的 models/model_patches；现有 Qwen Image 2.1 UNET、VAE、Qwen3VL 8B INT8 encoder 仍需安装。[ComfyUI 支持记录](https://github.com/Comfy-Org/ComfyUI/pull/16519)。[Fun Union 原作者许可](https://huggingface.co/alibaba-pai/Qwen-Image-2.1-Fun-Controlnet-Union) 和 [Qwen-Image-2.1 基座许可 §2](https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE) 均要求单独核验商业用途的许可；关闭或替换 Fun patch 不改变基座限制。本机小样仅为研究验证。不要重新分发权重。
- `control_strength`、`control_start_percent`、`control_end_percent` 可在已登记的绑定中调节，必须满足强度大于 0，0 ≤ start < end ≤ 1。姿态示例采用 40 步、0.65 强度、0–0.85 区间，避免过强时生成骨架本身。深度/边缘可保留模板默认或按画面复核调整。控制预处理器节点存在不证明检测器权重已就绪；本版接受准备好的控制图，不自动下载检测器。

### MV 显式首尾帧选项

仅想使用新视觉首尾帧路径时，在 MV 项目顶层设置 `"mv_frame_mode": "fl2va"`，每镜显式填写 `keyframe_t2i_prompt`、`keyframe_end_t2i_prompt`、`h3_motion_prompt`。已有默认 Pika Ref2VA 和 pi-H3 I2V 不变。分别核对首帧、尾帧候选；可用 `python -m ai_studio.cli.review_mv <项目> tails --approve <镜号>` 审核尾帧。需要合成时只指定已有且获用户授权的项目内源音轨（`music.source_file`），或设 `compose:false` 不合成。新图保持独立首尾输入与静音视觉输出；不声称该路线实现口型同步。其 H3 推理结果、实际时长和演出仍需另做实机验收。


## 7. 镜头导演与三维构图预演（0.8.0）

从 [导演预演示例](../examples/director-previs/project.json) 开始：将仓库 image 目录内的 t2i_comic_api.json 与 production_control_qwen_fun_api.json 复制到示例工程的 workflows 目录，按工程内实际文件重新计算 SHA-256 并更新注册表。示例仅包含两个虚构静帧，不需要音频。

### 镜头导演参数

每镜 shot.production.camera 可以配置如下（完整 JSON 见示例工程）：

    {
      "shot_size": "medium",
      "angle": "low",
      "view": "three_quarter",
      "focal_length_mm": 45,
      "sensor_width_mm": 36,
      "position": [2.6, -4.2, 0.95],
      "target": [0, 0.2, 1.45],
      "roll_deg": 0,
      "subject_position": "center",
      "depth_of_field": "medium",
      "movement": "locked",
      "axis_group": "shop-dialogue",
      "dialogue_axis": [[-0.85, 0, 0], [0.85, 0, 0]]
    }

- shot_size: establishing/wide/full/medium/medium_close/close/extreme_close/insert。
- angle: eye_level/low/high/overhead/ground_level/dutch；view: front/three_quarter/side/back/over_shoulder/pov。
- subject_position: center/left/right/rule_of_thirds_left/rule_of_thirds_right；depth_of_field: deep/medium/shallow；movement: locked/pan/tilt/dolly_in/dolly_out/track/arc/handheld。focus 可另填关注主体。运动只供审核，不自动更换视频图或生成运镜。
- 世界坐标 +Z 向上，单位米；相机 position 与 target 必须成对出现并不同。焦距 12–150 mm，传感器水平宽 1–100 mm；默认 50/36 mm 和 0° roll。无三维坐标时仅是文字构图意图。明确几何可计算水平视场角、目标面宽，并为同一轴组的相邻对白镜提示 180° 跨轴；允许在后一镜设置 allow_axis_cross 为 true 记录有意跨轴。这不是成片自动审美判断。
- 明确 camera 的视觉导演静帧将扩展已批准的正向提示词；旧工程无 camera 字段时保持原默认图、提示词和计划哈希。元数据修改后须重新规划和批准。

### 轻量 CPU 构图预演

在同一镜头的 shot.production.previs 中声明画幅、近远裁切、演员和道具等代理几何，例如：

    {
      "canvas": {"width": 720, "height": 1280},
      "near": 0.1,
      "far": 20,
      "actors": [
        {"id": "courier", "position": [-0.85, 0, 0], "height": 1.7, "facing_deg": 180, "pose": "standing"},
        {"id": "shopkeeper", "position": [0.85, 0, 0], "height": 1.65, "facing_deg": 180, "pose": "standing"}
      ],
      "objects": [
        {"id": "facade", "center": [0, 1.5, 1.4], "size": [4.8, 0.25, 2.8]}
      ]
    }

演员可用 standing/seated/walking 的标准骨架或显式世界坐标 COCO-18 关节。面向 +Y 为 0°。改变相机 position、target、焦距、roll 时，可按同一代理场景重新投影，而非让模型随机猜视角。无需 Blender 或新增模型；这里是简化透视和遮挡预演，并非实际布景扫描或逼真的角色网格。

    python -m ai_studio.cli.director <项目目录> previs 1 --plan-only
    python -m ai_studio.cli.director <项目目录> previs 1

输出工程内 output/director/previs/<镜号>/<版本标识>/layout.png、pose.png、depth.png 和 manifest.json，记录相机/场景意图、图像 SHA256、可见主体和遮挡警告。完全空构图阻断；空姿态图不能推荐为控制图。不覆盖文件、不修改 project.json、不自动批准任何素材。

**接入视觉导演**：人工查看布局、姿态、深度图，选择一种控制图，将 manifest 的对应 suggested_controls 条目复制到 shot.production.assets.controls.pose 或 depth，保留真实 path 与 SHA256；用户明确批准后才改 approved 为 true，并指定已注册 qwen-fun-pose 或 qwen-fun-depth 工作流。然后运行 python -m ai_studio.cli.production <项目> plan、review、approve、render、qc。相机、场景、画幅变更或 manifest/图像 hash 不匹配时阻断，须重新预演和审批；普通自备控制图方式保持不变。

**验证边界**：同一虚构双人场景正面和斜侧机位，384×640、24 步的 Qwen 深度控制两镜均完成实际 GPU 推理（62.9 与 54.8 秒），透视、相对站位和比例可见不同。服装身份仍可能跨镜漂移；下节说明如何固定输入证据和规划针对性修复，不能把预演当作实际商业成片或角色锁脸保证。

## 8. 跨镜连续性与参考+结构控制（0.8.0）

同一场景中的连续镜头尽量共用一个命名 baseline，不复制参考文件或随机换衣。先让人批准项目 `visual_assets.characters.shopkeeper.references` 中的文件，例如 `{ "path": "refs/shopkeeper-outfit.png", "approved": true, "sha256": "实际64位摘要", "outfit": "dark-jacket" }`。在项目 `production` 对象增加：

```json
{
  "continuity": {
    "groups": {
      "shop-dialogue": {
        "reference_slots": [
          {"role": "wardrobe", "asset_id": "shopkeeper", "outfit": "dark-jacket"}
        ],
        "props": {"door": "blue, closed"},
        "lighting": "soft daylight from camera left"
      }
    }
  }
}
```

在两镜的 `cast` 明确写入涉及的角色（如 `shopkeeper`）；在各镜的 `production` 中设置 `"continuity": {"group": "shop-dialogue", "start_pose": "standing", "end_pose": "standing"}`，保留既有 `camera` 与 `previs`。同组相邻镜的上一 `end_pose` 如已提供，则下一 `start_pose` 必须匹配；切到不同组或未启用镜头重置检查。有意改变使用 `change: {"approved":true,"reason":"剧情要求，道具门打开","props":{"door":"blue, open"}}`（仅当用户真正确认）；可替换 `reference_slots`、`props`、`lighting` 或明确 `allow_pose_jump:true`，仅影响本镜。持续变化另建组。参考选择需与镜头角色、场景匹配，一槽只能匹配唯一批准且摘要固定的图，服装角色需要 outfit；不能同时在 `assets` 中另写冲突的参考、source、repair。锁定服装参考不等于锁脸，未提供身份/场景参考的元素仍需人检查。

`workflows/image/production_qwen_fun_ref_1_api.json` 与 `production_qwen_fun_ref_2_api.json` 在实际 Fun 模型链同时加入 1/2 张显式参考的 Qwen 编码输入。复制到工程，参考 [示例登记](../examples/director-previs/project.json) 的 `qwen-fun-depth-ref1/ref2`，更新实际文件 SHA；`ref_1` → `12.image`、`ref_2` → `13.image`，深度图 → `9.image`。按照上一节准备并人工批准 pose/depth/Canny 图，以对应一种控制绑定注册，不把一张图冒充不同类型。参考用途会进入正向提示词，控制仍进入采样模型；预检必须证明所有声明信号接入，任何过期参考、素材、审批或缺失节点均阻断。运行 `plan` / `review` / `approve` / `render`，冻结的 HTML 与 `report` 列出参考覆盖范围、哈希、作者意图与变化记录。角色、道具、光线/姿态实际是否一致仍需人工验收。

**实机研究小样**（本机 RTX 5070 12 GB、ComfyUI 0.50.0，同一合成店铺场景、384×640、24 步）：单服装参考+深度两镜分别约 46.8/38.8 秒，技术通过，但双人构图被参考裁图压成单人，服装虽有相似处也串色，未通过人工构图。双参考+深度按两个角色分别指定服装参考，明确双人/服装/取景提示，强度 1.0、窗口 0–0.95，两镜约 62.9/62.9 秒；双人数量、深色外套/浅围巾、赭色外套和蓝背包均保留，但斜侧镜的透视仍较弱且面部不保证一致。这是同素材的调优对照（参考数量、提示词和控制强度均有变化），不是严格单变量质量或速度基准。复杂多人镜头应在 cast 中声明所有角色，先用匹配角色的审核参考与清晰预演，逐镜审构图；不要假定增加参考数量一定改善机位，也不要以技术通过代替视觉批准。

## 9. 按分镜缺陷定向修复（0.8.0）

先对当前已审批并成功出图的候选执行 `qc --shot <镜号> --attempt <attempt_id>`；`manual_review` 按景别、对白、动作、交代镜头、道具插入镜和视频意图给出人工检查项，技术指标单独列出。观察到具体缺陷后运行（以下为示意 PowerShell 命令，路径和摘要必须是实际批准的工程内素材）：

```powershell
python -m ai_studio.cli.production <项目目录> repair-plan 1 <attempt_id> hand --workflow qwen-repair --repair-assets '{"mask":{"path":"refs/hand-mask.png","sha256":"实际64位摘要","approved":true}}'
```

- `face/hand/prop`：候选原图和准确同尺寸灰度 PNG 遮罩，白区编辑，黑区保持；建议范围至多 50%。当前遮罩路线若不消费连续性锁所需的参考，则阻止而不暗中移除锁。
- `pose/depth/canny`：指定匹配的批准控制图 `{"controls":{"depth":{"path":"...","sha256":"...","approved":true}}}`；只能使用有实际连接并符合画幅的登记图，保留其余约束。
- `identity/wardrobe`：使用显式批准参考图 `{"reference_slots":[...]}` 或原连续性锁的匹配角色；不要用冲突的临时选择绕过组锁。可提供 `prompt` 修正意图，选择兼容登记图。
- `motion/timing`：需要视频候选；前者仅建议验证过的运动条件路线，后者需人工调整时间线。非视频局部问题不应整段重抽。

`--workflow` 可指定登记图；`--max-attempts` 默认 3，表示当前计划已观察尝试数与本次建议阶段的预算，不是跨新计划的持久自动限额。`ready` 仅代表静态可行建议，`automatic:false`；若条件不足则 `blocked` 或 `needs_review`。输出固定候选 attempt、plan、route 和 SHA，包含 `full_quality.shot_production` 更新建议，只有确实证明宽高进入保存图的采样器、无固定控制/遮罩坐标并且预算允许，才给可选 `preview`。先人工看选中的低成本预览，再按需要应用高质量配置。应用任何建议都要人工修改项目，重新 `plan`、`review`、`approve`；新尝试不覆盖原候选。此命令不修改文件、不提交 GPU、不自动评分、没有自动重试。

## 10. 对白与口型导演

导演时间轴必须先于视频任务。对于已有且获授权的对白录音或演唱片段，在对应镜头 `production.dialogue` 显式写入（摘要为示意，须换成真实 SHA-256）：

```json
{
  "mode":"dialogue",
  "speaker":"courier",
  "mouth_visible":true,
  "audio":{
    "path":"audio/dialogue_take.wav",
    "sha256":"实际64位摘要",
    "approved":true,
    "offset_seconds":12.2,
    "duration_seconds":3.0
  },
  "windows":[{"start_seconds":0.2,"end_seconds":1.6},{"start_seconds":1.9,"end_seconds":2.8}]
}
```

- 四种模式 `dialogue`（画内对白）、`singing`（画内演唱）、`voiceover`（画外音）、`none`（不说话）。画内说话者须在 cast，镜头应看得清嘴部；其他演员为反应镜头建议，明确谁在说话。变化说话者用独立镜头，不把多位角色同时冒充同一条音轨。`none` 不含音轨或窗口，画外音嘴部不可见；不让画外旁白驱动画内听众。
- 每个窗口是镜头内相对于批准片段起点的秒数，升序、不重叠、不越界；音频 `offset_seconds` 是相对于原始文件的读入偏移。既有片段短于镜头时必须留出未绑定部分，不补造或拉伸声音。支持已有 WAV/FLAC/MP3/M4A/AAC/OGG/Opus，核对原文件真实摘要、单音轨和时长；未批准、不符或越界阻断。
- `python -m ai_studio.cli.director <项目> dialogue <镜号>` 独立只读计划，给出口部可见性提醒、正反打/听众反应建议。`ai_studio.cli.production plan/review` 冻结作者意图与批准的源文件，但 `binding_status: advisory_only` 表示视觉渲染路线没有绑定或生成该音轨。已有 Pika/pi-H3 旧渲染器若不能证明精确批准输入和区间，不可携带新 opt-in 直接执行；无新字段的老项目默认路径不变。
- 原生 MiniMax H3 FL2VA 与 Ref2VA 是联合音画模型，参考音频不是逐采样复制的保证；需要同步已有录音或歌曲时，应先固定原始授权音轨，再按 [MiniMax 官方音频参考说明](https://code.minimax.io/tools/minimax-h3-video) 实际比较时间轴。新预检不提交 H3、MuseTalk 或其他音频/视频模型，不代表 H3 真实口型已通过。

### 独立对白音轨绑定（0.9.1）

这条 opt-in 单镜路径仅处理已有且明确批准的 PCM WAV、PNG 参考图和既定镜头时长；不合成声音，不自动执行 ComfyUI 工作流。当前要求 24fps 整帧、满足 H3 帧格及受控画幅合同；审批、输入或区间改变必须重新规划。已有正式 quality / 素材 DAG / flow 项目仍保持原审查闸门，不用本入口旁路。

```powershell
python -m ai_studio.cli.dialogue_take <项目> plan 1
python -m ai_studio.cli.dialogue_take <项目> prepare 1 --plan-id <id>
python -m ai_studio.cli.dialogue_take <项目> stage 1 --plan-id <id>
# 此处是独立的人工实机验收阶段；本 CLI 不提交模型任务。
python -m ai_studio.cli.dialogue_take <项目> review 1 --plan-id <id> --prompt-id <job> --video-sha256 <sha>
python -m ai_studio.cli.dialogue_take <项目> finish 1 --plan-id <id> --prompt-id <job> --video-sha256 <sha>
```

- plan/prepare 固定项目、批准原音频及完整样本区间、参考图、横竖画幅、具体 API 图与 SHA。dialogue/singing 绑定对应片段到 Pika refAudios；voiceover 只后配，none 不带音轨。准备包的输出链不连接模型生成音轨。
- stage 仅将图的实际依赖复制到已选本机实例输入，拒绝同名异内容及错误实例；既有旁白录音不作为模型输入。
- review/finish 只读查原 prompt history，验证成功、完整图、唯一保存视频、当前输入 SHA、人选候选 SHA、实际画幅、帧数和静音输出。history 能证明图记录及当前 staged 字节，不能证明运行时读取的每个字节或真实口型准确率。
- review 可额外传入绑定视频 SHA 的 `--roi` 或 `--observations`，只给人工审片或活动代理；独立 `take_review_id` 不是正式 production repair 凭据。finish 仅拼接已经批准的同一原音区间，保留其样本，其他部分不补造声音，独立候选和收据不可覆盖，不自动晋升。
- 当前仅云端历史 mock、真实静音视频与静音 PCM 夹具验证；实际 H3 音轨参考、唇形和画质需 RTX 5070 实机验收。

## 11. 口型专项质检与局部修复

针对当前已审批视频尝试（`render` receipt 的 `attempt_id`）：

```powershell
python -m ai_studio.cli.production <项目> lip-qc 1 <attempt_id> --roi '{"x":0.30,"y":0.55,"width":0.24,"height":0.15,"approved":true,"locked_framing":true,"video_sha256":"实际候选摘要"}'
```

ROI 为经人工核对并绑定当前视频 SHA 的镜头全程固定嘴部矩形，归一化坐标仅作活动代理，不能自动识别说话人或定位动漫脸。也支持 `--observations '{"video_sha256":"实际候选摘要","approved":true,"samples":[[0.0,0.1,0.9],...]}'`，每项为相对于窗口起点的秒数、0–1 口部活动、0–1 置信度；两者只能选一种。报告依据已批准片段、真实候选 SHA、采样覆盖、音频能量与口部活动；对齐偏移搜索 ±0.5 s、50 ms 步长，不能解释为音素级准确率。单人对白 1–30 秒、固定框视频帧率至少 20 fps、有效配对覆盖至少 80% 才有可解释代理；静音、混合音乐/演唱、画外音、多说话人及明显位移需人工审核。`needs_review` 为正常人工审核状态，即便代理没有发现异常；没有可信观测不输出分数。

如果人工检查确认嘴部仍有缺陷，且**已有合法、已批准的全长对齐静音修复视频**与全画布灰度 PNG 口部遮罩，可做显式无损合成：

```powershell
python -m ai_studio.cli.production <项目> mouth-repair-plan 1 <attempt_id> --patch '{"path":"review/mouth-patch.mkv","sha256":"实际摘要","approved":true}' --mask '{"path":"review/mouth-mask.png","sha256":"实际摘要","approved":true}' --start-frame 8 --end-frame 36 --lip-review-id <id> --lip-review-evidence '<lip-qc 输出的 lip_review_evidence JSON>' --confirm-lip-defect
python -m ai_studio.cli.production <项目> mouth-repair-apply 1 <attempt_id> <repair_id> --patch '{"path":"review/mouth-patch.mkv","sha256":"实际摘要","approved":true}' --mask '{"path":"review/mouth-mask.png","sha256":"实际摘要","approved":true}' --start-frame 8 --end-frame 36 --lip-review-id <id> --lip-review-evidence '<lip-qc 输出的 lip_review_evidence JSON>' --confirm-lip-defect
```

对显式 production.dialogue 的严格镜头，lip-qc 返回 lip_scope_id（锁定材料及区间）、lip_review_id（锁定实际规范化检查证据与报告）及 lip_review_evidence。上述 plan/apply 必须携带完整 evidence 和人工缺陷确认，分别实际复跑质检，核对报告摘要及审批；不接受仅有 scope ID、伪造/变更报告、过期候选或撤批。旧无该字段的镜头保持原流程。

只在记录的半开帧区间 `[8,36)` 内按遮罩合成；黑区和区间外的解码 RGB 完全不变，白区允许替换，灰区混合。要求原视频与修复视频同画幅/帧数/帧率、口部固定内侧小区域（非零 bbox 至多画面 12.5%），最多 20 秒、480 帧、768 MiB RGB；移动脸没有可靠跟踪则不可用固定遮罩。先查看 plan 的原片、补片、遮罩、帧范围及 repair_id，明确批准后才 apply。输出独立 `output/production/mouth_repairs/.../candidate.mkv`（FFV1 无损、无音轨），校验全部解码像素和时间规格后发布，旧候选永不覆盖；不会自动晋升到正式交付，也不会擅自复制/重建配音。需要配回原声时只使用已批准的已有素材并另外确认对轴。

本机 ComfyUI 可见 MuseTalk-KJ 节点，但未确认匹配的 UNet 与 Whisper 权重齐备，且加载器可能隐式下载。当前仅支持已存在的修复视觉素材合成，没有安装新权重或执行口型推理。优先验证已有 H3 路线，另有明确模型与许可时再考虑增加推理适配器。

## 12. 视频连续性与剪辑质检（0.8.0）

```powershell
python -m ai_studio.cli.production <项目> video-qc 1 <attempt_id>
# 人工确认前后镜是有意切镜时：增加 --expected-cut
```

本地 FFmpeg 有界抽取真实 PTS 帧（最多 73 个），报告采样间隔/覆盖、疑似亮度闪烁、冻结或突发画面变化；若独立 AI Studio 环境可用 OpenCV 与 NumPy，则按局部/整体位移代理提示固定机位偏移。可选安装源仓库 `requirements/visual-qc.txt`（仅 CPU 无界面版）；建议独立环境或 `--target` 隔离目录，按需设置单进程 `PYTHONPATH`，不要修改 ComfyUI/Torch 环境。只在当前计划相邻同连续性组且有可验证候选时对照上一镜的末尾与当前首帧；不同组不比较，有意切镜只调整衔接告警解释。采样不能覆盖全部帧，也不能证明人物身份、动作合格或高质量运镜。此命令只读，不会发 GPU 或自动重抽；缺陷仍由人工决定是否 `repair-plan`、修改导演计划或局部修复。

**第5–8项验证边界**：本机最终 607/607 完整测试及独立复审通过。实际只使用无音轨的合成视觉小样验证 FFmpeg 解码、口部无损合成和视频时序/位移；对白时序、活动偏移、低置信度及批准竞态通过数值/模拟回归。未做真实授权台词或演唱片段的原生 H3 对口型、MuseTalk 推理、动画成片人工验收，也不据此报告口型准确率。下一阶段素材任务管理及 MV/动画双编排已经独立实现，见 [素材任务开发版指南](ASSET_TASKS_PLAN.md)。

## 工作流定位及外部剪辑（按需排障，不是额外生产入口）

下列路径均相对实际 AI Studio 仓库（不在技能安装目录）。仅为识别真实模板，存在文件不代表该图已通过所选 ComfyUI 依赖预检或实机质量验收；不可凭文件名绕过当前路线、计划、审批、实际节点与源哈希绑定。

| 用途 | 仓库内模板 |
|---|---|
| 主力静帧、结构、原生遮罩 | `workflows/image/production_zimage_t2i_api.json`、`workflows/image/production_control_zimage_fun_api.json`、`workflows/image/production_zimage_fun_inpaint_api.json` |
| 独立美术候选 | `workflows/image/production_krea2_turbo_api.json` |
| 研究备用 Qwen | `workflows/image/production_qwen_ref_api.json` 及同目录 `production_qwen_ref_2_api.json` / `_3_api.json` / `_4_api.json`；`production_qwen_masked_repair_api.json`、`production_qwen_fun_inpaint_api.json`、`production_control_qwen_fun_api.json`、`production_qwen_fun_ref_1_api.json` / `_2_api.json`；基座及 patch 各自核验许可 |
| 视频模板定位 | `workflows/video/h3_pika_ref2va_mv_api.json`、`h3_pika_ref2va_api.json`、`h3_pika_ref2va_mv_lowvram8_api.json`、`production_director_i2v_api.json`、`production_mv_fl2va_api.json`；现行路由只用实际批准图，不默认加歌曲与 TTS 参考，不静默切换后端 |
| 兼容/历史低层图（非默认） | `workflows/image/t2i_mv_api.json`、`t2i_comic_api.json`；`workflows/video/h3_api_mv.json`、`h3_api.json`；`workflows/audio/acestep_api.json`，不要代替当前音乐候选/导演命令 |
| 本地配音模板定位 | `workflows/audio/tts_qwen3_api.json`、`tts_qwen3_custom_api.json`；仅实际支持及明确授权路线 |

新音乐候选图使用受验证的 `SaveAudioAdvanced` 输出，试听节点并非正式产物；当前导演视频图要求唯一 `SaveVideo` 输出，不能以旧 `VHS_VideoCombine` 描述替代。确认模板及节点用 [环境指南](COMFYUI_ENVIRONMENT.md) 的只读预检，继续按 [主技能](../SKILL.md) 处理授权、真实候选、失败恢复与交付。

外部剪辑（如剪映）仅在正式合成与交付证据成立后，复制真实 export 中的成片、独立镜头、授权音轨和已生成的 SRT 等字幕（以实际导出清单为准）；导入时间轴复核切点、字幕与声音，不重复混入同一对白，不覆盖正式母版。不要沿用旧手册的固定输出路径、旧会员权益、自动配音或直接删除 keyframes/output 以返工的指令。

## 表演和跨镜状态

MV 和漫剧按需在首帧计划前填写单镜的 `production.drama`。下例用于 `cast: ["lin", "mei"]`。按现有字段绑定定妆、场景和音轨。未使用该字段时继续原流程。

```json
{
  "group": "hospital-night",
  "looks": {
    "lin": {"identity": "long black hair, oval face", "wardrobe": "navy coat"},
    "mei": {"identity": "short chestnut bob, round face", "wardrobe": "grey sweater"}
  },
  "entry": {"door": "closed", "lin.hand": "right hand on the handle", "mei.position": "screen left"},
  "beats": [{"actor": "lin", "action": "eases the door open", "gaze": "toward the latch",
             "also": {"mei": "stops folding the letter and watches the gap"}}],
  "exit": {"door": "open", "lin.hand": "right hand on the handle"},
  "expected_cut": false
}
```

- 同一段连续时空沿用同一 `group`，插镜回来仍记得衣着、定妆引用和状态。`looks` 逐一覆盖出镜角色，空镜用空对象。身份描述跨组核对。衣服参考无法证明面部身份，缺少身份引用时提示人工核对。首帧只补外观与入镜状态，视频再补表演与出镜状态。只写跨切点需要保留的键，例如 `axis`、`lin.gaze`、`light.direction`、`key.holder`，相同状态沿用相同文字。
- `beats` 最多八段，按发生顺序写。`also` 的键限本镜主动作以外的出镜角色。用手、视线、呼吸表现潜台词。漫剧对白按实测时长留出听者反应，`production.dialogue` 继续决定发声人和口型窗。不要在 `h3_motion_prompt` 重复这段表演或另写相反动作。
- MV 先在定稿歌曲的 `production.timeline.markers` 确认乐句转折。例如四秒镜头从歌曲第 4 秒开始，标记为 `{"time":5.25,"kind":"beat","label":"release"}`，在该动作段加 `"marker":"release"`。24 fps 下，`route.timing.markers` 保留镜内偏移 30 帧，供审片时对照歌曲。H3 提示只描述动作在镜头前段发生，不插入时间码。按剪辑帧窗换算，含起点、不含终点。标签须在镜内唯一，多个落点按帧严格递增。无精确落点就省略，空镜沿用常规运动提示。提示不能保证实际落拍。
- 下一镜进门时若门已关，明确写入 `"entry":{"door":"closed"}` 和 `"changes":{"state.door":"切走期间保安关门"}`。其他变更键包括 `identity.lin`、`wardrobe.lin` 和 `ref.lin.identity.front`。未说明的冲突阻断计划，说明保留待复核记录。原素材审批仍生效。`expected_cut` 只影响有意切镜的亮度警示。
- 正式视频经两人实际观看通过时，原 `video-visual-review` 可追加 `--exit-state '{"door":"open","lin.hand":"right hand on the handle"}'`。只填剪辑窗最后保留帧能看到的状态，遮挡项留空缺。命令将观察与本镜 `exit`、下一同组镜的 `entry` 按同名键核对，冲突时停止本次登记并指出镜号和状态。先核对真实切点，必要时局部返工或重审计划。不得改写观察迁就原计划。
- 成功后原质检凭据只追加 `observed_exit`。命令另返回 `next_shot_id` 和有后镜时的 `next_entry`，供总导演核对。续作按[工作台记录](WORKBENCH.md#agent-与界面同步)读取已有观察，不从计划补齐未知事实，不自动改下一镜。MV 自愿登记，漫剧沿用现有双审要求。无须另建表或重做已通过的审核。

## 漫剧接戏、预演和审片

工作台镜头详情展开“3D 导演台”。按 `production.camera`、`production.previs` 预演取景与俯视站位。无绑定时使用临时参数。滑杆只在当前面板有效，复位后回到原位。可查看参数，由导演核对后在新计划中明确填写。不会自动写回工程或生成控制图。

### 操作顺序

以下命令均接在 `python -m ai_studio.cli.production <工程目录>` 之后。参数中的 JSON 作为一个命令行参数传入。选择表形如 `{"1":"<第一镜的 attempt_id>","2":"<第二镜的 attempt_id>"}`，逐镜填写当前已批计划的真实候选 ID。

1. 首帧阶段执行 `animatic <首帧计划ID> --selection '<首帧选择表>'`。按剪辑帧窗生成 24 fps MP4 草片，使用已批准对白和字幕时窗，有字幕时另存 SRT。输出在 `output/production/animatics/`，不覆盖同版，不自动推进阶段。核听后再执行原有的 `advance`。已进入视频阶段的工程也可预演，改用当前已批视频计划 ID，选择表仍须逐项匹配原冻结首帧。
2. 视频阶段执行 `episode-qc <视频计划ID> --selection '<视频选择表>'`。审片按场次汇总，核对剪辑帧窗内的抽样画面、相邻选片切点、运镜、等长镜节奏和对白。制作尚未齐全时显式加 `--partial`，选择表只列本批真实候选；检查 `coverage`（已审/待审镜号及帧数），不跨缺镜比较切点、不视为整集验收。检查 `flag_counts`、`review_shot_ids` 及各镜 `visual`、`lip_sync`。范围限混音前的选片。退出码 2 时区分 `needs_review` 和 `blocked`，不可自动签收。
3. 若需局部修复，先运行 `layer-plan <镜号> <视频候选ID> --overlay '<图层>' --mask '<遮罩>' --start-frame 4 --end-frame 32`。两项素材分别给出 `{"path":"工程相对路径","sha256":"实际文件摘要","approved":true}`，只使用经过确认的素材。图层须与底片同尺寸、同帧率、同总帧数且无声。遮罩是同尺寸 8 位灰度 PNG，黑色保留底片，白色取图层，灰色混合。适用于固定区域，帧号从零计，含 4 不含 32。
4. 核对方案后用 `layer-apply <镜号> <视频候选ID> <layer_id>` 加原样四项参数。核验后生成独立的静音 FFV1 MKV，位于 `output/production/layers/`。不覆盖源文件、不替换正式候选、不会进入自动合成。合成输出旁记录当前审批、底片、图层、遮罩、帧区间及无损解码摘要。
5. 需要进入正式流水线时，执行 `layer-promote <镜号> <原生候选ID> <layer_id> --sha256 <layer-apply 输出摘要>`，仅登记独立的待审分层候选。用返回的 `attempt_id` 检查 `episode-qc --partial`；两人实际观看登记的 `retained_frames` 区间后，仍需用实际文件 SHA 和两份不同观察登记 `video-visual-review` 才能正式选片。保留 Pika/I2V 的原始生成帧数，正式导出只取批准的帧前缀；不支持 FL2VA 的均匀采样、旧无凭据草稿、分层再分层或跨计划沿用。

### 中文口型复核

画内对白先运行一次 `episode-qc`，取得单镜的 `lip_scope_id` 和选片视频摘要。再次运行时传入 `--mouth`，以下为一镜的结构示例。坐标为归一化的固定嘴部区域，仅在确实核准时标记批准。运动镜头改用原有 `lip-qc` 的 `observations` 结构，二者互斥。

```json
{"1":{
  "roi":{"approved":true,"locked_framing":true,"video_sha256":"<本镜视频摘要>","x":0.42,"y":0.42,"width":0.16,"height":0.08},
  "mandarin":{"approved":true,"lip_scope_id":"<本镜复核ID>","events":[
    {"index":0,"initial":"b","audio_time":0.5,"closed_frame":12}
  ]}
}}
```

可选 `mandarin` 由核听人标注 b、p、m。字序从台词第 0 个字符起算，含标点。时间按批准音频截取后的秒数并在发声窗内，闭唇帧从镜头第 0 帧起算，允许在对白结束后的有效剪辑帧内记录迟闭唇。未闭唇写 `null`。标记缺失或绝对偏差达到 150 毫秒的事件，供回看。相对时间、嘴部活动和人工标注均不能自动判定读音正确。换镜、换人或换音轨后需重新核对。

### 真实画面验收（技术通过不等于成片质量）

- 先用既有同款定妆、道具与场景，挑选代表难点做小批验收：对白特写、双人视线接戏、手与道具近景、反光玻璃、含动作的全景、场景转场。沿用同一批准首帧、帧窗、模型及种子，只改变本次要验证的控制或表演指令。首轮小样至少 5/6 视觉 GO 才扩大批量；样本不足或有严重剧情/身份错误时先解决具体问题，不宣称整片通过。
- 主审核完整播放实际剪辑窗，检查起始、25%、50%、75% 和最后实际保留帧，关键动作和嘴部再逐帧复看；独立审核另看同一 SHA 视频及必要的前后镜/批准素材。出现换脸换衣、关键肢体/道具错误、非预期跳跃闪烁、漏动作、无声角色乱动口型或关键接戏错误，结论须待修。底片可用但需后期同样不是 GO。记录时间码、具体缺陷和最小修复目标；同一镜每次只调整明确的根因，预算内最多两轮优先修复，仍不合格则改机位/拆动作/重新布置，不无差别重生已合格镜头。
- 仅当两次实际观看均确认 GO，由总导演执行 `video-visual-review <镜号> <attempt_id> --sha256 <视频SHA256> --notes '<主审核实际观察>' --independent-notes '<独立复审实际观察>'`。命令只是记录声明并验证当前批准计划、候选、首帧及帧窗的准确绑定，不检测真实身份、不产生自动美术判断或冒充人工批准。原 `video_visual_qc` 记录可按确切证据复用；不能用技术质检、模型名、提示词或联系表替代观看。记录不可覆盖；问题镜返工后按新候选复审。底片待后期或未登记的固定遮罩稿不是正式选片；分层已登记也须以该独立候选逐镜双审。
- 自动漫剧运行器在全部镜头技术通过后检查真实视觉 GO，缺失时列出待审镜号，不进入配乐；原始批准的视频候选可继续生成、审看或者按授权返工，该门禁不改变已冻结计划。正式选片只从视觉 GO 候选中选取。手工 `compose` 同样强制正式漫剧视觉 GO，并将确切审核凭据绑定交付。未审视频可显式 `compose --draft --destination output/drafts/preview.mp4` 导出无声草片，不产生正式交付清单。仅已实际双审、无待后期且准确绑定当前候选的记录可视为 GO。全部视觉 GO 并核对完整剪辑和对白后才安排配乐、混音、合成和交付；后期成片仍需完整播放验收。
