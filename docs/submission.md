# 提交内容对照

对照《2026 全国大学生计算机系统能力大赛操作系统设计赛华东区域赛技术方案》里对“OS 原理”赛道模块实验设计方向的要求，逐项列出仓库里对应的内容。

## 选题、参照版本与增量

| 要求 | 本作品 |
| --- | --- |
| 选题方向 | OS 原理赛道方向（2）：针对课程实验中的一个模块做拓展延伸和优化创新。模块是文件系统的日志与崩溃恢复，并延伸到并发控制里的完成通知 |
| 参照版本 | MIT xv6-riscv，整个放在 `xv6/`，未改动，上游提交号见 [UPSTREAM_COMMIT](../UPSTREAM_COMMIT)，保留上游的 LICENSE 和提交历史 |
| 增量贡献 | 一个修改内核的实验（[写屏障](../labs/barrier/README.md)），两个课堂实验（[第十阶段](../labs/stage10/handout/README.md)、[第九阶段](../labs/stage9/README.md)），以及崩溃状态录制、离线穷举、证据归档与复核工具（`crashlab/`、`scripts/`） |
| 借用内容的来源标注 | xv6 源码只在 `xv6/` 目录和两份以它为基准的补丁里出现；`labs/barrier/wlrun.c` 由本项目的 `workloads/clrun.c` 改写；内嵌字体为 Noto Serif SC 与 Tinos 的子集，许可见 [fonts/OFL.txt](fonts/OFL.txt)；规范与 QEMU 的行为在指导书里注明出处 |

## 题目和答案的完整工程

| 实验 | 题目 | 答案 | 导出与自检命令 |
| --- | --- | --- | --- |
| 写屏障内核实验 | [starter.patch](../labs/barrier/starter.patch)，导出后为 `student/xv6/` | [answer.patch](../labs/barrier/answer.patch)，导出后为 `answer/xv6/` | `python3 scripts/barrier_lab.py export 目录 --check` |
| 第十阶段课堂实验 | `labs/stage10/starter_exercises.py`、`starter_policy.py` | `labs/stage10/exercises.py`、`crashlab/reuse/policy.py` | `python3 scripts/stage10_lab.py 目录 --check` |
| 第九阶段课堂实验（补充材料） | 导出后的 `student/` | 导出后的 `answer/` | `python3 scripts/stage9_lab.py 目录` |

- 源代码带注释：内核补丁、评分器和脚本的注释为英文，面向学生的说明为中文。
- 辅助编译的文件：`xv6/Makefile`；导出的工程自带评分脚本，不依赖仓库其他部分。
- 建立编译环境：[setup.md](setup.md)，持续集成的配置在 `.github/workflows/validation.yml`。

## 实验指导书

| 要求的内容 | 写屏障内核实验 | 第十阶段课堂实验 |
| --- | --- | --- |
| 实验原理和背景知识 | [第二节](../labs/barrier/README.md#二实验原理和背景知识) | [对应一节](../labs/stage10/handout/README.md#实验原理和背景知识) |
| 代码实现指导 | [第三节](../labs/barrier/README.md#三实验内容与代码实现指导) | [对应一节](../labs/stage10/handout/README.md#代码实现指导)及各练习正文 |
| 实验测试方法 | [第四节](../labs/barrier/README.md#四测试方法) | [对应一节](../labs/stage10/handout/README.md#实验测试方法) |
| 和现有实验相比的完善性和创新点 | [第六节](../labs/barrier/README.md#六和现有实验相比的完善性和创新点) | [对应一节](../labs/stage10/handout/README.md#和现有实验相比的完善性和创新点) |

第九阶段是较早完成的课堂实验，[指导书](../labs/stage9/README.md)保持原样，没有按这四项重新编排，作为补充材料提供。

教师用的答案、评分和讲评：[labs/barrier/TEACHER.md](../labs/barrier/TEACHER.md)、[labs/stage10/TEACHER.md](../labs/stage10/TEACHER.md)。

## 过程性资料与证据

- 开发历史：仓库的提交记录，以及各阶段的说明 [stage2.md](stage2.md) 至 [stage10.md](stage10.md)、[barriers.md](barriers.md)。
- 实测证据：[validation/](validation) 下按阶段归档，绝大部分可以不装 QEMU 重新判定，命令见首页。
- 演示与答辩材料：[演示视频](video/README.md)、[第十阶段演示页](../labs/stage10/demo.html)、[写屏障内核实验展示页](../labs/barrier/overview.html)、[演示与课程对照](stage10-defense.md)。

## 评分项与对应材料

技术方案给出的“OS 原理”赛道评分权重，以及评审可以直接查看的材料：

| 评分项 | 权重 | 对应材料 |
| --- | --- | --- |
| 代码（实验设计） | 30% | `labs/barrier/` 的两份内核补丁，`crashlab/`、`scripts/` 里的录制、穷举与评分代码，`labs/stage10/` 的题目与答案 |
| 文档（实验指导） | 30% | 上一节列出的两份指导书、两份教师说明，各阶段设计文档 |
| 有助于操作系统教学 | 10% | 可直接发放的学生版工程、评分器给出的最短反例、离线演示页与实验单、[试课记录模板](../labs/stage10/PILOT.md)（尚无课堂数据） |
| 文档撰写和代码注释符合软件工程规范 | 10% | 162 项离线测试与持续集成配置、归档证据的复核命令、代码注释、本对照表 |
| 现场演示 + 答辩 | 20% | [演示视频](video/README.md)、[第十阶段演示页](../labs/stage10/demo.html)、[内核实验展示页](../labs/barrier/overview.html)、[演示与课程对照](stage10-defense.md) |

答辩用的幻灯片不在仓库里。技术方案要求在答辩材料中用单独章节说明参照版本及增量贡献，可直接引用本文第一节。

## 开源协议

- 源代码按 MIT 许可，见 [LICENSE](../LICENSE)；`xv6/` 沿用上游的 MIT 许可。
- 文档按 CC BY-SA 4.0，见 [LICENSE-docs](../LICENSE-docs)。范围是 `xv6/` 以外的 Markdown 文档、实验指导书、实验单、演示页面里的文字与图示，以及演示视频。

## AI 工具使用

单独成篇，见 [ai.md](ai.md)，其中列出各阶段使用的工具、模型、场景和复核方式。

## 参考与引用来源

- MIT xv6-riscv 源码与教材：<https://github.com/mit-pdos/xv6-riscv>，课程主页 <https://pdos.csail.mit.edu/6.1810/>。本作品的基础版本，整个放在 `xv6/`。
- MIT 6.1810 文件系统实验（大文件、符号链接）：用于“和现有实验相比”的对照，没有使用其代码。
- virtio 规范块设备一章（OASIS，<https://github.com/oasis-tcs/virtio-spec>）：写何时稳定的四个条件，FLUSH 请求的格式。
- QEMU 源码（<https://github.com/qemu/qemu>）：`hw/block/virtio-blk.c` 中未协商 FLUSH 时关闭写缓存的行为，`block/blklogwrites.c` 的日志格式。没有复制其代码。
- 字体 Noto Serif SC 与 Tinos，SIL OFL 1.1；演示视频旁白用 Kokoro 语音模型经 sherpa-onnx（<https://github.com/k2-fsa/sherpa-onnx>）合成。
- 第九、第十阶段另行参考的资料列在 [stage9.md](stage9.md) 与 [stage10.md](stage10.md)。

## 仍需队伍自己完成的事

- 大赛 GitLab 项目的名称和描述（高校名称、队伍 ID、队伍名、选题方向和项目名称）在 GitLab 网页上填写。
- [演示与课程对照](stage10-defense.md)里与本校课程有关的内容，以及第一至八阶段的 AI 使用情况，需要队员按实际情况核对。
