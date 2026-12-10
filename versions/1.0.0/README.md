# live-topic-clipper 1.0.0

将长直播或访谈按话题表定位、审阅、导出为原编码流 MOV，生成字幕、文本与交付索引。Agent 负责语义理解与边界判断；脚本负责可重复执行、证据范围校验和媒体检查。

## 包含什么

- [SKILL.md](SKILL.md)：DSH 技能入口，含权限与质量闸门。
- [控制器](scripts/clipper.py)：预检、准备转写、分窗、审阅校验、导出、验收。
- [ASR](scripts/asr.py)：现有本地模型，分块上下文、词时间、概率与校验缓存。
- [媒体模块](scripts/media.py)：安全关键帧定位、原流 MOV、元数据与首尾解码检查。
- [审阅协议](references/review-protocol.md)、[样例](examples/job.import.json)、[配置 schema](schemas/job.schema.json)、[审阅 schema](schemas/review.schema.json)。

本包不包含模型、Python 环境、FFmpeg 或原始素材，不运行安装脚本。

## 环境

Python 3.10+。控制器与导入 JSON/CSV/SRT 路径使用标准库；XLSX 话题表可选 `openpyxl`。ASR 需要配置中现有解释器已安装 `faster-whisper`、`ctranslate2`、`numpy`，CUDA 模式还需要该环境已有的驱动与 CUDA 库。CPU 可选 `device: cpu`、`compute_type: int8`。只读检查可确认环境，缺项不会自动安装。

FFmpeg 与 FFprobe 必须已经存在，可在 job 内填完整路径，或使用 PATH 中的命令名。MOV 必须支持源编码；不支持时明确失败，不自动转码。源帧率必须能解析。无音轨源可使用已有相对时间转写进行审阅、导出；无法新做 ASR。

## 一次任务

将配置复制到本次工作目录，按当前素材填写。所有配置相对路径都相对于 job 所在目录，包括工具、模型、解释器、话题、转写和输出。

- 已有 JSON/SRT 转写：参考 [job.import.json](examples/job.import.json)。导入转写必须与视频相对时间对齐，脚本只验证范围，无法从数字证明内容对齐。
- 需要离线 ASR：参考 [job.asr.json](examples/job.asr.json)。必须填已有解释器与模型，不使用在线模型 ID。
- 话题输入支持 JSON、CSV、XLSX。表头可用英文规范字段，或编号/话题ID、标题/话题、内容/观点、分类、备注、评分/分数、禁用/不剪。规范格式见 [topics.csv](examples/topics.csv)。没有 ID 时按行生成 T001。禁用值不能使用含糊标记；公式字段请在 Excel 另存为值后再用。

PowerShell 示例（先将占位路径替换为实际完整路径）：

```powershell
$py = 'C:\existing-python\python.exe'
$script = 'C:\skills\live-topic-clipper\scripts\clipper.py'
$job = 'D:\current-project\job.json'
& $py -B $script inspect --job $job
& $py -B $script prepare --job $job
```

`inspect` 会写入新 run 的预检记录和普通日志，因此需要本次输出目录的写入授权。返回源时长、音轨、话题数、模式与 PCM 空间估算。`prepare` 导入转写或提取保留原时间轴的音频并做离线 ASR，随后生成分窗审阅材料。ASR 较长时用宿主管理的后台任务；等待完成通知或看日志，不重复启动。

默认 ASR 分块 600 秒，上下文 5 秒，中文、词时间、beam=5、VAD。没有拼接删去静音。音频为 16kHz 单声道 PCM16，约每小时 115.2 MB（十进制）。缓存隔离依据源/模型抽样身份、参数和解释器安装包版本，每块另存内容校验。模型文件身份含所有文件名与首尾抽样，不是模型全文件哈希。`prepare --merge-only` 要求分块已完整，仍使用 job 内同一 ASR Python 核验身份。

每次命令返回完整 `run_id` 和 `run_dir`。同一输入、配置、脚本身份得到相同运行目录；参数、话题或导入转写改变生成新目录。保留原身份记录，已有文件不相符时停下，不覆盖。

## 审阅与导出

通读生成的审阅索引和每个窗口，按 [协议](references/review-protocol.md) 写新 review JSON。可参考 [虚构审阅样例](examples/review.example.json)，其中 run_id 和十二秒时间轴必须换成当前实际值。样例文本不是原场直播事实。

```powershell
$review = 'D:\current-project\review.v1.json'
& $py -B $script validate-review --job $job --review $review
& $py -B $script export --job $job --review $review
```

`validate-review` 要求完整时间轴覆盖；禁用话题、未知证据、非有限时间、核心穿过禁用区间、同话题重复重叠等会拒绝。局部审阅仅做结构检查可加 `--allow-partial-coverage`，这种结果不能导出。多份叶子审阅可合并：

```powershell
& $py -B $script combine-reviews --job $job --parts 'D:\review\W001.json' 'D:\review\W002.json' --output 'D:\actual-run-dir\combined.review.json'
```

合并输出必须位于当前 run 内的新路径。跨窗口同话题重叠、相互矛盾、边界不清时，父 Agent 先在新的修订中解决，控制器不自动拼接语义。

输出按计划修订隔离，包含 `ready` 与 `partial` 分类、MOV/SRT/TXT、每片 receipt、HTML/CSV 索引和交付清单。`held` 不导出。源流复制的实际起点可早于核心切点，字幕偏移通过第一个视频编码包的源/输出时间对应计算。禁用区间对实际扩展后的区间仍生效；没有安全关键帧会停止，不放宽规则强出。

```powershell
& $py -B $script verify-delivery --delivery 'D:\actual-delivery-directory'
& $py -B $script status --job $job
```

`verify-delivery` 复核已记录的 receipt、输出身份、字幕文本哈希和索引，不重新解码全部视频。导出时的媒体检查结果见每片 receipt。内容修订须另存新的 review，产生独立交付目录；原修订保留。失败后遗留孤立 MOV/音频不视为成功，不覆盖、不自动删除，应保留用于诊断并使用新的输出路径。

## 验证范围

媒体导出验证：保留首视频和首音轨（有音轨时），视频编码/像素格式/尺寸/色彩/旋转与音频编码/采样率/声道等；首视频包关键帧与源包 SHA256 对应；核心覆盖、关键帧前滚上限、禁用区间；首尾各一小段解码。

上述属于有限验证。源与 MOV 文件身份是路径、大小、mtime 和首尾各 1MiB 抽样；不等同全片哈希。首尾解码不等同完整播放。ASR 可能误识别人名数字，字幕需听校；SRT 导入不伪造词时间。字幕段跨切点时会裁时间但保留原段文字，需回听调整。审阅 coverage 是审阅者声明，脚本不能证明已通读或语义正确。

现有环境改变（例如更换 ASR 依赖版本）若导致同 run 的规范转写不同，会拒绝覆盖。选择新的 output_dir，保留原缓存。空间不足、编码不支持、未知帧率或安全关键帧缺失均明确失败，不自动转码、降质或清理。

## 验证与打包

纯测试不下载或推理，所有新测试产物保留在包内 `.validation`，不自动清理：

```powershell
& $py -B -m unittest discover -s 'C:\skills\live-topic-clipper\tests' -p 'test_*_unit.py' -v
& $py -B 'C:\skills\live-topic-clipper\tests\integration_media.py' --ffmpeg 'C:\tools\ffmpeg.exe' --ffprobe 'C:\tools\ffprobe.exe' --output 'C:\skills\live-topic-clipper\.validation\media-unique\run-001'
& $py -B 'C:\skills\live-topic-clipper\tests\integration_controller.py' --ffmpeg 'C:\tools\ffmpeg.exe' --ffprobe 'C:\tools\ffprobe.exe' --output 'D:\new-controller-test-directory'
& $py -B 'C:\skills\live-topic-clipper\tests\integration_xlsx.py' --output 'D:\new-xlsx-test-directory'
```

只对新建的十至十二秒合成素材测试，不需要原场素材。媒体集成测试使用已有 Python 3.11，且输出必须是包内 `.validation/media-unique` 下未存在的新目录。XLSX 集成测试使用已有 `openpyxl`。本版 [验证记录](VALIDATION.md) 和 [机器可读摘要](references/validation-summary.json) 随最终包提供。打包脚本只选 skill、文档、schema、样例和脚本/测试；不会收进 `.validation`、原片、模型、环境和用户结果。

```powershell
& $py -B 'C:\skills\live-topic-clipper\scripts\package_skill.py' --output 'C:\skills\live-topic-clipper\dist\live-topic-clipper-1.0.0.zip'
```

ZIP 已存在时拒绝替换，逐文件 SHA256 校验完成后会生成旁置验证清单。它只生成可审阅包，不安装 skill。

## DSH 放置与安装边界

已核对 DSH `0.2.2-rc.5` 的目录式 skill：目录内需要带 YAML `name`/`description` 的 [SKILL.md](SKILL.md)，附属脚本以技能目录为资源基准。当前交付目录和 ZIP 是可审阅包，制作完成不等于已安装或已在本会话注册。

当前版本支持项目技能根 `.dsh/skills`、`.agents/skills` 以及用户技能根。安装前应确定具体目标并按用户权限要求说明路径与操作；选择项目范围通常便于隔离。此包不写 Profile、不修改技能目录、不运行 Plugin Manager。只有用户明确批准放置后再复制整个 `live-topic-clipper` 目录；验证技能目录中的名称和入口可发现，再报告安装状态。
