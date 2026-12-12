# 版本与下载

当前仓库根目录及推荐版为 **2.1.1**。它基于 2.1.0，包含本次话题查找规则和片段说明的修正；标签、Release、README、脚本版本输出和下载 ZIP 均统一为 2.1.1。

- [live-topic-clipper 2.1.1 Release](https://github.com/Abdullahccgdq/live-topic-clipper/releases/tag/v2.1.1)
- [下载 2.1.1 技能 ZIP](https://github.com/Abdullahccgdq/live-topic-clipper/releases/download/v2.1.1/live-topic-clipper-2.1.1.zip)
- [2.1.1 固定版本源码](https://github.com/Abdullahccgdq/live-topic-clipper/tree/v2.1.1)
- [2.1.0 原始源码归档](versions/2.1.0/README.md) · [2.1.0 Release](https://github.com/Abdullahccgdq/live-topic-clipper/releases/tag/v2.1.0)
- [2.0.0 原始源码归档](versions/2.0.0/README.md) · [2.0.0 原始 Release](https://github.com/Abdullahccgdq/live-topic-clipper/releases/tag/v2.0.0)
- [1.0.0 原始源码归档](versions/1.0.0/README.md) · [1.0.0 Release](https://github.com/Abdullahccgdq/live-topic-clipper/releases/tag/v1.0.0)

2.1.1 保留 2.1.0 的默认视频原流复制、可选精确重编码和完整外录同步/优化，同时加强全时间线话题查找、重复出现及独立话题边界要求，并简化话题说明。使用方式见 [README](README.md)，差异见 [CHANGELOG](CHANGELOG.md)。

验收：Windows / Python 3.12.14 下 52 项测试全部通过，失败、错误、跳过均为 0。历史 Python 3.11 兼容结果来自修改前源码，2.1.1 未在该解释器复验。详见 [验收记录](VALIDATION.md) 与 [源码绑定摘要](references/validation-summary.json)。未评测真实长视频语义找全、ASR 模型识别、主观听感、跨宿主或其他操作系统。

2.1.1 ZIP：82,115 字节，27 个条目。SHA-256：`ae41ff185d348bfae56e5ed2c19cc2dff278d2806b641378863fe2dbc08df634`。

**版本区分：2.0.0、2.1.0 与 2.1.1 分别有独立的标签、Release 和 ZIP。** 原始 2.0.0/2.1.0 下载资产及源码保留，不以较新版本覆盖。2.1.1 使用新的输出目录，旧 run、plan 和缓存不自动迁移。本仓库发布不执行安装，不包含原片、模型、Python 或 FFmpeg。
