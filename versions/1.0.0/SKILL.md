---
name: live-topic-clipper
description: 将中文长直播按话题表定位、审阅并导出原流 MOV 切片，支持离线分块 ASR、既有转写导入、禁用区间、断点续跑和可核验交付索引。
whenToUse: 用户需要从直播或长访谈中按选题表查找内容并制作切片，且愿意保留人工或 Agent 内容审阅环节时使用。
---

# 直播按话题切片

本 skill 负责预检 → 转写 → 全时间轴审阅 → 审阅校验 → 原流导出 → 交付核验。内容判断、例外处理、边界回听由 Agent 完成，脚本校验证据引用、覆盖范围和媒体产物。

## 开始前

1. 遵守当前会话与工作区权限。先确认视频、话题表、输出目录以及是否允许运行长任务。安装、下载、删除、改已有配置均不因加载本 skill 获得授权；本包不提供自动安装或清理。
2. 获取已有 Python 3.10+、FFmpeg、FFprobe 路径。需要新转写时，再获取本地 faster-whisper 模型目录及已装有依赖的 ASR Python。只用现有环境，缺依赖时说明缺项，不自动下载或安装。
3. 读 [README](README.md) 的配置和命令，按需读 [审阅协议](references/review-protocol.md)。复制并填好 [导入转写配置](examples/job.import.json) 或 [离线 ASR 配置](examples/job.asr.json)。所有相对路径以 job JSON 所在目录为基准。

## 执行

以下 `PYTHON` 为现有解释器的完整路径，`SCRIPT` 为本 skill 的 [控制器](scripts/clipper.py)，`JOB` 为当前任务配置文件。始终使用 `-B`，避免生成 pyc。

```text
PYTHON -B SCRIPT inspect --job JOB
PYTHON -B SCRIPT prepare --job JOB
```

- 先看预检的源时长、视频/音轨、话题数、模式和估算音频空间。话题表的墙钟时间不直接当作视频切点；时间统一使用源视频相对秒。发现对齐不明或时钟漂移时，先记可回听的锚点再继续。
- 长录音的 `prepare` 用宿主托管后台 job 运行并保留 job id。通过任务完成通知和日志查看结果，勿忙轮询或重复启动。ASR 保存每个分块，重复同命令会校验并复用；只合并已有完整分块用 `prepare --merge-only`，由配置中同一 ASR Python 执行。
- `prepare` 输出实际 `run_dir`、完整转写、带证据 ID 的分窗 JSON/Markdown、审阅索引和空白审阅模板。读取这些文件完成内容判断，不按关键词命中就直接定切点。

## 审阅闸门

按 [审阅协议](references/review-protocol.md) 写一份新的 review JSON。模板的空 coverage 不得当作已审阅。

- 每个窗口必须通读，责任区间写入 coverage；无语音区间也需检查。只有全轴覆盖后才可报告全局未观察到。
- `ready` 为完整可导出段；`partial` 明确内容不完整、单独交付；`held` 为尚未解决或不应导出段。禁用话题只能暂缓。低置信度、人名、数字、跨窗口转折、开头悬空或结尾中断需回听或 held。
- 每项引用真实且相交的 `evidence_ids`，给出明确理由和视频相对起止秒。证据存在只证明引用范围有效，不能证明语义或字幕已校对。
- 全部 exclusions 形成全局禁用区间。原流复制会向前扩到关键帧；扩展触及禁用区间或无法安全覆盖核心时停止，重新审阅或 held，不绕过检查。
- 可并行分窗委派，先明确每个子 Agent 的责任区间与上下文。子 Agent 只交 leaf review；父 Agent 处理跨界和重复项，不能让局部结果宣称全局未找到。局部格式检查用 `validate-review --allow-partial-coverage`；可用 `combine-reviews` 合并，但同话题重叠或矛盾结论需父 Agent 先解决。

```text
PYTHON -B SCRIPT validate-review --job JOB --review REVIEW
PYTHON -B SCRIPT export --job JOB --review REVIEW
PYTHON -B SCRIPT verify-delivery --delivery DELIVERY_DIRECTORY
```

禁止直接用未审阅时间段调用导出模块。验证失败会保留日志和未可信产物；查看原因后使用新 run/output 或新审阅修订，不删除、不强制覆盖。更改 review 会生成独立计划修订和交付目录；重跑相同修订仅复用校验通过的 receipt。

## 交付

交付 HTML 索引、CSV、交付清单、MOV、SRT、TXT，明确列出 held、partial、未观察到与未决话题。报告实际条数与字节数，区分当前已验证文件、历史记录和仍未验证的内容。不要将历史宣称当作当前验收。

媒体检查范围是参数保留、核心区间覆盖、首个视频编码包对应及首尾短解码；文件指纹仅首尾抽样。字幕源自 ASR 或导入转写，保留真实词时间，不造词级时间。本 skill 不证明全片逐帧无错、全片编码包哈希或逐句听校完成，也不自动发布内容。
