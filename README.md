# AI 漫剧 / 音乐 MV 全自动生产线

本地 ComfyUI（秋叶整合包）驱动的批量出片脚本：从 `project.json` 分镜出发，自动完成配乐/编曲、配音、首帧绘制、H3 视频渲染、字幕与成片合成。

> 当前分支 `optimize/pipeline-reliability` 正在执行可靠性优化，进度见 `docs/OPTIMIZATION_PLAN.md`。

## 功能一览

| 流水线 | 入口 | 主要阶段 |
|---|---|---|
| 横屏音乐 MV | `run_mv.py` | 原生编曲一次直出 → ASR 智能掐头去尾 + 音画对轴 → 首帧 → H3 视频 → SRT/LRC/切点表 → 合成 `成片.mp4` |
| 竖屏漫剧 | `run_comic.py` | 器乐 BGM → 本地 Qwen3-TTS（失败回退 Edge-TTS）多角色配音 → 首帧 → H3 视频 → 台词/字幕 → 混音 + 硬字幕烧录成片 |

两条流水线都支持**断点续跑**：已存在的 `song.*` / `bgm.*`、`keyframes\*.png`、`output\shot_*.mp4`、`output\tts\voice_*` 会自动跳过。首帧与视频按**内容指纹**续跑（提示词、时长、seed、首帧素材或工作流变化后会自动重做该镜而不是静默复用旧片），指纹记录在输出目录的 `.render_fingerprints.json`；删掉单镜素材后重跑只补该镜再重新合成。首帧、视频与本地 Qwen3-TTS 现在按镜**批量提交**（大小见 `config.json` 的 `batch_size`），结果按镜号映射回对应文件，单镜失败不影响其他镜；Edge-TTS 仍逐镜串行作为兜底。二采精修范围由 `config.json` 的 `refine.apply_to` 控制：`all` 为全部镜头，`climax` 为仅高潮镜。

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
| `refine.enabled` / `apply_to` / `steps` / `denoise` | 二采精修开关、范围（`all` 全部 / `climax` 仅高潮）、步数与重绘强度；OOM 时先改 `climax` 或关闭、再调低 steps/denoise |
| `h3_audio_driven.enabled` | 生成时音画联合（默认 `true`）：**画内角色真的开口的镜**自动走 MiniMax H3 r2v，把首帧作为 `<Picture 1>`、TTS 作为 `<Audio 1>`，H3 在生成时直接产出对口型视频（pi-H3 1.5 2 步，实测约 90 秒/镜，无需任何后处理嘴型脚本）；旁白 / 画外音 / 配角 / 背影 / 空镜一律走 i2v 首帧直出（台词由后期 TTS 轨叠加，不驱动口型）。判定依据是逐镜 `speaker` 是否等于项目级 `onscreen_speaker`，也可逐镜用 `lip_sync` 显式覆盖。设为 `false` 时全部回退 i2v（嘴型不同步）。口型在生成阶段完成，不再需要 LongCat / LatentSync 后处理 |
| 模型侧：DopeRef LoRA | `models/loras/minimax_h3_DopeRef_lora_diff.safetensors`（3.95 GB）经 `LoraLoaderModelOnly@1.0` 接在 pi-H3 1.5 adapter 之前，给 FL2VA 主干加 `<Picture>` 参考锁定、减少跨镜换脸；与 1.5 非 DWD 工作流兼容。移除该节点即可回退到纯 1.5 |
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
