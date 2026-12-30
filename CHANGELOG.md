# Changelog

> 历史记录：旧版开发计划及验证文件保留在 [0.4.0 审核提交](https://github.com/miyavis/ai-studio/tree/1ee16d71505959a0d9361204b45176801fd9e921/docs)，下文旧路径均为当时文件名。
> 本文件记录累计版本变更；`0.1.0` 段为基线累计记录。
> 格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

## [Unreleased]

- 修复 Windows 下普通镜头候选输出目录的检查遗漏。MV 与漫剧在提交渲染任务前逐级检查输出路径，遇到符号链接、目录联接或其他重解析点时停止提交。
- 修复 Windows 普通权限下 2 项离线测试报错、6 项跳过的问题。仅在系统拒绝创建符号链接时，测试改用真实目录联接或硬链接。普通权限下 1,055 项离线测试全部通过，原生符号链接环境下相关 8 项也全部通过。

## [0.14.0] - 2026-12-30

- 更新影视侧角验收与人物参考策略：已完成 A/B 48 张；C 试点仅一张出图、一张因成本中止，剩余十张未提交。优先 B 每角色一张原始参考，C 仅经授权用于疑难候选；不放宽严格正交或生产门禁。

- 精简只读导演台：退役旧工作台写入与作业派发适配器及仅对应旧执行路径的测试；统一使用正式生产 CLI，保留历史回执读取、POST 拒绝与原作业恢复凭据。退役重复 MV/漫剧批处理启动入口和仅旧流水线模拟的测试，迁移仍有效的核心行为回归。
- 后端统一投影时间轴的当前计划、选片、质检与交付证据；前端仅消费该投影并展示实时任务，原生生产、合成与恢复门禁不放宽。
- 原生只读观察复用单次历史收据扫描，保留最终独立计划、审批、收据与选择复核。
- 生产 CLI 的 44 个命令及参数不变，帮助按常用入口与高级操作分组；README 与 Skill 指南去重并增加独立包清单、示例字节与相对链接回归。
- 可选 CPU 视觉质检依赖通过独立 `requirements/visual-qc.txt` 安装，不修改 ComfyUI/Torch 或默认工作台环境；修复 Pika 预检测试依赖其他用例缓存端点的顺序问题。
- 日常测试分层为 smoke/changed/unit/full，正式发布保留完整回归；修复当前计划独立正式 MV 交付的时间轴完成状态。

- 本地完整离线验收 1,055/1,055 通过，零失败、零跳过（已独立安装 OpenCV/NumPy）；正式仓库定向复验 38/38 通过，两个历史项目的版本、候选进度及交付证据保持一致。旧入口为不兼容变更，续作请使用 production CLI 和只读工作台；未重新渲染已有影片。
- 发布 CI 的独立测试环境额外安装可选 CPU 视觉质检依赖，确保验证位移分析，不改变生产环境默认安装。

## [0.13.2] - 2026-12-29

- 正式合成的字幕路径与内容摘要纳入批准绑定，中断恢复拒绝缺失、篡改或改址的侧件；已持久化的末态观察在原冻结计划与复用目标冻结计划中重新核对，冲突时返回待核验。

- 统一漫剧正式视觉 GO、工作台状态与手工合成门禁；底片待后期不能正式交付，草片单独输出。正式交付中断后仅在原选择、决策、清单及成片摘要一致时补回执。实际末态按同组声明逐字段追踪。

- MV 与漫剧共用可选的 `production.drama`，首帧保留起态，视频加入主动作、同步反应和剪出状态。动作可按本镜唯一的时间轴标记定位。只有服装参考时提示复核身份。
- 两类正式视频可在原双审凭据记录剪出帧观察，核对本镜出镜及下一同组镜的入镜状态。只读工作台复用当前候选的已有记录。MV 未新增强制审核。
- 同步更新导演、美术、摄影、声音和独立质检的分工与示例。

- 新增人物跨镜一致性研究命令、用例与说明，独立于正式制作；离线准备、只读状态与明确授权的本地 Qwen 研究分离，不自动替换现有路线。
- 本地离线全量 1114/1114 测试通过，GitHub 对功能提交的离线回归 1113 通过、1 可选跳过；独立专项复审 26/26 GO。实际 GPU 画质、角色一致性和正式成片仍须实机验收；本次未恢复暂停的漫剧。

## [0.13.1] - 2026-12-28

- 修复中文闭唇帧在对白结束后、剪辑窗内仍被拒绝的问题，保留迟闭唇疑点。
- 漫剧审片支持显式部分选片，报告已审和待审覆盖率，不跨缺镜比较切点。
- 自动漫剧运行器在配乐与最终选片前要求逐镜真实观看的视觉 GO；复用原有候选质检记录，提供主审核/独立复审的精确摘要登记入口。

## [0.13.0] - 2026-12-28

### 漫剧表演与接戏

- 镜头可通过 `production.drama` 描述角色外观、服装、视线、微表情和动作顺序。计划阶段比对跨镜状态与定妆引用，未说明的跳变会阻止推进。旧工程可继续沿用原流程。
- 画内对白支持复核人工标注的中文 b、p、m 闭唇时机，标注绑定当前选片、说话人、音轨与发声窗口。系统提示可疑镜头，角色相似度、实际发音和表演效果仍需人工核验。

### 分镜预演与审片

- `animatic` 按 24 fps 剪辑帧窗生成分镜草片，复用已批准的对白与字幕时窗。视频阶段可使用已冻结的首帧重新预演。
- `episode-qc` 对选定的视频按场次汇总切点、亮度、运动、节奏与口型疑点，使用与正式合成一致的剪辑帧选择规则。报告覆盖混音前选片，不会自动批准成片。
- `layer-plan` 和 `layer-apply` 支持按帧区间、固定灰度遮罩及已确认图层生成独立无损静音候选，保留原素材。

### 3D 导演台

- 漫剧镜头详情新增透视取景器和俯视站位图，支持调整机位、焦距、角色位置与朝向。试调参数仅在当前页面生效，不改写工程或提交推理作业。
- 导演 Skill 与制作指南补充可选字段、命令示例和审核步骤。

## [0.12.4] - 2026-12-27

### 导演协作与美术实测

- Skill 增加总导演、美术、声音、摄影和独立质检的明确职责与交接；只读摘要提供按当前计划与候选匹配的 `role_briefs`，不创建额外任务表或审批关卡。
- 记录独立临时工程 72 张 / 36 对实际静帧对照的边界和结果：手绘定妆结构有益但长提示词可能让漫剧画风漂移；精致成年东亚写实女主按需优先真人电影感，Z-Image 仍为主力，Krea 2 为自然成熟写实备选。静帧、技术核验和真实参照锁脸、视频质量分开报告。
- 细化成年角色审美、画风、真实参考输入、镜头提示词和质检条件。正式工程和既有批准的素材不因小样结论自动修改。

### 生产可靠性与效率

- 显式支持静音/旁白漫剧竖屏首帧的确定性画布适配及 Pika portrait lowvram-8；冻结源图不覆盖，绑定真实派生图与模板证据，不替换其他默认路线。
- 改进媒体元数据复用、文件身份与路径检查、工作台状态读取及原作业恢复；仅缓存已核对的媒体属性，不缓存批准结果或放宽真实作业身份验证。
- 状态与候选摘要区分当前和历史版本，角色分工建议只作参考，不替代正式证据。

## [0.12.3] - 2026-12-27

### 漫剧生产与工作台

- 漫剧按照剧本、资产、实测对白、分镜首帧、视频、配乐与合成顺序推进。单曲器乐在画面质检完成后定稿、在合成时绑定，合成期间重新验证音轨；分段 Cue 仍由批准混音控制。
- 时间线准确区分视频质检通过、待配乐、待混音和待合成，避免将未生成配乐作为视觉前置条件。
- 已冻结工程支持按完整剧本摘要独立登记明确确认；工作台显示真实确认，不修改原工程或选帧凭据，剧本内容变化使旧确认失效。
- 兼容升级前已经冻结并选定首帧的漫剧：历史器乐元数据只用于保持视觉计划身份，合成仍独立校验当前批准音轨；保留旧候选、原批准和历史合成凭据。换配乐或重新混音后，旧成片仍可核验和浏览，但不再显示为当前完成；只需重新合成，不重生成视频。

## [0.12.2] - 2026-12-27

### MV 与漫剧工作台

- 打开和刷新工程时直接读取已保存的生产计划、素材登记和质检记录，同一次读取复用文件摘要，减少重复读盘。没有唯一匹配的计划时提示缺项，不重新规划或触发质检。
- 时间线区分分镜草案与正式批准。每镜都写好首帧和运镜提示词后显示「草案已完成」，素材按已登记数量展示进度。
- MV 区分歌曲待生成、待选曲和待定时间轴。漫剧单独显示剧本待确认及有声镜的录音绑定进度，已绑定录音仍需核对发声时间窗。
- 修复漫剧单集标题已含系列名时，工作台再次添加系列名的问题。
- 视频计划尚未保存时保留已选首帧的展示。视频工作流文件缺失或模板内容变更时，工作台提示原计划已失效。

## [0.12.1] - 2026-12-27

### 工作台与交付

- 打开项目时优先显示文稿和分镜，支持按工程与媒体观察版本有条件地刷新、恢复浏览位置与筛选，并复用现有预览；加入清晰的读取状态和失败重试。
- 按素材类别、镜头顺序、当前与历史候选展示制作记录，区分正式选片、质检结论、返工、未生成与待恢复。
- 只读工作台按当前工程、计划、生成批次和文件摘要展示已保存的质检结果，不因打开、切换或刷新项目重新抽帧。正式生产入口仍按原要求核验。
- 区分正式导出和有可核对证据的独立交付；独立交付经过来源、真实媒体及验收记录核对后才提供预览。记录缺失或不匹配不显示为通过。

### 导演生产与恢复

- 支持明确采用未变化的正式首帧和有完整来源凭据的已批准 Pika 视频候选。Pika MV 视频阶段可明确选择逐镜动作修订与低显存 `lowvram-8` 路线，不替换默认路线，也不改变已锁定的首帧和定稿音轨。
- 收敛视频规划、生成和恢复中的重复工作，保留批准版本、原作业与候选证据；质检工具链与交付编码器独立配置，工具或历史证据不一致时阻断，不写回旧凭据。

### 文档

- 将导演 Skill、示例及技术参考集中到可独立复制的 `docs/ai-studio-director/`，保留单独的研发路线图并移除重复旧手册。清单采用跨平台稳定的 LF 文本摘要。

## [0.12.0] - 2026-12-26

### MV 与漫剧制作

- 通过对话指定制作范围，Agent 按 Skill 调用统一导演 CLI。支持只准备工程、分阶段制作和完整交付，也可查询、继续或撤销运行授权。
- MV 先定稿歌曲，再按实际音轨安排节拍、字幕与镜头。漫剧先核对素材依赖，再制作对白与配音。两条流程均要求逐镜检查图片和视频。
- 本地 Qwen3-TTS 支持跟踪每次生成、查询原作业和核验导入音频。未确认原作业结果时，即使台词改变也不会重复提交。

### 工作台改为只读

- **使用方式变更**：移除网页操作模式、修改和提交任务的 HTTP 路由。请在对话中告诉 Agent 要保留的版本、返工镜号或停止位置。
- MV 和漫剧分别展示制作时间线，优先显示正在执行的任务。漫剧按作品和分集组织，支持查看完整剧本、分组素材、放大原图、试听对白和对比候选。
- 区分当前与历史候选，检查素材依赖和文件摘要。对白仅在实际文件与绑定记录一致时提供试听。

### 运行与恢复

- 按作品限制可执行动作、模型与音源、预算和有效期。修复工程被外部修改、授权撤销或过期、跨次重试及提交结果不明时的处理。
- 保留已有审批记录和历史成片，分别记录 Agent 的质检判断与用户确认。真实 GPU 渲染质量仍需实机验收。

## [0.11.1] - 2026-12-25

- 工作流 JSON 固定 LF 行尾，Windows checkout 与 Git 中已审核的工作流字节一致；不改变节点、参数或私人项目。

- 工作台采用统一深色视觉风格，紧凑项目概览、独立镜头/素材/候选计数、清晰工作区导航及不裁切的素材网格；保留原审批、生成和编辑行为。

- 工作台项目库按 MV、漫剧分组为可折叠树节点，支持数量、搜索自动展开和当前项目高亮；不改变原工程路径或 ID。

- 修复 Windows 原子替换后路径与文件句柄 ctime 来源不一致导致的工作台、音乐、LoRA、后期误判。保留同源时间戳、文件身份、硬链接、重解析点和 SHA 校验；写入后无法复核时明确返回冲突并要求刷新。

- 统一 Python 源码至 `src/ai_studio/`（cli/core/web），新增 pyproject 可编辑安装，更新模块命令、资源定位、启动器、CI 与文档。工作流、配置、私人项目及生产行为保持不变。

- Windows 四个 BAT 启动器统一移入 `scripts/`，保持参数透传和退出码，同步根目录路径说明。

- 纯结构重构：归类可选 requirements，Web 分层与公共 ComfyUI 传输抽取，拆分路由/生产/审查/分镜的长模块；旧自动生产实现不再进入运行时 CLI，仅保留历史测试夹具。保留 0.11.0 正式导演流程与公开命令，无新生成能力、无项目或工作流格式变更。

- 发布验收：独立 GPT-6.2 Astra Ultra 终审 GO，26/26 定向回归通过；新增 409 已写入但未能核验的中性提示和回归，25/25 工作流与原 Git 字节一致，316 个 Python 文件按 3.10 语法检查通过。此前结构迁移 Linux 949 项回归（948 通过、1 个可选 OpenCV 跳过）；Windows 初次 958 项回归中两个遗留行尾/锁测试已修正并定向通过。最终 Windows 全量复跑因客户端连接中断未取得末尾结果，正式发布由 GitHub 全量 CI 门禁；GPU 实机生成质量未重新验收。

## [0.11.0] - 2026-12-25

- 新增工程内音乐候选与定稿账本：ACE-Step 1.5 Turbo / XL Turbo / XL SFT、ACE Music V1 Flash INT8、MiniMax-Music3 INT8、Stable Audio 3 Medium / Small Music / Small SFX 共 8 条显式路线；真实节点/端口/权重选项预检，授权音轨导入、候选试听、原作业恢复、明确审批和换定稿 CAS。音效不冒充歌曲；原生拒单与响应不明分开，未知提交核验后可明确结束本地跟踪，不远端取消或自动重发。模型许可、品牌与 AI 标识独立核验，不自动下载权重或回退模型。
- MV 音乐导演时间轴：实际定稿与批准 ID/SHA 绑定，24fps 半开帧窗、段落、节拍/小节/乐句、独立字幕，支持重复歌词、跨镜字幕、多句一镜及器乐段。无歌词行数与镜头数强制一一对应；H3 镜头时槽 4～15 秒。换歌（包括换回旧歌）、文件内容或时间轴变化需重新审批，旧非零裁切偏移不能静默丢弃。
- 统一 MV/漫剧导演流程：明确版本迁移、原字节备份、16 个固定工作流文件，保留作者字段、候选及历史成片。Z-Image 优先、Krea 显式候选、Qwen 研究门禁也覆盖素材任务。旧启动器/旧 Web GPU 入口不再自动执行老路线。新正式首帧及视频分阶段计划、审核、择优、恢复、合成；显式 Pika Ref2VA、pi-H3 I2V、带批准尾帧的 FL2VA，不静默修改后端。
- Pika 原音绑定保留当前定稿/对白的真实时间窗，量化镜头切点检查、原图审核、持久提交/GET 恢复；实际 FFmpeg 使用授权原音混合、独立字幕及批准视频，不混入模型临时音轨。保留严格 take 历史核验流程，最终嘴型质量仍由实机评审。
- 动画本地 Qwen3-TTS 配音预阶段：VoiceDesign/CustomVoice 本机完整目录及节点预检、准备确切图、用户明确运行后依据实际历史导入、或独立授权录音导入。核听后显式批准本镜声音与发声窗口，跨镜审批不互相作废；改本镜台词/声线/窗口阻断旧证据。不自动 POST、下载、云端回退或克隆声音。
- 制作工作台追加音乐模型与提示词选择、候选试听和定稿、音乐时间轴编辑、有界 Agent 等待、导演首帧/尾帧/原声证据、明确首帧推进和成片选择；旧质量候选仍可查看，无新 LLM API 或全局数据库。

- 补齐音乐分析：定稿 SHA/审批 ID 固定、实际波形 onset/BPM/节拍草稿与低置信度拒绝；显式已安装本地 faster-whisper 或授权绑定 JSON 时间字幕，重复歌词按有证据的区间匹配。只填空白作者字段、保留人工编辑、独立审批；不自动使用远端 ASR 或下载模型。
- ACE-Step 三基座正式 LoRA：仅允许明确授权原创风格、原生 decoder PEFT 浮点 A/B 矩阵、实际 LoRA 文件 SHA 与全目标基座尺寸验证。显式强度、基座和许可确认，缺文件或不兼容即阻断，配方改变使旧批准失效，不自动换模型。
- 动画声音导演：跨集授权主题音频安全复制归档、素材独立审批、片头/片尾/角色主题、场次 BGM/环境声、镜头音效与静默 Cue，真实音轨时窗、渐变、重叠交叉渐变、对白压低、48kHz 样本级合成、响度/峰值与原声哈希，统一导演只用当前批准混音并防重复对白。
- 正式成片后期派生：CPU Lanczos source/1080p/2K/4K 与 FFmpeg 逐镜运动估计 48/60fps（非 AI 超分）；严格母版/切点摘要、原 AAC 包数据及时间戳校验、不覆盖和复验收据。真实 1080p、48/60fps 通过；2K/4K 计划已核对、尚未真实高分辨率编码。工作台接入分析草稿、LoRA 管理、系列音库与 Cue 混音、后期正式派生。
- 实验性原生 SeedVR2 视频超分：官方 3B INT8 + VAE 本机节点/权重签名，明确单镜短帧窗与真实画幅、固定原图、手动原图执行及成功历史/输出 SHA 导入；完整短源保留原音，局部静音候选标明范围。已知黑帧/周期性卡顿，默认不可正式自动晋升；GPU 质量、显存、批量神经合成及 RIFE 需另验。
- 云端开发终验：完整回归 947 项（946 通过、1 个可选依赖跳过、0 失败），171.079 秒；独立 GPT-6.2 Astra Ultra 终审 GO，同为 947 项（169.886 秒，测试不累计）。真实 FFmpeg 临时合成、合成静音 WAV/FLAC、受控 HTTP/DOM/Fake ComfyUI 与原作业恢复；未下载权重、未执行真实音乐/视频/配音 GPU 推理，Windows Desktop、真实浏览器及成片质量仍待验收。

## [0.10.0] - 2026-12-25

- 可选本地 Web 工作台：项目索引、工程媒体、歌词及既有分镜预览、提示词/受限参数编辑、候选对比和现有审批、定向请求和工作台任务监控；通过现有项目账本、CLI 和 core，不迁移 MV/comic 工程、不增加 LLM API、外部数据库或在线服务。
- Agent 侧增加 workbench_status status/next/wait，只读查看项目修订和状态修订、有界等待持久审批变化；不自动执行建议、不唤醒已退出的 Agent。
- 本机服务仅回环访问；同源会话保护、结构化受控操作、项目相对路径和媒体类型隔离、版本冲突检测及现有批准闸门，拒绝任意命令和重复/不明作业自动重发。不以全局队列或模拟数据冒充真实镜头步数。
- 验收：云端完整离线回归 842 项（841 通过、1 项可选依赖跳过、0 失败）；独立 GPT-6.2 Astra Ultra 终审 GO，组合定向 147/147，冻结后只读复跑 19/19（有重叠，不累计）。真实本地 FastAPI HTTP 和 SSE 验证临时工程新增媒体可刷新，而审批状态不变；Node DOM 交互验证含候选审批、冲突、分镜冻结、监控与恢复。未验证真实浏览器布局/解码、Windows 启动器、真实 ComfyUI GPU 节点/采样及成片，待实机验收。

## [0.9.1] - 2026-12-25

- 独立严格对白镜头：批准原 PCM WAV 精确样本区间、参考图、横竖画幅与已绑定 Pika API 图固定为计划；stage 仅准备实际图依赖，不提交推理，旁白不进入口型输入。review/finish 验证本机既有成功 history、图 SHA、当前 staged bytes、视频 SHA、真实帧数/画幅和静音候选，后配同一已有片段并核对样本，不自动晋升或生成声音。正式 quality/DAG/flow 不旁路；运行时读取字节与实机唇形尚未验收。
- 正式口型质检区分材料 scope 与实际 review 证据，ROI 必须绑定当前视频 SHA；严格修复需完整质检 evidence 与人工缺陷确认，规划/执行重新计算报告及复验审批、区间、候选和原音轨。既有静音补片保留遮罩/区间外像素；不自动批准、替换候选或声称逐音素准确。MuseTalk 未部署及实机验证。完整云端回归 771 项（770 通过、1 项可选依赖跳过）；专项 A 27/27、B 47/47，Astra Ultra 独立 73/73 终审 GO（另 2/2 证据标识复测）。

- 多环境兼容：检测官方 Desktop / Portable / 原生安装及秋叶的实际服务、独立 Python、输入输出路径；Windows 允许自动发现非默认端口，多个实例要求明确地址。新增只读 cli.comfy_doctor，报告节点/权重依赖、硬件和已识别启动参数；已有工作流不自动换模型或安装依赖。离线完整回归 747 项（746 通过、1 个可选 OpenCV 跳过），45/45 专项通过；Windows 启动脚本及 GPU 性能仍须实机验证。

- 为 AI Studio 自有代码、文档及工作流配置加入 Apache-2.0 许可，新增 LICENSE、NOTICE 及第三方模型和素材许可边界说明。

## [0.9.0] - 2026-12-25

- 正式单镜持久化 POST 意图与已接受 ID，进程/超时恢复仅 GET 原作业；同计划重跑复用候选，显式 new-take 才新提交。未知 ID 保留人工核验记录，单镜 OS 锁阻断并行重发，跨计划同效果未解决记录也阻断普通 render。过期计划仅 inspect-job（GET-only）核验，明确终态和 new-take 确认才另起。正常 wait 和恢复统一核验实际原图/ID/输出，终态新收据读取需完整 accepted 证据。
- 新增独立、原生 Kandinsky ImageSR 2.0 INT8 ConvRot + FLUX.1 VAE 静帧 2× 分块派生路线。锁定父候选、实际图及官方本地权重 SHA、固定画幅与参数；审批、独立 QC、显式交付，无自动重试或覆盖。
- ForecastCache 仅提供 Qwen 2.1 研究预览对照图的只读 benchmark 计划，正常生产白名单继续拒绝。未声称提速，未实机安装/运行模型。
- 发布前验证：云端 733 项离线回归（732 通过、1 项可选 OpenCV 缺失跳过、无失败），独立高推理终审 46/46 GO；38 个既有示例工作流和 1 个固定原生超分图 SHA 均核验。本次未安装新增模型权重或进行 Windows RTX 5070 实机 GPU 验证；超分画质、速度、显存以及 ForecastCache 收益仍须实测。既有 0.8.1 修复并入本版，未单独发布。

### 0.8.1 开发阶段（并入 0.9.0，未独立发布）

- 集成验证：云端完整回归 716 项，715 通过、1 项可选 OpenCV 缺失跳过，无失败；独立 Astra Ultra 交叉复验 49/49 GO，38 个示例工作流 SHA 一致。仅离线临时工程与模拟 ComfyUI，未复验 Windows GPU；该开发阶段未独立发布。

- 候选完整性：按已编译的实际输出画布验证静帧，尺寸不匹配不得入库、登记或正式交付；旧错尺寸收据也不得绕过质检。明确区分采样画布和有意后期缩放，无法证明尺寸的旧图需要人工核对。对所有声明 source+mask 的静帧局部修复统一验证单通道 PNG 遮罩、原图尺寸、无损输出和黑区 RGB。
- 提示词：项目锁定 style_suffix 进入真实正向图与路由 ID；Qwen 官方 qwen-still-research 登记独立负向绑定，明确负词须实际可用且 CFG>1，缺省保留模板，显式空串清除。Turbo CFG1 拒绝非空负词，不改原有资产独立提示词。
- 素材作业：提交前记录图与输出约束，服务成功返回 ID 后立即持久化提交收据；显式 recover 查询原作业，验证当前任务、依赖、图、输出前缀及实际尺寸，不自动重发。已成功接单后的临时输出 I/O、未证实终态等保留 submitted；预算变动不使已提交相同效果作业失效，恢复使用旧收据的原计划 ID。未确认提交提示人工核查；相同成功且当前有效的配方复用候选，故意新配方须重新规划。
- 看板：按当前可信的审核、批准、晋升预览、显式登记凭证建议下一步；只读状态不自动审批或写入。128 镜共享道具规划时 DAG 构建实测由 129 次降到 1 次，图片校验读取由 129 次降到 2 次；仅单次只读 plan 复用，规划结束复核，执行与审批保持实时核验。

## [0.8.0] - 2026-12-25

- 发布终验：667/667 本机完整回归通过、独立高推理终审 GO、11/11 定向复验通过、38/38 示例工作流 Git index SHA256 一致。

- 终审修复：Z-Image 必须将当前镜头正向提示绑定到实际采样器，拒绝超 2048 单边画幅和非整数 batch_size；发布示例统一 Git LF SHA-256。
- 版本发布：素材任务 DAG 与 MV/动画双流程、镜头导演、跨镜连续性、定向修复/口型质检，以及 Z-Image、Krea、Qwen 三模型路线统一纳入 0.8.0。

- RTX 5070 12GB 三模型科研对照：432×768 同提示/数值 seed 共 14 张真实 PNG（含一次 Krea 素材账本候选），全部技术输出成功。Z-Image / Krea 2 Turbo / Qwen 2.1 文生图 11.97/8.04/38.58 秒（8/8/40 步，计入加载/缓存，非通用速度排名）；Fun 深度同图 Z-Image 12.03s、Qwen 54.59s。Z 高强度 pose/depth 发生黑脸，0.55 恢复五官但深度视角弱化；Pose 0.7、Canny 0.8 在该样本表现更好。精准遮罩 0.65 重绘 8.05s，白区 12,374 像素变化，黑区 0 像素变化。峰值整卡采样显存 11,490 MiB（含其他占用）。未宣称全镜头视觉合格、稳定身份或高分辨率可用，未自动批准/晋升任何真实素材。

- 接入 Krea 2 Turbo FP8 显式美术分支（8 步/CFG 1/euler/simple）：新增 API 图及主力示例的 krea-art 路由、MV/动画独立素材 asset-art 路由；保留 Z-Image 默认主力和 Qwen 明确研究备用，拒绝混用模型族、忽略已批准引用/结构控制、负面词或多张批量。实际本机三份模型权重哈希与 Comfy-Org 官方一致，节点/模型预检通过；本机 432×768 文生图 8.04s，实际独立素材任务候选 8.1s；Krea 社区许可条件独立核验。

- 新项目主力改为 Z-Image-Turbo（8 步 / CFG 1）+ Fun 2602：新增文生图、pose/depth/canny、原生遮罩修复三种经过模型族校验的 API 模板和默认路由示例；Qwen 2.1 + Fun 仅显式研究备用，既有工作流及摘要不变，不自动回退或丢失批准参考。两套素材示例的独立资产任务使用 Z-Image。Lite 2602 已下载并核对官方 SHA-256，真实 ComfyUI 节点/模型预检通过；同条件真实 GPU 小样已测试，详见实测；不同项目及高分辨率仍须验收。

- 素材任务 DAG：从作者角色/服装/场景/道具/风格、显式引用和连续性组去重任务并建立依赖；固定任务指纹、注册工作流、重试预算，上游变化只标记真实依赖影响。新项目显式 opt-in，旧项目保持原流程。
- 独立素材候选账本及渲染：`cli.asset_tasks` 的 `plan/status/render-plan/render/review/approve/promote`；实际静帧链验真、独占尝试锁、重启恢复、候选 SHA 与审核 HTML、显式审批及可核验晋升。`promote --apply` 有项目原始备份和并发/撤批检查，只有完全相同选择器明确 `--supersede` 才撤回旧批准，保留原文件；不自动登记。
- 正式镜头依赖闸门同时证明批准参考图确实进入真实正向采样器，拒绝只接到无贡献节点、已撤批、来源/摘要改变、过期晋升或导入派生素材上游变更。直接执行前复核当前磁盘项目，未批准必要资产只阻断相关镜头和全工程正式冻结批准，不影响独立素材准备。
- `cli.asset_tasks ... flow` 双流程序列：MV 按作者段落/节拍标记和真实批准的已有音轨范围，动画按场次/说话人/明确对白意图。只读待办、依赖、当前尝试与正式批准状态及建议命令；缺少 MV 音轨时仅规划与资产准备，不会自动渲染/审批或生成音轨。增加共享 DAG 的 MV/动画示例和现行素材指南。
- 素材/双流程终审发现并修复隐式参考图无贡献混合分支、登记期间的并发编辑/撤批、DAG 与账本 ID 规范不一致、派生导入素材上游摘要变化、等价选择器替换及直接执行时磁盘撤批；完整本机离线回归 **657/657** 通过，无跳过，独立复审 GO。实际 ComfyUI 节点/模型预检 T2I 与单固定参考图均 ready；本轮因 GPU 持续有占用，未提交新增素材实际 GPU 生成或 H3/音视频模型，模拟服务覆盖真实候选/审批/晋升/依赖放行与撤回。

- 对白与口型导演：`production.dialogue` 可明确画内对白、演唱、画外音或无台词；校验演员、批准现有音轨 SHA、区间、停顿与机位意图。`cli.director ... dialogue` 独立只读预检，提供前后反应镜头建议；审核报告明确此时间轴不等于已绑定音频。旧路由无法兑现显式作者选择时阻断，不默默改用合成音轨。
- `lip-qc` 对批准的真实视频候选和现有单人对白音频提供可测量的活动时序代理。固定嘴部 ROI 或绑定视频 SHA 的审核观测为必要条件；低置信度、静音、遮挡、演唱、多说话人等情况不编造音素准确率。结果仅供人工复核。
- `mouth-repair-plan` / `mouth-repair-apply` 使用原候选、批准的既有同规格静音修复视频及小范围口部遮罩，指定半开帧区间，冻结修复 ID 后显式执行无损 FFV1 合成；校验输出解码 RGB、遮罩外/区间外像素、无音频及重新审批，不覆盖原候选。未接入未验证的 MuseTalk 推理权重，不生成口型模型输出或音频。
- `video-qc` 对当前候选定向抽真实时间戳帧，报告疑似冻结、闪烁、突变、固定机位位移及相邻同组首尾差异；支持人工确认有意切换，结果是技术代理和人工检查建议，不是自动角色身份或成片合格判定。
- 第5–8项终审发现并修复最终哈希/输出目录准备期间撤回批准的竞态；独立复验阻断撤批和素材变更，正常批准仅发布一个新修复候选。最终本机完整离线回归 **607/607** 项通过，无跳过；实际 FFmpeg 静音视觉样本通过口部无损像素合成、真实 PTS/局部活动与位移提取。没有生成或测试真实 H3/MuseTalk 音画/口型，也没有处理真实用户工程音频。

- 跨镜连续性：可选 `production.continuity.groups` 和每镜 `production.continuity`，冻结真实批准参考图的角色、服装、场景选择与 SHA-256，显式记录道具、光线、首尾姿态和有理由的变化；预检拒绝来源、参考图或图连接不符，审核页和报告区分作者意图/绑定证据与实际成片观察。
- 新增 `production_qwen_fun_ref_1_api.json` 和 `production_qwen_fun_ref_2_api.json`，在同一 Qwen 正向参考编码与 Fun ControlNet 模型路径中保留结构控制和 1/2 个明确角色参考槽。只接受显式可验证绑定，不替换默认流程。
- 分镜 QC 按对白、动作、交代镜头和道具插入镜等作者意图提供人工核对清单；`repair-plan` 固定当前已审批候选、路线与 SHA，针对脸/手/道具、结构、身份/服装、运动/节奏生成只读建议。仅在验证可用低分辨率图且预算允许时建议预览；局部遮罩、控制图及视频维持原坐标/审核，修改方案仍须重新审批。拒绝静默删除连续性锁和盲目重抽。

- 新增可选镜头导演结构化景别、机位、视角、焦距、位置、运动记录和正反打轴线预警；只在显式启用的视觉静帧编译批准提示词，无 camera 旧入口不变。
- 新增 CPU 透视/遮挡构图预演，导出布局、pose、depth 和内容哈希 manifest；不自动批准或改写工程。改变相机、场景、画幅时，预演控制图须重新导出及审核。
- 新增示例与现行说明；本机两台相机的深度控制小样均通过技术质检，跨镜角色一致性和真实 H3 成片尚需单独验证。
- 独立终审修复正向镜头提示被条件组合误接入负向，以及直接路由调用复用过期预演资产的漏洞；最终本机完整离线回归 511/511 通过。
- 第 3/4 项终审修复：等价图重编号、仅换随机种子不作为有效定向修复；运动正负条件隔离；显式连续性组正确限定相邻镜头 QC；直接路由入口在上传、提交前复核审批及路线指纹。最终本机完整离线回归 547/547 通过，无跳过。真实候选已通过只读修复建议验证，未执行自动重抽。
- 跨镜组合图实机：同店铺两镜 384×640/24 步，1 参考+深度 46.8/38.8 秒（双人构图失败）；2 参考+深度调优 62.9/62.9 秒（两人服装和背包更一致，但斜侧机位约束仍弱）。这四张图的技术 QC 均通过而视觉 QC 仍待人审；未验证稳定成片或真实 H3 生成。基座与 Fun 权重均需分别核验商业许可。

## [0.7.1] - 2026-12-24

### Added

- 可选有序 2/3/4 图 Qwen Image 2.1 参考工作流：同一角色可明确声明多个已批准视角、服装和场景，总数与绑定顺序必须完全匹配；提示词自动提示每个参考槽的用途。
- 两种局部修复：Qwen 参考编辑后按灰度遮罩合成，或使用原生 Qwen 2.1 Fun ControlNet patch 注入原图/遮罩并在输出合成；最终必须是原尺寸无损 PNG，并逐像素检查黑区 RGB 完全相等。
- Fun Union 的姿态、深度、Canny 三路共用模板及独立可配置的强度、开始、结束比例；静态预检和实机能力验证直接检查实际已批准控制图、模型/编码器/VAE、采样和输出连接，阻止 SD1.5 与 Qwen 不匹配、缺模型、错误端口和画幅。
- MV 显式 opt-in `mv_frame_mode: "fl2va"`，每镜独立首尾图和描述、审批、时间窗；静音视觉图保留首尾，已有授权音轨须显式提供并与内容哈希和原时长一致。默认 Pika、pi-H3 I2V、漫剧路径不变。
- 新增独立有序参考/修复和 ControlNet 示例工程、现行指南。Fun Union 衍生模型为研究许可，未将权重纳入仓库或宣称已获得商业授权。

### Fixed

- 兼容 ComfyUI 0.50.0 的 SaveVideo V3 动态参数和实际视频输出，验证已选枚举及嵌套选项，继续拒绝不支持的输入。
- Pika Ref2VA 横竖屏工作流缓存格式改为服务端支持的 raw；首次待渲染提交前检查已安装节点、模型和绑定参数，已有候选命中缓存仍可直接复用。同时校验 V3 COMBO 选项及动态组合所选分支的必填参数，提前阻断非法值和缺项。
- 在正式审核和 GPU 提交前锁定模板原始内容/哈希，变更即失败，不得用旧路径结果冒充新模板；MV 首尾帧输出必须经过唯一静音保存链，实际暂存候选用 ffprobe 核验无音轨后才接受。
- 绑定已授权音轨的内容哈希、大小和原时长；运行期间源发生变化需重新规划审核，不任意拉伸镜头。遮罩、引用、模型和图像采样连接均执行 fail-closed 检查。
- 独立全版本审查发现并修复：MV 首尾帧上传锁定已批准 SHA256 对应的原样字节，提交、等待、候选晋升和合成前复核审批；拒绝带非标准 EXIF 方向的结构控制、显式参考和遮罩素材；FFprobe 验证真实 MP4/MOV 容器、唯一正常视频流、无音轨且至少两帧，不能用 PNG 改名冒充视频。

### Changed

- 根目录六份 Python 命令入口迁移至 `cli/` 包，改用 `python -m cli.<入口>`；两个 PowerShell 启动器移至 `scripts/`，仍以仓库根为工作目录。根目录 `.bat` 双击和拖拽用法保持不变，已有工程、素材与配置不迁移。
- 将工作流执行器、H3 提示词和提示词校验器按职责拆分到 `core/comfy/runner/`、`core/prompts/h3/` 与 `core/prompts/lint/`。移除没有现行调用的旧 audio_driven 参数和 I2V→R2V 旁路，保留当前后端、审批与缓存行为。
- 按职责统一核心模块目录：`core/comfy/`、`project/`、`production/`、`prompts/`、`review/`、`media/`、`cache/`，测试按 `tests/unit/` 和 `tests/integration/` 分类；不保留旧模块路径兼容副本。
- 十份内置 ComfyUI API 模板移至 `workflows/image/`、`workflows/video/`、`workflows/audio/`，逐份核对迁移前后 SHA-256 相同。模板文件字节不变，已有工程自定义工作流相对路径与哈希校验机制不变。
- README、创作技能、操作手册、工作流对照与视觉导演指南同步新路径，独立提示词预检改为 `python -m core.prompts.lint`。
- 入口命令与 Pika 模板内容变化会让关联的旧审核计划或候选指纹失效；对要继续生产的工程重新规划、审核并按实际缓存命中情况处理，不覆盖现有成片。
- GitHub Actions 在 main 推送后运行离线测试；只有 CHANGELOG 最新稳定版本未创建且高于现有版本时自动创建 Tag 与 Release。现有标签和 Release 不覆盖；支持手动恢复未完成的已有标签发布。

### Validation

- 本机最终完整离线回归 476/476 项通过；追加完整版本独立审查的 11 项回归，覆盖首尾批准字节冻结、逐镜复验、EXIF 方位及伪 MP4 防护。
- RTX 5070 12GB / ComfyUI 0.50.0 实际图像小样：2/3/4 图参考均实际出图（2 图 17.0 秒、3 图 17.0 秒、4 图 38.8 秒；同组 384×640、8 步合成素材小样）、参考遮罩修复（12.8 秒）、原生 Fun 修复（30.7 秒，黑区像素完全相同），姿态、深度、边缘均实际生成成功。姿态另以 40 步、0.65 强度、0–0.85 窗口复验成功（46.6 秒）；上述为低分辨率合成素材验证，不代表商业片质量或抽卡率提升证明。
- INT8 Qwen Fun ControlNet 3.78 GB 公开权重经 SHA256 核验且被本机 ComfyUI 识别；MV 专用图 18 节点通过实机只读预检，并通过模拟/静音端点重定时测试；未执行真实 H3 生成，口型和完整视频表现待真实项目验收。
- 目录重组阶段 407/407 项通过；两个启动器共 6 项隔离验证通过。ComfyUI 0.50.0 静音 MP4 2 秒、2 帧、无音轨实机兼容性验证成功；Pika 真实节点与模型枚举预检通过。

## [0.7.0] - 2026-12-24

### Added

- 可选视觉导演 CLI `production.py`：逐镜静态规划、冻结带参考图的审核页、版本 ID 批准、单镜视觉任务、不可覆盖候选与收据、质检、统计和视觉收尾；旧入口不变。
- 检查候选文件哈希、图像几何、视频时长/帧率、近黑帧、重复帧、闪烁及跨镜亮度差。身份、演出、手部、口型和审美仍须人工复核。
- 按实际记录区分估算/实测用时和成本，按真实确认的成片秒数计算每分钟指标。视觉收尾支持调色和等比留边，默认静音，不覆盖源材或已存在文件。
- 60 秒 12 镜基准剧本示例与新导演工作流指南，便于比较同一镜头的通过率、重试和耗时。

### Fixed

- 视频生产绑定正式批准的镜头素材和时长，而非仅验证批准标记；审批、输入、镜长、图或模板变化立即失效。导出暂存后重做技术质检并在发布前确认计划仍有效。
- 精简 docs：移除四份历史计划、实机验证和单次 MV 复盘，保留 Git 历史；提炼有效实机验收经验进入现行指南，修正 README 和 SKILL 文档入口，补充新版导演 CLI、审批和实机验证边界。

### Validation

- 373 项云端离线测试通过，独立 Ultra 审查 65 项专项通过（另两项静音视频测试由全量验证覆盖）；未在带真实 ComfyUI/GPU 的环境运行生成，不能视为实机画质、角色或口型验收。

## [0.6.0] - 2026-12-24

### Added

- 按对白、动作、空镜、高潮、MV 与通用类型路由本地视觉工作流；明确可配置注册表、镜头帧窗、已有时间标记、估算与选择依据。
- 锁定工作流 SHA-256 及实际输入绑定；提交前核验本机 ComfyUI 节点、参数、模型和输出端口，不静默替换模型、不重复入队。
- 增加单参考图 Qwen 视觉工作流示例，按官方 AutoGrow 动态端口布局提交。实机模型仍需验收；姿态、深度、边缘与遮罩工作流需用户配置相应实际本地图。

## [0.5.0] - 2026-12-24

### Added

- 资产规划模块支持多视角角色/场景选择、服饰、表情、版本、批准标记与 SHA-256，含源帧、姿态、深度、边缘图及局部修复遮罩的校验与绑定要求。
- 缺失或变更的资产、无效图像/遮罩或不匹配的控制尺寸均阻断，防止把模型未支持的端口当作已使用。

## [0.4.0] - 2026-12-24

### Added

- 新增离线分镜预演 `storyboard.py`，导出 HTML 播放/定位、逐镜时间轴 JSON 和连续性报告。默认静音，仅在明确指定已有音频时使用该素材。
- 可在工程内声明角色、场景及已批准的参考图，镜头按 cast / scene_id 传入参考；连续性组检查角色、场景变化及缺失资产。
- 分镜预演优先使用已选正式首帧，未晋升时使用当前已选预览，拒绝损坏和过期选择。
- 可选 `quality.storyboard_review` 关卡，批准与当前图像内容和实际镜长绑定；漫剧也保存实际配音对齐后的镜长。
- 预演实时核验参考图与当前镜头简报，改动后不复用过期候选；支持参考图 SHA-256 固定，使用已有音轨作为播放时钟，处理缓冲与定位。

### Fixed

- 按 Pika 官方 Ref2VA 规范区分原曲切片完整或部分复用（按成片帧窗判定）、漫剧对白层复用及仅借音色的音频参考；画外旁白和画外歌曲明确不驱动画内口型，显式关闭口型不再被同名角色覆盖，无词片段不虚构发声者。原素材与最终混音未改。
- 正式分镜审批采用独立版本目录、内容清单和明确版本 ID；临时预演、过期 ID 或被修改的审批产物不能误批。
- MV 实际时间轴按带词镜头对齐，支持无前奏，拒绝缺镜、非正时长和总时长不一致。
- 已有音频尾部质检失败时保留原始和上次有效素材，并停止后续流程。
- 漫剧配音复用绑定当前台词、说话人、声线设置及素材内容；删台词、改词、换人、换素材均不能混入旧音轨。旧素材保留，可手动核听后绑定。
- 首尾帧和运动提示统一解析每镜角色；显式空 cast 不再注入项目默认主角。
- ComfyUI 批量历史记录截断时按任务 ID 限频补查，避免误报超时或重复任务；修复仓库外工程路径输出异常。

- 项目入口校验、独立提示词检查和实际渲染共享镜头角色规则，避免误拒显式配角、拒绝空镜口型。
- 启动器错误或未知命令参数在项目解析和任何生产操作前退出。

### Validation

- 口型提示词追加 11 项离线回归，总计 306 项通过；未做 GPU 出片或真实口型同步精度评估。
- 四组独立开发，GPT-6.2 Astra Ultra 独立终审，295 项离线测试通过；未验证实际 ComfyUI/GPU 渲染、真实口型效果或真实浏览器播放（播放器事件模拟测试通过）。


## [0.3.0] - 2026-12-24

### Added

- 可选 `quality.enabled` 视觉候选流程，兼容旧项目；定妆独立批准、低成本预览、正式首帧、尾帧和视频按阶段选片。
- 候选文件独立保存，记录 seed、输入、内容哈希和重试原因；支持单镜单阶段 1–3 个候选、指定种子、选片及旧正式素材归档，禁止旧候选自动覆盖和未经选择晋升。
- 新增 `review_shots.py` 状态、候选 HTML 审核页、select、retry、approve-reference、render-images 等命令。只跑图片时不会启动音频或视频生产。
- MV / 漫剧统一等待审核状态与退出码 2；重点演出镜头优先验证，才渲染其他视频镜头。
- 审核强化：明确选择才可晋升；同镜改选会使依赖项失效；同输入历史候选可显式复用；重点镜批准前不预上传普通镜素材。

### Fixed

- 修复旧 `review_mv.py` 的项目 JSON 加载导入错误。

## [0.2.3]

### Added

- `run_comic.py` 新增可选的 `locked_comic` 模式，默认关闭。启用后，每镜限 4–15 秒，`music.duration` 不超过 180 秒，须与分镜总时长相差不超过 0.01 秒，纯器乐工程同样校验。
- 锁定模式下，有台词的镜头须按 `speaker` 精确匹配本地 Qwen3 `voice_design`，并显式设置 `lip_sync: false`。本地配音缺失时停止，不回退到 Edge-TTS。实测配音加 0.35 秒尾留超过镜长时停止，避免自动延长镜头。
- `tests/test_locked_comic.py` 覆盖声线写入工作流、配置校验、禁止云端回退和配音超时。`docs/SKILL.md` 同步锁定模式的工程生成规则。

## [0.2.2]

### Changed

- 移除遗留的 `config.json` 字段 `h3_audio_driven.enabled`：口型路径现由 `h3_backend` 统一决定（Pika Ref2VA 参考音频 / pi-H3 FL2VA 原生对白），旧的 i2v+r2v 旁路开关不再被读取；`render_h3_videos(audio_driven=...)` 参数仅为兼容调用签名保留，默认 `False`。同步操作手册与验证结果文档。

## [0.2.1]

### Added

- MV 默认启用首帧全部审核和视频逐镜审核。新增 `review_mv.py`，审核记录绑定文件内容，支持抽帧预览和断点续跑。
- 新增《回声》制作复盘，记录角色漂移、特写变形、歌词对轴和长镜头补帧问题。

### Fixed

- MV 无画内歌词的镜头也传入对应歌曲片段，保持音频参考与剪辑时间一致。

### Changed

- 修复 Pika MV 画外歌词镜头遗漏歌曲参考的问题。逐镜失败时在当前阶段结束后停止后续流程，避免继续生成或合成缺失素材。
- Pika 额外身份图改为显式启用，默认使用镜头参考图。同步项目制作规范和操作手册，补充工作流对照。

- **MV 与漫剧默认后端切换到 Pika H3 Flex Ref2VA**：新增 `config.json` 的 `h3_backend`，默认 `pika_h3_ref2va`，`pi_h3_fl2va` 作为可选回退。Pika 每镜使用关键帧作参考；MV 按镜裁切歌曲作为音频参考。新增竖屏与横屏工作流，保留 INT8 底模、Pika Ref2VA LoRA、LCM 六步、CFG 1 参数。
- **Pika 画内对白使用同一条 TTS 驱动口型并混音**：`lip_sync` 画内对白的 Qwen3-TTS / Edge-TTS 同时作为 Ref2VA 音频参考和成片对白；旁白、画外音仍只后期混音。pi-H3 FL2VA 回退模式继续使用首尾帧与 H3 原生对白。
- **按 MiniMax H3 官方指南复核动作提示词**：FL2VA 明确描述从首帧状态、连续可见变化到尾帧落点；Ref2VA 保持六段字段和参考标签。移除每镜自动添加的微动作、相机路径和结尾停顿模板，避免过度编排；没有运镜词不再阻断，重复运镜改为非阻断提示。Pika Ref2VA 无论是否带音频参考，都按完整参考生成的 350–500 词建议校验。
- **区分 MV 画外演唱与对白**：当 Ref2VA 收到歌曲音频参考而画面没有可见歌手时，提示词按画外演唱与歌词节奏描述，不再把歌词误写成口语对白。
- **按 MiniMax H3 规范重整 Ref2VA 提示词**：配置角色定妆图时，Pika 同时接收身份参考与本镜构图参考；动作提示按一个连贯主动作、物理过程和可见结果组织，并保留适度的身份/构图上下文。
- 更新 MV 与漫剧提示词组装、参数校验、缓存指纹、工作流模板、启动器后端选择与文档；两种流水线共用后端配置，MV 的音频参考按镜头起点和时长裁切，成片仍使用完整歌曲。
- **保留 pi-H3 FL2VA 首尾帧回退路径**：每镜在原首帧之外生成并缓存尾帧；可用 `keyframe_end_t2i_prompt` 指定终点，未填写时从 `h3_motion_prompt` 的最后动作段构造尾帧提示词，并以首帧作为图像参考。`h3_api.json` 将首尾帧分别接入 `first_frame` / `last_frame`，视频提示词明确描述起点、连续过渡和终点。
- **重做 FL2VA 缓存与校验**：尾帧独立记录内容指纹，首帧、尾帧或工作流变化会使对应视频重渲。漫剧校验检查首帧描述、尾帧提示词和过渡动作，不再套用 Ref2VA `detailed_description` 的 350 词要求；`core.prompt_lint` 增加 `--video-mode fl2va`。
- **调整 pi-H3 FL2VA 回退模式的对白与配音分工**：画内同步对白由 H3 原生生成语音和口型，跳过该镜外部 TTS；旁白、画外音及 `lip_sync: false` 的镜头继续使用 Qwen3-TTS / Edge-TTS 后期配音。FL2VA 不能用这段外部 TTS 音频驱动口型；混音保留 H3 原生对白，并静音采用后期 TTS 的镜头原生音轨以避免重复。
- 更新 README、漫剧创作规范和操作手册，说明 FL2VA 尾帧字段、提示词校验及原生对白 / TTS 的使用方式。

### Validation

- **Pika Ref2VA 实机对照**：使用同一随机种子，在钢琴侧面镜头和脸部推进镜头分别比较单场景参考与身份加场景参考，共生成 4 段约 5.17 秒短片。抽帧可见两种接法均保留大体发型和服装，脸部比例随视角变化。双参考未显示稳定优势，尚不能保证跨镜身份锁定。临时对照文件已清理。

- **图片实机对照**：Qwen Image 2.1 使用相同种子分别生成纯文字图和带参考图，均成功。参考图版本保留了短黑发和脸部污迹，面部比例仍有变化。该对照仅验证图片链路，未验证 Pika 视频中的身份一致性。
- 首帧参考输入改用 `<image1>` 指代，连接 `image_1` 并明确参考分辨率为 1024。测试覆盖节点接线。清空临时强制重渲镜号，恢复运镜校验阻断，旧式时间区间不再转换。

- **ComfyUI 实机烟雾测试**：完成 5 秒 / 124 帧 H3 FL2VA 渲染，MP4 同时包含视频与音频轨；首尾帧均成功接入导演台。
- **人物一致性未通过**：尾帧生成和视频渲染成功，但即使加入角色锚点，脸部仍有可见漂移。后续需按 Qwen Image 2.1 编辑工作流补齐 `<image1>` 引用和参考图分辨率设置后再做 A/B。
- 自动化测试精简后通过 208 项。Pika 视频对照结果见上方验证记录。

## [0.2.0] - 2026-12-13

### Changed

- **H3 提示词按官方结构重写（审计后）**：`core/h3_prompt.py` 全部改为 spec-driven——
  - **r2v 路由修正**：旧实现对每一镜都写死「青发白裙少女 = `<Subject 1>`」并要求 `Her lips move precisely with every syllable of <Audio 1>`；审计发现实际项目 24/30 镜是 `no_anchor`（空镜/配角/手部）、22/30 台词是画外音，等于让主角替旁白张嘴。现改为按 `speaker == onscreen_speaker && !no_anchor` 判定 → 该项目从 30 镜全 r2v 变为 **r2v 7 镜 + i2v 23 镜**；画外音走官方 `says in an off-screen voiceover` + `lips remain completely closed`，空镜不再出现 `<Subject 1>`。
  - **I2VA 补全**：MV 与旁白镜原先**没有画风、没有角色锚点、没有开场构图**，现全部注入（`style_suffix` / `character_anchor` / `keyframe_t2i_prompt` 压缩成开场构图句）。
  - **运镜归一**：新增 `normalize_camera_terms()` 把 `dolly in` / `crane up` / `orbit` / `whip pan` 等自由词改写为官方枚举（Push In / Pull Out / Truck / Pedestal / Pan / Arc Shot…）；锁机位模板句（`stays locked off` 等）进入机器校验。
  - **台词镜 soundscape**：自动剥掉 `no dialogue / no narration / no singing` 禁令，避免与台词自相矛盾。
- **口型改为生成时音画联合，彻底移除后处理**：有台词的镜自动切 H3 r2v，首帧作 `<Picture 1>`、TTS 作 `<Audio 1>`，H3 直接生成与台词同步的嘴型；无台词镜继续 i2v。实测 pi-H3 1.5 2 步约 **90–95 秒/镜**（比 LongCat 10 分钟快 6 倍），抽帧确认嘴型随台词开合、角色/场景基本保持。
- 删除 `core/lipsync.py`、`core/latentsync.py`、`tests/test_lipsync.py`、`run_comic.py` 第 7 阶段「对口型精修」及 `config.json` 的整个 `lipsync` 段；漫剧阶段数回到 6。
- 新增 `config.json` 的 `h3_audio_driven.enabled`（默认 `true`，设 `false` 全部退回 i2v）。
- `core/workflow_runner.py`：按台词自动选 r2v/i2v（路由逻辑抽到 `core/h3_prompt.resolve_voice_mode()`，校验与渲染共用同一判定）；`_apply_r2v_audio()` 把 i2v 组换成 r2v 组并接 `LoadAudio`；渲染指纹纳入配音文件签名，改配音自动重渲。
- `core/h3_prompt.build_r2va_prompt()`：按官方 MiniMax H3 **Ref2VA** 格式（`subject_definitions` / `summary` / `retention_analysis` / `detailed_description` + `<d>[Chinese] 台词</d>` + 情绪）拼装，完整写入 `project.json` 的角色锚点与画风——pi-H3 1.5 对此敏感，简单提示词效果会明显变差。
- `core/project.py` 新增机器校验（`config.json` 的 `lint.camera_template` 控制运镜检查为 `error`/`warn`/`off`）：每镜必须含官方运镜词、不得含锁机位模板句；`lip_sync: true` 但缺 `narration` / 说话人是画外音 / 该镜 `no_anchor` 直接报错；另对重复句式、中文 `emotion`、尾部空档、r2v 提示词不足 350 词给出警告。
- `docs/SKILL.md`：新增 `onscreen_speaker` 项目键、逐镜 `lip_sync`、官方 H3 运镜词表与口语→官方词映射、锁机位模板禁令清单、r2v 提示词长度要求；`README.md` 与操作手册同步新的 r2v 路由说明。
- 工作流切换 pi-H3 1.5：两套 `h3_api*.json` 的 adapter 改为 `pi_h3_1_5_2step_adapter.safetensors`，scheduler 改 `max_raw_t=1.0` / `final_step_size_scale=0.5`；并在模型链路插入 DopeRef LoRA（`minimax_h3_DopeRef_lora_diff.safetensors`，3.95GB，`LoraLoaderModelOnly@1.0`）锁 `<Picture>` 身份、减少跨镜换脸。旧 1.0 adapter 保留作回退。
- `core/comfy_client.upload_audio()`：复制本地音频到 ComfyUI input（本机 `/upload/audio` 返回 405，不用该接口）。
- `core/render_cache.py` 撤销全局指纹旁路，改为 `render_cache.force_shots` 按镜号强制重渲；`task_timeout_sec` 配置驱动。
- **r2v 幽灵声静音**：`run_comic.py` 新增 `_r2v_slots()`，`_build_ambience_track(..., muted=...)` 让 H3 自己配音的镜在环境音轨里直接填静音，不再把模型原生人声压到 −18 dB 垫在 TTS 下面。
- **r2v 镜取最近网格帧**：`core/h3_grid.py` 新增 `snap_h3_frames_nearest()` / `h3_frames_for_duration_nearest()`，r2v 用最近吸附（4.5 秒 → 107 帧而非向上吸到 124 帧）、i2v 仍向上吸附；`core/workflow_runner.py` 把 `target_frames` 纳入 `stable_seed` / `fingerprint`，改镜长自动重渲。
- **`emotion_en`**：r2v 镜的英文语气描述写进 H3 提示词，中文 `emotion` 继续喂本地 Qwen3-TTS；两者缺一会有 lint 警告。
- 删除 `project.json` 的死字段 `lipsync.shot_ids`。
- **尾部空档校验改用实测配音**：`core/project.py` 新增 `measure_voice_durations()`，`validate_project(..., voice_durations=...)` 优先用 `output/tts/voice_XXX` 的实测时长判定空档，没有配音时才退回 0.33 秒/字估算（原先对停顿长的台词误报）。
- **《废墟星海钢琴曲》第1集 `project.json` 按新版 `docs/SKILL.md` 重生成**：30 镜运镜全部改为官方运镜词、删除锁机位模板句，r2v 收到 2 镜（15、26，女主正脸开口），`detailed_description` 367 / 358 词；镜长按实测配音收紧为「配音 + 0.8 秒（下限 2.0 秒）」，总长 133.0s → 107.9s，`music.duration` 改 112 秒，运镜时间点同步重切。
- **工作流模板口径对齐**：`workflows/acestep_api.json` 移除硬编码 `bpm=128` / `keyscale=G major` / `duration=150` / `language=zh`，改为由 `apply_acestep_params()` 在运行时注入（未传入则取中性默认）；`workflows/t2i_comic_api.json`、`workflows/t2i_mv_api.json` 的 `negative_prompt` 改为英文官方列表（`low quality, blurry, deformed, extra limbs, bad hands, watermark, on-image text, cartoon, flat shading`），去掉中文否定词。
- `core/h3_prompt.py`：`dolly zoom` 不再映射为非官方复合短语 `push in while zooming out`，改为官方口径 `push in at fast speed`。
- `project.json`（第1集）：`style_suffix` 移除 `cinematic`，与 `_adapt_style_for_h3()` 对抽象画质词剥离的口径一致；shot 19 `keyframe_t2i_prompt` 扩充至 240 词、`h3_motion_prompt` 扩充至 ≥150 词，消除剩余 `t2i_thin_prompt` / `h3_thin_prompt` warn。
- `docs/SKILL.md`：第 173 行 `style_suffix` 示例移除 `cinematic`。
- **验证**：`config.json` 的 `lint.prompt_lint` 已改为 `error`；`python -m core.prompt_lint` 对第1集工程返回 `0 error / 0 warn`，门禁通过，可安全进 GPU 渲染。

### 验证（实测）

| 方案 | 耗时/镜 | 结果 |
|---|---|---|
| MuseTalk 1.0 | — | DWPose 检不出风格化 3D 脸 |
| LongCat 480P | 10.2 分钟 | 可用但太慢 |
| LatentSync 1.5 | 79 秒 | 嘴部糊化、脸部变形，质量不可用 |
| **H3 r2v 音画联合** | **94 秒** | **口型同步、身份接近，采用** |

- 端到端验证通过真实流水线 `render_h3_videos()` 跑镜 15，日志显示 `r2v 音画联合（TTS 驱动口型）`，94.4 秒出片 768×1376。
- 测试：全套 155 项通过，`compileall` / `git diff --check` 干净。

## [0.1.10] - 2026-12-13

> 自 `0.1.9`（`56f3faa`）以来的增量：GPU 前提示词/参数拦截门禁落地、H3 提示词模板按官方 §4.2 改成连续散文、ACE-Step 器乐口径修正，以及配音「全片同一女声」的死代码修复。上方 `[Unreleased]` 段的 H3 提示词重写与口型改造与本版本同一提交发布。

### Added

- **`core/prompt_lint.py`：GPU 前提示词/参数拦截（28 条规则）**——逐条带官方依据，覆盖 Qwen-Image 2.1 / MiniMax H3（含 pi-H3 1.5）/ Qwen3-TTS / ACE-Step 1.5 的格式与参数口径。已挂进 `validate_project()`，档位由 `config.json` 的 `lint.prompt_lint`（`off` / `warn` / `error`）控制，漫剧入口额外传入声线映射做原生语言比对；也可单独跑 `python -m core.prompt_lint <project.json> --workflows t2i=…,h3=…,tts=…,acestep=… --mode error --out lint.txt`（28 条中 `h3_abstract_adjectives`、`workflow_format_unsupported` 为用户追加）。
- `tests/test_prompt_lint.py`：41 项（规则单测 + 两个 sample fixture「零 error」回归 + CLI 报告回归）。
- `workflows/tts_qwen3_custom_api.json`：`Qwen3CustomVoice` 路线工作流（此前只有 `VoiceDesign`）。

### Fixed

- **配音全片念成同一个女声**：`run_comic.py` 算出的 `QWEN3_VOICE_PRESETS` 从未写进 TTS 工作流（`_qwen3_tts_batch` 只传四元组），`Qwen3CustomVoice.speaker` 一直是模板里写死的 `Serena`——旁白、男主、反派全部同一个女声。现透传 `preset`。**修复前渲染的 `output/tts/` 是脏数据，重出需先删除**。
- **中文台词用了英/日原生声线**：默认映射改为中文原生五音色（`旁白`/`老者`→`Uncle_Fu`、`男主`→`Dylan`、`女主`→`Serena`、`反派`→`Eric`、`萝莉`→`Vivian`），弃用 `Aiden` / `Ryan` / `Ono_Anna`；工程根 `voice_presets` 可覆盖，配音与 lint 读同一张表。
- **说话标签查不到就静默放行**：新增 `core/prompt_lint.normalize_speaker_label()`，`run_comic._norm_speaker()` 改为委托同一张归一表（`女机械师`→`女主`、`地底`→`旁白`），lint 不再漏判。
- **ACE-Step 器乐轨 `language` 写死 `zh`**：`core/workflow_runner.py` 抽出 `apply_acestep_params()`，`lyrics` 为 `[Instrumental]` 或被剔空时自动置 `unknown`，带词演唱保留模板值。
- **BGM 每轮换曲不可复现**：`music.seed` 现可透传（同时写入 ACE-Step 文本编码节点与 KSampler，并打印生效 seed），不写才随机。
- **漫剧 BGM caption 堆否定词**：`run_comic.py` 不再自动追加 `instrumental only, no vocals, no singing`（官方点名的互斥/否定式 caption）。

### Changed

- **H3 提示词模板改为一镜到底的连续散文**：官方 `base-en.txt` §4.2 明确 `At 00:0X.000` 只标**真切镜点**、首镜不写时间戳，`[Shot N]` 由脚本自动补。`core/h3_prompt._timeline_body()` 不再输出 `From … to …`，改为把历史 `[0s-2s]` 区间折叠成 `, then ` 顺承散文并删除 `_clock()`；默认 `overall_soundscape` 改为纯肯定式（1–4 句），不再写 `no dialogue / no singing` 禁令。
- **`docs/SKILL.md` 阶段三重写**（已同步到安装位 skill）：新增「0. 四模型官方口径骨架」——`keyframe_t2i_prompt` 八段散文骨架与硬禁令（比例数字、渲染器堆叠词、数字年龄、否定句、style/negative 互斥）、`h3_motion_prompt` 连续散文口径、`emotion` 字数反推公式（`(duration − 0.8) ÷ 0.33`：4 秒 ≤9 字、5 秒 ≤12 字）、`music.tags` 512 字符与 5–12 关键词；画风 A/B 两套 `style_suffix` + `negative_prompt` 重写，去掉 `vertical 9:16` 与 `Unreal Engine 5 / Octane render`。
- 操作手册第 3 节「`h3_motion_prompt` 仍按 `[0s-2s]` 简写」改为连续散文口径。
- `tests/fixtures/comic.sample.json` / `project.sample.json` 重写为官方形状，并由「零 error」测试锁住。

### 验证

- `python -m unittest discover -s tests` → 212 项中 **209 通过 / 3 失败**（本分支此前记录 155 项）。3 项失败均为**断言过期**，非功能回归，测试未随本轮行为变更更新：
  - `test_h3_prompt.BuildPromptTests.test_style_and_opening_composition_lead_the_shot`：`_adapt_style_for_h3()` 按官方建议剥离 `cinematic` / `photorealistic` 等抽象画质词，`photorealistic 3D render, cinematic` 现输出为 `3D render.`，断言仍要求原文打头。
  - `test_h3_prompt.R2VAPromptTests.test_official_ref2va_structure`：`_emotion_clause()` 只注入英文语气（pi-H3 1.5 正文需英文），中文 `emotion` 不再进 H3 提示词，断言仍要求 `平静里带一点恨意` 出现。
  - `test_project.DeadAirLintTests.test_measured_voice_exposes_dead_air_the_estimate_missed`：空档提示改写为 `台词（实测配音）2.2s，镜长 4.0s，尾部约 0.6s 空档。`，实测判定行为未变，断言仍匹配旧文案 `实测配音 2.2s`。
- 第1集实工程（`projects/comic/废墟星海钢琴曲/第1集/project.json`）：整改前 160 命中 / 74 error（`h3_range_notation`×30、`h3_duration_out_of_range`×22、`tts_line_overruns_shot`×18、`t2i_numeric_age`×2、style/negative 打架×1、慢语速×1）；用户整改后复核 **0 error / 77 warn**（`h3_frame_snap`×30、`h3_thin_prompt`×23、`t2i_thin_prompt`×22、`h3_abstract_adjectives`×1、`t2i_steps_low`×1），`validate_project()` 通过。
- 本版本**无 GPU 实跑**：提示词与参数改动只经离线测试与 lint 校验，画面/音质效果需实机复核。

### 已知 / 决策

- `lint.prompt_lint` 仍取 `warn`；error 清零后改为 `error` 也不会拦停当前工程。
- 提示词厚度（t2i 22 条 / h3 23 条 warn）与 t2i `steps=25`（官方发布管线 40–50）待用户决定是否加厚 / 调整。
- 第1集 `output/tts/` 是修复前产物（全部 `Serena`），重出需删除后重新配音。

## [0.1.8] - 2026-12-12

> 自 `0.1.7`（`7aaa682`）以来的增量：对口型提示词去硬编码、配音取用加固、测试与文档同步。

### Fixed

- 对口型工作流的正/负向提示词原写死为「青发白裙少女」，换角色/画风即失效；现由 `project.json` 的 `character_anchor` + `style_suffix` 与 `negative_prompt` 自动拼装，并支持 `project.json` 的 `lipsync.positive_prompt` / `lipsync.negative_prompt` 覆盖。
- 对口型阶段原先用通配符取配音，可能命中空文件；改用与配音阶段共用的 `_find_voice()`（带体积校验）。

### Changed

- `core/lipsync.py`：`run_lipsync()` / `build_prompt()` 增加 `project` 入参，提示词与项目角色、画风保持一致；移除未使用的 `import json`。
- `docs/SKILL.md` / 操作手册 / CHANGELOG：补充「对口型提示词由 project 派生」的说明。

### 测试

- `tests/test_lipsync.py` 8 项通过（帧数规则、配置默认、项目级/逐镜选择、LongCat 节点校验、提示词由 project 派生与覆盖）；全套 `python -m unittest discover -s tests` 125 项通过；`compileall` 与 `git diff --check` 干净。本次未执行 15/26 的实际 LongCat 生成与口型人工确认。

## [0.1.7] - 2026-12-12

> 自 `0.1.6`（`d7e1c8e`）以来的增量；包含对口型选中/回退修复、测试与文档同步。

### Added

- **`core/lipsync.py`** / **`tests/test_lipsync.py`**：LongCat 1.5 480P 对口型工作流、帧数规则、项目级/逐镜选择与节点测试；漫剧阶段表增至 7 阶段。

### Fixed

- 对口型阶段未把 `project` 传给 `selected_ids()`，导致 `project.json` 的 `lipsync.shot_ids` 实际无效、阶段可能空跑；现传 `validated` 并选中 15/26，逐镜 `"lipsync": true` 也生效。
- `fallback_on_error` 此前未被读取；现生效：`true` 逐镜回退原视频并继续，`false` 抛出并中止阶段/运行，不再静默继续。
- 对口型工作流的正/负向提示词原写死为「青发白裙少女」，换角色/画风即失效；现由 `project.json` 的 `character_anchor` + `style_suffix` 与 `negative_prompt` 自动拼装，并支持 `project.json` 的 `lipsync.positive_prompt` / `lipsync.negative_prompt` 覆盖。
- 对口型阶段原先用通配符取配音，可能命中空文件；改用与配音阶段共用的 `_find_voice()`（带体积校验）。

### Changed

- `docs/SKILL.md`：运镜/动作设计改为有意图的镜头语言（运镜词库 + 情绪映射表、两段结构、景别节奏、动作具体写法），禁止默认慢推；画风改为「写实 3D（默认）/ 2D 动画」二选一且两套提示词成对使用。
- 二采精修范围改为配置驱动：`refine.apply_to="all"`（默认，全部镜头）或 `"climax"`（仅高潮镜）；实机 A/B 显示精修后分辨率 864×480 → 1376×768、耗时 +47%、显存未 OOM。
- 新增 `delivery_size`（`config.json` 的 `comic` / `mv`，或 `project.json` 同名字段覆盖）：合成按精修后的物理尺寸交付（768×1376 / 1376×768），不再被 H3 基础分辨率缩回；要 1080p 需另加最终超分。
- 现有漫画工程按写实 3D 三件套改写：`style_suffix` / `negative_prompt` / `character_anchor` 同步，避免风格词与 `anime girl` 锚点冲突；修正服装描述自相矛盾（`fully covering` 与 `torn tattered` 冲突导致露肤），并接入 `character_ref_image` 锁角色。
- `character_ref_image` 只对未标记 `no_anchor` 的镜头注入，空镜/配角/插入镜不再被主角参考图串脸。
- 新增可选对口型阶段：`project.json` 的 `lipsync.shot_ids` 指定正脸关键镜（默认 15、26），用 LongCat 1.5 八步蒸馏在 480×864 上重生成唇形并替换该镜视频；`config.json` 只放机器参数。帧数满足 `N-1` 可被 4 整除、音频自动补边，失败回退原视频。其余镜按背/侧/手部/空镜规避；本项目 5/6/13/17/23 仍是正面/侧面/中景，未重拍前不会对口型。漫剧阶段表增至 7 阶段。

### 验证

- 实机 A/B（详见 `docs/REAL_ENV_VERIFICATION_RESULT.md`）：t2i cfg 2 vs 4 无质量收益，维持 2.0；H3 2 步 vs 4 步几乎无差别，维持 2 步；画风 2D vs 写实 3D 差距显著，默认改为写实 3D；latent_upscale 精修有效，已推广到全部镜头。

### 测试

- `tests/test_lipsync.py` 8 项通过（帧数规则、配置默认、项目级/逐镜选择、LongCat 节点校验、提示词由 project 派生与覆盖）；全套 `python -m unittest discover -s tests` 125 项通过；`compileall` 与 `git diff --check` 干净。本次未执行 15/26 的实际 LongCat 生成/口型人工确认。

### 文档

- README / SKILL / 操作手册 / CHANGELOG / 验证结果统一为：`shot_ids` 放 `project.json`，`config.json` 只放机器参数；手册 config 示例移除 `shot_ids` 并加注释。MuseTalk 已装但保留，不进入主流程。

### 已知 / 决策

- MuseTalk 在这张青发写实 3D 脸上 DWPose 检测不到人脸（mask 为空），保留不影响流程；LongCat 1.5 8 步 / 480×864 / Q3_K_M / block_swap 15 为当前对口型路径。
- 15/26 之外的 5/6/13/17/23 仍是正面/侧面/中景，未重拍前不会对口型；若要“其他镜用背/侧/手部规避”，需重拍/改分镜或把这些镜加入 `shot_ids`，或接受不对口型。

## [0.1.6] - 2026-12-12

> 自 `0.1.5`（`34deb5e`）以来的增量；提交 `b7a4081`。

### Fixed

- 拼接不再把镜头强行拉伸到固定 9:16：目标尺寸从 H3 工作流推导，改用保持比例的 `scale + pad` 补边，避免约 5–7% 变形。
- 首帧与视频续跑改为内容指纹判定（提示词 / 时长 / seed / 首帧素材 / 工作流 / 精修配置），输入变化后自动重做该镜，不再因文件存在而静默复用旧片；seed 改为按内容稳定派生。
- 阶段编号改为从唯一的声明表派生，不再出现漫剧 `5/5`、MV `4/4` 与实际 6 阶段不符的情况。
- 漫剧 / MV 成片改为先写临时文件再发布：失败时旧 `成片.mp4` 不会被破坏，归档与恢复均由 `finalize_movie` 保证。
- 漫剧合成时检测配乐与成片目标时长的差距；超过 5s 警告，并给结尾加 2.5s 淡出，避免硬截。
- 无参数启动多工程时交互选择，不再静默取最新；非交互环境要求显式传入 `project.json` 或目录。

### Changed

- 工作流模板清理（仅模板占位值，运行时仍由 runner 覆盖）：漫剧首帧改为 720×1280、MV 首帧改为 1280×720（均为严格 9:16 / 16:9）；ACE-Step 示例歌词清空、时长占位改为 150s、seed 置 0；Qwen3-TTS 种子改为 32 位 880000、示例文案改为占位文本。保留 ACE 8 步/cfg1 与 TTS 节点结构。
- 工作流注入改为声明式参数模板（`core/workflow_template.py`）：注入点按"角色 + 逻辑参数"查找节点，节点改名只需改一处模板规则，并由离线测试覆盖。
- `projects/` 默认加入 `.gitignore`，素材与成片不进入版本库（`project.json` 如需追踪需单独处理）。

### 验证

- `python -m unittest discover -s tests -t .` → 114 项通过；`python -m compileall -q core run_mv.py run_comic.py tests` 通过。
- 本次增量共 22 个文件，+863 / -175 行。
- 实机 A/B（ComfyUI 0.48.2 / RTX 5070，详见 `docs/REAL_ENV_VERIFICATION_RESULT.md`）：ACE 空歌词冒烟 7.6s 通过；t2i cfg 2 vs 4 与 H3 2 步 vs 4 步均无明显质量收益，维持 cfg 2.0 / H3 2 步 / ACE 8 步 cfg1。

## [0.1.5] - 2026-12-09

> 自 `0.1.4`（`4793d69`）以来的增量；提交 `06c18ee`。

### Docs

- `docs/OPTIMIZATION_PLAN.md` 新增「自动化边界与人工职责」：明确脚本/调度方与人的职责划分，避免把设计边界误当作待补缺口；README 文档索引同步指向该节。

## [0.1.4] - 2026-12-09

> 自 `0.1.3`（`0c0adc9`）以来的增量；提交 `8dc07c2`。

### Docs

- `0.1.0` 段整体规模改为标注"截至 `7802cdf`"，避免 CHANGELOG 追加自身记录后行数自指失效。
- 真实环境验证清单第 17 项补充判据：首帧应保留 `keyframe_t2i_prompt` 的构图与场景，不是参考图本身的复制。

## [0.1.3] - 2026-12-09

> 自 `0.1.2`（`24c2350`）以来的增量；提交 `7802cdf`。

### Docs

- 更新 `0.1.0` 段的整体规模为 `git diff main..HEAD`（全部已提交）：40 个文件、+3252 / -404 行。
- 澄清 `0.1.1` 验证段的 `git diff --check` 范围：工作区 exit 0；`git diff --check main` exit 2，仅 3 个 markdown 引用块行尾硬换行（有意保留），与 `0.1.0` 段表述一致。

## [0.1.2] - 2026-12-09

> 自 `0.1.1`（`979d286`）以来的增量；提交 `2f25388`。

### Fixed

- `h3_ambience_gain_db` 明确拒绝布尔值，与 `core/project.py` 中其它数值字段的约定一致；补充 `inf` / `-inf` / `nan` 的校验测试。

### Docs

- `docs/SKILL.md` 与操作手册补充 `character_ref_image` 可选字段说明（路径写法、作为 `image_1` / "Picture 1" 参考的作用、不填时的行为）。

## [0.1.1] - 2026-12-09

> 自 `0.1.0`（`c7dbd43`）以来的增量；主要提交 `b84b2d4`。

### Added

- **`core/h3_grid.py`**：H3 帧网格工具，按官方 `17k+5` 向上吸附并封顶 362 帧（15s）。
- **`core/h3_prompt.py`**：按官方 I2VA 结构包装提示词（首行对齐指令 + 三个核心字段），并检测时间标记是否超出镜头时长。
- **`core/music_tags.py`**：ACE-Step tags 净化逻辑抽为公共模块，两个入口共用。
- **`run_comic.py`**：`_build_ambience_track()` 抽取 H3 原生环境音并按槽位对齐混入成片（默认 `-18dB`，可关闭）。
- **测试扩充**：新增 H3 帧网格、I2VA 提示词、tags 净化、deadline、环境音与参考图测试，总数由 68 项增至 **96 项**；新增 `tests/__init__.py` 支持 `-t .` 发现模式。

### Changed

- **H3 渲染**：按帧网格请求帧数；`h3_motion_prompt` 自动包装为 I2VA 结构；超长镜头按上限渲染并提示拆镜；二采改为 `mode=latent_upscale` / `sampler=res_multistep` / `skip_fl2v=true`。
- **合成时间对齐**：`concat_video_segments()` 去掉 `setpts` 变速，改为源长截断 / 源短 `tpad` 定格末帧补齐。
- **首帧**：`cfg` 由 4 改为 2；新增可选 `character_ref_image`。
- **请求可靠性**：整体 deadline 贯穿 `_get_json()` 的单次读取、退避与重试；`wait_for_all()` 在 deadline 耗尽时逐镜记录失败。

### Fixed

- **角色参考图**：改用 `TextEncodeQwenImage21` 官方 `image_1` 键与 "Picture 1" 提示词引用，替换非官方的 `image_2` / `<image2>`。
- **`h3_ambience_gain_db`**：新增有限数字校验，非法值在加载工程时报错而非合成中途失败。
- 详见下方 `0.1.0` 段的累计记录（请求 P0、Pipeline、静默失败、歌词标记等修复）。

### Verification

- `python -m unittest discover -s tests -t .` → 96 项通过；`compileall` 通过；工作区范围 `git diff --check` 干净（exit 0）。`git diff --check main` 仍 exit 2，仅 3 个 markdown 文件的引用块行尾硬换行（有意保留的换行语法），与下方 `0.1.0` 段表述一致。
- 真实环境验证清单扩充至 17 项（`docs/REAL_ENV_VERIFICATION.md`）。

## [0.1.0] - 2026-12-09

### 提交索引

| 提交 | 主题 |
|---|---|
| `c9f7240` | Add resilient ComfyUI requests and adaptive polling |
| `eaf45da` | Add shared project validation and pipeline primitives |
| `283fbec` | Add FFmpeg wrapper and cached media duration probing |
| `8e890ec` | Document optimization implementation plan |
| `454bd8e` | Improve pipeline reliability and add batch rendering with offline tests |
| `ae0dab1` | Improve ACE-Step song duration budget and structure markers |
| `8be1381` | Align ACE-Step practices with official docs |

整体规模（截至 `7802cdf`，`git diff main..7802cdf`）：40 个文件变更，+3252 / -404 行。

### Added

- **`core/comfy_client.py`**
  - `ComfyRequestError(status, transient)` / `ComfyDeadlineError`：异常自带分类元数据，不再从消息文本正则反解状态码。
  - `queue_prompts()` / `wait_for_all()` / `batched()` / `set_output_prefix()`：按镜 key 映射、POST 不重试、单次 `GET /history` 合并轮询、历史被清理时按 id 补查、批量上限 8。
- **`core/project.py`**：`validate_project()`，校验根节点 / 镜号唯一 / 渲染必填字段 / 时长与 `music.duration` 一致 / MV 歌词行数铁律；新增 `intro_target` / `outro_target` 正数校验。
- **`core/pipeline.py`**：`run_pipeline()`（`(project, state)` 回调 + 共享 state + 阶段状态记录）、`temporary_work_dir()`（每次创建唯一 `_run_*` 子目录）、`print_status_summary()` / `has_failures()`。
- **`core/media_utils.py`**：`run_ffmpeg()` 统一 FFmpeg 调用（argv、超时、错误截断、缺二进制可读报错）；ffprobe 优先 + 按 mtime/size 缓存媒体时长。
- **`core/workflow_runner.py`**：按镜批量准备 / 提交首帧与视频工作流，输出按 `prompt_id → 镜号 → 文件` 映射；`_copy_audio` / `_copy_images` / `_copy_videos` 提取公共输出拷贝逻辑；视频渲染按 H3 帧网格取帧数并套官方 I2VA 提示词结构；首帧支持可选 `character_ref_image`。
- **`core/h3_grid.py`**：`snap_h3_frames()` / `h3_frames_for_duration()`，按官方 17k+5 网格向上吸附并封顶 362 帧（15s）。
- **`core/h3_prompt.py`**：`build_i2va_prompt()` 按官方 I2VA 结构包装（首行对齐指令 + `integrated_multimodal_description` / `overall_soundscape` / `non_diegetic_music`），`max_time_marker()` 检测提示词时间点超出镜头时长。
- **`core/music_tags.py`**：从 `run_mv.py` 抽出的 ACE-Step tags 净化（人声冲突标签、BPM / 调性描述、关键词数量上限），两个入口共用。
- **`run_comic.py`**：`_build_qwen3_workflow()` / `_qwen3_tts_batch()` / `_voice_request()`，本地 Qwen3-TTS 按镜批量合成并记录 `success`/`fallback`/`failed`；`_build_ambience_track()` 抽取 H3 原生环境音并按槽位对齐。
- **`config.json`**：新增 `batch_size` / `max_batch_size` / `poll_history_limit`。
- **`README.md`**：项目简介、快速开始、配置表、产物与保留规则、失败语义、文档索引。
- **`tests/`**：11 个离线测试文件 + 2 个 sample 工程夹具，共 **96 项**测试（请求、批量 API、批量接入、校验、Pipeline、入口冒烟、FFmpeg、ACE-Step 参数、H3 帧网格、H3 提示词、tags 净化）。
- **`docs/REAL_ENV_VERIFICATION.md`**：17 项真实环境验证清单（需在有 GPU / ComfyUI 的机器上执行）。

### Changed

- **文档结构**：`README.md` 留在根目录；`SKILL.md`、操作手册、`OPTIMIZATION_PLAN.md` 移入 `docs/`，所有互相引用改为 `docs/xxx.md`；`OPTIMIZATION_PLAN.md` 步骤 1–10 标记完成，新增第 11 节（ACE-Step 前奏 / 尾奏治理）。
- **两个入口**：加载 JSON 后立即校验；阶段由 `run_pipeline()` 编排并输出 `logging.INFO` 边界；打印逐镜状态汇总，有失败时 `sys.exit(1)`；`.ps1` / `.bat` 透传 `$LASTEXITCODE`。
- **首帧 / 视频 / TTS**：改为按镜批量提交；每镜写入唯一 `filename_prefix`（`keyframe/{sid}_`、`video/{sid}_`、`audio/tts_{sid}`）；单镜失败隔离，不覆盖已成功结果；视频先完成所有首帧上传再提交。
- **FFmpeg**：入口内 5 个位置共 7 次直接 `subprocess.run([ffmpeg_bin()/ff, ...])` 全部迁移到 `run_ffmpeg()`；剩余 `subprocess.run` 仅用于 `mediakit-cli` 与 `pip`。
- **合成临时目录**：两个 `step4_compose` 使用 `temporary_work_dir()`；成功只清理本次创建的 `_run_*` 子目录，失败保留诊断文件。
- **ACE-Step 生成侧**：`_estimate_song_duration()` 增加预算下界（`字数/2.7 + intro_target + outro_target`，默认 8+7 秒）；结构标记改为空 `[Intro]` / `[Outro]`；`_sanitize_music_tags()` 在 `bpm` / `keyscale` 参数已设置时剔除 tags 中的 BPM / 调性描述并提示关键词过多。
- **ACE-Step 官方实践对齐**：纯音乐标记由 `[inst]` 改为官方 `[Instrumental]`；歌词括号统一按"背景和声"语义处理；`docs/SKILL.md` 补充 6–10 音节、组合标记不要堆叠、`intro_target`/`outro_target` 字段说明；`docs/OPTIMIZATION_PLAN.md` 记录联网核对来源与 Repaint 前置条件修正。
- **首帧与二采工作流参数**：首帧 `cfg` 由 4 改为 2（cfg 1 时负向提示词不生效，cfg 2 更贴合复杂提示词）；`MiniMaxH3DirectorRefine` 改为 `mode=latent_upscale` / `sampler=res_multistep` / `skip_fl2v=true`。
- **合成时间对齐**：`concat_video_segments()` 去掉 `setpts` 变速，改为"源长于槽位则截断、源短于槽位则 `tpad` 定格末帧补齐"，成片动作速度与渲染素材一致。

### Fixed

- **请求可靠性 P0**：读超时 / 连接重置（`OSError`、`HTTPException`）归为瞬时错误参与重试；4xx / 无效 JSON 等永久错误立即抛出，不再白等 1200s；`_get_json()` 的单次读超时、退避与重试全部受整体 deadline 约束，耗尽时抛 `ComfyDeadlineError`（`wait_for_all()` 记为逐镜 `failed`），不再出现"整体超时后仍继续重试"。
- **Pipeline 原语**：`run_pipeline` 不再丢弃阶段返回值，`state` 可在阶段间传递 `audio` / `durations`；`temporary_work_dir` 修复 `exist_ok=True` 误删既有目录的缺陷。
- **静默失败**：合成缺素材 / 缺 FFmpeg 从"跳过并假装成功"改为抛错并计入失败汇总；首帧 / 视频未捕获输出、Qwen3-TTS 失败均记录为 `failed`。
- **歌词标记风险**：不再注入 `(instrumental intro)` / `[end]`；新增 `_clean_lyrics()` 主动剔除用户写成的独立器乐说明行（半角与中文全角括号均识别），避免被模型当背景和声唱出；歌词被剔除为空时显式警告将生成纯器乐。
- **校验强度**：对齐 `docs/SKILL.md` 铁律（时长总和、narration 行数），并校验渲染必填字段 `h3_motion_prompt`；新增 `h3_ambience_gain_db` 必须是有限数字的校验。
- **角色参考图**：改用 ComfyUI `TextEncodeQwenImage21` 官方 `image_1` 键与 "Picture 1" 提示词引用，替换非官方的 `image_2` / `<image2>` 写法。

### Removed / 待办

- 根目录的 `OPTIMIZATION_PLAN.md` / `SKILL.md` / 操作手册已移动至 `docs/`（Git 识别为 rename）。
- `docs/OPTIMIZATION_PLAN.md` 第 11 节的 **Repaint 局部重绘**仍为待办：当前 comfy-core 原生节点没有 `task_type` / `src_audio` / `repainting_start` / `repainting_end`，需先确认是否安装官方 `ACE-Step-ComfyUI` 自定义节点并启动本地 server（`127.0.0.1:8002`）。

### Verification

- `python -m unittest discover -s tests -t .` → 96 项通过。
- `python -m compileall -q core run_mv.py run_comic.py tests` → 通过。
- 两个 `.ps1` 经 PowerShell Parser 检查无语法错误；`git diff --check main` 仅报 3 个 markdown 文件引用块的行尾硬换行（有意保留的换行语法），无其他空白问题。
- 无 GPU / ComfyUI 的验证边界已写入 `docs/REAL_ENV_VERIFICATION.md`，待实机逐项确认。
