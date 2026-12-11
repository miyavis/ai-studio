# 真实环境验证结果（只读检查）

- 执行日期：2026-12-09
- 分支：`optimize/pipeline-reliability` @ `34deb5e`
- 验证方式：ComfyUI HTTP API 只读查询 + 本地只读检查
- 说明：本次**未生成任何媒体、未修改任何项目文件**，仅覆盖可静态确认的项目。

## 环境与机器

| 项目 | 结果 |
|---|---|
| 整合包 | 秋叶 `E:\ComfyUI-aki-v3.2` |
| ComfyUI 版本 | 0.47.5 |
| Python | `E:\ComfyUI-aki-v3.2\python\python.exe`（自动探测可命中） |
| GPU | cuda:0 NVIDIA GeForce RTX 5070，显存 11.9GB |
| 服务 | `http://127.0.0.1:8188` 正常，队列空闲（running 0 / pending 0） |
| ComfyUI output | `E:\ComfyUI-aki-v3.2\ComfyUI\output` 存在（自动推导可命中） |

## 已验证项

### 第 3 项：工作流与模型齐全 —— ✅ 通过

服务端 `/object_info` 共 2243 个节点，清单要求的节点全部存在：

- `MiniMaxH3Director` / `MiniMaxH3DirectorRefine` / `MiniMaxH3DirectorGroupReferenceToVideo`
- `TextEncodeAceStepAudio1.5`
- `TextEncodeQwenImage21`
- `Qwen3VoiceDesign`

本地 6 个工作流引用的节点类型全部可在服务端匹配（无缺失）：

| 工作流 | 节点数 | 缺失 |
|---|---|---|
| `acestep_api.json` | 8 | 0 |
| `h3_api_mv.json` | 15 | 0 |
| `h3_api.json` | 15 | 0 |
| `t2i_comic_api.json` | 8 | 0 |
| `t2i_mv_api.json` | 8 | 0 |
| `tts_qwen3_api.json` | 4 | 0 |

工作流引用的 10 个模型文件全部存在于整合包 `models/` 目录：

`ace_step_1.5_turbo_aio.safetensors`、`minimax_h3_audio_vae_fp32.safetensors`、`minimax_h3_fl2va_pruned_int8_convrot.safetensors`、`minimax_h3_latent_upscaler_3d_bf16.safetensors`、`minimax_h3_video_vae_fp16.safetensors`、`pi_h3_2step_adapter.safetensors`、`qwen_image_2.1_bf16.safetensors`、`qwen_image_2.1_vae_bf16.safetensors`、`qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors`、`qwen3vl_8b_int8_convrot.safetensors`。

### 外部依赖检查（第 8 项前置，仅检查未移除）—— ⚠️ 部分缺失

| 工具 | PATH | 本机其它位置 | 备注 |
|---|---|---|---|
| `ffmpeg` | 缺失 | 剪映 / director_master 自带；整合包 Python 装有 `imageio-ffmpeg` | 可通过 PATH 或 `imageio-ffmpeg` 解决 |
| `ffprobe` | 缺失 | 剪映 / director_master 自带 | 需临时加入 PATH |
| `mediakit-cli` | 缺失 | 未找到 | ASR 掐头去尾不可用 |
| `edge-tts` | 缺失 | 整合包 Python 未安装 | 漫剧云端配音不可用 |

## 未覆盖项

第 1、2、4～7、9～17 项需要实际渲染、破坏性操作或人工肉眼判断，本次只读检查未执行。

> 结论：ComfyUI 侧完全具备真实环境验证条件；外部媒体工具需先补齐/配置 PATH，才能进行端到端实跑。
