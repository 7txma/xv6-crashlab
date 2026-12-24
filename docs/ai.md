# AI 使用说明

本项目在开发中使用了 AI 工具。每一轮使用的工具、模型、场景和复核方式分开记录：

| 时间 | 内容 | 记录 |
| --- | --- | --- |
| 第九阶段 | I/O 资源复用课堂实验 | [stage9-ai.md](stage9-ai.md) |
| 第十阶段 | 旧回复与错误字节实验、证据与模型检查 | [stage10-ai.md](stage10-ai.md) |
| 2026 年 12 月 24 日 | 演示页面重做，写屏障内核实验 | 本文下一节 |

第一至八阶段没有单独的记录文件。

## 12 月 24 日　页面重做与写屏障内核实验

**工具**　Claude Code，Anthropic 的编码助手，在云端容器里读写仓库并执行命令。所用模型记录在这一轮各次提交的 `Co-Authored-By` 行，可用 `git log --since=2026-12-24 --format=%b` 查看。视频旁白另用了开源语音合成模型 Kokoro v1.1，并用开源语音识别模型 Paraformer 做了听写比对。

**使用场景与产出**

| 队员提出的要求 | AI 完成的工作 | 可复查的材料 |
| --- | --- | --- |
| 演示用的前端页面按给定的视觉风格全部重做 | 重写四个离线页面的版式、样式和交互，内嵌字体子集；页面里的数据和结论沿用原有内容 | `labs/stage10/demo.html`、`scripts/barriers.html`、`scripts/stage9.html`、`labs/stage10/handout/sheet.html`、`scripts/webfont.py` |
| 继续优化项目 | 提出并实现写屏障内核实验：参考答案的内核补丁、起始代码、设备侧录制与评分器、导出和归档脚本、离线测试、学生指导书和教师说明 | `labs/barrier/`、`crashlab/blklog.py`、`crashlab/kernlab.py`、`scripts/barrier_lab.py`、`scripts/test_stage8_kernel.py`、`docs/validation/kernel-barrier/` |
| 同上 | 给第十阶段指导书补写原理、实现指导、测试方法、与现有实验的比较四节，更新首页，编写提交内容对照表 | `labs/stage10/handout/README.md`、`README.md`、`docs/submission.md` |
| 做一段带配音和配乐的演示视频，展示页沿用同一视觉风格 | 写分镜和旁白稿，截取真实页面与评分输出，用开源语音合成模型生成旁白，用脚本合成配乐，合成视频；制作内核实验展示页 | `docs/video/`、`labs/barrier/overview.html` |

写屏障内核实验的选题、设计和代码都由 AI 在上述要求下提出并完成，队员负责提出要求、审阅和决定是否采纳。

**复核方式**　下列结果都由程序实际运行得到，不是模型的陈述。

- 参考答案内核在 QEMU 8.2.2 上通过 xv6 的全部 usertests，原始输出见 [usertests-answer.log](validation/kernel-barrier/usertests-answer.log)。
- 评分器对十一个内核的判定与设计相符：上游与起始代码 0 分，答案 100 分，逐一去掉六处刷盘的版本都被检出并给出反例。轨迹已归档，`python3 scripts/barrier_lab.py replay docs/validation/kernel-barrier` 可重算。
- `python3 scripts/barrier_lab.py export 目录 --check` 从导出的两份工程重新编译、启动并评分，学生版 0 分，答案版 100 分。
- 规范与实现的依据查了原文：virtio 规范块设备一章关于写何时稳定的四个条件，以及 QEMU `hw/block/virtio-blk.c` 中未协商 FLUSH 时关闭写缓存的代码。
- 页面重做前后，原有的全部离线测试通过，生成的报告与归档一致。页面只在 Chromium 上检查过。

**局限**　AI 生成的内容可能有错。本节列出的检查覆盖了代码行为，没有覆盖教学效果：写屏障内核实验还没有学生试做过。
