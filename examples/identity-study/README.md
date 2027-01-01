# Dot 执行单 · MV 与漫剧跨镜人物对照

> 适用于 AI Studio 0.15.4

只在仓库根目录运行。数据和结果放在 `output/identity-study/`，不进入正式制作目录。不恢复《启示录》，不启动服务，不生成视频、音频或正式首帧。所有图都是独立研究样本。

## 先看原图和计划

```powershell
pwsh -NoProfile -File .\scripts\identity-study.ps1 status
```

打开 [本地对照页](../../output/identity-study/comparison.html)，核对两张**已有的原创成年角色定妆图**、页面中的 MV 和漫剧计划，以及终端显示的 AB 批次号。该命令只读本地计划和收据，刷新对照页、结果和空白评分模板，不访问服务。工程已备好，不用重新准备。

- Lin 是酒红色礼服、长卷发、金色耳坠。MV 以她为主角，三镜分别改变机位、表情和光线。
- Ning 是米色夹克、橄榄绿衬衣、青色发带。漫剧先看她与 Lin 递票、反打，再看她单人反应。双人镜中 Ning 在左，Lin 在右。检查人物是否换脸、互换服装或凭空增员。
- 两人各拍正面、向画面左侧的严格侧面和背面三个独立全身镜头。三视图、漫剧为 720×1280，MV 剧情为 1280×720。每种构图固定 42731、91853 两个种子。A 纯文字，B 每人一张原图。两组采用同款 Qwen Image 2.1 BF16、40 步、CFG 2、Euler/simple，保持正文、负面词、种子、尺寸一致。B 增加图片及对应的角色绑定说明。

## 获得本批次研究出图授权后

先确认本地 ComfyUI 已由操作者准备好。只用注册的 Qwen 研究工作流。不要切换模型、下载权重、改参数或启动其他项目。把以下占位符换成本次核对过的批次号。`--approve-research` 会为两份临时计划登记批准，**只有 run 会提交出图**。

```powershell
$ab = '<AB 批次号>'
pwsh -NoProfile -File .\scripts\identity-study.ps1 run smoke --approve-research $ab
```

首批只出 4 张，MV 主歌和漫剧递票各一对。先看实图和收据。核对 A 无图，MV 的 B 接 Lin，漫剧的 B 按 Ning、Lin 顺序接两张不同的图，确认画幅、脸部可读性和人物归属。发现引用错误、严重串脸或不可用的输出就停下并报告。通过后、且其余样本已获授权，再依次运行下两条。每批之间看一次对照页。

```powershell
pwsh -NoProfile -File .\scripts\identity-study.ps1 run views --approve-research $ab
pwsh -NoProfile -File .\scripts\identity-study.ps1 run shots --approve-research $ab
```

A/B 共 48 张，包含最先的 4 张。成功的收据自动复用。遇到失败、提交结果不明、模型缺失或输入变化就停下，按原作业和计划核查，不清队列，不重复提交。收据在各临时工程的 `output/production/attempts/`，图片在 `output/production/candidates/`。

## 单独复测侧面

已有批次继续使用各自冻结的 `cases.json`。新版侧面词按机位、遮挡、角色外形组织，两个角色共用朝向和站姿要求，分别描述侧面能看到的发饰、衣装和鞋。下面两条命令只准备和查看 `output/identity-study-side-v2/`，复用原图，另建 8 张侧面计划。原批次的 48 张与这 8 张分开统计。

```powershell
pwsh -NoProfile -File .\scripts\identity-study.ps1 --side-only prepare
pwsh -NoProfile -File .\scripts\identity-study.ps1 --side-only status
```

核对计划并获得授权后，用新批次号执行 `--side-only run side --approve-research <新批次号>`。原批次若需补齐旧版侧面，可用原批次号执行 `run side --approve-research <原批次号>`。两者均可加 `--submit-before HH:mm` 设置当天本机时间的派发截止点。已派发的作业会继续完成，须预留推理和导入时间。

按同角色、同种子、同引用方式对照。检查外轮廓、远侧眼和手、双肩重合、前胸回转、鞋尖方向和鞋跟重叠，再检查衣装、饰品与肢体完整性。遮挡符合透视才算合格。复测不会自动替换原三视图或进入 C。

## 可选的多视图对照 C

**已完成的阶段结论：** A/B 48 张已完成，B 每位角色一张原始参考是推荐研究路线；另外获准的影视侧角复核与 C 试点独立归档。C 一张完成（253.2 秒，B 同镜 101.7 秒）、另一张 516.8 秒主动中止（B 同镜 171.0 秒），其余十张未提交。不要重跑旧 A/B 或自动补齐 C。正式影视参考与严格正交研究为不同口径；下面原严格选择命令仍适用于原研究，不得把自然侧角直接登记为严格三视图已通过。需要变更研究条件时另建隔离批次并取得授权。

独立审图者按每位主角自己的原图核对 B。只在两人各有一套同种子、方向正确、外形和服装连续、经明确选定的三视图时继续。任何一人没有合格套图就停在 A/B。下面的两个数字分别填 MV、漫剧实际选中的种子，不能直接选默认值。准备 C 不提交出图。

```powershell
pwsh -NoProfile -File .\scripts\identity-study.ps1 prepare-multi --accept-views <MV种子> <漫剧种子>
```

C 的主角仍以原始正面定妆图为准，侧图补充轮廓，背图只作服装参考。双人镜保留另一人的原始正面图。核对新计划与独立的 C 批次号，获得授权后再补 12 张同题剧情镜。不要回写角色库。

```powershell
pwsh -NoProfile -File .\scripts\identity-study.ps1 run multi --approve-research <C批次号>
```

## 交回结果

- `results.json` 可追到场景、角色、种子、引用顺序和哈希、作业和产物。原始输入来源在 `inputs/sources.json`。原参考与生成图均可在对照页点开原尺寸。
- 完成一个批次后另存 `review-template.csv` 再填。每次刷新会重建空白模板。每个可见角色单列，脸、头发、衣装、比例、姿态动作、画质、跨镜连续性可用 0（明显错）、1（轻微偏差）、2（稳定）、NA（不可判断）。串脸单列是或否，记录具体缺陷。背面不评脸。遮挡不能算通过。
- 先比原图，再按同种子同构图比较 A/B、B/C，然后跨镜、跨种子复看。分开报告 MV、漫剧和三视图，列出可判定样本数、明显换脸或串脸镜号、动作违例、画质代价及作业耗时。把选图种子和另一个种子的结果分开。标明主观非盲审，禁止仅凭哈希、提交成功或画面漂亮判定锁脸。不要把静帧结论推到视频。

### 在新检出目录复现

本地 PNG 和试验结果不进 Git。原图分别放到 `output/identity-study/inputs/Lin.png`、`Ning.png`，需分别匹配 [角色设定](cases.json)。在同目录的 `sources.json` 中以角色名为键，记录每张图的 `sha256`、来源和作业编号。仅使用获准用于测试的成人角色图。在空的试验目录首次运行 `pwsh -NoProfile -File .\scripts\identity-study.ps1 prepare`。已有输入、计划和历史结果不会被覆盖。
