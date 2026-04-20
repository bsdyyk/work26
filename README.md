# DSP Workspace

该仓库汇总了 4 组 DSP 与生物医学信号处理相关项目，覆盖盲源分离、ECG 去噪与 QRS 检测，以及 5 个课程实验方向。

## 项目结构

- `blind_source_separation/`
  双通道盲源分离实验，包含 Python demo、STM32 数据打包脚本、报告材料与输出结果。
- `ecg_pan_tompkins/`
  基于 Pan-Tompkins 流程的 ECG 去噪与 QRS 检测项目。
- `ecg_anc_qrs_system/`
  ECG 去噪 + ANC 自适应噪声对消 + QRS 检测的综合系统项目。
- `dsp_course_experiments/`
  面向课程作业整理的 5 个 DSP 实验集合：
  - ANC / NLMS
  - GCC / TDOA
  - DTMF / Goertzel
  - Vibration FFT
  - Spline Interpolation

## 推荐阅读顺序

如果你想快速了解仓库内容，建议按下面顺序阅读：

1. 根目录 [EXPERIMENT_SUMMARY.md](./EXPERIMENT_SUMMARY.md)
2. 对应项目目录下的 `README.md`
3. `docs/` 中的实验报告或设计说明
4. `demo/` 中的 Python 脚本与 `stm32/` 中的板端代码

## 说明

- 根目录用于汇总与导航，各子目录保存独立实验材料。
- 各项目中的 `outputs/`、`runner_outputs/`、`.bin`、`.npy`、`.wav` 等文件为实验输出或联调数据。
- 更完整的 8 个实验/项目综述、难度对比与选题建议请查看 `EXPERIMENT_SUMMARY.md`。
