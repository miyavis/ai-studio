# 真实环境验证清单

> 本清单保留历史验证项目。当前后端和工作流选择见 [流程与工作流对照](流程与工作流对照.md)。Pika 身份一致性需要实机抽帧复核。

> 分支：`optimize/pipeline-reliability`  
> 用途：在装有秋叶 ComfyUI 整合包、模型与 GPU 的机器上逐项实跑确认。  
> 说明：以下项目**不覆盖**离线单测（`python -m unittest discover -s tests -t .`，96 项已通过），需人工执行并填写结果。
> 本清单与 `docs/OPTIMIZATION_PLAN.md`「真实环境验证清单」章节内容一致，可单独复制带走。

## 准备

1. 拉取本分支代码，确认 `config.json` 中 `aki_python` / `comfy_output` 按本机情况填写（留空则自动探测）。
2. 启动秋叶 ComfyUI，确认网页端可打开 `http://127.0.0.1:8188`。
3. 准备一个合法的 `project.json`：可直接复制 `tests/fixtures/project.sample.json`（MV）或 `comic.sample.json`（漫剧）到 `projects/mv/<歌名>/` 或 `projects/comic/<剧名>/第1集/`。

## 验证项

| # | 验证项 | 操作 / 判据 | 结果 | 备注 |
|---|---|---|---|---|
| 1 | 启动器两种入参 | 无参数运行 `.bat` 自动选最新 `project.json`；再把 `project.json` 拖到 `.bat` 上也能启动 | ☐ | |
| 2 | Python 探测 | `config.json` 填显式 `aki_python` 与留空自动扫描两条路径都能启动 | ☐ | |
| 3 | 工作流与模型齐全 | `/object_info` 含 `MiniMaxH3Director`、`MiniMaxH3DirectorRefine`、`TextEncodeAceStepAudio1.5`、`TextEncodeQwenImage21`，本地配音还需 `Qwen3VoiceDesign` | ☐ | |
| 4 | 批量大小 1 与 >1 | 分别设 `batch_size=1`、`batch_size=2` 各跑一遍；首帧 / 视频 / TTS 输出按镜号归档，无串镜、无覆盖，无 OOM | ☐ | |
| 5 | 单镜失败语义 | 故意写坏某镜提示词或删掉其首帧；汇总表出现 `failed`，进程退出码 1，启动器透传该退出码，不打印"全自动生产完成" | ☐ | |
| 6 | 断点续跑 | 删除单个 `keyframes\00X.png` / `output\shot_00X.mp4` 后重跑，只补该镜并重新合成，其余镜头不重渲 | ☐ | |
| 7 | 二采 OOM 降级 | 制造高潮镜 OOM 后，将 `refine.enabled` 设为 `false` 或降低 `steps` / `denoise`，重跑可继续出片 | ☐ | |
| 8 | 缺依赖降级 | 分别临时移除 FFmpeg / ffprobe / `mediakit-cli` / `edge-tts`，确认报错可读、不静默假装成功 | ☐ | |
| 9 | 旧版 `project.json` 兼容 | 用缺少 `voice_design` / `voice_seed` 等可选字段的旧工程运行，能正常启动（漫剧 `lyrics: "[Instrumental]"` 不触发 MV 铁律） | ☐ | |
| 10 | 成片归档与素材保留 | 重跑成片时旧版归档为 `成片_旧版_HHMMSS.mp4`；`keyframes`、`shot_*`、`tts/voice_*`、字幕、`project.json` 均未被清理 | ☐ | |
| 11 | ACE-Step 结构标记与时长预算 | **固定 seed** 后同一首歌用旧写法 `[intro]\n(instrumental intro)` 与新写法空 `[Intro]` 各生成一次：确认新写法与自动剔除逻辑都不吐出括号说明、前奏/尾奏长度符合 `intro_target`/`outro_target` 预算且无中途硬切；`bpm`/`keyscale` 已设时 tags 中不再出现 BPM / 调性描述；另对比一次 `duration` 强制预算与 `duration=-1` 自动检测的实际差异 | ☐ | |
| 12 | 帧网格与截断 | 跑一个 4.0s 的镜头：日志显示"渲染 107 帧"，`shot_XXX.mp4` 实际 107 帧；成片该段时长为 4.00s 且动作速度与渲染素材一致（无加速感） | ☐ | |
| 13 | 超长镜头提示 | 造一个 20s 的镜头：日志出现"超过 H3 训练上限 15s / 362 帧"提示，渲染不报错，成片该段以定格末帧补齐 | ☐ | |
| 14 | 首帧 cfg=2 | 同一提示词同一种子分别用 `cfg=1` / `cfg=2` / `cfg=4` 各出一张首帧：`cfg=2` 不出现 `cfg=4` 的偏亮/偏暗或细节脏噪，负向提示词（`negative_prompt`）确实生效 | ☐ | |
| 15 | 二采真放大 | 高潮镜二采后成片分辨率高于一采素材（`mode=latent_upscale` 生效）；`res_multistep` 不报错；若 OOM 可按第 7 项降级 | ☐ | |
| 16 | 漫剧环境音 | 漫剧成片含 H3 原生环境音层（默认 `-18dB`），人声与 BGM 不被盖住；`"h3_ambience": false` 时与旧版一致 | ☐ | |
| 17 | 角色参考图（可选） | `project.json` 填 `character_ref_image` 后首帧工作流多出"角色参考图" LoadImage 节点（`TextEncodeQwenImage21` 的 `image_1`），提示词含 "Picture 1" 且不报错，跨镜主角外貌更一致，但首帧不是参考图本身的复制（保留 `keyframe_t2i_prompt` 的构图与场景）；不填时行为与旧版一致 | ☐ | |

## 结果记录

- 执行日期：________
- 机器 / 整合包版本：________
- GPU / 显存：________
- 失败项编号与原因：________
- 是否已回填计划状态：☐
