# 后续方案（Roadmap）

> 适用于 AI Studio 0.15.4

以下是待验证的候选方案，不代表当前版本已经实现，也不改变现有默认制作流程。

## 可选：RuiC-PoseAtlas 静态参考辅助（MV / 漫剧）

**目标：** 改善前期选姿态、机位构图、服装设计和关键帧的一次通过率，继续由 Agent 按 SKILL 制作，导演台保持查看和验收用途。

- **范围：** 新项目准备阶段可由 Agent 按镜头需要逐张选择普通成年虚构角色的姿态、视角或造型参考，记录来源及选用理由。RuiC-PoseAtlas 是静态二维线稿、衣装与人像图鉴，不提供 OpenPose 关节坐标、三维模型或连续动作序列；不直接作为运动控制器。
- **接入：** 优先依据参考原创重建 COCO-18 姿态图或场景布局、深度图，必要时生成经过审核的 Canny 边缘控制图。不得把原始人台线稿直接当作 OpenPose 骨架。复用现有 `director previs`、Z-Image-Turbo + Fun 的 `zimage-fun-pose/depth/canny` 路线及 `shot.production.assets.controls` 的工程内相对路径、SHA-256 和显式审批机制；参考图与身份卡不随意替换，也不静默丢弃。服装、头像只作为设计参考，再生成经批准的原创角色资产。
- **视频边界：** 经过上述步骤生成并审核首帧后交给现有 H3 视频路线。当前 H3 Pika Ref2VA 绑定单张参考图，没有直接接收姿态序列或 OpenPose 控制的能力；不宣称能解决口型、手部动作、身份漂移或完整运动一致性。不迁移旧工程，不重做已经批准的首帧或视频。
- **许可与数据边界：** [RuiC-PoseAtlas](https://github.com/HRuiCcc/RuiC-PoseAtlas) 的 MIT 仅覆盖自身软件代码；姿态、衣装、人像参考需核对各自[姿态](https://ai-pose-gallery.pages.dev/)、[衣装](https://ai-costume-gallery.pages.dev/)、[人像](https://ai-portrait-gallery.pages.dev/)原作者的当时使用条件。只允许符合许可的逐张本地选用或原创重建，不打包、复制图库，不批量自动收集或下载，不上传、再分发或镜像原始参考及其加工图；排除真实人物及未成年人相关用途。未经许可确认不使用任何第三方参考。
- **验证门槛：** 在新建独立小样中，用成年角色的全身站姿或行走、坐姿半身互动、双人同框三个典型镜头进行 A/B。每组锁定模型、种子、提示词、分辨率和采样配置，仅改变是否使用经批准的原创结构控制图。分别记录首帧姿态/构图、肢体正确性、人物身份与服装一致性、一次通过率、实际耗时和返工次数；逐镜检查短视频的运动连续性与伪影。只有实机质量和成本验证通过，才考虑新增可选 SKILL 指引；默认流程保持不变。

**状态：** 方案已登记；尚未实施、未进行 GPU 对照实验、未改变工作流或当前生产任务。

## 可选：Tela 独立 H3 视频实验后端（MV / 漫剧）

**目标：** 验证 C++20/CUDA 原生渲染是否能在当前 RTX 5070 12 GB、32 GB RAM 的 Windows 电脑上提高逐镜生产效率，同时保持画质与可恢复性。仅候选实验，不取代 ComfyUI，也不默认启用。

### 现有条件与外部证据（2026-12-26）

- [Tela v0.6.1](https://github.com/sfumato-ai/tela/releases/tag/v0.6.1) 为尚未稳定的 beta 版本，有 Windows x86_64 原生 `cu134` / `cu128` 预编译包及 SM120 支持；当前 RTX 5070（SM120，驱动 616.92）在声明的平台范围内，但 **尚无本机 Tela 推理验证**。不得把其他显卡的速度、显存或 Linux 宿主内存结果直接套用于本机。
- 官方 [README](https://github.com/sfumato-ai/tela) 提供 RTX 4090 / 3090 的 3 GB 显存流式实验，以及 [基准脚本](https://github.com/sfumato-ai/tela/blob/v0.6.1/scripts/plots/bench_speedup_vs_comfyui.py)。其 4090 Ref2VA 192 帧 736×1312、INT8 DiT/文本编码器、6 步 Pika LCM、开启 Spark、生成音频时，12 GB 预算 77.6 s，3 GB 预算 89.5 s；这些不是本机静音镜头，也不是 3 GB 的普遍性能保证。对 ComfyUI 0.45 的宣传比较使用旧版本、暖启动、不同文本编码器精度与其他设置；速度倍数不等于耗时减少百分比，外部结果未在本机复现。
- 第三方 [RTX 5090 测试](https://www.reddit.com/r/SECourses/comments/1ytqdej/a_5second_minimax_h3_clip_in_485_seconds_instead/)（Tela 0.5.21、1344×768）报告开启 Spark 的 5 秒 8 步 I2V 为 83.86→48.53 s（1.73×），10 秒双图+声音参考为 217.77→151.20 s（1.44×）；单次比较且有暖机/参考编码缓存差异，关闭 Spark 则仅 1.02–1.05×。另一 [RTX 4080 SUPER 测试](https://infinitenoodle.com/en/comfyui/minimax-h3-tela-vs-comfyui/)（16 GB VRAM/32 GB RAM、Tela 0.5.20、每组 9 镜、960×544/158 帧）暖机均值 ComfyUI 4 步 262 s、6 步 306 s、Tela 6 步 70 s，但同时更换 GGUF/INT4 权重并将文本编码器移至 GPU，画质测试也各有胜负，不能归因于引擎或担保本机收益。
- 实际风险：v0.6.1 Windows 的参考图/视频 HTTP 任务存在 [#562](https://github.com/sfumato-ai/tela/issues/562)、[#567](https://github.com/sfumato-ai/tela/issues/567) 内存账本门禁报错，以及偶发额外耗时、冷启动惩罚；[修复 PR #565](https://github.com/sfumato-ai/tela/pull/565) 在本次调查时仍未合并。32 GB 宿主内存的历史解码失败 [#501](https://github.com/sfumato-ai/tela/issues/501) 和 [#497](https://github.com/sfumato-ai/tela/issues/497) 已由 [PR #546](https://github.com/sfumato-ai/tela/pull/546) 宣称解决，但本机长镜头及连续生成仍待实测。不能通过绕过内存安全保护换取速度。

### 实验实施与验收门槛（未实施）

1. **隔离、复用现有权重：** 首先仅经明确授权在独立临时测试目录中验证 CLI（`--offline`、`--dry-run`），以可核验的绝对路径读取模型，不改 ComfyUI 环境。当前 ComfyUI 已实际枚举的五项权重：`minimax_h3_ref2va_pruned_int8_convrot.safetensors`、`qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors`、`minimax_h3_video_vae_fp16.safetensors`、`minimax_h3_audio_vae_fp32.safetensors`、`pika_h3_flex_ref2va_v1_bf16.safetensors`。依据 [v0.6.1 CLI 文档](https://github.com/sfumato-ai/tela/blob/v0.6.1/docs/cli.md) 可进行对应格式试验，但需先验证解析路径、文件摘要与实际加载，勿自动下载或改变当前权重。首次试验以本地 CLI 为主，待 HTTP 参考故障修复且稳定后再评估独立服务，使用独立端口，不同时占用 GPU 运行两套后端。
2. **等条件基线 A/B：** 从新建独立测试工程选取三类典型镜头（单人微表情、双人互动、快速运动），同一已授权参考图、提示词、seed、真实生成帧数（如 141/158 帧）、864×480、24 fps、静音。固定 Pika Ref2VA LoRA 强度 1、LCM 6 步、CFG 1、原 7 个 sigma knots `1.0,0.972973,0.923077,0.8,0.571429,0.333333,0.0` 及 `shift=12/3`；显式固定 INT8 DiT、原 NVFP4-AWQ 文本编码器、FP16 Video VAE 编解码、FP32 Audio VAE 和密集注意力（`spark off`、关闭 Spectral/step cache 等近似加速），禁止默默采用不同蒸馏模型或默认 LoRA。任何不能等价的算子、参考图缩放、随机数或编码参数都需记录，不能宣称逐像素等价。每类冷启动及暖机至少 3 轮，记录真实端到端时间、模型载入/文本及参考编码/采样/解码/写盘等阶段、峰值显存、宿主 RAM、磁盘占用和连续多镜头是否稳定。
3. **独立优化变量：** 密集基线质量通过后，分别验证 Spark、额外 INT4/NVFP4 量化（必要时独立验证 VAE/文本编码精度）的速度与质量；每次只改变一个变量，不减少帧数、尺寸或步数来冒充引擎提速。逐镜执行帧数、时长、静音、连续解码、冻结/跳帧、人物与姿态、手部、动作与伪影视觉验收，记录合格率、首次通过率、返工和每个合格镜头总成本。只保留实机稳定、画质不劣且收益明确的候选；其余继续 ComfyUI。
4. **生产边界：** 即使 CLI 或 HTTP 支持多镜头、seed、可选 latent 保存和恢复，也不是 AI Studio 的持久化作业账本。未来适配器须自行保存请求与模型/参照 SHA-256、attempt ID、子进程或 job ID、实际输出、质检和审批状态；断线后核实原任务、原产物、拒绝重复派发，不依赖服务进程内记录、默认 TTL 或临时文件自动删除。实现前仅记录与验证方案，不迁移旧项目、不改已批准首帧/视频，不影响当前生产与暂停决定。
5. **许可：** [Tela 软件 BUSL 1.1](https://github.com/sfumato-ai/tela/blob/v0.6.1/LICENSE) 当前并非 MIT/Apache-2.0，个人及条件合规的小规模生产、非生产评估可用，但商业使用受总财务规模与托管服务限制。MiniMax H3、Pika 与 INT4/NVFP4 衍生权重仍须各自遵守 [MiniMax H3 社区许可](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE)、[Pika H3 Flex](https://huggingface.co/Pika-Labs/Pika-H3-Flex)、[INT4](https://huggingface.co/sfumato-ai/MiniMax-H3-INT4)、[NVFP4](https://huggingface.co/sfumato-ai/MiniMax-H3-NVFP4) 的许可与地域限制，文本编码器、VAE/其他 LoRA 等也需单独核对。软件许可不能覆盖模型或衍生权重；不打包分发后端和权重，保留为独立可选工具。

**状态：** 方案已登记，未实现适配器，未安装或下载 Tela、未运行 GPU 对照、未修改现有工作流/模型/正在制作的工程。后续实际试验须独立授权并以真实本机验收为准。
