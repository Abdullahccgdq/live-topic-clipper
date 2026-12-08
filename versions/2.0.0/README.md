# live-topic-clipper 2.0.0

## 用途

`live-topic-clipper` 按话题表从长直播、访谈或其他长视频中找全每个话题的所有出现，提取为独立视频，按话题归档，并为每段生成字幕和原素材时间说明。它不负责判断内容是否有价值，也不设置论述完整性、证据、coverage 或状态闸门。

## 运行前提

需要当前环境已有 Python 3.10+、FFmpeg 和 FFprobe。使用已有转写时，不需要模型；新做离线 ASR 时，job 必须填写已有 ASR Python、本地模型和推理参数。本包不安装依赖、不下载模型、不处理原视频以外的副本来源。

配置路径相对 job 文件所在目录。job 和 plan 均为 2.0.0 格式，不兼容 1.1.0 的旧 run、review 或 delivery 产物。

## 流程

```text
prepare → Agent 按话题查找全部出现 → export（含完整性检查）
check：需要再次核对已有交付时可选使用
```

1. `prepare` 检查视频、话题表、工具和转写来源，建立本次 run 的私有 `.work` 目录。已有 JSON/SRT 转写可直接导入；没有时使用已有本地模型离线识别。
2. Agent 结合话题表、转写和必要的原视频上下文定位每个话题。找到 `match_start` 后，默认检查此前最多 20 秒；仅将相关前置内容纳入 `start`。这不是关键词命中即自动切片，时间判断由 Agent 完成。
3. 每段在下一个独立话题开始处结束。外层 A 内嵌 B 时，A 保留完整范围，B 另行截取并保存到 B 文件夹；A 与 B 可重叠。A 或其他话题再次出现时，形成同话题文件夹中的另一段。
4. `export` 默认重编码（libx264 CRF18；有音轨时使用 AAC），以尽量贴合计划的起止时间。重编码会增加时间和资源成本，输出体积和画质可能不同；媒体结果明确记录 `reencoded: true`。没有下一独立话题时，结束时间取原素材末尾。
5. `check` 只检查计划的片段是否全部有视频和字幕、每个已导出话题是否有说明、文件是否可读且时长基本正常。不检查价值、论述、证据、coverage、状态或用户侧索引。

## CLI

以下 `PYTHON` 是已有解释器的完整路径，`SCRIPT` 是本包 `scripts/clipper.py`：

```text
PYTHON -B SCRIPT prepare --job JOB
PYTHON -B SCRIPT context --job JOB --at SECONDS
PYTHON -B SCRIPT export --job JOB --plan PLAN
PYTHON -B SCRIPT check --job JOB --plan PLAN
PYTHON -B SCRIPT --version
```

`prepare` 返回实际 `run_id`、`run_dir`、规范转写位置和计划模板；不要猜测目录。`context` 用于查看匹配点附近的转写上下文。`export` 和 `check` 都使用实际 plan 路径；plan 必须属于当前 run。

`SCRIPT` 使用技能实际解压/保存目录中的完整路径；不要因 shell 工作目录不同而改用旧版脚本。长素材的新转写和重编码使用宿主已有的后台任务能力，保留任务 ID、日志和返回的运行目录；等待完成后继续，不重复启动同一任务。缺少依赖时报告缺项，不自动安装。

首次试跑准备原视频、话题表和新的输出目录即可；若已有与视频时间轴对齐的 JSON/SRT，也一并提供。话题表至少有“话题/标题”列，可附“内容/备注”帮助对应；编号缺省时按行生成。其他评分、分类等列不参与提取。话题匹配与内容是否找全由执行 Agent 检查，脚本只按填写的时间范围提取，不能自行证明已理解全部话题。

## Plan 字段

plan 顶层固定为：

```json
{
  "schema_version": 2,
  "run_id": "当前 run",
  "clips": [
    {
      "topic_id": "T001",
      "match_start": 15.0,
      "start": 0.0,
      "next_topic_start": 40.0
    }
  ],
  "not_found_topic_ids": []
}
```

所有时间是相对于原视频起点的数字秒。`0 <= start <= match_start`，且 `match_start - start <= 20`；`next_topic_start` 为下一独立话题开始时间，`null` 表示原素材物理末尾。plan 不添加 evidence、coverage、status、reason 或自定义输出路径。

## 交付结构

最终输出为 `output_dir/交付/`：

```text
交付/
├─ T001_话题A/
│  ├─ 说明.txt
│  ├─ 001.mov
│  ├─ 001.srt
│  ├─ 002.mov
│  └─ 002.srt
└─ T002_话题B/
   ├─ 说明.txt
   ├─ 001.mov
   └─ 001.srt
```

同一话题多段集中在同一个话题文件夹，文件名按该话题从 `001` 递增。每个话题一份说明，记录原素材文件名、话题名称、片段总数、各段原素材起止时间和嵌套/包含关系。字幕和视频一一对应。未找到的话题不创建空目录。用户侧不提供 HTML、CSV、总索引或 receipt。

## 限制与恢复

媒体输出记录请求的原素材时间和实际测得时长；重编码会受视频帧和音频包精度影响。相同 job/plan 中断时，重跑原命令复用已完成视频并补齐其余文件；若计划发生变化、已有文件不匹配或留下无完成记录的视频，保留原产物并使用新的 output_dir 后重新 prepare，不覆盖已有交付。

本版已完成本地 33 项合成素材、话题规则及交付完整性测试，全部通过；具体结果与复验命令见 `VALIDATION.md`。可使用配套源码包在已有 Python 和媒体工具的环境中试跑。真实素材的话题找全效果和 ASR 模型识别效果仍待试验；本轮未安装或发布，也未声明 WorkBuddy、其他宿主或其他操作系统已测。
