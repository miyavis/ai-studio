# 真实环境验证结果（只读检查）

> 历史记录，反映当时的工作流。当前 Pika / pi-H3 路由与文件清单见 [流程与工作流对照](流程与工作流对照.md)。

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

`ace_step_1.5_turbo_aio.safetensors`、`minimax_h3_audio_vae_fp32.safetensors`、`minimax_h3_fl2va_pruned_int8_convrot.safetensors`、`minimax_h3_latent_upscaler_3d_bf16.safetensors`、`minimax_h3_video_vae_fp16.safetensors`、`pi_h3_1_5_2step_adapter.safetensors`、`qwen_image_2.1_bf16.safetensors`、`qwen_image_2.1_vae_bf16.safetensors`、`qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors`、`qwen3vl_8b_int8_convrot.safetensors`。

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

## 实机 A/B 验证（2026-12-12）

- 分支：`optimize/pipeline-reliability` @ `d7e1c8e`（tag `0.1.6`）
- ComfyUI 已重启为 **0.48.2**（0.47.5 时做过只读检查），GPU 仍为 RTX 5070 11.9GB，服务正常、队列空闲
- `/object_info` 共 2258 个节点，`MiniMaxH3Director` / `MiniMaxH3DirectorRefine` / `TextEncodeAceStepAudio1.5` / `TextEncodeQwenImage21` / `Qwen3VoiceDesign` / `MiniMaxH3SigmaShift` / `pi-Flow Scheduler` 全部存在
- 本次生成 1 段音频、2 张首帧、2 段视频，产物均在系统临时目录，未进入仓库

### ACE-Step 冒烟 —— ✅ 通过

用当前模板（示例歌词已清空，`duration` / `seconds` 临时改为 12s，保留 8 步 / cfg1 / euler/simple）直接提交生成。

| 项目 | 结果 |
|---|---|
| 耗时 | 7.6s |
| 产物 | `smoke.flac` 934891 字节 |
| 结论 | 空歌词 + 占位时长不会破坏工作流；模板清理安全 |

### t2i cfg A/B（cfg 2.0 vs 4.0）—— 保持 2.0

同 prompt、同 seed `20251212`，`t2i_mv_api.json`（1280×720，25 步，euler/simple），各约 54.2s。

| 对比项 | cfg 2.0 | cfg 4.0 |
|---|---|---|
| 面部细节 | 眼睛高光、睫毛、发丝更丰富 | 线条更干净但表情偏平、细节减少 |
| 背景 | 柔和金色，层次自然 | 更饱和、偏橙 |
| 构图 | 手交叠身前，裙摆有褶皱 | 手撑舞台边缘，裙子更简洁 |
| 产物 | `cfg2.png` 1212229 字节 | `cfg4.png` 1038386 字节 |

结论：4.0 未带来明显质量提升，反而损失面部细节并加重背景饱和；**维持 2.0**。若要继续验证可补 cfg=3.5。

### H3 步数 A/B（2 步 vs 4 步）—— 保持 2 步

同 seed `20251212`、同 prompt、同首帧（`cfg2.png`），`h3_api_mv.json`（864×480，24fps，39 帧 ≈1.625s），关闭高潮精修。

| 对比项 | 2 步 | 4 步 |
|---|---|---|
| 画质 | 与 4 步几乎无差别 | 发丝/衣缘略锐，极轻微 |
| 产物 | 518868 字节 | 605730 字节 |
| 耗时 | 30.3s（首次含模型加载） | 22.7s（缓存后） |
| 帧数核对 | 864×480 / 24fps / 39 帧 ✅ | 864×480 / 24fps / 39 帧 ✅ |

结论：短镜上 4 步收益极小，**维持基线 2 步**。提质走精修而非抬高基线步数；长镜/大动作镜未测，不足以支持盲改基线。

### 画风 A/B（2D 动画 vs 写实 3D）—— 写实 3D 胜出

同 seed `20251212`，`t2i_comic_api.json`（720×1280，25 步），风格词与负面词整套对调；产物 `current_2d.png` / `market_3d.png`，各 54.2s。

| 对比项 | 当前 2D 风格 | 写实 3D 风格 |
|---|---|---|
| 皮肤 | 平涂色块、无质感 | 毛孔/光泽/细小绒毛，接近真人 |
| 头发 | 成束动画发片 | 逐根发丝、湿润高光 |
| 光影 | 明亮窗外日光、均匀 | 强侧逆光、暗部深沉、浅景深 |
| 眼神 | 动画式大眼、干净 | 眼球反光、睫毛立体、压迫感强 |

结论：这是与抖音参考视频观感差距的最大来源。`docs/SKILL.md` 已改为「写实 3D（默认）/ 2D 动画」二选一，两套提示词必须成对使用（只改一边无效）。

### latent_upscale 精修 A/B —— 有效，已推广到全部镜头

同 seed / 同 prompt / 同首帧（`cfg2.png`），`h3_api_mv.json`（864×480，24fps，39 帧）。

| 对比项 | 基础 2 步 | 精修 1 pass |
|---|---|---|
| 分辨率 | 864×480 | **1376×768**（×1.59） |
| 帧数 | 39 / 24fps | 39 / 24fps |
| 耗时 | 26.1s | 38.3s（+47%） |
| 显存 | 峰值约 10.2GB / 12.2GB | 未 OOM，结束后 7.4GB |
| 画质 | 发丝/眼神偏软 | 发丝、眼睛高光、衣料纹理明显更锐 |

结论：精修是目前唯一实测有效的提清晰度方案。代价是每镜约 +12s（30 镜约 +6 分钟），且会轻微改变面部细节，跨镜一致性需留意。`config.json` 已设 `refine.apply_to="all"`（全部镜头），OOM 时可改 `"climax"` 或关闭。

### 本次 A/B 后的参数决策

| 参数 | 决策 |
|---|---|
| t2i cfg | 保持 2.0（4.0 无收益且过饱和） |
| H3 基线步数 | 保持 2 步（4 步几乎无差别） |
| H3 二采精修 | **推广到全部镜头**（`refine.apply_to="all"`），分辨率 ×1.59 |
| t2i 画风 | 默认写实 3D，2D 动画为可选 |
| ACE 8 步 / cfg1 | 保持（冒烟通过） |
| ACE bpm/keyscale | 保持模板硬编码；节点不支持留空/None，需项目显式指定 |

### 嘴型方案验证与决策

| 方案 | 结果 |
|---|---|
| LongCat 1.5（768×1376） | >20 分钟未完成，已中断 |
| LongCat 1.5（480×864，Q3_K_M + 30 block swap） | **成功，10.2 分钟/镜**，嘴部开合可见、角色一致 |
| LongCat Q2_K + 15 block swap | 任务启动后被用户暂停，未取得耗时数据 |
| MuseTalk 1.0（kijai 节点） | ❌ DWPose 在这张青发写实 3D 脸上检测不到人脸（mask 为空），换检测器/通道均失败，45 秒即报错 |
| LatentSync 1.5（256/15 步，InsightFace 2.1 + 106 点） | 79 秒/镜、检测 128/129 帧通过（补了阈值/no-face-safe 补丁），但**嘴部糊化、脸部变形，质量不可用** |
| **MiniMax H3 r2v 音画联合（pi-H3 1.5 2 步）** | **94 秒/镜，口型随台词开合、角色/场景基本保持**；端到端流水线验证通过 |

最终决策：**口型放在 H3 生成阶段完成**，不依赖任何后处理嘴型脚本——LongCat / LatentSync / MuseTalk 均已弃用并从代码中移除。口型走哪条路径由 `config.json` 的 `h3_backend` 决定（默认 `pika_h3_ref2va`：参考图 + TTS/歌曲音频作口型参考；`pi_h3_fl2va` 回退：H3 原生生成对白与口型）。早期 `h3_audio_driven.enabled` 开关已随后端抽象移除。各方案身份保持均非像素级一致，需人工检查跨镜脸/服装。

### H3 提示词审计与重写（2026-12-12）

按官方 `ref-en.txt` / `base-en.txt` 逐条比对 `core/h3_prompt.py` 的产物，结论：**原实现不是最优，且存在会把画面带偏的系统性缺陷**。取证自 `projects/comic/废墟星海钢琴曲/第1集/project.json`（30 镜）。

| 审计项 | 审计前实测 | 处置 |
|---|---|---|
| r2v 路由 | **30/30 镜全走 r2v**；但 24 镜是 `no_anchor`（空镜/机械师/手部/影子），22 镜台词是画外音（旁白 15 + 女机械师 6 + 地底 1） | 改为按 `speaker == onscreen_speaker && !no_anchor` 判定 → **r2v 7 镜（4/6/13/15/18/23/26）+ i2v 23 镜** |
| `<Subject 1>` 与口型归属 | 旧 prompt 对**每一镜**都写死「青发白裙少女 = `<Subject 1>`」并要求 `Her lips move precisely with every syllable of <Audio 1>` → 让主角替旁白/配角张嘴 | 仅当主角真在画面里且本人开口时才写 `<Subject 1>` 与口型句；画外音走官方 `says in an off-screen voiceover` + `lips remain completely closed` |
| `<Picture 1>` 语义 | 空镜/配角镜也声称 `<Picture 1>` 是主角身份锚点 | 空镜不写 `<Subject 1>`，`<Picture 1>` 只声明为 `[Shot 1]` 首帧 |
| I2VA 镜内容 | MV 与旁白镜的提示词**没有画风、没有角色锚点、没有开场构图** | 三者全部注入（`style_suffix` / `character_anchor` / `keyframe_t2i_prompt` 压缩成开场构图句） |
| `detailed_description` 长度 | 242–286 词（官方建议 350–500） | 新增 lint 警告：r2v 镜不足 350 词时提示在 `h3_motion_prompt` 补足主体动作 / 构图层次 / 环境细节（不自动灌水，由生成侧补写） |
| 运镜措辞 | 大量 `stays locked off` / `no zoom and no push-in` 等锁机位模板句；自由词 `dolly in` / `crane up` / `orbit` 不在官方枚举 | 新增 `normalize_camera_terms()` 归一到官方枚举（Push In / Pull Out / Pan / Truck / Tilt / Pedestal / Arc Shot / Tracking Shot…），并把锁机位模板句列入 lint 硬错误 |
| `non_diegetic_music` | 恒为 `N/A`（BGM 只在后期轨） | 保持 `N/A`（后期 BGM 轨已存在，避免模型自带旋律与后期音乐打架）——**未改** |
| 台词镜的 `overall_soundscape` | 带 `no dialogue, no narration, no singing` 禁令，与台词镜自相矛盾 | 台词镜自动剥掉该禁令（`_clean_soundscape`） |

配套落地：`core/h3_prompt.py` 重写、`core/workflow_runner.py` 路由、`core/project.py` 机器校验（运镜词 / 锁机位模板 / `lip_sync` 与说话人一致性）、`docs/SKILL.md` 生成侧规范、`config.json` 新增 `lint.camera_template` 开关、`tests/` 扩到 140 项全绿。

**审计后已实施（2026-12-12 追加）**：

1. **r2v 幽灵声**：`_build_ambience_track(..., muted=_r2v_slots())` 让 r2v 镜的环境音槽位直接填静音（`anullsrc`），不再把 H3 原生人声压到 −18 dB 铺在 TTS 之下；i2v 镜照旧取原生环境音。
2. **`h3_grid` 槽位对齐**：新增 `snap_h3_frames_nearest()` / `h3_frames_for_duration_nearest()`，r2v 镜取**最接近**的 `17k+5` 网格帧数（4.5 秒 → 107 帧 = 4.458 秒，而不是向上吸附到 124 帧），避免把台词摊到更长的片长上导致口型与后期 TTS 错位；`target_frames` 纳入渲染指纹，改镜长会自动重渲。实测 r2v 镜仍可能差 6 帧以内，由合成阶段定格补齐。
3. **死字段**：`project.json` 的 `lipsync.shot_ids` 已删。
4. **`project.json` 按新版 `docs/SKILL.md` 重生成**：30 镜运镜全部改写为官方运镜词，删掉锁机位模板句；`r2v` 从 7 镜进一步收到 **2 镜（15、26）**——只有这两镜是女主正脸开口，其余女主镜是背影/过肩（显式 `lip_sync: false`）；r2v 镜补 `emotion_en`（英文语气），`detailed_description` 367 / 358 词。lint 通过。
5. **镜长按实测配音收紧**（用户决策）：用 `output/tts/voice_XXX.flac` 的实测时长把 30 镜镜长改为「配音 + 0.8 秒（下限 2.0 秒）」，总长 **133.0s → 107.9s**，每镜运镜时间点同步重切；`music.duration` 改为 112 秒。唯一保留的尾部空档警告是镜 28（3 字台词 0.72s，按下限留 2.0 秒给"按下最后一个音"的动作）。
6. **空档校验改用实测**：`validate_project(..., voice_durations=...)` 优先用 `output/tts/` 的实测配音时长判定尾部空档，没有配音时才退回 0.33 秒/字估算（此前该常数把 8 字台词估成 2.6s，对实测 3.44s 的镜 4 误报）。

> 未覆盖：清单第 1、2、4～7、9～10、12～17 项仍需完整流水线实跑、破坏性操作或人工判断；当前 ffmpeg/ffprobe 不在 PATH，`mediakit-cli` / `edge-tts` 缺失，端到端合成尚未实测。精修全开 + `batch_size=2` 的组合尚未实测，OOM 时先把 `batch_size` 降到 1。**镜长收紧后的 H3 渲染尚未实跑**，需用户在本机执行 GPU 生成后复核节奏。
