# AI Studio Director Agent Skill 安装与使用

> 适用于 AI Studio 0.15.1

仓库 `docs/ai-studio-director/` 就是可独立分发的 Agent Skills 标准目录；其中 `SKILL.md` 是唯一现行技能真源。可直接复制整目录，包含按需参考、合成示例与许可，不包含软件、模型、权重或私人项目。

## 目录

- [共享美术风格库](references/VISUAL_LIBRARY.md) 提供画风、角色、环境、运镜和三类作品的切点练习。

- [SKILL.md](SKILL.md)：主技能、制作流程和门禁。
- `roles/` 随主技能一起复制。总导演按需读取美术、声音、摄影、独立质检四份指引，在宿主允许时并行委派。无需单独安装或开启后台服务。单人复核须标明，不能代替独立验收。
- `references/`：模型提示词、正式生产、资产、环境、工作台、实验计划及真实 CLI 命令，按需阅读。
- `examples/`：源仓库公开的最小链接示例 JSON，仅作字段/结构参考；不会提供其引用的实际素材、模型或环境，不允许直接当作已批准工程；请在实际 AI Studio 仓库按版本使用示例。
- `manifest.json`：包内各文件与源文件 SHA-256（源文件包括未随包附带的选摘来源），可检查内容完整性。7 份工程示例与 1 份参考工作流来自仓库，独立分发需保留副本。
- [LICENSE](LICENSE)、[NOTICE](NOTICE)：项目自有内容 Apache-2.0，第三方软件/模型/素材独立许可。

## 安装（不需要把模型或工程拷贝进技能目录）

1. 从 AI Studio 仓库直接复制整个 `docs/ai-studio-director/` 目录。也可从 `docs/` 将 `ai-studio-director/` 单独打包为 ZIP 后分享（Windows PowerShell 示例：`Compress-Archive -LiteralPath ./ai-studio-director -DestinationPath ./ai-studio-director.zip`，先确保目标是新文件）。收到 ZIP 时验证分发 SHA-256（Windows `Get-FileHash <ZIP路径> -Algorithm SHA256`，macOS/Linux `shasum -a 256 <ZIP路径>`）；解压后保留唯一 `ai-studio-director/` 顶级目录，拒绝绝对路径、`..`、链接文件或额外内容，再对照 `manifest.json`。
2. **Codex（当前官方路径）**：将完整 `ai-studio-director/` 目录复制到 **二选一** 的位置：某项目使用 `<repo>/.agents/skills/ai-studio-director/`；所有项目使用 `$HOME/.agents/skills/ai-studio-director/`（Windows 的 `$HOME` 是当前用户主目录）。Codex 在仓库内还会扫描当前目录到仓库根的 `.agents/skills`；同名技能不会自动合并，不要在多个作用域重复安装。仅当旧客户端确已支持时才使用 `~/.codex/skills/` 或 `$CODEX_HOME/skills/` 旧路径，不保证新版发现。不要覆盖已有技能：先确认并备份，未识别时刷新或开启新会话。依据 [Codex 官方技能目录](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)。
3. 通用 Agent：在其支持的 Agent Skills 目录放置同一个完整文件夹；按其界面选择 `ai-studio-director` 或明确引用 `$ai-studio-director`（支持此语法的 Agent）。豆包等产品的技能导入方式依实际版本而定，若支持知识/技能文件导入，可先导入 SKILL.md 和必要 references 保留目录/链接；不支持本地文件/终端时只能规划，不可宣称能执行实际本机生成。未在这些客户端实际安装验证。
4. 提供一句需求，如“用 AI Studio 导演技能制作原创日系电影感 MV，主题是久别后的祝福，先完成方案和 project.json”。如需完整制作再明确授权范围；Agent 负责实际候选检查与流程推进。

## 运行前提（此 ZIP 不包含生产软件）

- 另行获得 [AI Studio 源仓库](https://github.com/miyavis/ai-studio) 的兼容版本，并选择真实仓库/已授权工程目录；不得把本技能安装路径视为仓库、伪造 project.json 或模型状态。
- 实际 Python 3.10+，依仓库说明配置 CLI。首次安装仅在授权后于真实仓库根目录执行 `python -m pip install -e . --no-deps`；Windows 启动器可按实际说明解析源码环境。安装前查看仓库所需依赖。
- 单独配置运行中的本机 ComfyUI、所需自定义节点及模型权重、FFmpeg 与可选配音/分析依赖，并核验各自许可证。模型、节点、权重、远端服务不能静默安装或下载，应通过当前真实路线预检。参见 [环境](references/COMFYUI_ENVIRONMENT.md)。
- 在真实仓库根目录确认 `python -m ai_studio.cli.production --help` 和 `python -m ai_studio.cli.comfy_doctor --help` 可执行，再只读检查 `production <实际工程> status` 与所选路线预检；命令形状以实际版本为准。ComfyUI 与 GPU 未就绪时可完成作者规划但不得报告成片。

## 维护与更新

维护者只在仓库 `docs/ai-studio-director/SKILL.md` 更新主技能。`references/` 是仓库唯一的现行技术指南目录；正式 CLI 改变时直接维护相应指南、例子和清单中的 SHA。`references/ROADMAP.md` 仅为便携节选，仓库根 `docs/ROADMAP.md` 是唯一完整研发规划源。避免复制第二份主技能。不将旧执行资料作为现行技能；重新分享只需复制或安全打包此目录，无需专用构建脚本。先核验版本、相对链接、源文件和包文件 SHA；仓库根目录 `python -m unittest discover -s tests/unit -p test_skill_manifest.py` 会核对清单、全部文件 SHA 与 8 份原样复制示例。示例只修改仓库源文件，随后同步对应 Skill 副本和清单；不要分别维护两份。此目录只带自有文档、合成示例和引用说明，不自动发布成片。
