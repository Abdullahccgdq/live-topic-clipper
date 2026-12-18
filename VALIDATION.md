# live-topic-clipper 2.2.0 验收记录

Windows、Python 3.12.14、FFmpeg 和 FFprobe 环境中，88 项通过，失败、错误、跳过均为 0，用时 39.239 秒。测试前后脚本及测试文件 SHA-256 一致，见 `references/validation-summary.json`。

覆盖分段复查、分块接缝、文件命名、字幕开关、批量准备、缓存复用、音频处理和媒体边界。36 秒合成素材验证同一计划分别选择复制和重编码，重剪后原交付文件摘要不变。ASR 复用测试采用模拟的已完成转写。

在技能根目录使用已有环境复验，确保 FFmpeg 和 FFprobe 在 PATH 中，并安装有 NumPy。

```text
python -B -m unittest discover -s tests -v
```

本轮仅运行合成素材和脚本测试。先前 49 段真实素材导出使用修复试验副本，本次没有重新导出。未评测真实素材的话题召回率、ASR 准确率、主观听感或跨平台兼容性。
