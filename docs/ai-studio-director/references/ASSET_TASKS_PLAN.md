# 素材任务管理：双流程、共享资产库（0.9.0 指南）

> A/B/C 已在第1–8项之后接入 0.8.0。本指南涵盖实际 CLI、数据格式和明确未验证的边界；本页保留历史组件细节。0.11.0 新旧工程实际正式生产统一迁移至导演台，参见 [现行指南](PRODUCTION_GUIDE.md)；MV 以音乐定稿与已批准时间轴为准，旧记录不会自动成为新审批。

## 0.9.0：提交恢复与可执行待办（整合原计划 0.8.1）

- `render-plan` 仍是显式规划；`render <task_id> <render_plan_id>` 使用已批准相同配方。仍有效的同效果成功候选重复请求复用已存在记录，单独修改预算不会重排；新提交仍受当前预算限制。确需不同候选请明确变动种子/配方重新规划，不盲目消耗预算。
- 服务返回 job ID 后立即写不可变提交凭据。如果等待中断，`status` / `flow` 会显示 submitted，按其精确参数执行 `python -m ai_studio.cli.asset_tasks <项目> recover <task_id> <attempt_id> <render_plan_id>`。只查询以前的作业；核验原图、当前配方、依赖、输出前缀及尺寸；完成后产生候选，不自动批准或晋升。仅修改预算时仍可用旧提交收据中的原 render_plan_id 恢复同效果任务。已接单后出现本地读写故障或缺少可验证的终态证据时保留 submitted，恢复查询，而不是视同永久失败；只有服务明确报告终态错误才登记失败。即使作业已被接单，其尺寸/审批不合格也不会进入候选。
- 对于无可验证 job ID 的 unconfirmed/旧中断，先查看本机 ComfyUI 的队列、历史和输出，不自行补填 ID、不重复提交。如确认已有图可将其作为独立已审导入素材固定 SHA；确需新候选时明确修改配方/种子后重新规划。旧尺寸不正确的候选不能登记。
- 看板按当前审核页、已批准决定、晋升预览和实际登记证据分别提供 review、approve、promote 和 promote --apply 等显式命令，可供操作者下一步决定；绝不自动提交批准或登记。
- 只读 plan_project 在单次调用内部复用素材 DAG 和批准文件快照，结束前重新核验；渲染/审批/交付仍实时检查。128 镜共享道具的模拟测试：DAG 129→1 次，素材图读取 129→2 次，原计划 ID 无变化。

## 1. 目标与设计选择

让 AI_Studio 从批量分镜执行器变成前期资产、镜头生产、后期质检的一体工具。先出能复用的角色/场景/道具/风格卡，审核通过后才让相应镜头依赖它们。不要为整部作品提前画完所有一次性素材。

| 方式 | 判断 |
|---|---|
| 一条完全相同的 MV/动画流水线 | 音乐节拍与戏剧对白生命周期冲突，不采用。 |
| MV 与动画各自独立复制整个资产库/审核系统 | 易产生重复代码、重复参考和不同审批规则，不采用。 |
| **双生产流程 + 共享资产任务 DAG** | 分别处理前期企划/时间轴，共用候选、引用、导演、检查、修复。推荐。 |

## 2. 两条生产流程

**MV**：已有授权的音轨与项目企划 → 曲式/节奏/情绪、段落与镜头时间轴（审核授权现有音轨；无音轨则仅规划）→ 歌手/主角、服装版本、重复场景、关键视觉道具和风格卡 → 资产审批 → 节拍分镜/机位预演 → 关键帧/视觉视频 → 时序、角色与演唱复核 → 剪辑并使用原批准音轨。无需给每个纯氛围镜头建角色资产。

**漫剧/动画**：剧本与角色关系 → 场次、说话人、动作及对白时间轴（已有批准原音）→ 角色表、服装/表情、场景平面、常用道具状态及风格卡 → 资产审批 → 场次分镜、轴线/预演、连续性组 → 关键帧和表演 → 口型/视频时序复核、局部修复 → 剪辑。重视角色身份、听众反应、道具状态，不强行套 MV 的节拍评价。

**共同阶段门**：企划可未完成全部素材；分镜草稿可见缺项。依赖某未批准关键资产的正式镜头不得执行，不阻止与该资产无关的可准备任务。全工程冻结审批仍保持现有机制，不为所谓局部缓存命中绕过正式计划审批。

## 3. 一个真实资产库、独立任务记录

已有 `visual_assets.characters/scenes` 是实际引用的真相来源；继续沿用已批准引用及 SHA-256、视角/服装/表情/版本、continuity reference_slots，不建立第二套平行的角色库。扩展 `visual_assets.props/styles` 的规范、以及构图输入实际消费方式必须纳入验收；仅作为文字指导的卡要标明，不冒充图像已接入采样器。素材任务描述记录需求而不是重复已批准引用。

推荐在项目 `production.asset_tasks` opt-in 声明需求/预算政策；读取剧本/企划现有 `shots[].cast/scene_id/production.camera/continuity` 等作者字段，补充 `props`、风格和用途等结构化字段。系统可生成待人确认的任务建议；不凭猜测自动发 GPU。每个任务包括 `task_id`、kind（character/wardrobe/expression/prop/scene/style）、asset_id、variant（view/outfit/state/time-of-day 等）、required_by（shot IDs/场次）、priority、dependencies、需求 fingerprint、登记工作流 ID/哈希、候选/尝试记录。任务 ID 稳定地由类型/资产/版本语义生成，内容变更由 fingerprint 管理。

- **人物**：主角和反复出现角色先产正面/三分之四/必要侧背面；服装单列版本，只有剧情用到时再建表情与动作参考。
- **道具**：可重复道具、交互视角和状态（空/满、开/关、破损等）；一次性物品按镜头需求派单。
- **场景**：全景设定、平面/立体代理构图、关键视角、光照或昼夜版本。
- **风格**：全项目或场次色板、画风、光影、镜头氛围；少量标准参考避免多图干扰取景。

## 4. 生命周期、依赖与成本

`proposed → pending → rendering → needs_review → approved`；`blocked/failed/stale/cancelled` 为明确分支。审批固定同一候选文件与 SHA、工作流、上游参考及作者意图；保存不可变活动记录。以 `projects/<工程>/output/asset_tasks/` 存任务记录、review HTML 与成本收据（不纳入版本管理），复用现有 `src/ai_studio/core/review/quality.py` 的 CandidateStore 设计和 `src/ai_studio/core/production` 的不可变尝试/审批边界；避免把整数镜号硬塞给资产任务，抽取最小可共享原语，而不是复制质量系统。状态导出与诊断可重现；用户显式批准并选择晋升后才登记到 visual_assets，不覆盖旧文件。版本变更将依赖新版本的任务标记 stale，列出受影响镜头；继续遵守全工程现有审批边界。

计划只读、渲染逐任务明确批准、预算有限。优先高复用/关键阻塞节点；低分辨率文生图预览仅在注册路由实际绑定画幅并允许时建议，结构图/遮罩保留审核坐标；已合格候选可复用。失败仅重试该节点，不能用种子变化冒充修复。次数、耗时、真实成本有收据，未知指标不记 0。

## 5. 已实施能力与验收范围

A. **素材任务规划与缺项闸门**：结构化脚本提取/显式需求、合并重复需求、DAG 循环检查、优先级、`ai_studio.cli.asset_tasks ... plan/status` 只读计划；资产缺失将依赖镜头标为阻塞，不影响独立任务准备。测试同一角色跨 8 镜只提出一次对应服装/视角任务、角色版本变化仅列正确影响、循环和未知依赖拒绝、旧工程不变。

B. **审批、重试与可恢复执行**：`ai_studio.cli.asset_tasks ... review/approve/render/promote` 命令，使用实际注册的视觉工作流与不可变文件指纹；新候选独立保存、重启恢复 pending、重复调用不覆盖、未经批准不排正式镜头。模型许可、输入节点、实际消费链和本机预检缺一不可。定向小样只用虚构/用户授权图像；禁止误用未授权音轨或自动合成媒体。

C. **双流程生产入口与可视化进度**：MV 以段落和节拍安排素材/镜头，动画以场次和对白安排；共享角色/道具/场景/风格、导演/previs、continuity、lip-QC 和 video-QC。按阶段输出待办、阻塞原因、预算、实际首轮通过率、复用率/重试数和受影响镜头；展示真实批准参考与相应镜头。目前 CLI JSON 看板和候选 HTML 审核已实现；没有新 Web 服务或数据库。

验收使用虚构场景、模拟 ComfyUI 单张图候选和已经批准的测试素材：角色/道具/场景按任务准备 → 部分批准/撤批 →依赖拒绝/允许 → 重启恢复/重试 → 逐镜授权视觉烟测。离线全量测试和独立高推理终审；本机两种新增素材渲染工作流通过实际 ComfyUI 只读能力预检；本轮未启动真实 GPU 生成（现有 GPU 有负载），未验收音画成片或真实抽卡率。版本、发布仍需用户另行授权。

## 6. 暂不做

不建新数据库、不自动执行 LLM 提取的未审核任务、不把所有视角和表情强制预生成、不安装或内置未核验模型；原生 H3 参考音频可指导口型但不是原声逐采样复制的保证，后续先用确实已授权的短对白素材专门评估。Qwen Image 2.1 基座和 Fun 模型商业许可均须单独核验，不能关闭 patch 就视作可商用。

## 7. 实际配置与命令

从 [MV 示例](../examples/asset-flow-mv/project.json) 或 [动画示例](../examples/asset-flow-animation/project.json) 复制至自己的工程目录（不提交项目素材）。两者共用相同角色、场景、风格和手册道具 DAG；独立资产文生图默认 Z-Image；独立无依赖的概念、配色、场景探索可明确把要求的 workflow 改为已注册的 asset-art（Krea 2 Turbo），不能用它跳过批准依赖、不能自动回退；示例有依赖的 Qwen 参考任务仅供非商业研究，正式商业项目必须换成经过验证的可商用参考路线，不能丢弃依赖。把对应仓库 `workflows/image/production_zimage_t2i_api.json`、`production_qwen_ref_api.json`、`production_qwen_ref_2_api.json`、可选美术 `production_krea2_turbo_api.json` 复制到工程 `workflows/`，核验实际文件 SHA-256；Windows CRLF 或编辑导致摘要改变时按真实文件重新登记。示例尚无批准素材；MV 尚无授权音轨，故只能企划与准备素材；动画是静默演出示例。不要把预填示例当作真实资产或音轨审批。

典型 `production.asset_tasks`：

```json
{"enabled":true,"max_attempts":3,"requirements":[
 {"kind":"style","asset_id":"palette","variant":{"version":"v1"},"required_by":[1,2],"prompt":"Warm color palette sheet","workflow":"asset-still"},
 {"kind":"character","asset_id":"courier","variant":{"view":"front"},"prompt":"Full body character reference","workflow":"asset-ref","depends_on":[{"kind":"style","asset_id":"palette","variant":{"version":"v1"}}]}
]}
```

`kind` 支持 character/wardrobe/expression（写入 characters）、scene、prop、style；`variant` 使用视角/服装/表情/版本（角色），视角/版本（场景），状态/视角/版本（道具），版本（风格）。人物和场景从 `cast`、`scene_id`、现有 assets selectors / explicit reference_slots / continuity 等推断；道具和风格用 `shot.production.asset_tasks.props/styles:[{"asset_id":"...","variant":{...}}]` 或显式 requirement/required_by。任务 ID 与语义选择器绑定，fingerprint 还绑定提示词、登记图描述及上游任务指纹，预算与无关镜号不改变任务身份。禁止循环、未知依赖、非法 ID、冲突配方及超限输入。预算每任务/指纹 1–5 次（默认 3），中断尝试也有收据和预算，不重复自动发单。

```powershell
python -m ai_studio.cli.asset_tasks <项目> plan
python -m ai_studio.cli.asset_tasks <项目> status
python -m ai_studio.cli.asset_tasks <项目> render-plan <task_id>
python -m ai_studio.cli.asset_tasks <项目> render <task_id> <render_plan_id>
python -m ai_studio.cli.asset_tasks <项目> review <task_id> <attempt_id>
python -m ai_studio.cli.asset_tasks <项目> approve <task_id> <attempt_id> <approval_id>
python -m ai_studio.cli.asset_tasks <项目> promote <task_id> <attempt_id> <approval_id>
# 查看精确登记条目后，明确选择写入用户自己的 project.json：
python -m ai_studio.cli.asset_tasks <项目> promote <task_id> <attempt_id> <approval_id> --apply
python -m ai_studio.cli.asset_tasks <项目> flow
```

`plan/status/flow/render-plan` 只读；仅 `render` 明确匹配当前 render_plan_id 后提交单张视觉图。每个声明的依赖 reference 必须确实进入 Qwen 正向参考编码和真实单张采样/解码/输出链，不能只接无效混合分支；不接受视频/音频节点。尝试目录和素材候选在 `output/asset_tasks/<task_id>/<fingerprint>/...`，不会污染镜头候选目录。候选审核 HTML 显示批准素材的真实字节、SHA、配方及上游证据；`approve` 只冻结候选审批，不自动晋升；`promote` 默认返回精确登记条目而不改 project.json。`--apply` 明确登记且备份项目原字节，接近写入时再次验证批准和原文件；仅当同一精确选择器的旧批准需替换时明确 `--apply --supersede`，旧参考改为未批准但不删除文件，不会把宽/窄范围不同的参考默默替换。不要在外部编辑器并发编辑 project.json。重复登记同一条目不写新版本。

既有导入素材可使用 `visual_assets` 中唯一匹配、明确批准、SHA固定的真实 PNG/JPEG/WebP；有上游依赖的普通导入素材还需在参考记录 `asset_dependencies` 明确记录当前全部上游 task_id → `{path,sha256}`。生成候选在保留命名空间或声称 `asset_task` 来源时必须通过实际 ledger 审批、晋升、当前任务指纹及依赖的重验。撤回上游批准或更改摘要会阻断依赖。角色/场景的实际引用必须就是经批准的路径和 SHA 且真正接入采样；prop/style 仅作为镜头的作者依赖时不声称已经作为图像绑定（在素材渲染中作为显式直接依赖的图才必须实接参考图）。正式生产计划仍使用全工程现行审核，不把局部素材就绪冒充镜头批准。启用新任务/flow 的工程须用此 CLI 与 `ai_studio.cli.production`，旧自动流水线会拒绝绕开闸门。

## 8. MV / 动画双流程配置

**MV**：`production.kind:"mv"`，`production.flow:{enabled:true,mode:"mv",sections:[{id:"intro",start_seconds:0,end_seconds:4,label:"Opening"},...]}`；按实际镜头总时长连续覆盖；现有 `production.timeline.markers` 是作者声明的 `{time,label}`，标记须在总时长右开区间内。不自动推断音乐 BPM 或曲式。只有用户确实授权已存在音轨时，填写 `flow.audio:{path,sha256,approved:true,offset_seconds,duration_seconds}`（项目内真实本地音轨，时长严格等于镜头总时长，不补造或伸缩）。如也声明 `music.source_file`，须与批准 path 一致。缺少音轨或 SHA/时间窗不符，仍可规划和准备素材，但不能启动正式视觉渲染。

**动画**：现有 `production.kind:"comic"`，`production.flow:{enabled:true,mode:"animation",scenes:[{id:"scene-a",shot_ids:[1,2],label:"Arrival"},...]}`；场次必须按现有镜号升序连续分组，恰好覆盖每个镜头；不写 scenes 时由连续 `scene_id` 推导。对白/画外音/演唱实际时间轴使用已有 `production.dialogue` 与获批音轨；只有叙事/说话人却未声明对白计划的镜头须先补齐，不能默默合成。静默镜头可注明 `dialogue:{mode:"none"}`。流程重点检查场次/轴线/角色与对白意图，而非 MV BPM。

`flow` 看板输出两种时间轴、已批准资产、待办、已知尝试/预算/复用、确切下一步 argv、正式视觉计划/审核状态及当前候选。对最多少量可执行素材给出离线 render-plan；人工决定何时按建议命令进行，绝不自动调用 review/approve/render/promote 或旧的音视频合成。实际成本未知保持 null。现有 H3 音轨仅是作者计划与绑定意图；原生口型不是自动保证，真实表演、原声与成片均须另行验收。

## 9. 验证记录

最终本机 657/657 完整离线测试通过、无跳过，独立高推理审查 GO。完整合成视觉 fixture 覆盖任务去重、审批、登记、上游撤批、真实采样链与故障恢复；MV/动画示例各有 4 项共享素材任务，MV 缺少真实授权音轨时只准备素材，动画的作者时间轴可规划。文生图和单批准参考图在本机 ComfyUI 实际只读能力预检均通过；GPU 持续有负载，本阶段未执行新增真实 GPU 推理或音视频合成，不代表资产/商业成片质量已验收。
