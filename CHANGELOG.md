# Changelog

> 分支：`optimize/pipeline-reliability`  
> 本文件记录 `0.1.0` 相对 `main` 的全部变更（2026-12-09）。  
> 格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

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

整体规模：28 个文件变更，+2563 / -381 行。

### Added

- **`core/comfy_client.py`**
  - `ComfyRequestError(status, transient)` / `ComfyDeadlineError`：异常自带分类元数据，不再从消息文本正则反解状态码。
  - `queue_prompts()` / `wait_for_all()` / `batched()` / `set_output_prefix()`：按镜 key 映射、POST 不重试、单次 `GET /history` 合并轮询、历史被清理时按 id 补查、批量上限 8。
- **`core/project.py`**：`validate_project()`，校验根节点 / 镜号唯一 / 渲染必填字段 / 时长与 `music.duration` 一致 / MV 歌词行数铁律；新增 `intro_target` / `outro_target` 正数校验。
- **`core/pipeline.py`**：`run_pipeline()`（`(project, state)` 回调 + 共享 state + 阶段状态记录）、`temporary_work_dir()`（每次创建唯一 `_run_*` 子目录）、`print_status_summary()` / `has_failures()`。
- **`core/media_utils.py`**：`run_ffmpeg()` 统一 FFmpeg 调用（argv、超时、错误截断、缺二进制可读报错）；ffprobe 优先 + 按 mtime/size 缓存媒体时长。
- **`core/workflow_runner.py`**：按镜批量准备 / 提交首帧与视频工作流，输出按 `prompt_id → 镜号 → 文件` 映射；`_copy_audio` / `_copy_images` / `_copy_videos` 提取公共输出拷贝逻辑。
- **`run_comic.py`**：`_build_qwen3_workflow()` / `_qwen3_tts_batch()` / `_voice_request()`，本地 Qwen3-TTS 按镜批量合成并记录 `success`/`fallback`/`failed`。
- **`config.json`**：新增 `batch_size` / `max_batch_size` / `poll_history_limit`。
- **`README.md`**：项目简介、快速开始、配置表、产物与保留规则、失败语义、文档索引。
- **`tests/`**：7 个离线测试文件 + 2 个 sample 工程夹具，共 **68 项**测试（请求、批量 API、批量接入、校验、Pipeline、入口冒烟、FFmpeg、ACE-Step 参数）。
- **`docs/REAL_ENV_VERIFICATION.md`**：11 项真实环境验证清单（需在有 GPU / ComfyUI 的机器上执行）。

### Changed

- **文档结构**：`README.md` 留在根目录；`SKILL.md`、操作手册、`OPTIMIZATION_PLAN.md` 移入 `docs/`，所有互相引用改为 `docs/xxx.md`；`OPTIMIZATION_PLAN.md` 步骤 1–10 标记完成，新增第 11 节（ACE-Step 前奏 / 尾奏治理）。
- **两个入口**：加载 JSON 后立即校验；阶段由 `run_pipeline()` 编排并输出 `logging.INFO` 边界；打印逐镜状态汇总，有失败时 `sys.exit(1)`；`.ps1` / `.bat` 透传 `$LASTEXITCODE`。
- **首帧 / 视频 / TTS**：改为按镜批量提交；每镜写入唯一 `filename_prefix`（`keyframe/{sid}_`、`video/{sid}_`、`audio/tts_{sid}`）；单镜失败隔离，不覆盖已成功结果；视频先完成所有首帧上传再提交。
- **FFmpeg**：入口内 5 个位置共 7 次直接 `subprocess.run([ffmpeg_bin()/ff, ...])` 全部迁移到 `run_ffmpeg()`；剩余 `subprocess.run` 仅用于 `mediakit-cli` 与 `pip`。
- **合成临时目录**：两个 `step4_compose` 使用 `temporary_work_dir()`；成功只清理本次创建的 `_run_*` 子目录，失败保留诊断文件。
- **ACE-Step 生成侧**：`_estimate_song_duration()` 增加预算下界（`字数/2.7 + intro_target + outro_target`，默认 8+7 秒）；结构标记改为空 `[Intro]` / `[Outro]`；`_sanitize_music_tags()` 在 `bpm` / `keyscale` 参数已设置时剔除 tags 中的 BPM / 调性描述并提示关键词过多。
- **ACE-Step 官方实践对齐**：纯音乐标记由 `[inst]` 改为官方 `[Instrumental]`；歌词括号统一按"背景和声"语义处理；`docs/SKILL.md` 补充 6–10 音节、组合标记不要堆叠、`intro_target`/`outro_target` 字段说明；`docs/OPTIMIZATION_PLAN.md` 记录联网核对来源与 Repaint 前置条件修正。

### Fixed

- **请求可靠性 P0**：读超时 / 连接重置（`OSError`、`HTTPException`）归为瞬时错误参与重试；4xx / 无效 JSON 等永久错误立即抛出，不再白等 1200s；轮询单次读超时按剩余 deadline 收敛；整体超时使用独立 `ComfyDeadlineError`，与读超时可区分。
- **Pipeline 原语**：`run_pipeline` 不再丢弃阶段返回值，`state` 可在阶段间传递 `audio` / `durations`；`temporary_work_dir` 修复 `exist_ok=True` 误删既有目录的缺陷。
- **静默失败**：合成缺素材 / 缺 FFmpeg 从"跳过并假装成功"改为抛错并计入失败汇总；首帧 / 视频未捕获输出、Qwen3-TTS 失败均记录为 `failed`。
- **歌词标记风险**：不再注入 `(instrumental intro)` / `[end]`；新增 `_clean_lyrics()` 主动剔除用户写成的独立器乐说明行，避免被模型当背景和声唱出。
- **校验强度**：对齐 `docs/SKILL.md` 铁律（时长总和、narration 行数），并校验渲染必填字段 `h3_motion_prompt`。

### Removed / 待办

- 根目录的 `OPTIMIZATION_PLAN.md` / `SKILL.md` / 操作手册已移动至 `docs/`（Git 识别为 rename）。
- `docs/OPTIMIZATION_PLAN.md` 第 11 节的 **Repaint 局部重绘**仍为待办：当前 comfy-core 原生节点没有 `task_type` / `src_audio` / `repainting_start` / `repainting_end`，需先确认是否安装官方 `ACE-Step-ComfyUI` 自定义节点并启动本地 server（`127.0.0.1:8002`）。

### Verification

- `python -m unittest discover -s tests -q` → 68 项通过。
- `python -m compileall -q core run_mv.py run_comic.py tests` → 通过。
- 两个 `.ps1` 经 PowerShell Parser 检查无语法错误；`git diff --check` 干净。
- 无 GPU / ComfyUI 的验证边界已写入 `docs/REAL_ENV_VERIFICATION.md`，待实机逐项确认。
