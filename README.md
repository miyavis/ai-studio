# AI 漫剧 / 音乐 MV 全自动生产线

本地 ComfyUI（秋叶整合包）驱动的批量出片脚本：从 `project.json` 分镜出发，自动完成配乐/编曲、配音、关键帧绘制、H3 视频渲染、字幕与成片合成。

> 当前分支 `optimize/pipeline-reliability` 正在执行可靠性优化，进度见 `docs/OPTIMIZATION_PLAN.md`。

## 功能一览

| 流水线 | 入口 | 主要阶段 |
|---|---|---|
| 横屏音乐 MV | `run_mv.py` | 原生编曲一次直出 → ASR 智能掐头去尾 + 音画对轴 → 首帧 → Pika H3 Ref2VA（按镜裁切歌曲音频作口型参考）→ SRT/LRC/切点表 → 合成 `成片.mp4`；可选 pi-H3 |
| 竖屏漫剧 | `run_comic.py` | 器乐 BGM → Qwen3-TTS / Edge-TTS 配音 → 参考帧 → Pika H3 Ref2VA（TTS 参考驱动画内口型）→ 台词/字幕 → 混音 + 硬字幕烧录成片；可选 pi-H3 FL2VA |

两条流水线都支持**断点续跑**：已存在的 `song.*` / `bgm.*`、`keyframes\*.png`、`output\shot_*.mp4`、`output\tts\voice_*` 会自动跳过。关键帧、pi-H3 尾帧与视频按**内容指纹**续跑（提示词、时长、seed、参考图或工作流变化后会自动重做该镜），指纹记录在输出目录的 `.render_fingerprints.json`；删掉单镜素材后重跑只补该镜再重新合成。关键帧、尾帧、视频与本地 Qwen3-TTS 按镜**批量提交**（大小见 `config.json` 的 `batch_size`），结果按镜号映射回对应文件，单镜失败不影响其他镜；Edge-TTS 仍逐镜串行作为兜底。二采精修范围由 `config.json` 的 `refine.apply_to` 控制：`all` 为全部镜头，`climax` 为仅高潮镜。Pika 后端只需关键帧，不生成 pi-H3 FL2VA 尾帧。

## 前置条件

1. **Windows + 秋叶 ComfyUI 整合包**，且已启动、网页端可访问 `http://127.0.0.1:8188`；`workflows\*.json` 引用的模型需已安装。
2. **Python 3.9+**：优先用整合包自带 `python.exe`。探测顺序：`config.json` 的 `aki_python` → 环境变量 `COMFY_PYTHON` → E/D/C/F/G 盘的 `ComfyUI-aki*\python\python.exe`。
3. **FFmpeg**：在 PATH 中，或安装 `imageio-ffmpeg`（脚本会自动使用其内置二进制）；`ffprobe` 可选，缺失时回退用 FFmpeg 解析媒体时长。
4. 可选：`mediakit-cli`（提供 ASR 掐头去尾，缺失时跳过）、`edge-tts`（Qwen3-TTS 失败时的兜底，缺失时脚本会尝试自动安装）。

## 快速开始

1. 建立工程目录与 `project.json`：

   ```text
   projects/
     mv/<歌曲名>/project.json
     comic/<漫剧名>/<第1集>/project.json
   ```

   字段规范、创作铁律与示例见 `docs/SKILL.md`。脚本会在渲染前校验工程结构：`shot_id` 正整数且唯一、每个镜头 `h3_motion_prompt` 非空、`music.duration` 与镜头 `duration` 为有限正数；对含真实歌词的 MV 还会校验带词镜头数等于歌词行数、镜头时长总和等于 `music.duration`（漫剧 `lyrics: "[Instrumental]"` 跳过后两项）。

2. 双击对应启动器（`.bat` 自动设置 UTF-8 并调用 `.ps1`）：

   - `启动MV生产.bat`
   - `启动漫剧生产.bat`

   没有参数时，若根目录只有一个 `project.json` 直接使用；有多个则在终端中选择序号（非交互环境必须传入 `project.json` 或目录）。也可把 `project.json` 或其所在目录拖到 `.bat` 上，或传参给 `.ps1`：

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\启动MV生产.ps1 "D:\ai-studio\projects\mv\示例歌曲\project.json"
   ```

3. 也可直接用 Python 运行：`python run_mv.py <project.json 或目录>`、`python run_comic.py <project.json 或目录>`。

产物在工程的 `output\`：`成片.mp4`、`shot_*.mp4`、`字幕.srt`，MV 另有 `MV同步歌词.lrc` / `分镜切点表.txt`，漫剧另有 `tts\voice_*`。重出成片时旧版自动归档为 `成片_旧版_HHMMSS.mp4`；合成临时目录 `_compose\_run_*` 只在成功时清理、失败时保留供诊断，用户素材与成片永不清理。完整保留与单镜重做规则见 `docs/SKILL.md`「素材保留硬规矩」。

## 配置 `config.json`

| 字段 | 说明 |
|---|---|
| `aki_python` | 整合包 `python.exe` 路径；留空自动探测 |
| `comfy_url` | ComfyUI 地址，默认 `http://127.0.0.1:8188`；环境变量 `COMFY_URL` 优先 |
| `comfy_output` | ComfyUI 输出目录；留空时从 `aki_python` 推导 |
| `fps` | 出片帧率，默认 24 |
| `delivery_size` | 最终交付尺寸：`comic` / `mv` 各一组 `[宽, 高]`，默认 `768×1376` / `1376×768`（即精修后的物理像素）。可用 `project.json` 的 `delivery_size` 覆盖；要 1080p 需另加最终超分，插值补不了细节 |
| `batch_size` / `max_batch_size` | 批量提交大小与硬上限（默认 2 / 8）；只减少提交与轮询开销，不并发执行 GPU 作业 |
| `poll_history_limit` | 批量轮询时 `/history` 的历史条数上限；0 表示不限制 |
| `task_timeout_sec` / `render_cache.force_shots` | 批量任务等待上限（默认 14400s）；`force_shots` 里的镜号跳过指纹缓存强制重渲（如 `[26, 28]`），其余镜头仍严格按指纹判断，避免全局旁路导致改了提示词却不重渲 |
| `refine.enabled` / `apply_to` / `steps` / `denoise` | 含 `MiniMaxH3DirectorRefine` 节点的工作流的二采精修开关、范围（`all` 全部 / `climax` 仅高潮）、步数与重绘强度；默认 Pika Ref2VA 六步路径不使用 pi-H3 latent_upscale 精修 |
| `h3_backend` | 同时控制 MV 与漫剧，默认 `pika_h3_ref2va`：关键帧作为角色/场景参考；漫剧画内对白使用 TTS 作 Ref2VA 口型参考，MV 逐镜裁切歌曲音频作参考。设为 `pi_h3_fl2va` 可回退；漫剧使用 pi-H3 FL2VA 首尾帧，MV 使用 pi-H3 I2V。pi-H3 漫剧对白由 H3 原生生成，声线不保证与 TTS 一致 |
| 模型侧：DopeRef LoRA | `models/loras/minimax_h3_DopeRef_lora_diff.safetensors`（3.95 GB）只用于可选的 pi-H3 1.5 FL2VA 工作流，帮助参考锁定；Pika 使用独立的 Ref2VA INT8 + `pika_h3_flex_ref2va_v1_bf16.safetensors` 配置，不加载 DopeRef |
| `studio_dir` | 预留字段，当前脚本未使用；路径由脚本所在目录推导 |

批量配置的上限由 `MAX_BATCH_SIZE` 硬编码为 8，`batch_size` 超过上限时自动收敛到 8。批量提交只减少请求开销，不并发执行 GPU 作业；ComfyUI 仍按自身队列串行渲染。

## 常见问题

- **连不上 8188**：先启动秋叶 ComfyUI，确认网页能打开再重跑；脚本支持断点续跑。
- **缺模型**：查看对应 `workflows\*.json` 里的权重名，到整合包 `ComfyUI\models` 下逐项核对。
- **二采 OOM**：先把 `refine.apply_to` 改为 `climax`（只精修高潮镜）或把 `refine.enabled` 设为 `false`，再把 `batch_size` 降到 1、降低 `refine.steps` / `refine.denoise`。
- **运行中断 / 部分失败**：脚本会打印逐镜状态汇总（`success` / `failed` / `skipped` / `fallback`）；任一阶段或镜头失败时以退出码 1 结束，启动器（`.bat` / `.ps1`）会把该退出码传给调用方。成功文案只在零失败时打印。详见 `docs/OPTIMIZATION_PLAN.md` 步骤 8。

## 测试与文档

```powershell
# 离线单元测试（无需 GPU / ComfyUI）
python -m unittest discover -s tests
```

无 GPU / ComfyUI 的环境会跳过依赖真实服务的用例。

- `docs/SKILL.md`：创作阶段契约、`project.json` 字段规范与素材保留规则
- `docs/AI_漫剧与MV_秋叶整合包终极操作手册.md`：面向创作者的图文操作手册
- `docs/OPTIMIZATION_PLAN.md`：可靠性优化计划与进度，含「自动化边界与人工职责」
- `CHANGELOG.md`：本分支全部变更记录

## 流程与工作流核对

详见 [流程与工作流对照](docs/流程与工作流对照.md)。逐镜失败会在当前批次结束后阻止后续阶段，修复失败镜头后可续跑。
