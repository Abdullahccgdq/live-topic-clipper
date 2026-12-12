# live-topic-clipper 2.1.0

2026-12-12 审阅修正版：按维护者确认替换 GitHub **v2.0.0** 发布入口及同名 ZIP；包内实现版本仍为 **2.1.0**。当前修正版源码在仓库根目录及替换后的 v2.0.0 标签下；`versions/2.0.0/` 和 `versions/2.1.0/` 保留各自原始发布源码，详细导航见 `VERSIONS.md`。

按话题表从长直播、访谈或长视频中找全每个话题的所有出现，导出独立视频、字幕和原素材时间说明。2.1.0 默认复制视频流，并可一次性对齐、轻度优化完整外录，用它替换各段的原音轨。

## 运行前提

使用已有 Python 3.10+、FFmpeg 和 FFprobe。自动外录同步需要当前 Python 已有 NumPy；手动同步使用用户提供的实测参数。XLSX 话题表需要已有 openpyxl。JSON/CSV 话题及对齐 JSON/SRT 转写可直接导入；新 ASR 需要已有解释器、模型及其依赖。本包不会安装依赖或下载模型。

路径相对于 job 文件所在目录。job/plan 的 `schema_version` 仍为 2；run 身份绑定本版全部脚本、输入和配置。旧 run/plan 不能只替换 ID 后复用，升级或改参数后应使用新的输出目录重新 prepare。历史版本及交付保留。

## 使用步骤

```text
prepare → Agent 按话题查找全部出现 → export（自动检查）
check：需要再次核对时使用
```

1. 准备原视频、话题表、新的输出目录，以及已有对齐转写或本地 ASR 配置。可选提供完整外录。话题表至少有话题标题，可用内容/备注帮助匹配。
2. `prepare` 检查输入，有外录时先对齐优化一次，再导入已有 JSON/SRT，或调用已有本地 ASR；生成按时间分段的检索材料和本 run 的计划模板。
3. 逐段读完整条转写，再逐个话题搜索所有时间段。话题表行序、关键词和备注时间只是搜索线索；禁止按第 N 行话题直接配给第 N 段转写，也不要默认每题只有一段。每次出现分别列入计划。
4. 对每个候选 `match_start` 检查此前最多 20 秒，只把相关前置内容纳入 `start`。终点取素材中下一独立话题真正开始的时刻，该话题可以不在表中；不能直接取下一行话题的 `match_start`。外层 A 内嵌 B 时，A 保留完整外层范围，B 单独保存并在回到 A 时结束。在 plan 的选定范围中，仅在实际存在嵌套/包含时保留相应重叠，普通相邻独立话题不应误重叠；copy 的实际范围可能因关键帧扩展带入相邻内容，这不改变计划中的话题边界。
5. 只有完整通读并搜索相关时间范围后，才能填 `not_found_topic_ids` 或宣称找全。若转写稀疏、缺段或不足以判定边界，利用 `context` 检查上下文；仍无法确认时说明缺少材料并询问用户，不能靠转写空白、行序或推测补齐计划。
6. `export` 提取视频、按实际视频范围生成字幕及话题说明，完成后自动检查配套文件和时长。程序检查通过只表示文件与媒体时间记录完整，不证明话题找全或内容相关。不增加价值判断、证据、语义 coverage 或 ready/partial/held 闸门。

## 命令

`PYTHON` 为已有解释器完整路径，`SCRIPT` 为本包实际保存目录中的 `scripts/clipper.py`：

```text
PYTHON -B SCRIPT prepare --job JOB
PYTHON -B SCRIPT context --job JOB --at SECONDS
PYTHON -B SCRIPT export --job JOB --plan PLAN
PYTHON -B SCRIPT check --job JOB --plan PLAN
PYTHON -B SCRIPT check --job JOB --plan PLAN --mode media
PYTHON -B SCRIPT --version
```

使用 prepare 返回的实际 `run_id`、`run_dir`、转写和模板路径，不猜测目录。只填写本 run 的 `plan.template.json` 定义的字段；不要手工添加哈希、source_duration 等内部字段。`context` 显示匹配点附近的转写上下文。长 ASR、外录处理或重编码通过宿主后台任务运行，保留任务 ID 和日志，完成后收集结果，不重复启动。

`check` 默认 `time`：复用导出时实测记录，核对源时间范围、实测时长、文件大小/mtime、字幕和说明。`--mode media` 额外核对输出首尾抽样指纹并重新 FFprobe 基本轨道和时长。两种模式均不证明真实话题找全、逐帧内容正确或实际听感；常规 export 成功后不要求再次检查。

## 导出模式

| 配置 | 视频 | 声音 | 边界与成本 |
| --- | --- | --- | --- |
| 默认 `copy` | 原视频编码流复制，`reencoded: false` | 无外录时复制原音轨；有外录时替换为 AAC | 在前后安全关键帧切出，单侧最多扩展 30 秒；可能包含相邻内容，通常更快 |
| `accurate` | libx264，默认 CRF18/preset fast，`reencoded: true` | 有声音时 AAC | 尽量贴合选定时间，受源帧和音频包精度限制；增加计算成本，可能改变体积、画质、像素格式和 HDR |

`reencoded` 只描述视频；替换外录在两种模式中都会编码为 AAC。复制模式检查编码、尺寸、像素格式、色彩标签和旋转等已有元数据，但不承诺任意编码/封装均兼容 MOV。无安全关键帧时拒绝复制并提示使用 accurate，不自动转换模式。accurate 不承诺保留 HDR/10 位特性。

job 可配置：

```json
"export": {"mode": "copy", "preset": "fast", "crf": 18}
```

preset/crf 只影响 accurate。字幕、替换音轨和话题说明按实际切出的原素材范围生成；计划选择的范围保留在私有运行记录中。说明时间四舍五入到整秒，仅影响显示，字幕和媒体时间仍保留原有精度。

## 外录同步与优化

参考 `examples/job.external-audio.json`：

```json
"external_audio": {
  "path": "完整外录.wav",
  "sync": {"mode": "auto", "max_offset_seconds": 120}
}
```

自动同步要求原视频有声音且与外录有共同波形。多点相关估计偏移和线性时钟漂移，要求首、中、尾有效锚点，拒绝静音、周期音、歧义或不一致结果。`max_offset_seconds` 限制视频零点的截距，默认 120 秒，允许大于 0 且不超过 3600 秒。累计搜索包络及窗口内比例搜索支持 ±2000 ppm；最终锚点残差不超过 40 ms。它是抽样信号验证，未采样的中间剪辑仍可能未被发现。

无原声、缺 NumPy 或无法唯一同步时，提供用户实测的手动校准：

```json
"sync": {"mode": "manual", "offset_seconds": 0.25, "drift_ppm": 600}
```

参数含义：

```text
external_seconds = (1 + drift_ppm / 1000000) * video_seconds + offset_seconds
```

正 offset 表示外录前面有应去掉的前奏。auto 不填写非零 offset/drift；手动值不由程序独立证明正确。完整录音须覆盖视频，只有测得首尾各不超过 0.1 秒的小缺口可补齐；明显缺失不生成大片静音。

支持已有 FFmpeg 可读的单/双声道录音，不自动下混多声道。整段校时及优化一次，缓存成 48 kHz/24 位 PCM WAV（可为 Extensible/RF64），每段从此音轨取声，不混入原视频声音。链路包含轻度高通/降噪、80% 降噪支路和 20% 原声支路混合、最多 6 dB 固定增益及峰值保护；最终独立解码测量帧数、响度和真峰值，真峰值高于 -1 dBTP 拒绝完成。

保留自然动态，不做连续压缩、噪声门、混响或说话人分离。时钟校正会带来与漂移相应的微小速度/音高变化。主播与观众已混录时会共同受处理；程序无法保证修复原有削波和编码损失。未实际试听，不承诺音色完全不变或干涩感已消除。优化录音、波形锚点和测量报告都保存在本 run 的私有 `.work`，不作为额外用户交付文件。

## 计划格式

```json
{
  "schema_version": 2,
  "run_id": "当前 prepare 返回的 run_id",
  "clips": [
    {"topic_id": "T001", "match_start": 15.0, "start": 0.0, "next_topic_start": 40.0}
  ],
  "not_found_topic_ids": []
}
```

所有时间从原视频零点起算。`0 <= start <= match_start < end <= 视频时长`，前移不超过 20 秒。`next_topic_start: null` 表示原视频物理末尾。不要添加 evidence、coverage、status、reason 或输出路径；不能因转写空白而臆造未找到话题。

## 交付与续跑

```text
output_dir/交付/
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

同话题多段从 `001` 递增；每个视频有同编号字幕，每话题一份说明。说明仅列话题名、原片名、片段数、音轨来源，以及每段编号、原片实际起点、终点和片长；时间使用分秒格式，超过一小时用小时分秒，不重复显示小数秒。无片段话题不建空目录。用户侧不提供 HTML/CSV/总索引/receipt。技术格式详见 `references/extraction-format.md`。

同源码/job/plan 可重跑原命令复用完成视频及准备音轨，补齐缺失配套文件。输入、代码、设置或计划改变，缓存不匹配，或者留有未完成的音频/无完成记录的 MOV 时，保留全部记录，换新输出目录重新 prepare。原视频和录音不改写，不自动清理或发布。

验收结果和验证边界见 `VALIDATION.md`，源码绑定见 `references/validation-summary.json`。本版仅在所列本地环境验收；真实长素材检索、真实听感、ASR 模型识别、跨宿主和其他系统的效果需要各自实测。
