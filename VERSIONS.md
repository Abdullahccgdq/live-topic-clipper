# 版本与下载

当前默认源码与推荐版本为 **2.1.0**。仓库根目录的技能入口、脚本、样例及测试来自已验收的 2.1.0 分发包。

- [最新 2.1.0 发布](https://github.com/Abdullahccgdq/live-topic-clipper/releases/tag/v2.1.0)
- [下载 2.1.0 技能 ZIP](https://github.com/Abdullahccgdq/live-topic-clipper/releases/download/v2.1.0/live-topic-clipper-2.1.0.zip)
- [2.1.0 固定版本源码](versions/2.1.0/README.md)
- [2.0.0 历史源码](versions/2.0.0/README.md) · [历史发布](https://github.com/Abdullahccgdq/live-topic-clipper/releases/tag/v2.0.0)
- [1.0.0 原入口归档](versions/1.0.0/README.md) · [历史发布](https://github.com/Abdullahccgdq/live-topic-clipper/releases/tag/v1.0.0)

2.1.0 增加默认视频原流复制、可选精确重编码，以及完整外录的一次性同步、轻度优化和逐段替换音轨。使用方式见 [README](README.md)，差异见 [CHANGELOG](CHANGELOG.md)。升级应使用新的输出目录；旧 run、plan 和缓存不自动迁移。

验收：Windows / Python 3.12.14 下 48 项全部通过，0 失败、0 错误、0 跳过。Python 3.11.9 无 NumPy 环境为 40 项通过、8 项跳过。详见 [验收记录](VALIDATION.md) 与 [源码绑定摘要](references/validation-summary.json)。这些文件中的“本轮仅本地打包、未发布”描述的是打包前的本地验收阶段；远端发布状态以 GitHub Release 为准。未实测真实长直播检索、ASR 模型识别或主观听感。

已验收 ZIP：80,986 字节，27 个文件。SHA-256：

```text
9cc430048abc1e54ce95a88d0e625a0f7491a8be98b2ed0403c45b1d50da87f9
```

历史标签、Release 和旧分发包保留，可按固定版本回退。本仓库更新不执行安装，不包含原片、模型、Python 或 FFmpeg。
