# ai-studio 0.5–0.7：视觉导演工作流

可选的本地 ComfyUI 视觉生产入口。已有工程的 `cli/run_mv.py`、`cli/run_comic.py` 和 0.4 审核方式保持不变；不要在没有实机验证的情况下把新图当作已通过的生产工作流。新入口不生成音频，默认视觉收尾静音。

## 1. 起步：使用已有 Qwen 工作流

在工程目录内创建 `workflows/`，将仓库的 `workflows/image/t2i_comic_api.json` 原样复制为工程内的 `workflows/t2i_comic_api.json`。注册表的 `path` 始终是相对工程目录的文件路径，与新仓库模板目录无关。然后在 `project.json` 中配置：

下面的 SHA-256 为原 LF 版模板的示例值。Windows Git 检出可能转换为 CRLF；复制模板后在工程目录执行 `(Get-FileHash -LiteralPath workflows/t2i_comic_api.json -Algorithm SHA256).Hash.ToLowerInvariant()`，将实际文件哈希填到注册表的 `sha256`。不要因此重写模板文件或跳过哈希校验。

```json
{
  "title": "导演测试",
  "production": {
    "enabled": true,
    "kind": "comic",
    "fps": 24,
    "routes": {"default": "qwen-still"},
    "workflows": {
      "qwen-still": {
        "version": "1",
        "path": "workflows/t2i_comic_api.json",
        "sha256": "b9c0d570cac775816af80ce42df436c0e672c8c0111129b4e972b9e948a0df5b",
        "bindings": {"prompt":{"node":"4","input":"prompt"},"seed":{"node":"6","input":"seed"}},
        "output": {"node":"8","key":"images","media_type":"image"}
      }
    }
  },
  "shots": [
    {"shot_id":1,"duration":5,"production":{"shot_type":"establishing"},"keyframe_t2i_prompt":"Vertical cinematic illustrated street, morning light, empty frame."}
  ]
}
```

此模板只支持无参考资产的文生图；需要已安装 Qwen Image 2.1 模型、编码器、VAE 和 TextEncodeQwenImage21 节点。使用现有 `config.json`，`comfy_url` 必须指向本机 loopback（如 `http://127.0.0.1:8188`），`comfy_output` 对应实际本机 ComfyUI 输出目录。规划时不会连接或入队，render 时检查服务报告的节点、模型、输入、输出类型与图结构；不支持或缺失即阻断，而非改用其他模型。

## 2. 0.5：多视角资产、结构控制与局部修复

单一参考图示例：将仓库的 `workflows/image/production_qwen_ref_api.json` 原样复制为工程内的 `workflows/production_qwen_ref_api.json`，按第 1 节计算复制后文件的实际 SHA-256 并注册一个新工作流。该图来自原 Qwen 工作流并增加一个实际连接的参考图槽，静态结构与 mock 提交已验，未做 GPU 验收。

```json
{
  "version":"1",
  "path":"workflows/production_qwen_ref_api.json",
  "sha256":"6138b50a9e2f5e74201d5f13a218d617e9b7ff5b27683ac644d6f930aadefea0",
  "bindings":{"prompt":{"node":"4","input":"prompt"},"seed":{"node":"6","input":"seed"},"ref_1":{"node":"9","input":"image"}},
  "output":{"node":"8","key":"images","media_type":"image"}
}
```

以镜头中的单个角色或场景为实际参考，保持 assets 的批准记录。参考图也可固定 `sha256`：

```json
{
  "visual_assets": {
    "characters": {"hero":{"references":[
      {"path":"refs/hero-front.png","approved":true,"view":"front","outfit":"coat","expression":"neutral","version":"v1"},
      {"path":"refs/hero-side.png","approved":true,"view":"side","outfit":"coat","expression":"neutral","version":"v1"}
    ]}}
  },
  "shots":[{"shot_id":1,"duration":5,"cast":["hero"],"keyframe_t2i_prompt":"Keep the identity in <image1>, medium close-up.","production":{"workflow":"qwen-ref","assets":{"camera_angle":"side","characters":{"hero":{"view":"side","outfit":"coat","expression":"neutral","version":"v1"}}}}}]
}
```

设 `production.workflows.qwen-ref` 为上一段注册配置，然后补齐实际本地图片。多角色/场景需使用实际接好对应数量参考图槽的 graph，不能把第二张参考偷偷丢掉。支持 `shot.production.assets.scene`（view、version）、`controls.pose/depth/canny`（工程内图像路径或含 path/sha256 的对象），以及 `repair:{source,mask}`。维修遮罩是单通道灰度 PNG，白色编辑区、黑色保留区，须与源图同尺寸。0.7.1 已新增经过本机 GPU 小样验证的 2/3/4 图参考、Fun ControlNet 三类控制、参考遮罩修复和原生遮罩重绘模板；按第 6 节复制并注册。自定义图必须把批准素材绑定到真实有效节点并核对实际模型能力。MV 首尾帧图已通过只读能力预检，尚未验证真实 H3 生成。

## 3. 0.6：镜头路由与导演时间轴

`shot.production.shot_type` 可选 dialogue / action / establishing / climax / mv / standard。显式值优先，否则根据镜头元数据透明推断，不使用付费模型自动判断。通过 `production.routes` 按类型映射已登记工作流，或以 `shot.production.workflow` 显式指定。工作流注册必须指明版本、相对路径、SHA-256、每个输入绑定和输出；遗漏素材槽、控制槽或节点能力会阻断。

`production.timeline.markers` 可填已经人工确认的时间点，例如 `[{"time":12.5,"label":"节奏切点"}]`，系统只映射到实际帧窗，不猜拍点、不读取或生成歌曲。视频路由需要已审核的 `shot.production.assets.storyboard_frame`，已有 0.4 正式分镜关卡启用时仍需匹配本镜已批准的首帧与时长。仅允许能从输出反向证明首帧确实来自已审源帧的图；无法证明的图须阻断。

```powershell
python -m cli.production <项目目录> plan
python -m cli.production <项目目录> review <plan_id>
# 打开 review 输出的 HTML，核对素材、镜长、选定工作流、成本估算。
python -m cli.production <项目目录> approve <plan_id>
python -m cli.production <项目目录> render 1 <plan_id>
```

`plan` 完全只读，`review` 冻结审核稿，`approve` 必须使用已查看的完整版本 ID；素材、项目或工作流改变均需重新审批。只有 `render` 提交单镜视觉任务，重跑产生独立候选，旧素材不覆盖。不要用 `cli/production.py` 代替已有 MV/漫剧整片合成入口。

## 4. 0.7：质检、后期与成本统计

```powershell
python -m cli.production <项目目录> qc --shot 1
python -m cli.production <项目目录> qc --shot 1 --attempt <attempt_id>
python -m cli.production <项目目录> report
python -m cli.production <项目目录> report --finished-seconds 60
python -m cli.production <项目目录> finish 1 <attempt_id> deliver/shot01.png --accept-review --width 1080 --height 1920 --look neutral
```

质检检查文件内容、尺寸、时长和帧率、近黑/重复帧、闪烁及跨镜亮度差等；帧抽样只是代理指标，脸部身份、手部结构、嘴型、演出和审美始终需要人工复核，无模型评分不虚构。失败回报具体修复建议，不自动覆盖。收尾提供 neutral / contrast / muted 调色与等比留边；默认静音，不增添新音轨。只有确认源中已有音轨获授权时才可显式选择 `--preserve-audio`，输出到新文件。对于技术性失败，不能以人工接受跳过。

耗时、GPU/费用按实际可得数据与显式估算分开，未知不填零；有已确认实际成片秒数时才报告每分钟指标。质量通过率、重试次数和导出数用于比较方案，不等同于主观画质。

## 5. 实机验收与复盘要点

- 环境：检查本机 ComfyUI 可达，所需模型节点与工作流版本正确。先单镜静态图，再运行批准的参考图及控制图，最后测试真实视频；确认失败不会覆写候选或重复入队。
- 角色、服装、构图：逐镜看脸、手、道具、场景布局和色彩。特写提示词只描述镜头内能看到的内容；避免把部分物体泛化成整个物体。
- 视频：比较首尾帧、画面闪烁、人物漂移、口型与动作、镜长度及剪辑连接。长镜头未覆盖预定时间时，设计意图明确的停顿或拆镜，不盲目补帧。
- 现有授权音轨：核对实际剪辑窗、字幕和声音是否一致，不重建缺失内容。
- 商业漫剧基准：[纸鹤信使 60 秒、12 镜纯视觉测试剧本](../examples/production-benchmark/project.json)（复制为工程的 project.json，并按第 1 节从仓库 image 目录复制工作流 JSON、核对工程内实际 SHA-256；静态文生图基线，未生成图片或视频）。用同一个镜头脚本，对相同镜头比较首轮通过率、重试数、每镜实际耗时、交付规格、角色/动作连续性和人工口型验收。先验证低成本工作流，再决定哪些镜头需要高质量流程。

旧版本开发计划、实机测试记录和单次复盘仍可从 Git 历史查看，不能作为 0.7 的 GPU 出片证明。


## 6. 0.7.1 减少抽卡：有序参考、遮罩修复、ControlNet

### 有序多参考图

将 [有序参考和遮罩示例](../examples/production-visual/project.json) 复制为独立测试工程的 project.json，按示例工程相对路径准备已批准的参考图/原图/灰度遮罩，并将仓库 `workflows/image/` 下对应 JSON 文件原样复制到工程的 `workflows/`。在 Windows 中用 `Get-FileHash -Algorithm SHA256` 核对每份工程实际文件并更新注册表中的 sha256（换行方式不同也会改变摘要）。不要把仓库相对路径直接当成用户工程路径。

- `production_qwen_ref_2_api.json` / `_3_api.json` / `_4_api.json`：分别绑定 2、3、4 张已批准图。通过 `shot.production.assets.reference_slots` 明确按顺序选择素材，例：`[{"role":"identity","asset_id":"hero","view":"front"},{"role":"identity","asset_id":"hero","view":"side"},{"role":"wardrobe","asset_id":"hero","outfit":"coat"},{"role":"scene","asset_id":"street"}]`。角色必须列于本镜 cast，场景必须匹配 scene_id；每项精确匹配唯一批准素材，禁止重复内容、缺槽或交换槽。提示词自动带出 Image N 到用途的对应关系。
- 工作流绑定：prompt=4.prompt、seed=6.seed、width/height=5.width/height；ref_1…ref_4 依次绑定 9…12 的 image，输出 8.images，固定实际 SHA；按有序槽数选择模板。无显式槽的旧工程保留原选择方式。
- 走 `python -m cli.production <项目> plan → review → approve → render → qc`，不要把示例占位引用直接放进正式生产。

### 两类局部修复

- `production_qwen_masked_repair_api.json`：使用批准原图作为参考编辑，最后按白色编辑区合成。不是原生掩膜采样。外部像素保持不变，便于修脸、手和道具。
- `production_qwen_fun_inpaint_api.json`：额外使用原生 Qwen 2.1 Fun patch 的原图和遮罩条件，最后仍按同一遮罩合成、检查黑区 RGB 原样。要求工程 production.width/height 与源图、遮罩尺寸严格相同且为 16 的倍数。
- 两种都绑定 source=9.image、mask=10.image、prompt/seed=4.prompt/6.seed、width/height=5.width/height、output=8.images。工程 `shot.production.assets` 设置 `reference_slots: []`、`repair: {"source":{"path":"refs/source.png","approved":true},"mask":{"path":"refs/mask.png","approved":true}}`。灰度 PNG 黑色保留、白色编辑，谨慎使用灰度过渡边；输入需已转正、展平且尺寸一致。实际输出无损源尺寸 PNG，若任意黑区 RGB 像素变化直接失败，候选不晋升。

### 姿态 / 深度 / 边缘控制

使用 [ControlNet 示例](../examples/production-control/project.json) 中三路注册表，共用 `production_control_qwen_fun_api.json`。分别准备与输出尺寸完全一致的 RGB 姿态图、深度图或 Canny 边缘图。每镜显式选择一个控制图；不是用文字猜测姿态。图节点通过批准素材 → Fun patch → 实际 sampler → SaveImage 的完整信号链检查。不支持 SD1.5 权重加载到 Qwen，缺节点/模型/编码器、尺寸不匹配或非法参数均阻断。

- 必需 patch：`qwen_image_2.1_fun_controlnet_union_int8_convrot.safetensors`（3.78 GB），[发布文件页](https://huggingface.co/Kijai/QwenImage_experimental/blob/main/model_patches/qwen_image_2.1_fun_controlnet_union_int8_convrot.safetensors)，放 ComfyUI 的 models/model_patches；现有 Qwen Image 2.1 UNET、VAE、Qwen3VL 8B INT8 encoder 仍需安装。[ComfyUI 支持记录](https://github.com/Comfy-Org/ComfyUI/pull/16519)。原作者 [Qwen Research License](https://huggingface.co/alibaba-pai/Qwen-Image-2.1-Fun-Controlnet-Union)，[许可原文](https://github.com/QwenLM/Qwen-Image-2.1/blob/main/LICENSE)，模型用于研究/评估；正式商用需另核授权。不要重新分发权重。
- `control_strength`、`control_start_percent`、`control_end_percent` 可在已登记的绑定中调节，必须满足强度大于 0，0 ≤ start < end ≤ 1。姿态示例采用 40 步、0.65 强度、0–0.85 区间，避免过强时生成骨架本身。深度/边缘可保留模板默认或按画面复核调整。控制预处理器节点存在不证明检测器权重已就绪；本版接受准备好的控制图，不自动下载检测器。

### MV 显式首尾帧选项

仅想使用新视觉首尾帧路径时，在 MV 项目顶层设置 `"mv_frame_mode": "fl2va"`，每镜显式填写 `keyframe_t2i_prompt`、`keyframe_end_t2i_prompt`、`h3_motion_prompt`。已有默认 Pika Ref2VA 和 pi-H3 I2V 不变。分别核对首帧、尾帧候选；可用 `python -m cli.review_mv <项目> tails --approve <镜号>` 审核尾帧。需要合成时只指定已有且获用户授权的项目内源音轨（`music.source_file`），或设 `compose:false` 不合成。新图保持独立首尾输入与静音视觉输出；不声称该路线实现口型同步。其 H3 推理结果、实际时长和演出仍需另做实机验收。
