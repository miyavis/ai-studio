# ComfyUI 多环境检测与启动参数实测

在实际 AI Studio Python 中先从仓库根目录执行 `python -m pip install -e . --no-deps`；Windows scripts 启动器自动定位源码。

## 安装和诊断

可选择官方 Desktop（建议独立稳定与测试实例、共用模型）、官方 Portable、手动安装或已有秋叶整合包。不同安装方式不代表自定义节点或模型已具备；保留既有环境作为回退，避免重复复制权重。

在 AI Studio 目录中双击 `scripts/检测ComfyUI.bat`，或使用独立 Python：

```powershell
python -m ai_studio.cli.comfy_doctor --json
python -m ai_studio.cli.comfy_doctor --workflow workflows/image/production_zimage_t2i_api.json
```

默认展示所有 API 图；指定图时，只要有未验证依赖或缺失项就返回退出码 2。检测仅查询所选服务的 `/system_stats` / `/object_info`，不运行工作流或安装依赖。若某项为 `needs_check`，例如无法枚举的模型加载器，仍需单独核验。

配置文件字段：`studio_python`（独立解释器）、`comfy_url`（所选实例地址）、`comfy_root`（实际含 main.py 的目录）、`comfy_input`、`comfy_output`（输入输出独立绝对路径）。当前 Windows 探测以实际监听进程为证据，多个服务时要求明确地址，不自动选择另一套安装。相对启动目录无法安全推断时请明确路径。已有 `aki_python` 继续有效。Desktop 允许共享模型但输入与输出可以分别指定，不应由模型目录或解释器反推。

## 启动参数配置原则

诊断会报告实际 ComfyUI/PyTorch 版本、显存/RAM 与识别的启动参数，并给出建议；**不改写启动设置**。以下是实测方案，不是已经验证的最优组合。

- 首先用官方默认动态显存、异步卸载与默认注意力跑基准。
- 注意力后端分别比较 PyTorch SDPA、SageAttention、FlashAttention、Comfy Kitchen（仅当前构建实际支持时）；不要叠加互斥参数。自定义 H3/KJ 节点可能使用独立后端，需要另行验证。
- 12GB 显卡不要直接套用 `--gpu-only` / `--highvram`；对于视频大模型，比较保留显存、动态内存、异步卸载以及缓存设置。动态显存开启时某些传统模式无效；以实例实际 --help 为准。
- 不直接启用所有实验性 `--fast` 特性。先验证型号、PyTorch/CUDA 兼容及单个参数效果，保留可复现的官方默认配置。
- 每轮只更改一种因素，固定工作流、输入、模型、seed、分辨率。分别记录冷启动/热缓存耗时、峰值显存、系统内存、OOM、视觉差异；为生图、静音视频、超分确定各自配置。此处未做 GPU A/B 测试。

官方参考：[Desktop 安装](https://docs.comfy.org/installation/desktop/overview)、[实例设置](https://docs.comfy.org/installation/desktop/usage/settings)、[Portable 安装](https://docs.comfy.org/installation/comfyui_portable_windows)、[启动参数](https://github.com/Comfy-Org/docs/blob/main/development/comfyui-server/startup-flags.mdx)。
