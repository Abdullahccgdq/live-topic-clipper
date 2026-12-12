# 版本与下载

当前仓库根目录为 **2.1.0 实现的 2026-12-12 审阅修正版**。按维护者明确确认，这份源码及新 ZIP 替换 **v2.0.0 发布入口**；标签名称不等于包内实现版本，包内 `--version` 仍返回 2.1.0。

- [当前修正版发布（v2.0.0 入口）](https://github.com/Abdullahccgdq/live-topic-clipper/releases/tag/v2.0.0)
- [下载当前修正版 ZIP](https://github.com/Abdullahccgdq/live-topic-clipper/releases/download/v2.0.0/live-topic-clipper-2.0.0.zip)
- [当前修正版固定标签源码](https://github.com/Abdullahccgdq/live-topic-clipper/tree/v2.0.0)
- [原始 2.1.0 源码归档](versions/2.1.0/README.md) · [原始 2.1.0 发布](https://github.com/Abdullahccgdq/live-topic-clipper/releases/tag/v2.1.0)
- [原始 2.0.0 源码归档](versions/2.0.0/README.md) · [原始提交](https://github.com/Abdullahccgdq/live-topic-clipper/tree/398f035b006a8f6360a3db30b4ce4838dfd7167e)
- [1.0.0 源码归档](versions/1.0.0/README.md) · [1.0.0 发布](https://github.com/Abdullahccgdq/live-topic-clipper/releases/tag/v1.0.0)

本次修正强化全时间线查找、重复出现和真实话题边界要求，并将话题说明简化为实际起止、实测片长和音轨来源。默认 copy、可选 accurate 和完整外录同步/优化继续使用 2.1.0 实现。使用方式见 [README](README.md)，变更见 [CHANGELOG](CHANGELOG.md)。

当前源码在 Windows / Python 3.12.14 下 **52 项全部通过，0 失败、0 错误、0 跳过**。历史 Python 3.11 的 48 项兼容结果属于修改前源码，当前修正版未在该解释器复验。完整记录见 [验收记录](VALIDATION.md) 和 [源码绑定摘要](references/validation-summary.json)。真实长素材语义找全、ASR 识别、主观听感及其他系统/宿主未实测。

当前修正版 ZIP：83,020 字节，27 个条目。SHA-256：

```text
3a073f5d58966bd2d6fc0a3e281e89320e10cb8c41540fa0823568b4e8fd4dfe
```

本次授权替换 v2.0.0 标签、Release 及下载内容；原始 2.0.0 源码仍可从归档和原提交访问，原本地 ZIP 及记录保留。v1.0.0、v2.1.0 标签/Release/下载包和全部历史提交不变。

使用新的输出目录，旧 run、plan 和缓存不自动迁移。仓库发布不执行安装，不含原片、模型、Python 或 FFmpeg。
