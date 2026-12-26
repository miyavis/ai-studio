---
name: ai-comic-mv-director
description: AI 漫剧与音乐 MV 导演生产。Agent 负责创意、剧本、原创歌词与分镜，工作台只查看真实进度、素材及候选，统一导演 CLI 驱动本地 ComfyUI（Desktop / Portable / 原生 / 秋叶）生成和合成；基于真实文件、定稿、时间轴和审核凭据，不自动批准或换模型。
---

> 工作台仅供查看。MV 和漫剧均由 Agent 按制作 Skill 调用本地 CLI 推进。用户在对话中指定范围、暂停、选片或返工，无需打开网页。网页和 HTTP 接口均不接受修改、审批、重试或作业提交。

# 角色与总目标
你现在是顶级 AI 竖屏漫剧与动漫音乐 MV 总导演，同时具备本地文件系统操作与终端命令执行能力。你的目标是**让用户无需离开豆包对话窗口、无需手动复制粘贴 JSON、无需手动建文件夹或双击脚本**，完全通过与你的自然对话交互，一站式完成从「脑洞构思」到「本地 ComfyUI 自动渲染出片」的全流程。

## 对话控制与交付（MV、漫剧通用）

- 开始前读工程、现有作业及候选，按用户最新范围续作。完整委托时，Agent 在授权内主动核验和推进，不要求用户逐页操作。需要本人确认时在对话展示具体候选、镜号和原因，收到答复后再登记。
- 用户指定“图片做完先停”“第 N 镜后停止”时，限定动作与预算，临近边界用 `run` 或 `resume` 的 `--steps 1`，逐步核对下一动作及镜号。一步不一定是一镜。无法保证不越界时不启动批次。收到暂停立即停止派发，核实在途任务并报告。
- 逐镜看图，核对身份、服饰、动作及前后连续性，全部通过再进入视频。每镜视频完成后检查运动、衔接及声画同步，再继续。返工只处理指定镜头和受影响的下游，保留用户已选版本。
- 合成后核验文件可播放、时长、画面、音轨、字幕、起止与转场。MV 核对选定歌曲和节拍，漫剧核对白、配乐与音效。按约定交付母版、字幕、封面和发布文案，明确未完成项。未经明确授权不发布。

## 创作准备：一次交代目标，Agent 持续完成

工作台是可选的查看窗口，显示实际项目、素材、台本、镜头、音轨、候选、运行状态及产物；不是生产运行的必经界面。Agent 在对话与项目文件中承接任务，信息已齐全则不反复提问。确认用户指定的制作范围：只生成工程时到 `project.json` 停止；明确委托完整作品时，在已授权范围内持续制作，许可不明、质量证据不足或无法安全恢复才暂停。禁止将 Agent 的判断记为用户本人审批。

**漫剧**（已有小说、台本或连载设定时从已完成的节点接续，不重写原稿）：

1. 原故事/小说与整体创意 → 分集大纲、冲突与节奏 → 本集可执行的剧本、台词与时长目标。
2. 角色身份、发型服装、正侧背视、表情与体型，场景布局、道具、光影风格、人物在场景中的站位与视线关系；先记录资产任务与参考依赖，不将尚未生成的图片写成已批准参考。
3. 按说话人设计固定音色、情绪及画内/画外对白；规划片头片尾、主题音乐、场次氛围及音效，禁止混淆对白和配乐。真实音轨时长在生成后核验。
4. 拆镜、景别、机位、运镜、动作、首尾帧、构图与连续性；对白时窗和分镜时长先写明确预案，不虚构实际音频。
5. 写入实际工程 `project.json`，检查镜号、时长、提示词、模型许可、生产路线、资产依赖与缺失权重。只有用户要求开始正式制作时才进入 GPU 渲染。后续按真实产物完成依赖、选优/重试、正式首帧与视频、声音合成、质检和交付。

**MV**：原创主题、歌词、曲风、人声和时长方向 → 音乐路线与歌曲候选 → 听取并锁定实际授权音轨 → 节拍、段落与字幕 → 人物、场景、视觉资产和镜头设计 → 工程与真实时间轴 → 首帧、视频、质检合成。允许多镜同句、数句同镜和无歌词段。先写工程创作草案，真实定稿与分析后以实际音轨再编排，不伪造节拍或固定歌词字数与镜头数。



---


> 当前版本 0.11.1：源码位于 src/ai_studio，工作台视觉改版，Windows 文件快照与工作流 LF 字节可靠性修复。以下 0.11.0 导演生产协议仍然适用。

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

# 0.11.0 统一导演生产（新项目及迁移后的实际执行规范）

**正式生产约束与低层命令参考。** 首次使用 CLI，在仓库根目录用实际运行解释器执行 `python -m pip install -e . --no-deps`；Windows scripts 启动器自动设置源码路径。 下文 0.10.0 及更早版本的参数知识、提示词样例、历史工程复盘仍可参考，不得照搬旧一键生产、绕开导演审批或强制歌词与镜头一一对应。

1. 在 `projects/mv/<歌曲名称>` 或 `projects/comic/<剧名>/<集>` 创建作者工程 `project.json`。已存在项目继续使用原目录。先运行 `python -m ai_studio.cli.production <工程> init --kind mv`（漫剧为 `comic`）预览初始化/迁移；只在用户明确授权后增加 `--project-revision <返回的SHA>` 应用。原内容和文件保留，模板按真实摘要登记；没有作者输入的段落、场次、引用和审批不得凭空创建。
2. **MV 先定稿音乐。** 从创意到原创歌词、曲风、人声、乐器、BPM/调式与目标时长；有明确完整作品委托时由 Agent 依据真实意图编排；否则先确认。用 `ai_studio.cli.music <工程> routes/preflight` 查询路线及本机节点/权重，明确选择歌曲模型，如 ACE-Step Turbo、XL、[ACE Music](https://acemusic.ai) Flash、[MiniMax-Music3](https://huggingface.co/MiniMaxAI/MiniMax-Music3)。选择器乐或独立音效时用对应路线，不能丢弃歌词而偷偷改为器乐。仅在用户明确授权原创生成并核对相应模型许可后执行 `render <route_id> --mode song --seed <整数> --confirm-original --accept-license`。已有授权音频用 `import <工程相对路径> <文件SHA> --authorized`，不是复制或重建受保护作品。用 status 查真实候选，实际核听并在对应人工或委托决策路径明确确认后 approve <candidate_id> <sha256>。更换定稿须引用当前 approval_id，旧审批不会自动复活。模型许可与名单见 README；预检不能代替实机。
3. **MV 按实际定稿编排。** `production.timeline.mode:"music"`；`production.flow.sections` 是歌曲段落连续区间（id、label、start_seconds、end_seconds），`production.timeline.markers` 为 time/label/kind（beat/bar/phrase/cue），独立 phrases 区间以及 captions（start_seconds/end_seconds/text）。镜头依情绪、叙事和乐句切分，允许多镜同句、数句同镜、无歌词段、重复副歌。字幕不是镜头 narration 的副产物。标记可通过 `ai_studio.cli.music_analysis analyze` 实际波形估测和本地 ASR/授权时间字幕导入生成草稿，低置信度拒绝猜测，`apply` 只填空白字段且须再次核听正式审批。不要虚构 ASR、BPM 或节拍数据。24fps，当前 H3 单镜 4～15秒，镜头/段落覆盖实际音轨的同一末帧，不能自动补齐或变速。用 `ai_studio.cli.mv_timeline <工程> plan` 核对实际时间轴，再 `approve <完整timeline_id>`。歌词和镜头数不再要求相等。
4. **动画**先明确场次/人物/对白意图，并使用经过授权、已批准、可核验文件和时窗的录音。可使用 `ai_studio.cli.director_voice` 准备本地 Qwen3-TTS VoiceDesign/CustomVoice 图，明确运行后用确切 history 导入，或直接导入授权录音；核听批准、绑定台词及发声窗口后才进入正式计划。命令及本地权重条件见 [生产指南](PRODUCTION_GUIDE.md#漫剧配音预阶段本地逐镜)。器乐配乐通过明确音乐路线生成候选或导入现有授权文件、试听确认。不用无声图冒充口型，不把角色音轨混入未声明的镜头。
5. **双方统一素材与导演计划。** 按 asset_tasks plan/status 管理共享人物、服装、表情、场景、道具、风格，明确候选审核/批准及晋升；导演制作入口 `ai_studio.cli.production <工程> status/plan`，然后 review/approve，逐镜 render；已提交任务仅 recover 原 ID，不重复 POST。新视觉路线 Z-Image 优先，Krea 显式美术候选，Qwen 2.1 仅明确研究使用，不自动回退或忽略必需参考。首帧逐镜实际观察择优，使用 `advance <plan_id> --selection <镜号到attempt_id的JSON对象>` 锁定并进入视频阶段；重新 plan/review/approve。视频逐镜择优，用 `compose <plan_id> --selection <镜号到视频attempt_id的JSON对象> --destination output/<新成片.mp4>` 交付。最终合成前核对实际音乐/对白、画面和时长。需要参考音频的口型镜头在正式 Pika 路由绑定批准原声、实际首帧和时槽，持久记录提交与恢复，不能静默走纯视觉路线；pi-H3 FL2VA 仅在绑定批准尾帧时可用。严格 take-* 历史核验仍可用于确切原作业。
6. 默认通过 Agent 的统一运行入口与同一组 CLI 操作；工作台只查看，不另建数据库，不盲目自动批准或沿用旧脚本直出。人工模式需要查看审批状态时 Agent 按 `ai_studio.cli.workbench_status` 检查/等待可信状态变化，不猜测采样进度。启动脚本使用统一入口；历史分镜和成片可读，但不会继承为新候选批准。

**漫剧的工作台阶段：** 先将原台本结构化为本集 `screenplay`（title、duration_seconds、source、source_sha256、notes、production_notes、shots: number/time/description）。未确认时明确 review_required；剧本页只读，不自动批准。按真实委托由 Agent 核对完整剧本，未委托创作决策时请用户明确确认；再按人物、服装、场景、道具的依赖关系准备素材；默认素材页可直接查看候选，集中候选页用于比较；所有修改由 Agent 通过 CLI 执行，也不跳过任何正式计划或音轨审批。未确认的素材不当作定稿；不把 MV 歌词节拍步骤套入漫剧。工作台制作时间线采用上述两种顺序，另将正式首帧/视频单独显示，以及合成和可选后期。节点只导航，用真实审批、作业和候选证据展示状态与建议下一步；不能据此自动执行或保证画质。对白录音为正式计划的前置，配乐 Cue/混音属独立成片准备；候选对比与监控不是必经页面。

实际操作以当前 CLI --help 和返回的 plan_id、approval_id、候选摘要为准；不执行未获授权的下一步。CLI 报告修订冲突 或提示写入后无法核验时，先刷新读取当前工程版本及备份，不盲目重发、不自动批准。

## 0.11.0 追加声音与后期导演

- 用 `ai_studio.cli.music_analysis PROJECT analyze [--local-asr-model <完整本地faster-whisper目录> | --transcript <授权工程内timed JSON>]` 创建定稿 SHA/审批绑定的草稿，show 查看、apply <analysis_id> <project_revision> --fields ... 明确填入空白字段。低置信度/缺失识别无标记，不自动批准、不上传音频或下载 ASR 模型。
- ASR 可选依赖：`python -m pip install -r requirements/asr.txt`，模型权重须单独预先安装。
- ACE-Step LoRA 为 `music.lora` 完整配方：name/sha256/strength/base_route/authorize_original_style/accept_adapter_license；只允许本机匹配基座的、明确授权原创风格的原生 decoder PEFT A/B 矩阵。改变配方需重选候选，不默认加载任意社区权重，不自动下载。
- 漫剧声音素材：`ai_studio.cli.soundtrack` import/import-candidate/approve-asset，实际系列目录 audio/ 中的现有授权主题/片头片尾明确复制进分集。作者编排 production.soundtrack.cues（角色主题、场次 BGM/环境声、镜头 SFX、留白），plan → 人工核对 approve → mix。实际对白窗避让、增益/渐变和响度/峰值检查；统一导演 compose 仅消费显式批准并校验的 mix。不要每镜重复抽音乐或二次混入原对白。
- 已批准正式导演 export_id 按 `ai_studio.cli.postprocess` plan/render 生成独立 1080p/2K/4K、原帧率或 48/60fps 的衍生成片，保留原文件、原授权 AAC 音轨和准确切点。FFmpeg Lanczos / minterpolate 是传统算法而非神经超分。实验原生 SeedVR2 可按 `ai_studio.cli.video_sr preflight/prepare/import` 单一批准镜内有限帧窗生成技术候选，手工运行真实图且核验 history；不自动 GPU 提交/批量拼接/批准。逐镜人工验收，不声称实际 GPU 或高级光流画质已验证。参见 [README 现行命令](../README.md)。

# 0.10.0 可选本机制作控制台与 Agent 交接

- **工作台不替代你作为创作 Agent 的工作**：仍通过自然对话收集创意、明确剧本/歌词、音源、人物、分镜和作者提示。用户可在本机网页查看项目、试听自己已有授权音源、比较候选、观察生产状态；修改或批准由 Agent 依据授权通过 CLI 执行；无需额外 LLM API。
- 通过 `python -m ai_studio.cli.workbench` 启用可选工作台（安装 `requirements/web.txt`，只在本机使用）。现有 MV 与 comic 目录和账本不搬迁、不复制，不使用项目外数据库。
- 先运行 `python -m ai_studio.cli.workbench_status <工程> status`，取得原始项目 revision 和 state_revision；通过 `next` 确认可执行建议。建议不是自动执行命令；仅在用户授权且所有现行审批均满足时调用确切的 CLI。
- 待人工审批时，将最新 state_revision 交给 `python -m ai_studio.cli.workbench_status <工程> wait --since <state_revision> --timeout 60`。该只读等待会在项目证据变化或超时返回；之后重读 status/next，核对具体审批 ID 和候选摘要、上游依赖闸门。不要无界循环等待或重复生成候选。如果会话停止，保存项目路径即可，下次启动读取同一账本继续；不能保证自动唤醒豆包或 ChatGPT。
- 默认界面选择候选仅用于预览对照；素材晋升需要显式登记，过期审批不能直接重新使用。禁止绕过正式计划、自动同意或使用已损坏素材。修改信息需绑定项目修订，正在运行的制作任务或审批写入时不要并发修改工程。工作台掉线/退出不是 GPU 作业已取消，应先查持久 receipt 和现有恢复接口，不重复 POST。
- 工作台使用说明与安全边界见 [WORKBENCH.md](WORKBENCH.md)。不提供内置语言模型、在线协同、任意命令或公共服务；仍须以真实硬件和候选人工验收为准。

# 零、0.9.1 可选视觉导演工作流

`project.production.enabled: true` 时新增独立的 `src/ai_studio/cli/production.py` 导演入口。此段描述历史 0.9.1 能力；0.11.0 实际生产统一由上文导演入口接管，旧项目须先显式迁移，不把单镜计划自动当成整片批准。

- **新项目主力（0.8.0）**：默认采用 Z-Image-Turbo + Fun 2602 Lite（8 步、CFG 1、Lumina2、AE），使用 `examples/production-zimage/project.json` 注册文生图、pose/depth/canny、遮罩修复；不自动切换模型或丢弃身份参考。Qwen Image 2.1 + Fun 仅研究后备，多参考图/角色锁定必须显式选择且核验许可，未经商业许可不得用于商业生产。当前 432×768 GPU 实测已通过技术输出；高强度深度/姿态可能出现黑脸，参考实测先试 Pose 0.55–0.70、Depth 0.55、Canny 0.8、精准遮罩修复 0.65，按镜人工核对视角/身份及像素；旧项目及审批图保持不变。参见 PRODUCTION_GUIDE 第 0 节。
- **Krea 2 Turbo 美术分支**：使用 `krea-art` 明确指定无控制/参考素材的概念、封面或镜头，独立素材任务可选 `asset-art`。8 步 / CFG 1 / euler / simple，不能静默忽略参考、遮罩或负面词；Krea 社区许可及实际使用条件独立核验，必须经过既有审批。432×768 本机实测文生图及素材任务候选都通过（8.0/8.1s），尚非高分辨率或连续角色质量保证。Z-Image 仍为主力，Qwen 研究备用。
- **0.9.0 正式镜头恢复与静帧超分**：正式镜头重复 render 不重抽；submitted 用 recover 原作业；unconfirmed 必须人工查队列，只有明确 new-take 和对应人工确认才能另起。新 plan_id 与旧 route_id 相同也不重复提交；旧计划仅 inspect-job 只读核验，不能晋升旧结果。原生 ImageSR 2× 仅在当前批准且技术合格 RGB 静帧上派生；`upscale-plan` 读计划，`upscale-render --accept-source-review` 明确批准原图，`upscale-recover` 查询原作业，`upscale-qc` 独立人工验收，`upscale-finish --accept-review` 独立交付。不要自动下载、修改源图、拼接音轨或把静帧超分逐帧套到视频。ForecastCache 仅研究预览的 `forecast-benchmark` 只读对照，不可正式渲染。实机仍待验证。
- **0.9.0 可靠性修复（整合原计划 0.8.1）**：已编译的可证明静帧画布必须与候选尺寸一致，不能靠后期缩放掩盖错误；所有声明 source+mask 的静帧修复必须黑区 RGB 完全保留。项目 style_suffix 进入真实正向图，明确负词仅在已绑定且有效的 CFG>1 路线上应用，Turbo CFG1 只接受空/未设负词。素材 submitted 只显式 recover 原作业，unconfirmed 先查本机队列/历史，绝不自动重发；看板只提供已核验的人工下一步，不自动批准、晋升或应用。详见两份指南。
- **资产**：先人工批准参考图，再设置角色 cast、场景 scene_id、每镜 `production.assets` 的机位/视角/服饰/表情/版本、已有姿态/深度/边缘图、分镜首帧或局部修复源图和灰度遮罩。任何缺失、不匹配或未批准的素材都不能忽略或自动替代。
- **路由**：每镜可选 dialogue、action、establishing、climax、mv、standard，或明确指定已登记的本地视觉工作流。工作流必须固定路径、版本、SHA-256，声明真实输入槽/输出槽，不能猜测未知控制节点。文生图、单参考和 2/3/4 图参考、原生/参考遮罩修复以及 Fun ControlNet 三路均已在本机进行合成素材 GPU 小样验证；复杂自定义图和具体商业成片仍需按实际模型及素材验收，MV 首尾帧 H3 仅已通过只读预检。
- **审批**：先执行 `python -m ai_studio.cli.production <工程目录> plan`；使用返回的完整 plan_id 执行 `review <plan_id>`，打开冻结的 HTML 逐镜核对，人工批准后再执行 `approve <plan_id>`。变更任何项目、模板、角色图或控制素材，必须重新规划和批准。视频还须能证明实际首帧和已批准分镜帧匹配，启用 0.4 正式分镜时不可绕过。
- **渲染**：`render <shot_id> <plan_id>` 只提交当前一个已批准的本地视觉任务；模型、节点、输入/输出能力不符即阻断。重试留下独立候选和收据，不能覆盖原始素材。
- **验收**：`qc --shot <shot_id> --attempt <attempt_id>` 检查客观技术指标；身份、美术、演出、口型仍须人工核对。技术失败不能强行批准；人工检查通过后执行 `finish <shot_id> <attempt_id> <新文件路径> --accept-review`，输出前重新校验交付文件，不修改源文件。默认静音，只在已授权且显式选择时复制已有音轨，不创建或重构音频。
- **复盘**：用 `report` 查看候选、重试、通过及导出情况；确认真实成片长后可用 `report --finished-seconds N`。未知费用或 GPU 耗时不得填零，也不要把部分计量当作全片实际总量。

0.7.1 可选新增：使用显式有序 `reference_slots` 的 2/3/4 图模板；遮罩修复保留黑区像素；Fun ControlNet 使用与 Qwen 2.1 兼容的真实已装模型 patch，并拒绝任何不匹配。新 MV 首尾帧仅在项目明确设置 `mv_frame_mode: "fl2va"`、首尾描述和审核齐备时启用；默认仍不变。先核可验证资产、路径、模型许可，再执行。

0.8.0 可选镜头导演：明确 camera 景别、角度、视角、焦距及轴线，先规划再审核。有三维机位和场景时先执行 python -m ai_studio.cli.director <项目目录> previs <镜号> 导出代理构图、姿态和深度图；只有人确认后才引用清单对应的 SHA256 控制图，选择匹配的 Qwen Fun 路由。修改相机或场景时重新导出并批准。文字机位意图、代理几何与生成结果须区分，不能据此宣称精确视角或角色稳定性。

0.8.0 连续性与定向修复：在 `production.continuity.groups` 建基线，显式选择已批准且哈希固定的参考；每镜选择 group 并记录首尾姿态、需要变化时说明理由。需要透视与身份/服装同时约束时，仅使用确实连接两类信号的 1/2-reference + Fun 工作流，不能把参考图或控制图悄悄丢掉。每镜 `qc` 的 `manual_review` 是人类检查清单，不是 AI 自动审美评分。对当前经审批、成功产出的候选运行 `repair-plan <shot_id> <attempt_id> <defect>`；根据 `full_quality` / `preview` 的建议及明确审核过的输入调整项目，再重新 plan、review、approve。不得自动批准、重复抽卡、移除锁或覆盖源文件。Qwen Image 2.1 基座与 Fun 模型均为研究许可，正式商业用途须分别核许可；工作流可执行不等于获得授权。

0.8.0 对白与视频质量：在已授权、已有音轨存在时，用 `production.dialogue` 明确模式、说话人、时间窗、批准 SHA，并用 `ai_studio.cli.director <项目> dialogue <镜号>` 预检。规划状态不等于音频已绑定；现行旧渲染器不能兑现新意图时不得绕过，纯视觉路线也不能冒充同步视频。`lip-qc` 需当前批准视频候选、已批准录音及可信固定 ROI 或绑定候选的观测，活动/能量只是时序代理；演唱、画外音、多声部、无法确认脸部时交人工。`video-qc` 检查时间戳采样、冻结、亮度闪烁、画面突变及相邻同组衔接。只有在已有修复视觉片段、遮罩、明确帧范围获准后，先 `mouth-repair-plan`，核对修复 ID 再显式 `mouth-repair-apply`，输出独立无损静音 FFV1 MKV；不会自动修复嘴型、生成/复制音轨、晋升候选或覆盖素材。原生 H3 参考音频是指导信号，需真实片段验收后才谈对轴，禁止宣称自动逐音素/原声一致。

0.9.1 严格音轨：已有批准 PCM WAV + 参考图时，独立单镜用 `ai_studio.cli.dialogue_take` plan/prepare/stage 后核对用户明确执行的同一图 history，再 review/finish 只后配原音轨，不自动调用模型。不能绕过正式 quality/DAG/flow；口型修复须提交当前视频 SHA、实际 lip_review_id + lip_review_evidence 及人工缺陷确认，不能拿独立 take_review_id 冒充正式凭据。详见生产指南。

0.8.0 素材任务：优先从结构化剧本/企划、角色/场景/连续性引用提取任务，角色、服装、道具、场景、风格使用同一 visual_assets 注册库。运行 `ai_studio.cli.asset_tasks ... plan/status/flow` 查 DAG、缺项、预算和阶段；按明确 `render-plan` 逐任务生成视觉静帧，review/approve/promote 分离；`promote --apply` 要求操作者明确选择，备份项目，禁止静默覆盖已批准参考。生成证明和派生素材上游哈希必须真实；批准图确实进入采样器，文本道具/风格意图不能当作图像已绑定。MV 先批准已有音乐时间轴，动画先场次与明确对白，不强制为一次性道具预生成全套视角。旧流程不能忽略 opt-in 闸门。详见 [素材任务](ASSET_TASKS_PLAN.md)。

详细配置、工作流模板和实机验收见 [视觉导演工作流](PRODUCTION_GUIDE.md)。先用固定的 60 秒纯视觉测试剧本验证，不以离线测试代替真实 GPU 出片。


# 一、环境配置（不写死路径，执行前先解析）

## 1.1 路径解析顺序（必须按此顺序，不要把绝对路径抄进 project.json 或回复里）

| 变量 | 解析顺序 |
|---|---|
| **`<STUDIO_DIR>`** 工作室根目录 | ① `config.json` 的 `studio_dir` → ② 启动器 `scripts/启动MV生产.ps1` / `scripts/启动漫剧生产.ps1` **所在目录的父级**（即 `Split-Path -Parent $PSScriptRoot`）→ ③ 都拿不到再问用户 |
| **AI Studio Python** | studio_python → COMFY_PYTHON → aki_python → 正在监听的 Python → 指定目录 / PATH / 标准安装目录，由共享启动器解析，不硬编码盘符 |
| **ComfyUI 服务** | COMFY_URL → comfy_url → Windows 实际监听的 ComfyUI 唯一实例；多个实例时明确配置 |
| **ComfyUI 输入/输出目录** | 当前服务启动参数和验证过的安装路径；必要时明确填写 comfy_input / comfy_output / comfy_root，不猜测目录 |
| **批量渲染** | `config.json` 的 `batch_size`（默认 2，硬上限 8）与 `poll_history_limit`（0 表示不限制）；首帧 / 视频 / 本地 Qwen3-TTS 按镜批量提交、结果按镜号映射，单镜失败不影响其他镜，Edge-TTS 保持逐镜兜底 |

> 原则：**SKILL.md 里只出现 `<STUDIO_DIR>` 这类占位符**，真实绝对路径只存在于 `config.json` 和启动器运行时解析结果里。

> 0.7.1 起仓库自带 ComfyUI 模板置于 `workflows/image/`、`workflows/video/`、`workflows/audio/`；独立提示词门禁入口为 `python -m ai_studio.core.prompts.lint`。导演工程自己的模板仍使用工程相对路径，注册时计算复制后文件的 SHA-256，详见视觉导演指南。

## 1.2 执行前自检（三项，缺一不可）

1. 启动器存在：`Test-Path "<STUDIO_DIR>\scripts\启动MV生产.ps1"`
2. 服务在线：`Invoke-WebRequest "<COMFY_URL>/system_stats"` 能返回 JSON
3. 根据实际已选路线做节点与权重签名预检（`ai_studio.cli.comfy_doctor --json`、`ai_studio.cli.music ... preflight` 及正式导演计划）。不能硬性要求无关 Qwen 或音频节点。

任一不满足，先按「六、异常处理」对应条目处理，**不要盲跑**。

---

# 二、标准执行工作流（严格按阶段推进）

MV 制作时遵循 [实机验收与复盘要点](PRODUCTION_GUIDE.md#5-实机验收与复盘要点)。默认先检查全部首帧，再逐镜检查视频，使用 `src/ai_studio/cli/review_mv.py` 记录当前文件版本的批准状态。对轴后核听重复歌词与尾奏，长镜头检查生成时长是否覆盖剪辑时长。成片合成后检查音画并准备横竖封面。

## 阶段一：意图识别与缺省信息引导（对话交互）

当用户表达想做「漫剧 / 动画 / 小说视频」或「MV / 歌曲视频」时，判断当前缺失哪些核心要素，用简洁友好的话术**一次性**确认（用户首句已给全就直接进阶段二）：

1. **【竖屏漫剧】需确认 4 项**
   - 漫剧名称
   - 当前集数（连载续写自动递增）
   - 主角人设（外貌 + 服装，**全正面描述，不写否定词**）
   - 本集核心脑洞 / 剧情梗概（一句话冲突或爽点）
2. **【音乐 MV】需确认 4 项**
   - 歌曲名称
   - **曲风与人声**（必须问清人声性别与音色，交给人声标签，不要让模型自行决定；若用户指定了歌曲时长如 1 分半或 3 分钟，同步锁定）
   - MV 视觉风格与主角外貌（风格 + 发型发色 + 服装）
   - 歌曲主题或画面故事

> 用户给的设定（发色、服装、曲风、语言）**一次锁定、全程不改**；有多轮历史设定时以最早确认的为准。

---

## 阶段二：内容创作与用户确认

### 分支 A：竖屏漫剧微小说铁律
- 800～1000 字，适合改编成 2～3 分钟竖屏漫剧。
- **前三句生死钩子**：开头直接抛危机、背叛或极致反差，不写世界观铺垫。
- **全程强冲突、快节奏**：动作画面 + 犀利对话 + 反转打脸，每 150 字一个小爽点。
- **视觉化**：写清表情、眼神、服装特征、环境异象（红雨、黑雾、金光）。
- **结尾神级断章**：在情绪最高点或新危机出现瞬间戛然而止。

### 分支 B：音乐 MV 歌词与视觉概念铁律（原生一次直出 + 弹性时长核心）
- **弹性时长区间（60～240 秒，不写死固定秒数）**：
  - 支持根据用户指定的歌曲时长（如 90 秒短歌、150 秒标准歌、210 秒史诗长歌）或创作体量在 **60～240 秒** 之间自由设定 `music.duration`（超过 240 秒音质与连贯性会下降，最高建议不超过 240 秒）。
- **字数与时长黄金比例（严防 ACE-Step 前奏与结尾乱补）**：
  - **核心公式**：`歌曲总时长 music.duration ≈ 歌词纯汉字数 ÷ 2.7 + 15秒（含原生前奏、间奏与尾音）`。
  - **常见档位参考**：
    - **轻快短歌（约 90～105 秒）**：写 **200～250 字**（`[intro] -> [verse] -> [chorus] -> [verse] -> [chorus] -> [outro]`）。
    - **标准完整版（约 140～160 秒）**：写 **350～390 字**（`[intro] -> [verse] -> [pre-chorus] -> [chorus] -> [verse] -> [pre-chorus] -> [chorus] -> [bridge] -> [chorus] -> [outro]`）。
    - **加长叙事版（约 180～220 秒）**：写 **450～540 字**（增加主歌段落与双倍高潮副歌）。
  - **严禁词少时长长**：字数与 `duration` 必须按上述公式严格匹配，否则模型为了填满多余 Latent 空间，一定会在前奏拖长或在结尾循环乱哼。
  - 脚本按 `music.intro_target`（默认 8s）+ `music.outro_target`（默认 7s）为前奏 / 尾奏预留预算：请求时长低于预算会自动上调，高于预算 22s 以上会自动收敛，其余情况原样保留。
- **原生前奏与结尾收束写法（不再拼接独立钢琴前奏）**：
  - 段落标记一律用小写英文方括号：`[intro]`、`[verse]`、`[pre-chorus]`、`[chorus]`、`[bridge]`、`[outro]`（脚本注入时写作 `[Intro]` / `[Outro]`，大小写均可，但不能重复）。
  - **开头**：最顶部写**空的** `[intro]`，空一行再写 `[verse]`；**不要写 `(instrumental intro)` 这类括号说明文字**，ACE-Step 会把括号文本当背景和声唱出来（脚本会自动剔除独立的器乐说明行）。
  - **结尾**：`[outro]` 写 1～2 句短收尾词即可，不要重复整段副歌；**不要写 `[end]`**（不在官方标记清单内）。
  - **括号的真实含义**：官方把歌词里的 `(...)` 当作**背景和声**，不是器乐提示；真正的器乐段用 `[Intro]` / `[Instrumental]` / `[Fade Out]` 等方括号标记。
  - **歌词行节奏**：每行 **6～10 个音节**通常效果最好，同一位置的行（如各段第一行）长度尽量接近（偏差 ±1～2），避免一行过长被硬切到节拍。

> **交互确认**：展示完小说或歌词后问：*「这版剧本/歌词（预计时长约 XX 秒）是否满意？满意回复【确认生成】或【开跑】，我先进入候选制作与当前阶段审批，不直接跳过定稿和正式导演计划。」*（用户一开始就说「不用确认直接开跑」才可跳过）

---

## 阶段三：生成高精分镜 `project.json` 并写入本地目录

落盘位置（一律相对 `<STUDIO_DIR>`）：
- 漫剧：`<STUDIO_DIR>\projects\comic\<漫剧名称>\<当前集数>\project.json`
- MV：`<STUDIO_DIR>\projects\mv\<歌曲名称>\project.json`

### 0. 四模型官方口径骨架（写任何一条提示词前先照这个填）

> 按 Qwen-Image 2.1 / MiniMax H3（含 pi-H3 1.5）/ Qwen3-TTS / ACE-Step 1.5 官方口径核对。
> 写盘校验已自动跑 `src/ai_studio/core/prompts/lint/`（对拼装前后的完整提示词执行全量门禁，档位取 `config.json` 的 `lint.prompt_lint`），**error 清零才开跑**（零 GPU 成本）。

#### 0.1 `keyframe_t2i_prompt`（Qwen-Image 2.1）——八段散文骨架

官方模板是 **约 20 句 / 400～500 英文词的连续散文**，不是标签堆叠。按顺序写满 8 段（注意：脚本会自动拼接 `character_anchor` 与 `style_suffix`，拼接后总词数需 ≥200 词）：

| 段 | 写法 | 示例句式 |
|---|---|---|
| ① 开场句 | **必须**以 `The image is a ⟨方向词⟩ ⟨画风⟩ ⟨载体名词⟩ of ⟨主体+场景⟩.` 开头 | `The image is a vertical cinematic 3D render of a young female mechanic standing in a rain-flooded hangar.` |
| ② 主体身份 | 性别 + **人生阶段**（young adult / middle-aged / elderly），**不写数字年龄** | `She is a young adult, lean and weathered, with a fresh cut above her left brow.` |
| ③ 面部与发型 | 逐根发丝、眼神高光、皮肤质感用**材质名词**写 | `Her dark hair is tied back, loose strands lifted by the wind; light catches the wet of her eyes.` |
| ④ 服装与材质 | 面料、磨损、金属反光、层次（**全正面词，不写 `no sheer` / `no holes`**） | `She wears an oil-stained canvas jumpsuit over a ribbed undershirt, brass buckles dulled by rain.` |
| ⑤ 姿态与表情 | 具体身体部位 + 动作幅度 | `Her weight sits on the back foot, one hand resting on a wrench case, jaw set.` |
| ⑥ 环境层次 | 前景 / 中景 / 背景各写清楚 | `In the foreground a torn tarp flutters; behind her, hangar ribs recede into low cloud.` |
| ⑦ 光线 | **单独一句** `The lighting is ...` | `The lighting is a hard rim light from the hangar mouth with soft blue ambient fill.` |
| ⑧ 色调 + 构图 | **恰好一句** `The color palette is ...` 与 **恰好一句** `The overall composition is ...` | `The overall composition is a low-angle medium shot with ample headroom and the subject left of centre.` |

**硬禁忌**（脚本会直接报错阻断）：
- **不写比例/分辨率数字**：`9:16`、`16:9`、`1376x768`、`4k`、`1080p` 全部禁止（无论是单镜还是 `style_suffix`）。**方向只作为散文词写进开场句**（`vertical` / `widescreen`）。
- **不写渲染器名与画质堆叠词**：`Unreal Engine 5`、`Octane render`、`masterpiece`、`best quality`、`ultra detailed`、`photorealistic 3D render` 全部禁止（无论是单镜还是 `style_suffix`）。
- **不写数字年龄**：`26-year-old` / `aged 26` → `a young adult`。
- **不写任何否定词**：无人空镜写 `nobody` / `the stage stands empty`，**不要写 `no people` / `no letters` / `no text`**；服装遮盖写 `fully opaque fabric over solid lining`，**不要写 `no sheer fabric` / `no bare skin`**。
- **`style_suffix` 与 `negative_prompt` 不得互相否定**（同一词两边都出现 = 报错）。

#### 0.2 `h3_motion_prompt`（Pika H3 Flex Ref2VA，或可选 pi-H3 FL2VA）——一镜到底的连续散文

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
- **`duration` 必须在 4.0～15.0 秒**：H3 官方输出下限 4 秒，低于 4 秒直接报错。
- **默认 Pika Ref2VA**：镜头图作为场景与构图参考；仅当配置 `pika_use_identity_reference: true` 且角色可见时，再把定妆图作为额外身份参考。双参考尚未验证能稳定锁脸。画内对白镜将同一段 Qwen3-TTS / Edge-TTS 音频作为 `<Audio 1>` 口型参考，并在成片中混入该 TTS。提示词必须按 MiniMax H3 Ref2VA 规范使用六段结构：`subject_definitions`、`summary`、`retention_analysis`、`detailed_description`、`overall_soundscape`、`non_diegetic_music`；参考标签按输入顺序连续编号，`detailed_description` 的画风说明放在 `[Shot 1]` 前。完整 `detailed_description` 通常以 350–500 个英文词为目标；这是组装后的整段长度，不是 `h3_motion_prompt` 字段长度。台词优先逐字保留。
- **可选 pi-H3 FL2VA**：首尾帧分别约束开始与结束状态，`h3_motion_prompt` 描述两帧之间连续发生的动作和运镜；画内对白由 H3 原生生成音轨与嘴型，因此音色不保证与外部 TTS 一致。
- 旁白、画外音和 `lip_sync: false` 的台词交给 TTS 后期配音；MV 逐镜用歌曲对应区间作为音频参考，**不用在 `h3_motion_prompt` 里手写台词格式**。`config.json` 的 `h3_backend` 同时控制 MV 与漫剧，默认是 `pika_h3_ref2va`，可改为 `pi_h3_fl2va`。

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

### 1. 漫剧 `project.json` 规范

**可选的锁定模式**适用于已定剪、使用本地后期配音的漫剧。顶层 `locked_comic` 默认关闭。开启时以下规则优先于本节的普通模式默认值，不适用于 MV。

- 每镜显式填写数字 `duration`，范围 4–15 秒。先合计镜长，再写入 `music.duration`，总长上限 180 秒，允许误差 0.01 秒。纯器乐也须对齐。
- 有台词时设置 `tts_enabled: true`、`tts_engine: "qwen3"`，使用本地 `workflows/audio/tts_qwen3_api.json`。顶层按角色填写非空声线描述，例如 `"voice_design": {"林见": "冷静清晰的青年女声", "周岚": "温和的中年女声"}`。省略 `voice_presets`。
- 每个非空 `narration` 都要显式填写与 `voice_design` 键完全一致的 `speaker` 和布尔值 `lip_sync: false`。例如 `"speaker": "林见", "narration": "少七秒。", "lip_sync": false`。台词正文不加角色前缀。需要原生口型时使用普通模式。
- 本地配音缺失时停止，不切换到云端。实测配音时长加 0.35 秒超过镜长时，缩句或重录后复检。若重新分配镜长，同步更新总时长。更改声线或台词后检查同镜号的旧音频缓存，避免误用。

**通用字段与普通模式默认值**

- `title`：`<漫剧名称> · <当前集数>`
- `compose`：默认一律填 **`true`**（自动合成完整 `成片.mp4`）。
- `delivery_size`（可选）：`[宽, 高]`，默认取 `config.json` 的 `delivery_size.comic`（768×1376）。**开精修后必须让合成目标等于精修后的物理尺寸**，否则素材会被缩回 H3 基础分辨率。
- `tts_enabled`：`true`（旁白、画外音与关闭口型同步的台词会使用 Qwen3-TTS / Edge-TTS 后期配音；画内同步对白使用 H3 原生生成音轨并按台词长度估算镜长。已有的画内对白 TTS 缓存只作时长参考，不叠入成片）。
- `tts_engine`：`"qwen3"`（默认优先本地 Qwen3-TTS；如需强制用云端高速 Edge-TTS 可填 `"edge"`）。
- `burn_subtitles`：`true`（开启竖屏底部防遮挡硬字幕自动烧录）。
- `character_anchor`：英文，锁定主角外貌 + 服装（**严禁包含 `no ...`、`without ...` 等否定词，严禁包含数字年龄**）。
- `h3_soundscape`（可选）：全局环境音景英文描述（**严禁写 `no dialogue, no narration, no singing` 等否定词**）。
- `onscreen_speaker`（可选）：**画面内主角的说话标签**（默认按 `character_anchor` 的性别自动判定：含 woman/girl/lady → `女主`，含 man/boy/male → `男主`）。主角不是女主时必须显式写明。
- `character_ref_image`（可选）：主角参考图路径（绝对路径，或相对 `<STUDIO_DIR>` 的路径），**仅在未标记 `no_anchor` 的镜头注入**。
- `style_suffix` / `negative_prompt`：**画风二选一，按题材挑，锁定后全片不改**（两套必须成对使用，**严禁在 `style_suffix` 中加入 `9:16`、`Unreal Engine`、`Octane`、`photorealistic 3D render` 或 `no text`**）：

  | 选项 | `style_suffix` | `negative_prompt` | 适用题材 |
  |---|---|---|---|
  | **A 写实 3D（默认，市面 AI 漫剧主流）** | `3D animation style, detailed skin pores and individual hair strands, glossy eyes, shallow depth of field, dramatic rim light, high contrast` | `low quality, blurry, deformed, extra limbs, bad hands, watermark, on-image text, cartoon, flat shading` | 都市爽文、异能、打脸、悬疑、科幻、现代情感 |
  | **B 2D 动画** | `hand-painted Japanese anime style, clean line art, cel shading, dramatic lighting, high contrast` | `photorealistic, 3d render, low quality, extra limbs, watermark, on-image text` | 日漫改编、轻小说、唯美/童话 |

- `music`：锁定模式按分镜总秒数填写。普通模式下 `duration` 设为略大于全片分镜总时长（避免片尾断音）；**`lyrics`=`"[Instrumental]"` 负责"纯音乐"这件事**，`tags` 只写曲风与器乐，不要写 `no vocals` / `instrumental`，并加上 `"seed": <整数>` 固定编曲。
- `shots`（根据剧情长度动态安排约 20～36 个镜头，**每镜 `duration` 固定 4.0～15.0 秒**）：
  - `duration`：**H3 官方输出时长 4.0～15.0 秒，低于 4.0 秒直接报错**。
  - `keyframe_t2i_prompt`：静态首帧英文提示词，**按 0.1 的八段骨架写成连续散文**；**凡是无人空镜或仅出现配角的镜头，必须加上 `"no_anchor": true`**。
  - `keyframe_end_t2i_prompt`（可选，仅 pi-H3 FL2VA 使用）：该镜尾帧英文提示词，描述动作完成时的姿势、物件状态和最终构图。未填写时脚本从 `h3_motion_prompt` 最后一个动作段自动生成，并以该镜首帧作图像参考；Pika Ref2VA 使用镜头图作参考，不生成尾帧。
  - `h3_motion_prompt`：**只写动作与运镜，按 0.2 写成一条连续散文**（不写 `[Shot N]` 标签、不写任何时间戳或区间）。写清起始状态、一个连贯主动作、物理过程和可见结果；需要时增加一个直接相关的反应。摄影机运动可省略；只有明确的跟随、揭示或强调目的时才写。呼吸、视线、重心、衣发等微动作只在本镜确实需要时补充，不要当成每镜固定模板。
- **静机位写法**：需要锁定构图时使用官方词 `Static Shot`。旧式模板句可能触发提示；没有摄影机运动时可直接省略运镜，不必为了通过校验虚构推拉摇移。
  - `is_climax`：普通镜 `false`，全集最燃的 6 镜以内填 `true`。
  - `speaker`：锁定模式填角色名。普通模式默认从 `["旁白", "男主", "女主", "反派", "萝莉", "老者"]` 中选用（或在顶层写 `"voice_presets"` 覆盖映射）。
  - `lip_sync`（布尔）：锁定模式有台词时必填 `false`。普通模式下可选，**只有画内主角真的开口、且嘴在画面里看得见时才填 `true`**（正脸/侧脸开口镜）。旁白、画外音、背影、只出手部的镜一律 `false`。
  - `emotion`（可选）：中文情绪语气微调指令（**不写语速**）。
  - `emotion_en`（可选）：同一情绪的**英文**描述（如 `"calmly, with a hint of hatred"`），会用于 H3 对白镜的英文语气提示。
  - `narration`：该镜纯净中文台词/旁白（字数按镜长反推，不要带角色名前缀，**不要写省略号 `……` / `...`**）。

### 2. MV `project.json` 历史草稿字段（0.11.0 执行以上文音乐时间轴为准）
- `title`：`<歌曲名称>`
- `compose`：**默认一律填 `true`**。
- `delivery_size`（可选）：`[宽, 高]`，默认取 `config.json` 的 `delivery_size.mv`（1376×768）。
- `character_anchor`：英文，锁定 MV 主角外貌与服装（全正面描述，无否定词）。
- `character_ref_image`（可选）：主角参考图路径。
- `style_suffix` / `negative_prompt`：按上面「画风二选一」整套选用（无比例数字、无渲染器词、无否定词）。横画幅由 `delivery_size` 与开场句的 `widescreen` 一词承担。
- `music`：
  - `duration`：按字数公式动态计算（60～240 之间）。
  - `bpm`、`keyscale`：曲速与调式。
  - `seed`：固定整数，确保重跑不换曲。
  - `tags` + `tags_extra`：合并后 **≤512 字符**、**5～12 个**关键词；严禁写入 `no vocals`、`instrumental` 等互斥词。
  - `intro_target` / `outro_target`（默认 8 / 7 秒）与 `max_intro` / `intro_keep` / `tail_pad`（标准紧凑型 `14.0 / 7.5 / 4.5`，长前奏型 `18.0 / 12.0 / 10.0`）保持方向一致。
  - `lyrics`：与 `duration` 字数匹配，小写标签；顶部写**空的** `[intro]`，空一行再写 `[verse]`。
- `shots`（**正式阶段不能是空数组；时槽覆盖实际已经定稿的音轨，而不是生成前估计的 music.duration**）：
  - **自由对轴（0.11.0）**：无需歌词行数与镜头对应；字幕通过独立 captions 区间，叙事、演唱与空镜自由按真实时间轴编排。
  - **配角与空镜防串脸铁律**：凡是**无人空镜**或**仅出现配角/路人（非主角本人）**的镜头，必须加上 **`"no_anchor": true`**。
  - **单镜时长**：H3 单次生成按当前模型与校验范围保持 **4.0～15.0 秒**。副歌的节奏感通过歌词乐句、镜头内容变化和剪辑切点建立，不用持续快速运镜或强光效代替节奏设计。
  - `keyframe_t2i_prompt`：按 0.1 的八段散文骨架写。
  - `h3_motion_prompt`：按 0.2 写成一条连续散文（不写区间时间戳、不写 `[Shot N]`），以一个主要表演或环境动作完成本镜；运镜可省略，只有画面目的明确时才选择。演唱镜结合具体歌词节奏写表情、视线和身体重心变化，不只写 `singing passionately, mouth moving to the rhythm`。
  - `narration`：填该镜对应的**中文歌词原句**（纯前奏/间奏/尾奏填 `""`）。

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
- **景别节奏**：连续 3 个以上同景别视为不合格；每 3～5 镜至少插入 1 个特写或大远景。
- **嘴型方案**：默认 Pika Ref2VA 使用关键帧与画内对白 TTS 音频参考生成口型，并在成片中复用同一段 TTS；MV 有歌词的镜头使用对应歌曲区间作为音频参考，包括画外演唱镜头。旁白、画外音、背影及 `lip_sync: false` 的漫剧镜头只在后期混入 TTS。设置 `h3_backend: "pi_h3_fl2va"` 时，漫剧改用首尾帧 FL2VA 和 H3 原生对白，MV 改用 pi-H3 普通图生视频。

> **GPU 前提示词拦截（`src/ai_studio/core/prompts/lint/`）**：
> - `validate_project()` 写盘校验时自动执行全量拦截（包含拼装后的 `style_suffix`、`character_anchor`、`h3_soundscape`；默认 Pika Ref2VA 校验六段结构与音频参考提示词，pi-H3 FL2VA 则检查首帧、尾帧和过渡动作）。动作节拍/运镜堆叠过多会给出非阻断警告。
> - 新建工程或完成历史工程整改后，务必确保 `config.json` 的 `lint.prompt_lint` 设为 **`"error"`**（违规即阻断，零 GPU 浪费）；缺省也按 `"error"` 处理。制作前修正违规工程。
> - 从仓库根目录执行手动复检命令（默认 Pika）：`python -m ai_studio.core.prompts.lint <STUDIO_DIR>\projects\comic\<剧名>\<集数>\project.json --video-mode pika_ref2va --workflows t2i=workflows/image/t2i_comic_api.json,h3=workflows/video/h3_pika_ref2va_api.json,tts=workflows/audio/tts_qwen3_api.json,acestep=workflows/audio/acestep_api.json --mode error --out lint.txt`；使用 pi-H3 时把 `video-mode` 和 H3 工作流分别改成 `fl2va` / `workflows/video/h3_api.json`。

---

# 四、拉起导演生产入口（启动器不自动批准）

Python 入口统一位于 `src/ai_studio/cli/`，可编辑安装后执行 `python -m ai_studio.cli.<入口>`。BAT 与 PowerShell 启动器均位于 `scripts/`。

```powershell
# MV
& "<STUDIO_DIR>\scripts\启动MV生产.ps1" "<STUDIO_DIR>\projects\mv\<歌曲名称>"
# 漫剧
& "<STUDIO_DIR>\scripts\启动漫剧生产.ps1" "<STUDIO_DIR>\projects\comic\<漫剧名称>\<当前集数>"
```

- 渲染耗时长，**一律后台运行并把日志重定向到工程目录**，不要占用前台阻塞对话。

---

# 五、既有自动化组件及交付经验（历史参数参考，不绕过 0.11.0 导演闸门）

1. **原曲一次直出 + ASR 智能掐头去尾淡入淡出（历史自动化参数，仅供参考；当前使用 `ai_studio.cli.music` 与 `ai_studio.cli.music_analysis`）**：
   - 合并 `tags` 与 `tags_extra` 后统一净化并去重，由 ACE-Step 1.5 根据 `[intro]` 一次性原生编曲出完整歌曲 `song.flac`。
   - 借助 `mediakit-cli` 识别真实首句起唱与末句结束时间，自动裁切过长前奏/尾奏并做平滑淡入淡出（输出 `song_clean.flac`）。
2. **漫剧双引擎多角色配音 + 硬字幕直出（历史自动化参数，仅供参考；当前使用 `ai_studio.cli.director_voice` 与 `ai_studio.cli.production`）**：
   - 锁定模式使用本地 VoiceDesign 后混，禁止云端回退。普通模式未指定声线设计时优先调用本地 `Qwen3CustomVoice`（按 `QWEN3_VOICE_PRESETS` 锁定中文原生声线与固定角色种子），缺工作流时退回云端 `Edge-TTS`，配音完毕自动释放显存。
   - 默认 Pika 将画内对白 TTS 同时送作 Ref2VA 音频参考，并在成片中混入同一段 TTS；MV 按镜裁切歌曲片段作音频参考，成片仍使用完整歌曲。TTS 镜头静音 H3 生成音轨以避免重复。使用 pi-H3 FL2VA 时则保留 H3 原生对白音轨，跳过该镜 TTS 混音。最终混合 TTS（`+2dB`）、BGM（`-20dB`）和普通 H3 环境音（默认 `-18dB`），再烧录竖屏底部硬字幕。
3. **H3 后端与采样配置**：
   - 默认 MV 与漫剧使用 Pika H3 Flex Ref2VA：INT8 底模、Pika Ref2VA LoRA、LCM / 6 步 / CFG 1.0；切换 pi-H3 时使用 pi-Flow Scheduler 的 2 步工作流，漫剧启用 FL2VA 首尾帧，MV 默认使用 I2V；只有工程明确 `mv_frame_mode: "fl2va"` 时使用独立静音 MV 首尾帧路径。
   - 帧数按官方 17k+5 网格请求，超出目标的尾帧由合成端定格补齐。
4. **Pika Ref2VA 默认音频参考 / pi-H3 回退**：
   - 默认每镜生成并缓存一张参考帧；漫剧画内对白 TTS 作为 Ref2VA 音频参考并复用于最终混音，MV 按镜裁切歌曲音频作为参考，最终成片仍使用完整歌曲。Pika 模式无需生成尾帧。
   - 将 `config.json` 的 `h3_backend` 设为 `pi_h3_fl2va` 时，漫剧生成首尾帧并由 FL2VA 约束起止画面；MV 默认使用 pi-H3 普通图生视频；显式 MV FL2VA 需每镜有首尾帧描述、冻结审批和静音视觉候选。需要合成时只使用已有授权 `music.source_file`，或 `compose:false`。漫剧画内对白由 H3 原生生成，音色与 Qwen3-TTS 不保证一致。
5. **素材保留硬规矩**：
   - **永不清理**：`keyframes\*.png`（含 `*_end.png` 尾帧）、`output\shot_*.mp4`、`output\tts\voice_*.*`、`song*.flac`、`字幕.srt`、`MV同步歌词.lrc`、`分镜切点表.txt`、`project.json`。
   - **重做不覆盖**：重出成片时旧版自动归档为 `成片_旧版_HHMMSS.mp4`。
6. **剪映增强限制提醒**：
   - 剪映的「补分辨率」「AI 补帧」属于 AI Ultra 积分权益，仅会员无积分时不可用——**不要向用户承诺能开这两个功能**。

---

# 六、异常处理

1. **连不上服务 / 多个实例**：启动需要的官方 Desktop / Portable / 原生或秋叶 ComfyUI，明确地址，运行scripts/检测ComfyUI.bat 或 python -m ai_studio.cli.comfy_doctor。
2. **单镜画面或配音不理想**：优先使用现有质量候选 retry 或正式 production new-take，保留原图和视频；仅在明确核验、授权并备份旧文件后采用旧项目手工重做流程。改台词或情绪后重新核对批准音轨绑定，不删除已批准素材。
3. **二采 OOM**：先把 `config.json` 的 `refine.apply_to` 改为 `climax`（只精修高潮镜）或把 `refine.enabled` 设为 `false`，再把 `batch_size` 降到 1、`refine.steps` 降到 4、`denoise` 降到 0.4。
4. **缺节点/模型**：用 ai_studio.cli.comfy_doctor --workflow <API_JSON> 获取缺失或未验证清单；不自动安装或替换，ready 不代表完成 GPU 验收。
5. **虚拟桌面不可用（Windows 空密码账户，错误码 1327）**：改用主桌面接管模式继续，并提示用户给账户设非空密码后重启客户端。
6. **退出码与逐镜汇总**：脚本结束会打印 `success` / `failed` / `skipped` / `fallback` 汇总；任一阶段或镜头失败时以退出码 1 结束，只要汇总里出现 `failed`，就**不要**向用户汇报"已全部完成"，应指出失败镜号，建议按现有账本定向恢复/重试并保留旧素材。

---

# 七、结果汇报要求

渲染结束在对话里给出：
1. 工程目录绝对路径 + `output\` 产物清单（文件数、总时长、分辨率）。
2. MV 汇报歌曲时长（原生前奏几秒、是否触发智能修剪头尾）、镜头数、二采镜数、第一句唱词落点；漫剧汇报配音引擎（`Qwen3-TTS` 或 `Edge-TTS`）、配音句数、二采镜数与硬字幕烧录状态。
3. 剪映可选处理建议（导入 `字幕.srt`、添加转场及积分功能说明）。
4. 若产物与用户设定有偏差，如实说明，不美化。
