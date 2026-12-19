# 代码优化落地计划

> 历史计划。当前执行路径和适配状态见 [流程与工作流对照](流程与工作流对照.md)。

> 分支：`optimize/pipeline-reliability`  
> 目标：提升漫剧 / MV 生产流程的可靠性、可维护性与运行效率，同时保持现有项目配置兼容。  
> 评审结论：方向正确，但"已落地"范围被高估，批量入队的输出映射与配置/测试缺口需在实施前补齐（详见下文 P0 项）。  
> 2026-12-09 补充：经 `open-code-review` 审查 + 人工核验，新增 2 个 P0（请求重试语义缺口）与 3 处基线偏差，见"代码审查发现"。

## 当前进度

| 优化项 | 状态 | 已有内容 / 后续工作 |
|---|---|---|
| ComfyUI 请求可靠性 | ✅ 已落地（含 2026-12-09 P0 修复） | GET 有限重试 / 超时 / 退避；`POST` 不重试防重复入队。已修：新增 `ComfyRequestError(status/transient)` 与 `ComfyDeadlineError`，读超时 / 连接重置（`OSError`、`HTTPException`）归为瞬时并参与重试；4xx / 无效 JSON 等永久错误立即抛出，不再拖满 1200s；轮询的单次读超时、退避与重试全部受整体 deadline 约束，耗尽抛 `ComfyDeadlineError`；14 个离线单测通过。合并轮询仍待批量 API（步骤 1）。 |
| FFmpeg 统一封装与媒体时长缓存 | ✅ 已落地（步骤 6） | `core/media_utils.py` 的 `run_ffmpeg()` 统一超时 / 可读报错；两个入口 5 个位置共 7 次直接 `subprocess.run` 已全部迁移，入口中零 ffmpeg 直调；缺素材 / 缺 ffmpeg 由静默跳过改为明确失败。 |
| 项目 JSON 基础校验 | ✅ 已落地（步骤 5） | `core/project.py` 新增 MV 铁律校验（带词镜头数 = 歌词行数、镜头时长总和 = `music.duration`，仅在有真实歌词行时生效）、`h3_motion_prompt` 必填、`music.duration` 与镜头 duration 有限正数校验；错误含项目路径 / 镜号 / 字段路径。 |
| 公共 Pipeline 原语 | ✅ 已落地（步骤 5 + 7） | `run_pipeline` 改为 `(project, state)` 回调 + 共享 state，记录阶段状态 / 错误并打印汇总；两个入口按 6 个命名阶段编排并配置 `logging`；`temporary_work_dir` 改为每次创建唯一子目录，不再误删既有内容。 |
| ComfyUI 批量入队 | ✅ 已落地（步骤 1–4） | `queue_prompts()` / `wait_for_all()` / `batched()` + `set_output_prefix()` 已实现；首帧 / 视频 / 本地 TTS 均按镜批量提交，按 `prompt_id → 镜号 → 目标文件` 映射，按镜唯一 `filename_prefix`，单镜失败隔离，TTS 失败按镜回退 Edge-TTS，批量上限 8。 |
| 临时文件清理接入 | ✅ 已落地（步骤 7） | 两个合成流程使用 `temporary_work_dir()`；成功时仅清理本次创建的 `_run_*` 子目录，失败时保留诊断文件，`SKILL.md` 的"永不清理"清单不受影响。 |
| 入口 FFmpeg 调用统一迁移（新增） | ✅ 已完成（并入步骤 6） | 5 个位置共 7 次 `subprocess.run([ffmpeg_bin()/ff, ...])` 已改为 `run_ffmpeg()`；剩余的 `subprocess.run` 仅用于 mediakit-cli 与 pip。 |
| 失败语义与退出码（新增） | ✅ 已落地（步骤 8） | 首帧 / 视频 / 配音逐镜记录 `success`/`failed`/`skipped`/`fallback`；阶段异常记录后抛出；有失败时入口 `sys.exit(1)`，两个 `.ps1` / `.bat` 传递退出码；完成文案只在零失败时打印。 |
| 配置与文档同步（新增） | ✅ 已落地（步骤 10） | `config.json` 已加三个批量字段；`README.md` 同步了校验 / 批量 / 退出码；`docs/SKILL.md` 同步了批量配置、强校验规则、退出码与逐镜汇总要求。 |
| 自动化测试 | ✅ 已落地（步骤 9，离线部分） | 已建 `tests/`：`test_comfy_client.py` / `test_comfy_batch.py` / `test_batch_integration.py` / `test_project.py` / `test_pipeline.py` / `test_entrypoints.py` / `test_media_utils.py` / `test_mv_song.py` / `test_h3_grid.py` / `test_h3_prompt.py` / `test_music_tags.py` 共 96 项离线测试通过；`tests/fixtures/project.sample.json` 与 `comic.sample.json` 提供兼容基线；真实环境验证清单已列入本计划（待在有 GPU / ComfyUI 的机器上执行）。 |

## 本轮进展（2026-12-09）

- **已完成**：审查待修项 P0-1 / P0-2 / P1-1 / P2-1；步骤 1–10 的离线可验证部分。
- **改动文件**：`core/comfy_client.py`、`core/project.py`、`core/pipeline.py`、`core/workflow_runner.py`、`core/h3_grid.py`、`core/h3_prompt.py`、`core/music_tags.py`、`run_mv.py`、`run_comic.py`、两个 `.ps1` / `.bat` 启动器、`config.json`、`tests/`（11 个测试文件 + 2 个 sample 夹具）、`README.md`、`docs/SKILL.md`、`docs/REAL_ENV_VERIFICATION.md`、本文档。
- **实现要点**：
  - 新增 `ComfyRequestError(status, transient)` 与 `ComfyDeadlineError`；不再从异常消息正则反解状态码。
  - `_read_response` 把 HTTP 错误、`URLError`、读超时 / 连接重置 / `HTTPException` 分别归类；4xx 与无效 JSON 为永久错误，429 / 5xx / 网络与读取中断为瞬时错误。
  - `_get_json` 只对瞬时错误退避重试；`wait_for_completion` 只重试瞬时错误，永久错误立即抛出，整体超时抛独立的 `ComfyDeadlineError`。
  - 轮询的单次读取超时、退避与重试都受整体 deadline 约束（`_get_json(deadline=...)`）：耗尽时抛 `ComfyDeadlineError`（`wait_for_all()` 记为逐镜 `failed`），不再出现整体超时后仍继续重试的情况。
- **步骤 5 要点**：`validate_project()` 在两个入口加载 JSON 后立即调用；MV 铁律仅在 `music.lyrics` 含真实歌词行时生效（漫剧 `[Instrumental]` 跳过时长总和 / 台词行数检查），避免误伤旧漫剧工程；`run_pipeline` 用共享 `state` 传递 `audio` / `durations`，两入口拆为 6 个命名阶段并配置 `logging.INFO`。
- **步骤 6–8 要点**：入口内 7 次 ffmpeg 直调全部改为 `run_ffmpeg()`；合成缺素材由静默跳过改为抛错；`temporary_work_dir()` 改为每次创建唯一 `_run_*` 子目录，只清理本次运行内容；`render_keyframes` / `render_h3_videos` 按镜返回 `success`/`failed`/`skipped`，配音记录 `success`/`fallback`/`failed`；`run_pipeline` 记录阶段状态并打印汇总，有失败时入口 `sys.exit(1)`，启动器透传 `$LASTEXITCODE`。
- **步骤 1–4 要点**：新增 `queue_prompts()` / `wait_for_all()` / `batched()` / `set_output_prefix()`；首帧与视频先准备全部待渲染工作流（视频先完成所有首帧上传），再按配置分批提交、统一等待，按 `prompt_id → 镜号 → 目标文件` 拷贝输出；本地 Qwen3-TTS 按镜批量合成，失败按镜回退 Edge-TTS；`config.json` 增加三个批量字段。
- **步骤 9–10 要点**：新增 MV / 漫剧两个 sample `project.json` 夹具并纳入校验测试；`docs/SKILL.md` 同步批量配置、强校验规则、退出码与逐镜汇总；本计划新增"真实环境验证清单"（17 项需在有 GPU / ComfyUI 的机器上执行）。
- **验证**：`python -m unittest discover -s tests -t .` → 96 项通过（请求 14 + 批量 API 11 + 批量接入 6 + 校验 13 + Pipeline 8 + 入口冒烟 5 + FFmpeg 5 + ACE-Step 16 + H3 帧网格 6 + H3 提示词 8 + tags 净化 4）；`python -m compileall -q core run_mv.py run_comic.py tests` → 通过；两个 `.ps1` 经 PowerShell Parser 检查无语法错误。
- **下一步**：按本计划"真实环境验证清单"在秋叶整合包上实跑；P2-2 / P2-3 暂不阻塞。

## 实施顺序

### 1. ComfyUI 批量任务 API（✅ 已完成 2026-12-09）

- **前置（P0）：统一请求错误分类与重试语义** —— 批量 API 会复用同一套分类，必须先修（详见"代码审查发现"P0-1 / P0-2 / P1-1）：
  - 用带 `status` / `transient` 字段的异常类型替代"从异常消息正则反解状态码"（`comfy_client.py:88-92`）。
  - `_read_response`（`comfy_client.py:62-70`）补 `except OSError`，把读超时（`TimeoutError`）、连接重置（`RemoteDisconnected` / `ConnectionResetError`）归为瞬时错误；当前它们既不是 `RuntimeError` 也不是 `URLError`，会穿透 `_get_json:85` 与 `wait_for_completion:201` 两层容错。
  - `wait_for_completion`（`comfy_client.py:201-207`）只对瞬时错误退避重试，永久错误（4xx、无效 JSON）立即抛出，不再拖到 1200s。
  - 读超时与整体 deadline 超时必须可区分（当前同为内置 `TimeoutError`，见 `comfy_client.py:192`）。
- 在 `core/comfy_client.py` 增加 `queue_prompts()` 和 `wait_for_all()`。
- 每个输入任务使用调用方提供的唯一 key（例如镜号），返回结果按 key 映射（`{key: {prompt_id, status, error}}`），避免依赖提交顺序。
- **三级映射（P0）**：调用方在提交前建立 `prompt_id → 镜号 key → 目标文件` 映射表，等待完成后按 key 写文件。禁止假设"提交顺序即结果顺序"。
- **按镜唯一 `filename_prefix`（P0）**：批量工作流中的图像 / 音频 / 视频节点必须显式写入镜号（如 `keyframe/00X_`、`audio/tts_00X`、`video/shot_00X`），否则多任务输出会互相覆盖或归属错乱。`run_comic.py:102` 当前按目标文件名设置前缀，依赖单任务即时拷贝，必须改造。
- 工作流提交失败（HTTP 400 / `node_errors`）应记录对应 key，不影响其他任务提交。
- **合并轮询口径**：改用 `GET /history` 一次拉取多任务结果（可带 `max_last_history_items`）；明确历史条数上限 / 被清理时的降级策略——对缺失的 key 回退到 `/history/{prompt_id}` 单次查询。
- **超时策略**：保留单任务 1200s 概念，批量提供整体超时上限；任务失败、超时、节点错误分别记录到 `{key: status}`，单个失败不中止整批。
- 不对 `POST /prompt` 自动重试，避免网络超时后重复创建 GPU 作业。
- 批量大小从 `config.json` 读取并设硬上限（默认保守值，如 1–8，默认 2–4）；ComfyUI 仍按自身队列和显存能力执行，客户端不默认并发执行 GPU 作业。
- `free_vram()` 的调用位置改为"每批结束后一次"，在接入各步骤时明确落实。

### 2. 接入图像首帧渲染（✅ 已完成 2026-12-09）

- 在 `core/workflow_runner.py` 中先准备所有尚未生成的工作流与镜号映射：跳过已存在的 `keyframes/{sid:03d}.png`。
- 逐镜克隆工作流时写入唯一 `filename_prefix`；按配置分批提交，再统一等待并将结果按镜号保存。
- 单镜失败仅报告该镜，不覆盖已经成功生成的结果。
- 返回逐镜状态（成功 / 跳过 / 失败）供步骤 8 的汇总使用。

### 3. 接入视频渲染（✅ 已完成 2026-12-09）

- 视频任务同样按镜号构造工作流并分批提交；保持现有高潮精修、帧数、seed、上传图片和提示词逻辑（`workflow_runner.py:174-239`）不变。
- **分批前先完成所有首帧上传**，建立 `upload_name → 镜号` 映射后再构造工作流；上传文件名按镜唯一。
- 每镜写入唯一 `filename_prefix`；任务失败时保留镜号、prompt_id 和错误摘要，便于单镜重跑。
- 当前 `workflow_runner.py:257-260` 未捕获视频输出时只打印警告，改为返回失败状态。
- 采用保守批量大小；批量入队只减少提交 / 轮询开销，不意味着多个重型模型任务必然同时占用 GPU。

### 4. 接入 Qwen3-TTS（✅ 已完成 2026-12-09）

- 先确认现有 TTS 工作流结构：`Qwen3VoiceDesign` 的 text / instruct 是通过节点链接指向上游节点（`run_comic.py:96-100`），批量时必须逐镜克隆工作流并改写链接目标节点的文本。
- 每镜设置唯一 `filename_prefix`（如 `audio/tts_{sid:03d}`），成功音频按镜号写入 `tts/voice_{sid:03d}.*` 缓存。
- 只批量提交可安全独立运行的文本合成任务；Edge-TTS 保持原有流程。
- 失败任务按镜沿用 Edge-TTS 兜底，不影响同批其他镜；成功/兜底状态纳入失败汇总。
- 若 ComfyUI 工作流存在共享状态或模型资源限制，使用较小批次或保留串行模式配置。

### 5. 校验与公共 Pipeline 接入（✅ 已完成 2026-12-09）

- `run_mv.py:392`、`run_comic.py:274` 加载 JSON 后立即调用 `validate_project(project, str(project_path))`。
- 扩展 `core/project.py` 的校验规则：
  - 保留已有：根节点为对象、shots 非空数组、`shot_id` 正整数且唯一、`duration` 有限正数、`music` 为对象。
  - **对齐 `docs/SKILL.md:163` 铁律**：所有镜头 `duration` 之和必须严格等于 `music.duration`（允许极小误差，如 0.01s）；有歌词时带词 `narration` 条数必须等于歌词行数。
  - **渲染必填字段**：`h3_motion_prompt` 必须存在（当前 `workflow_runner.py:176` 直接 `shot[...]`，缺失会 KeyError）；`music.duration` 必须是有限正数。
  - 错误消息包含项目文件路径、镜号和字段路径。
- **改造 `run_pipeline` 接口**：支持 `callback(project, state)` 与共享 `state` dict（用于在阶段间传递 `audio`、`durations`），返回 state。领域专属业务函数继续保留在入口或领域模块，避免过度抽象，不改动业务逻辑。
- 在两个入口配置 `logging.basicConfig(level=logging.INFO, format=...)`，使 `pipeline.py` 的阶段边界日志真正可见。

### 6. 入口 FFmpeg 调用统一迁移（✅ 已完成 2026-12-09）

- 将以下直接调用改用 `core.media_utils.run_ffmpeg()`：
  - `run_mv.py:138-145`（`_trim_audio_by_asr`）—— **无空值检查**，`ffmpeg_bin()` 为空时把空串当可执行文件
  - `run_mv.py:165-169`（`_asr_lines`）—— **无空值检查**，同上
  - `run_mv.py:374-383`（`step4_compose` 最终合成）—— `ff` 取自 `run_mv.py:355`，已有 `if not ff` 守卫
  - `run_comic.py:237-245`（逐镜人声归一化，含 237 / 240 / 245 三次调用）—— `ff` 取自 `run_comic.py:217`
  - `run_comic.py:257-267`（混音 + 字幕烧录最终合成）—— 同上
- 统一超时、错误详情截断（stderr 末尾 2000 字符）与缺 FFmpeg 时的可读报错；`run_mv.py:138` / `run_mv.py:165` 调用前必须检查 `ffmpeg_bin()` 非空。
- **缺 FFmpeg 的失败语义（补充）**：`run_mv.py:356-357` 在缺 FFmpeg / 缺音频时**静默 `return`（无提示）**，`run_comic.py:219-221` 在缺 FFmpeg / 缺素材 / 缺 BGM 时打印"跳过自动合成"后 `return`；两者都属于静默降级，需与步骤 8 对齐，缺 FFmpeg 计入失败汇总并以非零退出码结束，不能让启动器看到"成功"。
- `concat_video_segments()` 已使用 `run_ffmpeg()`，保持不变。
- 完成标准：两个入口中零 `subprocess.run([ffmpeg_bin(), ...])` / `subprocess.run([ff, ...])` 调用。

### 7. 临时目录生命周期（✅ 已完成 2026-12-09）

- **修复 `pipeline.py:16-31` 的缺陷**：`temporary_work_dir` 当前 `mkdir(exist_ok=True)` 且成功时 `rmtree(path)`，若传入已存在目录会误删用户内容。改为 `exist_ok=False` 或创建 `path / f"_run_{timestamp}_{pid}"` 子目录，只清理由本次运行创建的目录。
- `run_mv.py:369-384` / `run_comic.py:226-268` 的手写 `_compose`（`mkdir(exist_ok=True)` + 成功时 `shutil.rmtree`）改用该原语；失败时默认保留 `_compose` 供诊断，成功后清理。
- 只清理由当前运行创建的可重建目录 / 中间音轨；显式保护 `docs/SKILL.md:192` 的"永不清理"清单：`keyframes/*.png`、`output/shot_*.mp4`、`output/tts/voice_*`、`song*.flac`、`字幕.srt`、`MV同步歌词.lrc`、`分镜切点表.txt`、`project.json`。
- 旧成片归档语义（`archive_existing_movie` → `成片_旧版_HHMMSS.mp4`）保持不变。

### 8. 失败语义与执行结果汇总（✅ 已完成 2026-12-09）

- 批量 API 与各阶段返回逐镜状态：`{sid: "success" | "skipped" | "failed" | "fallback"}`，附带错误摘要。
- 两个入口 `main()` 打印逐镜汇总表；存在 `failed` 时以非零状态退出。保留 `finally` 中的 `isatty()` 等待，但退出码须在等待后生效。
- 修改启动器 `启动漫剧生产.ps1:53-57` / `启动MV生产.ps1`：执行 Python 后检查 `$LASTEXITCODE` 并 `exit $LASTEXITCODE`。
- 禁止把"部分失败"打印成"全自动生产完成"；完成文案只在零失败时使用。
- 单镜失败不误报为其他镜头成功，也不触发重复入队。

### 9. 测试与验证（✅ 离线部分已完成 2026-12-09）

- 使用标准库 `unittest`（零第三方依赖）建立 `tests/` 目录；不要求测试环境安装 ComfyUI 或 GPU。
- 使用 mock HTTP（临时 `http.server` 或 mock `urlopen`）测试：批量提交、按 key 映射、合并轮询、超时、单任务失败隔离、唯一 `filename_prefix`。已有 `tests/test_comfy_client.py`（14 项）覆盖请求分类 / 重试 / 读超时不中断 / deadline 类型区分 / 重试不越 deadline，`tests/test_comfy_batch.py`（11 项）覆盖批量提交 / key 映射 / 合并轮询 / 失败隔离 / 批量上限 / 超时逐镜记录，`tests/test_project.py`（13 项）、`tests/test_pipeline.py`（8 项）、`tests/test_entrypoints.py`（5 项）、`tests/test_media_utils.py`（5 项）、`tests/test_batch_integration.py`（6 项）、`tests/test_mv_song.py`（16 项）、`tests/test_h3_grid.py`（6 项）、`tests/test_h3_prompt.py`（8 项）、`tests/test_music_tags.py`（4 项）覆盖校验 / 阶段编排 / 临时目录 / 入口冒烟 / FFmpeg 封装 / 批量渲染接入 / ACE-Step 参数 / H3 帧网格 / I2VA 提示词 / tags 净化，共 96 项通过；`tests/fixtures/project.sample.json` / `comic.sample.json` 为兼容基线。
- **重试语义回归（补充）**：瞬时错误（429 / 5xx / 连接失败 / 读超时 / 连接重置）会重试；永久错误（4xx、无效 JSON）立即抛出且不再退避到 deadline；单次读超时不中断 1200s 等待；读超时与整体 deadline 超时可按类型或消息区分；重试与退避不越过整体 deadline。
- 测试 `project.json` 合法 / 非法输入、重复镜号、时长总和不等于 `music.duration`、缺失 `h3_motion_prompt`、旧版 JSON 兼容。
- 新增最小合法工程夹具 `tests/fixtures/project.sample.json`，作为"向后兼容"的可验证基线（当前 `projects/` 目录不存在，无法真实验证兼容性）。
- 测试媒体文件 mtime/size 改变后时长缓存失效；测试缺少 FFmpeg 时错误可读。
- 测试 `temporary_work_dir`：成功清理、失败保留、不误删预存在目录。
- 对入口脚本做 import 和语法检查；GPU / ComfyUI 相关测试用显式 skip 条件跳过，并在文档中记录未覆盖的真实环境验证项。

### 10. 配置与文档同步（✅ 已完成 2026-12-09）

- `config.json` 增加批量配置字段（如 `batch_size`、`max_batch_size`、`poll_history_limit`），默认保守值；注意 `comfy_client.CFG` 为导入期加载，读取方式需兼容。
- 更新既有 `README.md`（面向首次使用者，已存在且已引用本计划）：一句话简介、两条流水线、前置条件、快速开始、`config.json` 字段表、产物与断点续跑、常见问题、测试命令、文档索引。内容须与代码现状一致；批量配置、失败汇总与非零退出码落地后同步更新对应段落。
- `docs/SKILL.md` 同步批量配置、失败汇总、非零退出码与新校验规则的说明；完成后更新本计划状态表。
- 文档目录约定：`README.md` 留在仓库根目录，其余文档（`SKILL.md`、操作手册、本计划）统一放在 `docs/`；文档之间的互相引用使用 `docs/xxx.md` 路径。
- 不修改现有 `project.json` 字段格式，保证旧工程直接可跑。

### 11. ACE-Step 前奏 / 尾奏长度治理（◐ 部分完成 2026-12-09）

**问题**：ACE-Step 1.5 的 `duration` 只是目标时长（官方指南称元数据是"引导而非精确指令"），前奏 / 尾奏长度由"总时长预算 − 歌词实际演唱时间"剩下的部分自由分配。预算紧时前奏被压到接近 0、结尾在乐句中途硬切；预算松时前奏被拉长、结尾进入"歌词唱完仍在生成"的循环式拖尾。

**已完成（生成侧 + 后处理侧）**

- `run_mv.py` 的 `_estimate_song_duration` 补下界：预算 = 歌词字数 / 2.7 + `music.intro_target`（默认 8s）+ `music.outro_target`（默认 7s），请求时长低于预算时自动上调（原先只防上界不防下界）。
- 结构标记改为官方写法：注入空 `[Intro]` / 空 `[Outro]`，不再注入 `(instrumental intro)` 与 `[end]`；官方明确歌词里的 `(...)` 会被当作**背景和声**，所以括号说明行会被"唱"出来，脚本还会主动剔除用户写成的独立器乐说明行。
- `_sanitize_music_tags` 在 `bpm` / `keyscale` 参数已设置时剔除 tags 中的 BPM / 调性描述（官方要求元数据走参数、不写进 Caption），关键词超过 12 个时提示稀释风险。
- 后处理已有 `_trim_audio_by_asr`（裁掉过长的前奏与尾奏）与 `step1c_qc_song`（尾部静音 > 3s 重生成），覆盖"太长"一侧。
- 已同步 `docs/SKILL.md`：歌词改为空 `[Intro]` / `[Outro]`、不再写 `(instrumental intro)` / `[end]`，并补充 `intro_target` / `outro_target` 生成预算字段（与 ASR 修剪阈值的区别）；`tests/fixtures/project.sample.json` 与 `tests/test_project.py` 同步改用新写法；`docs/REAL_ENV_VERIFICATION.md` 新增第 11 项实机验证。
- 纯器乐标记统一为官方写法 `[Instrumental]`（`[inst]` 不在官方清单内；旧工程仍可运行，校验按"无歌词行"处理）。

**官方实践联网核对（2026-12-09）**

> 来源：[ACE-Step 1.5 README](https://github.com/ACE-Step/ACE-Step-1.5)、[官方中文教程](https://github.com/ACE-Step/ACE-Step-1.5/blob/main/docs/zh/Tutorial.md)、[官方推理 API 文档](https://github.com/ACE-Step/ACE-Step-1.5/blob/main/docs/zh/INFERENCE.md)、[官方 ComfyUI 节点](https://github.com/ACE-Music/ACE-Step-ComfyUI)。

- **已确认正确**：BPM / 调性不写 Caption 而走元数据参数；空 `[Intro]` / `[Outro]`；括号=背景和声；`duration` 是引导而非精确指令；`[end]` 不在官方标记清单内。
- **新发现需留意**：
  - 官方对**带歌词歌曲推荐 `duration=-1` 自动检测**；本项目为了音画对轴强制预算时长，属于有意偏离，需实机对比后确认。
  - `workflows/acestep_api.json` 节点 94 硬编码 `bpm=128`、`keyscale="G major"`、`duration=150`（原模板值 185.2，已改为占位）：`run_acestep()` 对 `duration` / `seconds` 是**无条件写入**（`project.json` 未给时用默认 150s），模板里的占位时长不会生效；`bpm` / `keyscale` 仅在 `project.json` 显式给出时才写入，未指定时保留模板硬编码值，等于禁用 LM 自动推断。**节点不支持留空/None 自动推断**：本机 ComfyUI 节点定义（`comfy_extras/nodes_ace.py`）中 `bpm` 为 `Int` 且 `min=10`、`keyscale` 为固定音名 `Combo`，传空值会被校验拒绝；要改变速度/调性只能在 `project.json` 中显式指定。
  - 歌词写作补充：每行 **6–10 个音节**、同位置行长度接近；可用 `[Chorus - anthemic]` 这类组合标记，但不要堆叠过多，否则标记本身可能被唱出。
  - 官方批量 8 + 自动打分用于"同一首歌多变体抽卡"；本项目的批量是"不同镜头并行提交"，两者不要混写。

**待办：Repaint 局部重绘（"太短"一侧后处理救不了）**

- **前置（已联网修正）**：当前工作流用的是 comfy-core 原生节点 `TextEncodeAceStepAudio1.5`，本地 JSON 里没有 `task_type` / `src_audio` / `repainting_start` / `repainting_end`，不能直接套 Repaint。官方 Repaint 在另一套自定义节点 `ACE-Step-ComfyUI` 中（`is_repaint` 开关 + `repaint_start` / `repaint_end` + `src_audio`），并且依赖 **cloud API key 或本地 server（127.0.0.1:8002）**。先确认整合包是否安装该节点、能否启动本地 server；若不可用，本项作废，退回"调整预算 / 删歌词行 / 整首重生成"。
- 补前奏：对已生成且主体满意的歌曲，划开头区间重绘延长；续尾：划尾部区间续写并收束。歌词已唱完但仍在循环的尾奏同样用尾部区间重绘收束。
- 区间参数（官方确认）：3–90 秒；精确区间需 `chunk_mask_mode="explicit"`，否则自动分块可能偏移；`repainting_end=-1` 表示到文件末尾。`audio_cover_strength` 越高越贴近源音频（1.0 强保持、0.5 平衡、0.2 宽松风格迁移）。
- 社区 SOP 补充（来源 newvfx，**未在本机验证、非官方**）：前后保留 ≥2 秒完整上下文；纯修复 / 续写取 0.8–1.0；衔接不自然时优先把区间移动 0.5–1 秒而不是硬拉参数；同一区间连续重绘不超过 3 次。
- 接入方式（修订）：不能只在 `core/workflow_runner.py` 的现有原生节点上加分支。需先确认自定义节点与本地 server 可用，再按其工作流（`Text2music Gen Params` → `Text2music Server` → `Save Audio`）构造 Repaint 任务，复用唯一 `filename_prefix` 与结果映射；由 `run_mv.py` 在检测到"首句入点接近 0"或"末句结束点贴近音频结尾"时触发，产物写入独立文件（如 `song_repaint_*.flac`），不覆盖原曲。

**验证（待实跑）**：固定 `seed` 后同一首歌对比改前 / 改后的首句入点、尾部静音时长与是否仍有硬切；确认旧 `(instrumental intro)` 写法与空 `[Intro]` 写法的实际听感差异；Repaint 需额外确认区间边界无节奏 / 和声断层。

## 代码审查发现（2026-12-09）

> 来源：`open-code-review`（`ocr review --from main --to HEAD`，4 个文件 / 8 条评论）+ 人工逐条核验 + 本机 Python 3.12 异常类型实测。评论已按"是否成立"过滤，误报单列在末尾，避免后续实施时照改。

### 待修项

| 级别 | 位置 | 问题 | 判据 / 修法 |
|---|---|---|---|
| P0-1（✅ 已修） | `core/comfy_client.py:62-70` | 读超时与连接重置绕过全部重试层。`_read_response` 只捕获 `HTTPError` / `URLError`，但 `resp.read()` 阶段的读超时抛内置 `TimeoutError`、连接被重置抛 `RemoteDisconnected`，两者都是 `OSError`，既非 `RuntimeError` 也非 `URLError`（实测：`TimeoutError` MRO `[TimeoutError, OSError, Exception]`，`isinstance(e, RuntimeError) == False`），因此穿透 `_get_json:85` 与 `wait_for_completion:201`，一次 15s 读超时就中断整个 1200s 等待 | 补 `except OSError` 归为瞬时错误，但必须放在 `HTTPError` / `URLError` 分支之后（两者都是 `OSError` 子类），且只把连接 / 读取类错误归为瞬时；上层按类型而非消息文本判定 |
| P0-2（✅ 已修） | `core/comfy_client.py:201-207` | `wait_for_completion` 捕获**所有** `RuntimeError` 并退避重试到 deadline，包括 `_get_json` 已判定为永久性的错误（4xx、无效 JSON）。`workflow_runner.py:54/142/244` 无局部捕获（最终只由两入口 `main()` 的兜底打印"运行中断"）；`run_comic.py:103` 虽被 `run_comic.py:168-174` 的 `try/except Exception` 兜住并回退 Edge-TTS，但仍先白等最长 1200s。真实故障（如网关返回 HTML）会被拖满 1200s | 外层只重试瞬时错误，永久错误立即抛出 |
| P1-1（✅ 已修） | `core/comfy_client.py:88-92` | 用 `re.search(r"HTTP (\d{3})", str(e))` 从异常消息反解状态码判定瞬时性，消息格式一改就静默失效；且修 P0-2 时若照抄会在两处重复同一段脆弱逻辑 | 改为带 `status` / `transient` 字段的异常类型 |
| P2-1（✅ 已修） | `core/comfy_client.py:198` | `max(1, min(15, int(remaining)))` 在剩余不足 1s 时仍阻塞最多 1s，最多超出 deadline 1s，无实际影响 | 可选：`max(0.001, min(15, remaining))` |
| P2-2 | `core/media_utils.py:57-58` | `subprocess.TimeoutExpired` 被转成内置 `TimeoutError`，改变异常契约（前者是 `SubprocessError` 子类，后者是 `OSError` 子类，互不可捕获）。全仓仅 `media_utils.py:86` 内部捕获 `TimeoutExpired`，当前无调用方依赖 | 可选：保留原异常或补关键属性 |
| P2-3 | `core/project.py:39-40` | `music` 只校验为对象，未校验内部结构；本计划步骤 5 已把时长总和、`music.duration` 数值类型列为待补规则 | 随步骤 5 一起落地 |

### 计划基线校准（本轮核验结论）

- 计划主体方向与实施顺序成立：三级映射、按镜唯一 `filename_prefix`、不对 `POST /prompt` 重试、失败汇总与非零退出码、离线 `unittest` 都是必要且顺序合理的设计。
- 已核对**成立**的引用：`run_mv.py:392` / `run_comic.py:274` 加载 JSON、`run_mv.py:369-384` / `run_comic.py:226-268` 手写 `_compose`、`workflow_runner.py:176` 直接 `shot["h3_motion_prompt"]`、`workflow_runner.py:257-260` 未捕获视频输出仅打印警告、`run_comic.py:96-100` 与 `:102` 的 TTS 节点改写与前缀、`docs/SKILL.md:163` 自检铁律、`docs/SKILL.md:192` 永不清理清单、两个 `.ps1` 启动器（调用点在第 54 / 56 行）不检查 `$LASTEXITCODE`、`tests/` 与 `projects/` 目录不存在、`config.json` 无批量字段、入口未配置 `logging`。
- 已修正的偏差：
  - "入口仍有 5 处 `subprocess.run`" → 实为 5 个位置共 7 次调用；其中只有 `run_mv.py:138` / `run_mv.py:165` 缺空值检查，`run_mv.py:355`、`run_comic.py:217` 已有 `if not ff` 守卫，但守卫命中时是**静默跳过**而非失败（已补进步骤 6）。
  - "新建 `README.md`" → `README.md` 已存在且已引用本计划，应为更新（已改步骤 10）。
  - "ComfyUI 请求可靠性：已落地" → 存在 P0-1 / P0-2 两个缺口，状态改为"部分落地"（已改进度表）。

### 已核验不采纳（误报，勿照改）

- "`_duration_from_ffprobe` 应改用 `run_ffmpeg`"（`media_utils.py:74-81`）：`run_ffmpeg` 在 `media_utils.py:42` 固定使用 `ffmpeg_bin()`（ffmpeg 可执行文件），ffmpeg 不支持 `-show_entries` / `-of json`，照改会让时长探测直接失效。
- "`temporary_work_dir` 的 `except BaseException` 应改为 `except Exception`"（`pipeline.py:26`）：当前分支会重新抛出，不改变 `SystemExit` / `KeyboardInterrupt` 语义；默认 `preserve_on_error=True` 时错误路径本就不删除任何内容。改成 `Exception` 反而导致 `preserve_on_error=False` 时 Ctrl-C 不清理临时目录。步骤 7 要修的是 `exist_ok=True` 误删既有目录，与此无关。
- "`free_vram` 裸 `except Exception`"（`comfy_client.py:143`）：与 `main` 分支代码完全一致，非本分支引入；且为"尽力而为"清理，吞异常是刻意设计。

## 自动化边界与人工职责

> 本节说明设计边界，不是待补缺口。脚本把重复性执行工作自动化，把需要创意、环境维护和判断的部分留给人或外部调度方。

**脚本 / 调度方负责**

- 工程 JSON 的结构校验、错误定位与阶段编排。
- tags / 时长预算 / 歌词结构标记的机械修正；ASR 掐头去尾、音画对轴。
- 首帧 / 视频 / 本地 TTS 的按镜批量提交、结果映射、失败隔离与逐镜汇总。
- Qwen3-TTS 失败回退 Edge-TTS、尾部静音超限时的有限次重生成。
- 字幕生成、混音（含 H3 原生环境音）、成片归档、临时目录清理、非零退出码。
- 调度方（Windows 任务计划 / cron）可代替人**触发**启动器，并按退出码告警。

**人负责**

- 创作歌词、分镜与 `project.json`：题材、审美、叙事、镜头设计属于创意判断。
- 安装模型与依赖、启动秋叶 ComfyUI、保证 `127.0.0.1:8188` 可用；脚本对服务只做短重试，**不负责拉起服务**。
- 在实机执行 `docs/REAL_ENV_VERIFICATION.md` 的 17 项验证并确认画质、音画对轴与听感。
- 失败镜头由人判断是否拆镜、调整 `refine` / 时长预算，或删对应素材后单镜重跑；脚本只记录 `failed`，**不自动删除素材重跑**。
- 二采 OOM 时手动关闭 `refine.enabled` 或降低 `steps` / `denoise`；缺模型时按工作流权重名人工核对。

因此当前状态应理解为"从合法 `project.json` 到成片已基本无人值守"，而非"从零创意到出片完全不需要人"。

## 真实环境验证清单（需在秋叶 ComfyUI 上执行，离线测试不覆盖）

> 可单独复制到另一台机器勾选的副本：`docs/REAL_ENV_VERIFICATION.md`。

- [ ] 启动器两种入参：无参数自动选最新 `project.json`，以及拖入 / 传入 `project.json` 或其目录
- [ ] Python 探测：`config.json` 显式 `aki_python` 与留空自动扫描两条路径均能启动
- [ ] 模型齐全：`acestep` / `t2i` / `h3` / `tts_qwen3` 四个工作流所需节点与权重存在
- [ ] `batch_size=1` 与 `batch_size>1` 各跑一遍：首帧 / 视频 / TTS 输出按镜号归档，无串镜、无覆盖
- [ ] 单镜失败（如删除某镜首帧、故意写坏提示词）后逐镜汇总显示 `failed`，退出码 1，启动器透传
- [ ] 断点续跑：删掉单个 `keyframes\*.png` / `output\shot_*.mp4` 后重跑，只补该镜
- [ ] 高潮镜二采 OOM 时，将 `refine.enabled` 设为 `false` 或降低 steps/denoise 后可继续
- [ ] 缺 FFmpeg / 缺 ffprobe / 缺 `mediakit-cli` / 缺 `edge-tts` 时的降级与可读报错
- [ ] 旧版 `project.json`（无 `voice_design` / `voice_seed` 等可选字段）可直接运行
- [ ] 成片重跑时旧版归档为 `成片_旧版_HHMMSS.mp4`，用户素材与字幕文件未被清理
- [ ] ACE-Step 结构标记：空 `[Intro]` / `[Outro]` 不吐出括号文本，前奏 / 尾奏符合 `intro_target` / `outro_target` 预算（详见第 11 节与 `docs/REAL_ENV_VERIFICATION.md` 第 11 项）

## 完成标准

- 两个生产入口都在开始生成前完成项目结构校验（含 SKILL 铁律与渲染必填字段），错误消息含项目路径、镜号和字段路径。
- 首帧、视频以及适用的本地 TTS 能按镜号批量提交并稳定映射结果；输出文件名按镜唯一，无覆盖或串镜。
- 单个任务失败不会误报为其他镜头成功，也不会触发重复入队；逐镜失败汇总与非零退出码对 PowerShell 启动器可见。
- 两个入口中零直接 `subprocess.run(ffmpeg)` 调用，FFmpeg 缺失时错误可读。
- 合成临时文件在成功时清理、失败时按策略保留；`docs/SKILL.md` 的"永不清理"清单有测试保障。
- 有离线 `unittest` 自动化测试覆盖关键逻辑（96 项通过）；无 GPU / ComfyUI 的验证限制以本计划"真实环境验证清单"明确记录，待实跑确认。
- 旧项目 JSON 的向后兼容性有 sample 夹具验证。
- 请求错误分类可判定：瞬时错误（429 / 5xx / 连接失败 / 读超时 / 连接重置）会重试，永久错误立即失败且不拖到 1200s；单次读超时不中断长等待；读超时与整体 deadline 超时可区分；重试与退避不越过整体 deadline。
