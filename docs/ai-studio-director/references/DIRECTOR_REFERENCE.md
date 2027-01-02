# AI Studio 导演按需参考

> 适用于 AI Studio 0.16.0

入口是 [制作 SKILL](../SKILL.md)。此文件只在需要细节时阅读，不作为附加流程；不要求用户手工点击/逐镜审批，不改变授权、工作台只读、模型/素材许可、审批或事实核验要求。命令与示例以当前仓库实际 `--help` 和经过批准的工作流为准。旧 0.x 的命令、默认值及硬性创作公式不得用作现行生产指令。

- [当前命令与阶段契约](#当前命令与阶段契约)：按需查看真实 CLI 形状和授权、音乐、台本、资产、后期操作。
- [模型提示词与镜头写法](#模型提示词与镜头写法)：Z-Image 主力、Qwen 研究参考、H3、语音、ACE-Step。
- 本目录只提供当前制作所需的参考，不传播旧执行口径。
- 详细实现及验证范围：[生产指南](PRODUCTION_GUIDE.md)、[素材任务](ASSET_TASKS_PLAN.md)、[环境](COMFYUI_ENVIRONMENT.md)、[工作台](WORKBENCH.md)、[后续规划](ROADMAP.md)。

## 当前命令与阶段契约

以下迁移的是原 SKILL 的 0.12 统一委托和 0.11 底层合同（前者优先）。CLI `--help` 已确认 `authorize/run/run-status/decide/resume/init/advance/compose/new-take/recover/reopen/adopt-videos` 等命令以及参数；没有统一 `video-revision` 入口。不要把文档结构整理说成增加任何执行功能、进一步实机验证或发布。

在本次明确授权内，Agent 核听/核看片并记录委托决策；低层 `approve` 仍遵循实际 CLI 与人类审核身份限制，不能把 Agent 结论伪装成用户本人批准。`--spec` 等参数的实际数据格式是 CLI 说明中的完整 JSON 对象，不猜测参数。初始化/迁移仅在有相应授权时写入；失败/不确定原作业先核验确切原 ID 和 history，不盲重投。需要迁移固有资产、参考与视频时只走现行确切证据绑定的入口。以下底层参考并非额外审批层。
# 统一作品运行入口（Agent 委托模式）

用户明确要求制作完整作品时，Agent 负责在当前会话内完成编排、真实观察与质量决策；用户无需在工作台点击每一项。未要求启动推理的工程准备任务，不创建运行授权。没有模型使用权、专门许可、音源授权或声音授权时停在对应边界，不以“全自动”替代授权。

1. 先完成前述创作准备、工程校验与显式导演初始化。依据用户本次真实委托，构建有限的作品授权：作品类型、请求来源、允许的固定动作、实际模型/音源/声音权利、每类与总作业预算、有效期限、新成片输出位置；需要额外权限只问缺少的那项。不可用历史聊天猜测法律或许可权利。
2. 使用统一命令（实际参数以当前 `--help`、返回的 ID 与规范 JSON 为准）：

   ```powershell
   python -m ai_studio.cli.production <工程> authorize --project-revision <当前SHA> --spec <真实有限委托JSON>
   python -m ai_studio.cli.production <工程> run <run_id>
   python -m ai_studio.cli.production <工程> run-status <run_id>
   python -m ai_studio.cli.production <工程> resume <run_id>
   ```

   运行器执行确定性步骤，每轮读取真实结果；已提交但未确认的作业恢复查询原 ID 或唯一确切历史，不重发。无授权、超预算、项目/凭据变化或失败都必须报告，不能跳过步骤。对于暂时没有受控自动动作的作者编辑或媒体处理，Agent 应依据实际状态完成既有安全入口所支持的动作，再按返回规则续作。
3. 运行器返回需要 Agent 决策时，打开实际候选文件并核验摘要、声音实听、视觉实看，结合客观质检选择或定向重试。用 `decide <run_id> --action <返回action> --binding <返回规范JSON> --project-revision <当前SHA> --state-revision <当前SHA> --observation <实际证据JSON> --conclusion approve|reject|retry` 记录真实判断，再用 `resume <run_id> --decision-ref <确切返回ref>`（需要绑定参数时同时传 `--choice`）。禁止只为跑通流程填空洞理由、伪造核听或跳过技术失败。作品授权不是对未来任意模型、文件或自动付费的授权。
4. 按运行结果循环推进，而不是让用户手动点击工作台。当 Agent 无法实际观察、未获相应授权、预算用尽、原作业无法安全确认，或需要改变作品目标时明确暂停。工作台只查看；停止对话不等于停止已提交作业，也不保证已退出的 Agent 能继续自动决策。用户撤销委托后不得再启动新的效果；已提交作业及历史有效决定保留。
5. 最终以真实导出文件、时长、分辨率、音画/字幕检查和失败镜号汇报。合成不覆盖既有成片；超分、补帧、外部发布不因作品委托自动授权。

下面保留正式生产 CLI 的逐项规则作为调试、明确决策与人工模式参考，不能把历史一键脚本当成新版自动运行器，也不能绕过统一门禁。

# 统一导演生产（新项目及迁移后的实际执行规范）

**正式生产约束与低层命令参考。** 首次使用 CLI，在仓库根目录用实际运行解释器执行 `python -m pip install -e . --no-deps`；Windows scripts 启动器自动设置源码路径。 下文 0.10.0 及更早版本的参数知识、提示词样例、历史工程复盘仍可参考，不得照搬旧一键生产、绕开导演审批或强制歌词与镜头一一对应。

1. 在 `projects/mv/<歌曲名称>`、`projects/short/<片名>` 或 `projects/comic/<剧名>/<集>` 创建作者工程 `project.json`。已存在项目继续使用原目录。先运行 `python -m ai_studio.cli.production <工程> init --kind mv`（漫剧为 `comic`）预览初始化/迁移；只在用户明确授权后增加 `--project-revision <返回的SHA>` 应用。原内容和文件保留，模板按真实摘要登记；没有作者输入的段落、场次、引用和审批不得凭空创建。
2. **MV 先定稿音乐。** 从创意到原创歌词、曲风、人声、乐器、BPM/调式与目标时长；有明确完整作品委托时由 Agent 依据真实意图编排；否则先确认。用 `ai_studio.cli.music <工程> routes/preflight` 查询路线及本机节点/权重，明确选择歌曲模型，如 ACE-Step Turbo、XL、[ACE Music](https://acemusic.ai) Flash、[MiniMax-Music3](https://huggingface.co/MiniMaxAI/MiniMax-Music3)。选择器乐或独立音效时用对应路线，不能丢弃歌词而偷偷改为器乐。仅在用户明确授权原创生成并核对相应模型许可后执行 `render <route_id> --mode song --seed <整数> --confirm-original --accept-license`。已有授权音频用 `import <工程相对路径> <文件SHA> --authorized`，不是复制或重建受保护作品。用 status 查真实候选，实际核听并在对应人工或委托决策路径明确确认后 approve <candidate_id> <sha256>。更换定稿须引用当前 approval_id，旧审批不会自动复活。模型许可与名单见 README；预检不能代替实机。
3. **MV 按实际定稿编排。** `production.timeline.mode:"music"`；`production.flow.sections` 是歌曲段落连续区间（id、label、start_seconds、end_seconds），`production.timeline.markers` 为 time/label/kind（beat/bar/phrase/cue），独立 phrases 区间以及 captions（start_seconds/end_seconds/text）。镜头依情绪、叙事和乐句切分，允许多镜同句、数句同镜、无歌词段、重复副歌。字幕不是镜头 narration 的副产物。标记可通过 `ai_studio.cli.music_analysis analyze` 实际波形估测和本地 ASR/授权时间字幕导入生成草稿，低置信度拒绝猜测，`apply` 只填空白字段且须再次核听正式审批。不要虚构 ASR、BPM 或节拍数据。24fps，正式导演 H3 单镜剪辑 1.5～15 秒，其他 H3 入口 4～15 秒，镜头/段落覆盖实际音轨的同一末帧，不能自动补齐或变速。用 `ai_studio.cli.mv_timeline <工程> plan` 核对实际时间轴，再 `approve <完整timeline_id>`。歌词和镜头数不再要求相等。
4. **动画**先明确场次/人物/对白意图，并使用经过授权、已批准、可核验文件和时窗的录音。可使用 `ai_studio.cli.director_voice` 准备本地 Qwen3-TTS VoiceDesign/CustomVoice 图，明确运行后用确切 history 导入，或直接导入授权录音；核听批准、绑定台词及发声窗口后才进入正式计划。命令及本地权重条件见 [生产指南](PRODUCTION_GUIDE.md#漫剧配音预阶段本地逐镜)。逐镜视频质检通过后，再根据实际画面节奏生成或导入授权器乐配乐，试听定稿后合成。不用无声图冒充口型，不把角色音轨混入未声明的镜头。
5. **双方统一素材与导演计划。** 按 asset_tasks plan/status 管理共享人物、服装、表情、场景、道具、风格，明确候选审核/批准及晋升；导演制作入口 `ai_studio.cli.production <工程> status/plan`，然后 review/approve，逐镜 render；已提交任务仅 recover 原 ID，不重复 POST。新视觉路线 Z-Image 优先，Krea 显式美术候选，Qwen 2.1 仅明确研究使用，不自动回退或忽略必需参考。首帧逐镜实际观察择优，使用 `advance <plan_id> --selection <镜号到attempt_id的JSON对象>` 锁定并进入视频阶段；重新 plan/review/approve。视频逐镜择优，用 `compose <plan_id> --selection <镜号到视频attempt_id的JSON对象> --destination output/<新成片.mp4>` 交付。最终合成前核对实际音乐/对白、画面和时长。需要参考音频的口型镜头在正式 Pika 路由绑定批准原声、实际首帧和时槽，持久记录提交与恢复，不能静默走纯视觉路线；pi-H3 FL2VA 仅在绑定批准尾帧时可用。严格 take-* 历史核验仍可用于确切原作业。
6. 默认通过 Agent 的统一运行入口与同一组 CLI 操作；工作台只查看，不另建数据库，不盲目自动批准或沿用旧脚本直出。人工模式需要查看审批状态时 Agent 按 `ai_studio.cli.workbench_status` 检查/等待可信状态变化，不猜测采样进度。启动脚本使用统一入口；历史分镜和成片可读，但不会继承为新候选批准。

**漫剧的工作台阶段：** 先将原台本结构化为本集 `screenplay`（title、duration_seconds、source、source_sha256、notes、production_notes、shots: number/time/description）。未确认时明确 review_required；剧本页只读，不自动批准。按真实委托由 Agent 核对完整剧本，未委托创作决策时请用户明确确认；再按人物、服装、场景、道具的依赖关系准备素材；默认素材页可直接查看候选，集中候选页用于比较；所有修改由 Agent 通过 CLI 执行，也不跳过任何正式计划或音轨审批。未确认的素材不当作定稿；不把 MV 歌词节拍步骤套入漫剧。工作台制作时间线采用上述两种顺序，另将正式首帧/视频单独显示，以及合成和可选后期。节点只导航，用真实审批、作业和候选证据展示状态与建议下一步；不能据此自动执行或保证画质。对白录音为正式计划的前置，配乐 Cue/混音属独立成片准备；候选对比与监控不是必经页面。

实际操作以当前 CLI --help 和返回的 plan_id、approval_id、候选摘要为准；不执行未获授权的下一步。CLI 报告修订冲突 或提示写入后无法核验时，先刷新读取当前工程版本及备份，不盲目重发、不自动批准。

## 追加声音与后期导演

- 用 `ai_studio.cli.music_analysis PROJECT analyze [--local-asr-model <完整本地faster-whisper目录> | --transcript <授权工程内timed JSON>]` 创建定稿 SHA/审批绑定的草稿，show 查看、apply <analysis_id> <project_revision> --fields ... 明确填入空白字段。低置信度/缺失识别无标记，不自动批准、不上传音频或下载 ASR 模型。
- ASR 可选依赖：`python -m pip install -r requirements/asr.txt`，模型权重须单独预先安装。
- ACE-Step LoRA 为 `music.lora` 完整配方：name/sha256/strength/base_route/authorize_original_style/accept_adapter_license；只允许本机匹配基座的、明确授权原创风格的原生 decoder PEFT A/B 矩阵。改变配方需重选候选，不默认加载任意社区权重，不自动下载。
- 漫剧声音素材：`ai_studio.cli.soundtrack` import/import-candidate/approve-asset，实际系列目录 audio/ 中的现有授权主题/片头片尾明确复制进分集。作者编排 production.soundtrack.cues（角色主题、场次 BGM/环境声、镜头 SFX、留白），plan → 人工核对 approve → mix。实际对白窗避让、增益/渐变和响度/峰值检查；统一导演 compose 仅消费显式批准并校验的 mix。不要每镜重复抽音乐或二次混入原对白。
- 已批准正式导演 export_id 按 `ai_studio.cli.postprocess` plan/render 生成独立 1080p/2K/4K、原帧率或 48/60fps 的衍生成片，保留原文件、原授权 AAC 音轨和准确切点。FFmpeg Lanczos / minterpolate 是传统算法而非神经超分。实验原生 SeedVR2 可按 `ai_studio.cli.video_sr preflight/prepare/import` 单一批准镜内有限帧窗生成技术候选，手工运行真实图且核验 history；不自动 GPU 提交/批量拼接/批准。逐镜人工验收，不声称实际 GPU 或高级光流画质已验证。参见 [项目命令参考](PROJECT_COMMANDS.md)。

## 共用美术与运镜规范

先读[共享美术风格库](VISUAL_LIBRARY.md)，按作品选画风，按场景锁定光向与空间，按镜头选择表演和运动。

1. 美术先从已批准参考中提取主体轮廓、服装或环境标志物、材质、主光方向与主色。首帧写清机位、前中后景、动作起势及运动留白。空镜沿用地形、天气与光线连续性，不强加人物。
2. 摄影按镜头目的选择固定机位或一种主要运动。交代起幅、运动方向、速度变化和落幅，让人物表演、环境运动与相机运动可区分。无叙事需要时允许静止。保留视线、屏幕运动方向与轴线，转轴或跳时要有可见依据。
3. 剪辑沿用现有分镜时窗和 `h3_motion_prompt`。用上一镜实际剪出帧核对下一镜的构图、动作、光向和道具状态。未实看时标注待核验，不把预想末态登记为实测。独立质检按同一组要点检查变脸、空间跳变、闪烁和运镜突停。

| 作品 | 美术重点 | 运镜与剪辑依据 |
|---|---|---|
| MV | 主角身份与重复意象，随段落演进的色温 | 依定稿乐句、重拍和情绪落点切镜，允许跨句延续动作 |
| 小短片 | 竖屏主体层次、留白、光影和环境细节 | 用景深、视差或主体动作衔接器乐转折，首尾保留呼吸，检查平台遮挡区 |
| 漫剧 | 角色定妆、空间方位、道具和服装状态 | 以对白实测窗口、反应停顿、正反打和动作接续为准，发声时保持嘴部可见 |

## 模型提示词与镜头写法

当前主力 Z-Image-Turbo CFG 1 的负面词必须空/未设。定妆、场景与分镜按[图片提示词与首帧示例](#图片提示词与首帧示例)选取画面信息。Qwen 2.1 + Fun 仍为受明确许可限制的研究路线。其旧英文长度、句式只供该路线参考，实际严重级别由当前代码/配置决定。不要套用同一个长提示词到每条模型路线。

下方H3文本写法适用于一镜连续动作；生产中实际可用图、音频和条件以 `production` 已批准计划及真实图节点为准。当前 Pika 对批准首帧/参考图的绑定并不等于多图身份锁定、精确口型或准确音频复现。旧 `pika_use_identity_reference`、自动歌曲切片引导、云端 TTS 回退、pi-H3 原生音频默认等描述是已退役的执行口径，不能静默采用。正式口型必须按实际说话人、已批准音频 SHA、发音窗口及可见嘴部绑定；沉默/旁白/画外演唱按实际镜头意图走明确的相容声画路线。当前模板编译六段结构与参考编号时，只以实际输入为依据；参考图不能直接驱动骨骼动作。
**实际末态和交付证据。** 可选的 `production.drama` 规定表演、镜间离散状态及明确允许的变化；实看剪辑窗最后保留帧后才可用 `video-visual-review --exit-state` 登记真实末态，不填补未知观察。读取旧双审记录同样按当前冻结镜头序列核验；跨计划复用同时重验原计划和目标计划。未通过双审或尚需后期的漫剧只允许独立无声草片，不登记正式交付。正式选片绑定包含应发布字幕的逐文件 SHA-256；恢复时原决策、选片、成片、清单及侧件路径和内容必须一致（允许正确的空字幕），否则停待人工处理。旧成片可历史读取，但缺少新侧件绑定的中断记录不自动补成功回执。本次这些行为经离线逻辑与 CPU 合成测试，不等同实际 GPU 画质/表演验收，不启动或恢复任何暂停工程。

### 0. 四模型官方口径骨架（写任何一条提示词前先照这个填）

> 按 Qwen-Image 2.1 / MiniMax H3（含 pi-H3 1.5）/ Qwen3-TTS / ACE-Step 1.5 官方口径核对。
> 写盘校验已自动跑 `src/ai_studio/core/prompts/lint/`（对拼装前后的完整提示词执行全量门禁，档位取 `config.json` 的 `lint.prompt_lint`），**error 清零才开跑**（零 GPU 成本）。

#### 0.Z Z-Image-Turbo 人物定妆与首帧（可选创作参考，MV / 漫剧）

此节是新项目 Z-Image 主力路线的美术提示词写法，已完成独立静帧实机比较（见下方结论），不新增生产阶段、审批或配置；不改变既有工程、已批准素材及正式运行器。先确定角色的独特审美，再组织提示词，不把更漂亮误解成换脸或夸张身体比例。

按下列层次编写自然、清晰的英文正向散文；只描述画面中可见且有区分度的细节。

1. **身份与脸型（恒定）**：成年原创人物的人生阶段（young adult / middle-aged / elderly，不写数字年龄）、自然体型、辨识度明确的脸型、眉眼、鼻唇、眼色、发型与发色。优先精致自然的比例与五官、有记忆点的少量特征、柔和可信的表情，避免泛化网红脸。
2. **服装与配饰（按批准造型）**：版型、内外层、面料、颜色搭配、鞋及关键饰物的位置，选择统一而有设计感的主辅色。服饰、发型、体型与身份作为同一角色卡的稳定来源，不为每镜重新抽脸。
3. **美术方向（项目统一）**：在正文开头明确单一目标画风：手绘电影动画、真人电影感、或特定 3D 风格。动画写清线条、色块和手绘光影；真人电影以真实成人比例、皮肤纹理、真实发丝、织物与电影布光表达，少用易触发卡通的泛化 CGI character。不要把写实材质词与手绘风格相互冲突地堆叠，也不因项目类型默认换脸、年龄、物种或体型。
4. **姿态、镜头及画面（按用途变化）**：定妆用中性站姿、全身脚完整、统一背景和柔和均匀光；首帧只写本镜可见动作起态、表情、主体位置、景别、机位、场景层次及有叙事作用的电影光影，让镜头的视觉重心清晰。特写只描述入镜部位，不强求全身。
5. **质量意图（正向表达）**：自然解剖、完整可见的手脚、有结构的衣褶、清晰轮廓、一致光色、纯净背景。当前 `production_zimage_t2i_api.json` 的 8 步 / CFG 1 路线虽有空负面编码节点，但负面采样分支不生效；保持项目、镜头和工作流 `negative_prompt` 空或未设置，不登记负面绑定，不复制网页反向词，也不把否定词转塞正向。画布尺寸交给实际配置，完整编译提示词仍遵守现行 lint 与正式预检，不因示例降低门禁。

**定妆与连贯性**：按授权及预算先做 2–3 个原创成年定妆候选，实际观察并挑选最美且最符合角色、容易跨镜保持的版本；依据用户审美及既有人工/委托决策锁定同一角色卡、脸/发/衣/配饰。三视图可以分别生成正面、侧面、背面，以相同身份、比例、服装、背景、光照和相机尺度为准，只替换观察方向（正面时描述可见脸，背面时描述发型与衣装背部）。逐张真实比对脸、头身比例、服装细节、鞋和配饰，审核后按现有素材任务登记批准候选及真实引用/源图 SHA-256。跨镜沿用同一角色卡、已批准素材与确切引用；若路由只能文生图（当前 Z-Image 主力静帧并非多参考图锁脸），哈希仅证明证据一致，不能冒称实际图像输入或必然保持身份。需要姿势可使用已批准的原创 pose/depth/canny 控制图，RuiC-PoseAtlas 仅作可选姿态启发，详见 [后续规划](ROADMAP.md)。变化必须有剧情理由并沿用已存在的审批。

##### 图片提示词与首帧示例

**MV 和漫剧的三视图侧面**。先写相机沿双肩连线平视，头、胸、髋和鞋尖都朝画面同一侧，视线平直。再写可见的眉眼、鼻唇轮廓、近侧耳饰、肩带或袖缝、腰线和鞋型。保留角色卡中的服装设计，避免要求正面领口、两侧口袋或双眼同时入画。参考图只在实际接图的路线声明用途。审图时分开记录侧面机位、人物一致性与肢体自然度。**日常影视参考采用自然侧角标准**，允许合理站姿造成的远侧鞋尖或手部露出，只要侧向清楚、身份、服装、配饰及比例稳定且无畸形；不强行要求两只鞋完全重合。只有正交三视图、建模或技术实验明确要求时才采用严格 90° 遮挡标准，两个验收口径不得混称。单张正面照无法证实侧背细节完全一致。剧情镜头按表演需要取景。

**参考策略（2026-12-29 至 12-30 实机研究）**。对于明确批准、支持真实身份参考输入的 Qwen-Image 2.1 研究路线，默认每位入镜人物使用一张已批准的原始身份图（B；双人分别绑定），不要默认叠加多角度图。固定种子的 A/B 48 张非盲静帧对照中，B 脸部稳定 20/24（A 0/24）、衣装 28/28（A 0/28）、跨镜造型 25/28（A 0/28）；动作未显著改善。严格正交轮廓控制复测侧视 0/2，V3 自然侧角复核两人参考候选 2/2 可用。C 多参考试点中单人镜 253.2 秒，B 同镜 101.7 秒；C 脸更贴近定妆但视线、表演较僵；双人 C 在 516.8 秒未出图后中止（B 同镜 171.0 秒），剩余十张未提交。C 样本不足以证明普遍增益，仅在 B 明显失败且用户批准额外预算时作疑难候选；先验证一两张，质量或成本不划算就停。不要把中止当成成图、把影视可用当成严格三视图通过，或把静帧结论推断为视频连续性。保留 Z-Image 主力、授权许可、工作流与真实证据绑定门禁，不自动切换模型。

从[搅拌站提示词广场](https://comfyit.cn/prompts)挑同用途的样图，对照正文看哪些细节真正画出来了。按需要借用构图、光线或姿态关系，换回本片已确定的人物和故事。下表可直接离线使用，无需逐镜查网站。

| 用途 | 可借鉴的画面关系 | 落到本片时检查 |
|---|---|---|
| 定妆 | [Z-Image 角色设定](https://comfyit.cn/prompt/128)先定人数、视角和取景边界，再交代服装层次 | 发顶和鞋底留边，手臂与衣摆分开。换视角时保留发束位置、衣长和鞋型，剧情光留给分镜 |
| 场景与道具 | [窗边背影](https://comfyit.cn/prompt/53)用近处窗框隔开人物与远景。[球馆持拍](https://comfyit.cn/prompt/86)把握持方式、物件朝向和场地线条写在一起 | 空景先定入口、固定物和主光方向。人物入画后写清哪只手接触道具的哪个部位，焦点落在需要读懂的细节上 |
| MV 情绪与节奏 | [公路插画](https://comfyit.cn/prompt/267)借近大远小的透视和道路走向产生速度感 | 按乐句选择机位，回到同一场景时保留可辨的构图，改变人物间距、留白或光色。去掉样图的海报题字，统一道具名称 |
| 漫剧双人和群像 | [江边送别](https://comfyit.cn/prompt/283)用俯身与仰视表现关系。[街巷群像](https://comfyit.cn/prompt/282)分左右两组，靠视线突出说话人 | 分开写画面左右、人物自己的左右手、谁在看谁。群像样图比正文指定的六人更多，验图时实际数人、看谁持物，检查嘴部遮挡和前后镜衔接 |

**实机 A/B 小样结论（2026-12-27，RTX 5070 12 GB）**。在独立临时工程以实际 ComfyUI 工作流比较，72 张 / 36 对完整 PNG、尺寸、原作业、图参数和 SHA 均对应。下表为实际审看，不是盲评、排名基准或正式生产批准；早期停止的 13 张旧主角方向试样另存、不计入。

| 对照 | 实际结果及使用判断 |
|---|---|
| 手绘动画新旧写法，36 张 / 18 对，3 个种子 | 定妆新版手绘符合 6/6（旧版 0/6）；MV 新版手绘 6/6（旧版 5/6），相对偏好旧 3、新 2、平 1；漫剧新版手绘 1/6（旧版 6/6），过长写实材质描述导致漂移。因此定妆可用稳定结构，动画剧情词需保持风格在前、缩减材质及空间歧义，不能全局替换旧词。 |
| 成人东亚女主两类写实、24 张 / 12 对，2 个种子 | 真人电影质感 12/12 符合；高写实 CG 目标的两个版本定妆均偏卡通（0/4 达到真人观感），短写剧情易变真人、长写剧情易保持卡通，并非真人 CG 成功。喜爱高颜值真人女主时优先真人电影摄影语言；真实 3D 数字人仍须单独验证。 |
| Z-Image Turbo BF16 对 Krea 2 Turbo FP8，12 张 / 6 对，2 个种子 | 同题、同种子、720×1280、各原生 8 步 CFG 1、不同原生采样器。两模型 6/6 写实；按本轮用户所需精致性感成年东亚女主的主观美感，Z-Image 6/6 对更受偏好，Krea 的成熟演员质感、皮肤与冷暖光亦有优势。排除各首次的平均服务端耗时分别 10.78s、15.07s。样本有限，不保证任意人物或剧情均领先，不修改默认路线、模型许可或 GPU 预算。 |

这三组均无实际参考图片条件、没有视频、真正多视图或独立盲审，不能证明锁脸、正式首帧/视频质量或一次通过率。长词不是目标；按角色属性、目标画风、姿态/机位、背景光影和唯一关键动作择取可见细节。相同 seed 不等于相同人物，也不能拿不同模型的 seed 当身份凭据。

**成年女主高颜值方向（按作品需要选择）**。本轮偏好为精致、优雅、有电影女明星气质的原创成年东方女性；不把这一偏好强加给其他角色、年龄或题材。用户或剧情要求成熟性感时，用明确成年身份、自然比例、精致五官、长发或既定发型、适当妆造、服装剪裁和电影构图表达魅力，不把夸张身体或过度磨皮当质量。可将身份、自然美感与造型锚点写入角色卡，再按镜头只加变化项。例如真人特写用正向片段：`Photorealistic live-action feature film still, a beautiful adult East Asian woman, refined natural facial proportions, expressive brown eyes, glossy dark waves, subtle luminous makeup, realistic skin microtexture, elegant burgundy silk dress, soft directional window light and warm edge light, a poised confident expression.` 这是便于组合的示意片段，不是已实测的固定生产词；应依据角色卡和当前 lint 修改。已有定妆必须沿用，不因审美偏好覆盖。真实锁脸需确认所选路由实际输入批准参考；没有支持时明确仅文本一致性。

**正文只写这一刻。** 先说观众应看见什么，再选能说明它的景别、重心、视线、光源和材质。把情绪落到可见细节，例如“她的手仍压着票角，目光停在对方伸出的掌心”。后续松手、接票和转身留给视频。单镜正文优先取 `shots[].production.prompt`，未设时取 `keyframe_t2i_prompt`。按[正式静帧流程](PRODUCTION_GUIDE.md)核对最终拼接的风格、机位和引用，避免两个字段各写一套或误以为旧全局定妆会自动送入模型。

以下是一位原创成年角色的定妆和三张首帧。每条英文示例可独立阅读。复用时按本片角色卡和画幅改写，只保留入镜细节，已由工作流拼接的内容不重复写。篇幅随画面需要变化。

- **定妆正面，固定造型**。 `A full-length front view of one young adult woman in a hand-drawn animated film. She stands on a pale grey studio floor against a seamless background. A slim margin of grey surrounds her hair and both boot soles. Her face tapers gently from broad cheekbones to a softly squared chin. Warm brown almond-shaped eyes sit beneath straight eyebrows, with a slight arch at the outer ends. She has a small rounded nose and a quiet smile that lifts the left corner of her mouth. Chestnut waves gather low at the nape beneath a muted teal ribbon. A loose curl follows her right cheek. Her cream cotton field jacket ends at the hip, with a short standing collar, two square patch pockets and turned cuffs. The open front reveals a moss-green shirt tucked into straight charcoal trousers. Brown leather boots lace up to the ankle. Her feet are set a comfortable distance apart, her weight evenly distributed. Her arms hang loosely with a little daylight between each sleeve and her waist. Both hands are relaxed, fingers gently curved. The level camera preserves her natural proportions. Soft, broad light reveals the brushed cotton, the smooth ribbon and the creases above the boot toes. Fine warm outlines and simple shaded planes keep the silhouette easy to read.`
- **MV 主歌，靠近**。 `An eye-level medium two-shot from across a train aisle frames a pair of blue seats. At the right, beside the window, a young adult woman with a softly squared chin and warm brown almond-shaped eyes is smiling at the man beside her. A loose curl rests against her right cheek. Her chestnut waves are tied low with a muted teal ribbon. The turned cuff of her cream cotton field jacket catches the last orange light of the afternoon. Her left hand rests lightly on the brass rail beneath the window. In the left seat, a young adult man with short dark curls and a rust wool coat leans just far enough for their shoulders to touch. His eyes meet hers. The corners of his eyes crease as if they share a private joke. A faded vertical seam in the blue upholstery peeks above his shoulder. The curved top of each seat sits just below the window latch. A dark strip of the opposite seat frames the lower edge of the image. Beyond the glass, a distant river glows between soft banks of reeds. The sunlight picks out individual wool fibres where the two sleeves meet. Fine ink contours and transparent washes of warm colour give the scene the intimacy of a hand-painted animated film.`
- **MV 尾奏，空位**。 `A pair of blue train seats seen straight across the aisle at seated eye level. The empty seat takes up the left half of this medium shot. Its faded vertical seam is visible all the way down the backrest to a small hollow in the cushion. At the right, a young adult woman sits alone by the window. The curve of each seat back falls just below the brass window latch. The opposite seat makes a narrow dark band along the bottom of the frame. Her cream cotton field jacket is open over a moss-green shirt. Chestnut waves gather low beneath a muted teal ribbon, a loose curl tracing her right cheek. Her warm brown almond-shaped eyes rest on the seam of the vacant seat. The left corner of her closed mouth lifts almost imperceptibly. Her left hand rests on the brass rail beneath the glass, fingers loose against the metal. A sliver of amber carriage light catches the turned edge of her cuff. Outside, the river and reeds have softened into bands of deep blue. The last patch of light on the water lies level with her hand. Spare ink lines define the face and fingers against broad washes of evening colour in this hand-drawn animation frame.`
- **漫剧，递票前的迟疑**。 `A vertical medium two-shot of two adults at a railway ticket counter, seen from the open end of the counter. On the left, a young woman in a cream cotton field jacket leans slightly forward. Her chestnut waves are tied low with a muted teal ribbon. A loose curl follows her right cheek. In profile, her lips are pressed together, her warm brown eyes lowered to the clerk’s waiting hand. Her right forearm lies along the near edge of the counter. Her right thumb pins the near corner of a single blue ticket against the wood. The far edge of the ticket points towards the clerk. At upper right, a grey-haired clerk in a navy vest faces her in three-quarter view. His lips are slightly parted, his chin clear of his collar, his gaze directed at her face. His left hand lies palm up on the counter, fingertips a finger’s width from the paper. A green enamel lamp lights the fine strip of bare wood between them. The diagonal grain of the counter leads from her thumb to his open palm. The cool grey station wall behind him falls softly out of focus. Fine ink contours and restrained cel shading keep both faces and the space between the hands distinct.`

**H3 视频另写**。以实际批准的首帧为准。尾奏镜可以让左手从扶栏抬起、贴住玻璃后停住。递票镜可以让她用右拇指把票推到对方掌边。只在必要时加一条摄像机路径，详见 0.2。不要把整段定妆词、构图词库或反向词复制到 H3。

**使用边界**。遵循站点[用户协议](https://comfyit.cn/protocol)，独立创作角色及词句，不复制整库、原文、示例图、真人脸或现存版权角色。不同模型案例只借用画面表达，不带入采样参数、负面词或模型选择。单条素材、模型及权重的使用权另核。以上静帧小样仅支持限定范围结论。需要验证新风格、真三视图、参考图输入或视频时，只在获准的独立试验中固定真实图、模型、权重、画幅、种子与采样，按实际角色美感、身份/三视图、一次通过率、返工数及耗时分别报告；把独立盲评和技术核验区分，未经实测与批准不更换生产模型或素材。

#### 0.1 Qwen-Image 2.1 研究路线（按需参考）

多参考编辑优先保留批准输入。授权后按[六步与 40 步工作流表](PRODUCTION_GUIDE.md#qwen-六步研究路线)明确选择，不把负面词写入六步正向描述，不因提速丢失角色或场景参考。


选择明确授权的研究图时，用连贯英文描述主体身份、可见面部与发型、衣装材质、人物姿态表情、环境层次、灯光、色调及构图；短镜根据当前真实需求写，不堆模板句。画幅由实际 latent/配置决定，避免比例数字、渲染器/画质堆叠词、数字年龄、互相矛盾的正负词。CFG 1 不使用负面分支；非空负面词仅在选定实际支持、真实绑定且有效的 CFG>1 图中使用。不要把旧字数建议或硬性禁词描述视为所有路线的当前必然结果。实际严重级别由当前 prompt lint/配置和正式导演预检决定。

#### 0.2 `h3_motion_prompt`（Pika H3 Flex Ref2VA，或可选 pi-H3 FL2VA）——一镜到底的连续散文

**显式竖屏 Pika 适配**适用于已批准的 MV 和漫剧 video 阶段，仅支持静音或画外旁白，禁止对白或演唱口型驱动。预检本机模板和节点后，设 `production.width=480`、`production.height=864`，并在 `production.director` 指定 `video_workflow: pika-dialogue-take` 和 `pika_attention_backend: lowvram-8`。MV 原生 480×864 PNG 首帧无需设置 `pika_portrait_size`。漫剧或需适配同画幅首帧的 MV 须显式设置 `pika_portrait_size: [480, 864]`。按冻结源图 SHA 做最小居中 Lanczos 适配，独立绑定派生图 SHA，保留原批准首帧。参考图不保证逐像素复现，不自动迁移既有计划或切换工作流。

官方口径（MiniMax H3 Video Prompt Writing Guide）：**时间戳只用来标真实切镜点，单条素材内不写时间戳**——
`[Shot 2] At 00:03.500, the camera cuts to …` 表示画面真的切到另一个镜头。我们每镜是一条连续素材，所以：

```
⟨参考图中的起始状态⟩ → ⟨一个连贯、可见的主动作及其物理过程⟩
→ ⟨动作结果；FL2VA 再逐步收束到尾帧状态⟩。
⟨只有在能改善跟随或构图时才写一条摄影机路径；否则省略。⟩
```

例：
```
She braces the lantern against a gust; its flame bends sharply, then her grip steadies as the wind passes. A Static Shot keeps her hands and the flame readable.
```

- **不要写 `[Shot 1]` 标签**：脚本会按后端生成结构。默认 Pika 将 `<Picture 1>` 作为角色/场景参考而非固定首帧；切换 pi-H3 FL2VA 时则标记首帧与尾帧。
- **禁止** `[0s-2s]` / `[2s-5s]` 区间写法，也禁止 `From 00:00.000 to 00:02.000` 或 `At 00:02.000`——一镜到底两段之间用 `then` / `as` / 顺承句连接，**不要靠时间戳控制节拍**。
- **禁止任何否定词**：H3 在 `cfg=1.0` 下没有负面分支，脚本已禁止向 H3 注入 `negative_prompt`；你在 `h3_motion_prompt`、`character_anchor`、`h3_soundscape` 中也**绝不能写 `no text`、`no dialogue`、`no bare skin`、`Strictly avoid`** 等否定词，否则会把禁词当正向概念喂给模型。
- **动作按物理过程写**：明确谁在什么位置、用什么动作改变了什么，写出观众能看见的结果。一个主动作可以包含必要的连续步骤和直接反应；删掉与因果无关的动作、物件变化和环境特效。眨眼、呼吸、衣发运动只在情境确实需要时写，不要每镜自动补一套微动作。
- **运镜可选**：官方允许 `Static Shot`。动作和构图已清楚时可以不写运镜；确有跟随、揭示或强调目的时再选一条路径，并只在有帮助时写幅度和速度。不要按情绪/题材套固定运镜，不要把推、摇、环绕等不同路径堆在同一镜。静机位需要明确说明时使用 `Static Shot`。
- **FL2VA 额外要求**：首帧状态 → 可观察的中间变化 → 差异逐步缩小 → 尾帧落点；默认一镜到底，最后必须到达尾帧。两张图必须是同一角色与同一套服装、场景和光线，除非剧情明确要求变化；动作只改动剧情需要变化的姿势、物件状态或构图。
- 校验只对明显的多动作/多运镜堆叠给非阻断警告；缺少运镜词本身不算错误，也不需要为了过校验硬加摄影机运动。
- **禁止省略号**（`……` / `...`）：官方反馈省略号常伤清晰度。
- **`duration` 表示剪辑时长**。正式导演 H3 可用 1.5～15 秒，其他 H3 入口仍为 4～15 秒。生成帧与保留帧的区别见[整片审片与剪辑](PROJECT_COMMANDS.md#整片审片与剪辑)。

TTS 实际模型/声音权利、语言、配方及发声窗口以正式配音入口为准；下方字数/估时仅用于创作规划，真实录音长度和核听才是正式依据。ACE-Step 标签和种子为对应模型参考，不要求全部其他音乐模型继承 ACE 字段。
#### 0.3 `emotion` 与台词字数（Qwen3-TTS 本地配音）

- 只写**情绪与语气**（`克制着的愤怒，尾音发紧`），**禁止写语速词**（`语速很慢` / `缓慢` / `slowly`）。实测「语速很慢」把秒/字从 0.33 抬到约 0.50，短镜直接爆掉。
- 使用 CustomVoice 且 `language=Chinese` 时，`speaker` 映射到的预设只能用**中文原生**声线：`Vivian`(年轻女·亮) / `Serena`(年轻女·温) / `Uncle_Fu`(男·低沉) / `Dylan`(北京话男) / `Eric`(四川话男)。`Ryan` / `Aiden` 是英文原生，`Ono_Anna` 日语，`Sohee` 韩语——给中文台词用它们会触发 `tts_speaker_language_mismatch`。
- 说话标签归一规则：自由标签会先按内置关键词归一到六类（女机械师→女主、地底→旁白），lint 和配音用的是同一次归一结果。
- **台词字数按镜长反推**：中文按 `0.33s/字`、英文按 `0.42s/词`，加上 `0.5s` 尾音余量：**中文纯字数 ≤ (duration − 0.5) ÷ 0.33**（例如 4.0 秒镜 ≤10 字，5.0 秒镜 ≤13 字；若含英文缩写需额外留出 0.5 秒余量）。

#### 0.4 `music.tags` 与 `music.tags_extra`（ACE-Step 1.5）

- 合并 `tags` + `tags_extra` 后总长度上限 **512 字符**，关键词 **5～12 个**；写曲风、人声性别、器乐、情绪，**不写否定词**（`no vocals` / `instrumental only` / `no singing` 会稀释风格，脚本会自动剔除并警告）。
- **器乐与否由 `lyrics` 决定**：纯音乐填 `lyrics: "[Instrumental]"`（`tags` 与 `tags_extra` 里不要再写 `instrumental`）。
- BPM / 调式交给 `bpm` / `keyscale` 参数，`tags` 里重复写会被脚本剔除。
- **复现性**：想锁定编曲就在 `music` 里写 `"seed": <整数>`（如 `"seed": 20261213`），未填固定 seed 时拦截器会报 `ace_seed_randomized` 警告。
- `language` 由脚本按器乐/人声自动处理：`lyrics` 为 `[Instrumental]` 或空时强制 `unknown`，带词演唱保留模板值（中文歌为 `zh`），不用手填。


镜头设计以剧情、节奏与构图目标为准。以下原镜头词表可用于描述可见运动；固定景别频次仅为创作建议而非自动失败门槛，情节需要可以连续同景别。没有必要运动时省略，现行模板和 lint 为准。
### 3. 运镜与动作设计铁律（漫剧 / MV 通用）

**H3 官方运镜表达（优先使用）**：`Push In / Pull Out`（推/拉）、`Pan Left / Pan Right`（摇）、`Truck Left / Truck Right`（横移）、`Tilt Up / Tilt Down`（俯仰）、`Pedestal Up / Pedestal Down`（升降）、`Arc Shot`（环绕）、`Tracking Shot`（跟拍）、`Zoom In / Zoom Out`（变焦）、`Static Shot`（固定机位）、`Shake Slightly / Shake Strongly`（抖动）、`POV`（主观视角）、`Roll Clockwise / Counterclockwise`（滚转）。幅度和速度只在确实重要时写：`with small/large amplitude`、`at slow/fast speed`；普通幅度和速度可省略。

按构图目标选运镜，不按情绪或题材套模板：

| 画面目的 | 可选官方运镜 | 例子 |
|---|---|---|
| 保持表情、手势或动作细节清楚 | `Static Shot` | 人物抬眼、落泪、手指松开物件 |
| 跟着移动主体 | `Tracking Shot` | 人物穿过房间，镜头平稳跟随 |
| 展示主体周围空间 | `Pull Out`、`Truck` 或 `Pan` | 从角色移向门口、街道或另一件关键物体 |
| 强调一个重要细节 | `Push In` | 镜头靠近角色手中的信物或面部表情 |

- **动作结构**：从主体当前状态写到一个可见动作结果；只在动作因果需要时用 `then` 连接后续步骤，不强制加第二段动作或改变运镜方向。
- **表演与镜头**。先找观众要看清的变化。比如一个人把车票递到半空，另一人手指松开又停住。用固定双人中景保留两人的距离。若重点是对方没有接票，等手停住再推近。使用[表演和跨镜状态](PRODUCTION_GUIDE.md#表演和跨镜状态)时，将主动作和同步反应分别写在同一拍的 `action` 和 `also`，正文只补镜头、环境和未覆盖的动作条件。
- **MV 呼应镜**。主歌两个人隔窗并肩，尾奏沿用同样的窗框和机位，空出一侧。副歌重拍只给最重要的变化，允许镜头跨过小节。**漫剧反应镜**。从台词里找角色没说出口的意思。嘴上答应，手仍攥着车票。切到听者时保持对视方向、持票手和窗边光向，给观众看清反应的时间。
- **景别节奏**：服务叙事与表演；连续同景别不是自动不合格，每隔若干镜是否改变景别由导演结合构图、声音和节奏判断。

## 剧本到剪辑的创作复核

写剧本、拆镜和返工时使用。总导演在已有剧本和分镜内完成取舍，摄影与独立质检只回传建议。直接续作时只看受影响场次与相邻镜，不要求补录旧项目。

### 四级规则

| 级别 | 怎样处理 | 例子 |
|---|---|---|
| structural_invariant | 可机械验证的矛盾交现有校验处理，修正后重验 | 对白窗超出剪辑范围、必要引用失效 |
| reviewed_invariant | 按现行审核要求查看实际媒体，注明镜号、时间点和所见所闻。遮挡或缺材料时保留未知 | 剪出帧持物、人物身份、口型与声音 |
| craft_default | 作为复看建议，说明叙事理由即可保留，不能自动重抽 | 动作过密、反应时间短、连续等长 |
| taste_option | 按创作者选择执行，不计为缺陷 | 冷暖色调、长镜头、开放式结尾 |

先辨认问题性质。例如有意留白属于审美选择，缺少必需录音仍按现有生产约束处理。创作建议不得改变授权、预算、候选选择、双审或恢复条件。

### 写作与改稿

1. 从确认稿提取不可更改的事实、人物各自知道的信息和首次揭示时间。给每场找出观众进入时的问题、人物采取的行动和离场时的变化。没有变化的场次先检查是否承担必要的节奏或空间交代。
2. 冲突场写清前一个策略为何失效、下一次选择付出什么代价。证据仅支持有限结论时，允许人物误判，但要让观众分清推测与事实。不要用旁白重复画面。氛围片与 MV 沿用情绪、乐句和光线变化，不强加对手或反转。
3. 自拟对白逐句试演，找出试探、隐瞒、拒绝或缓和的具体动作。原作者台词只按委托改动。初稿估时仅用于排练，定镜按实测发声窗和不能重叠的动作安排。超时先调整切点，修改原意时回到剧本确认。

### 分镜与表演

先固定同场人物站位、视线方向、门窗和关键道具。选择观众跟随谁、在哪一刻看清线索，再安排景别。只有信息、注意力或空间关系发生变化时才考虑切换机位。跨轴可先展示走位或用中性镜头交代方向。冻结首帧只呈现起点，不能提前泄露动作结果。

例如林把钥匙藏进右手，梅只听到金属声。观众可以先知道钥匙在哪里，梅仍不知道。

| 镜头 | 观众得到的信息 | 表演与切点 |
|---|---|---|
| 双人中景 | 梅背向桌面，门在画右 | 林伸手，保持两人方位，切在指尖触碰钥匙时 |
| 手部近景 | 钥匙被藏起 | 林右手合拢，金属声出现。只在能确认时记录持物 |
| 梅的反应近景 | 她察觉声音，尚未看到钥匙 | 梅停笔，视线转向声源。不要让她直接说出钥匙的位置 |

同镜反应写入对应动作段的 `also`，单独反应镜使用自己的主动作。同步发生的动作不重复累加时长。剪出帧看不见手时不补造观察；下镜需要看清钥匙时，核对最后可见证据和中间动作。按[表演和跨镜状态](PRODUCTION_GUIDE.md#表演和跨镜状态)处理有因变化。

### 复看与局部返工

先完整观看，再把发现对应到镜号、时间、原始意图和实际证据。对白结束前的反应和下镜承接都可能成立。优先在原有剪辑空间解决；若必须拆镜，先核对新增生成帧、配音窗与相邻镜入态。保留未受影响的候选，按原流程复核受影响的计划。没有母版时只评价分镜可行性。
