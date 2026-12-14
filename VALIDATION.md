# live-topic-clipper 2.1.2 验收记录

2026-12-14 在 Windows、Python 3.12.14 和本地 FFmpeg / FFprobe 环境运行 59 项测试，全部通过，失败、错误、跳过均为 0。测试前后 Python 文件的 SHA-256 一致，详见 `references/validation-summary.json`。

本版基于 2.1.1，新增 7 项媒体回归，覆盖相机帧率与 PCM 音频、非零时间起点与外录波形、短全关键帧片段、开放 GOP 原声同步、尾包缺失、起点回退时的外录对齐和首包不匹配。失败输出不得作为成功缓存复用。

在技能根目录使用已有环境复验，确保 FFmpeg 和 FFprobe 在 PATH 中，并安装有 NumPy。

```text
python -B -m unittest discover -s tests -v
```

本轮仅运行合成素材和脚本测试。先前 49 段真实素材导出使用修复试验副本，本次没有重新导出。未评测真实素材的话题召回率、ASR 准确率、主观听感或跨平台兼容性。
