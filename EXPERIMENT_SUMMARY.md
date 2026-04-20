# DSP 实验汇总

本文件用于统一记录 `dsp` 大目录下 8 个实验/项目的必要信息，便于答辩、提交和后续维护。

## 1. 已整理项目总览

| 序号 | 项目目录 | 主题 | 当前状态 |
|---|---|---|---|
| 1 | `blind_source_separation` | 双通道盲源分离 | 已完成 Python demo、STM32 半仿真骨架、报告 |
| 2 | `ecg_pan_tompkins` | ECG 去噪与 QRS 检测 | 已完成 Python demo、PC runner、STM32 骨架、报告 |
| 3 | `ecg_anc_qrs_system` | ECG + ANC + QRS 综合项目 | 已完成主项目、PC runner、STM32 骨架、报告 |
| 4 | `dsp_course_experiments/01_anc_nlms` | ANC / NLMS | 已完成 demo、runner、报告、STM32 skeleton |
| 5 | `dsp_course_experiments/02_gcc_tdoa` | GCC / TDOA | 已完成 demo、runner、报告、STM32 skeleton |
| 6 | `dsp_course_experiments/03_dtmf_goertzel` | DTMF / Goertzel | 已完成 demo、runner、报告、STM32 skeleton |
| 7 | `dsp_course_experiments/04_vibration_fft` | 振动 FFT 诊断 | 已完成 demo、runner、报告、STM32 skeleton |
| 8 | `dsp_course_experiments/05_spline_interpolation` | 三次样条插值 | 已完成 demo、runner、报告、STM32 skeleton |

## 2. 关键实验信息

### 2.1 blind_source_separation

- 主题：双通道人声-背景音乐盲源分离
- 数据：Python 合成双源混合信号
- 关键 DSP / 算法：FFT、FIR、矩阵运算、FastICA
- 当前效果：
  - `corr ≈ 0.998 / 0.998`
  - `SI-SNR ≈ 25.07 / 24.18 dB`
- 备注：算法演示效果强，但更偏研究型，课程契合度略低于 ECG 项目

### 2.2 ecg_pan_tompkins

- 主题：ECG 去噪与 Pan-Tompkins QRS 检测
- 数据：MIT-BIH `record 100`, `30 s`, `360 Hz`
- 关键 DSP / 算法：IIR 带通、微分、平方、滑动积分、峰值检测
- 当前效果：
  - Python：`Se = 1.0`, `PPV = 1.0`, `F1 = 1.0`
  - Runner：`Se ≈ 0.973`, `PPV = 1.0`
- 备注：最适合作为课程大作业主项目

### 2.3 ecg_anc_qrs_system

- 主题：ECG 去噪 + ANC + QRS 检测
- 数据：MIT-BIH ECG + `8~20 Hz` 带限相关噪声
- 关键 DSP / 算法：ANC/NLMS、带通、微分、积分、QRS 检测
- 当前效果：
  - `SNR_noisy ≈ 5.14 dB`
  - `SNR_anc ≈ 8.99 dB`
  - baseline `F1 ≈ 0.756`
  - ANC 后 `F1 ≈ 0.921`
  - board emulation `F1 ≈ 0.900`
- 备注：当前逻辑最完整，最适合作为“主项目 + 附加模块”的综合作业

### 2.4 01_anc_nlms

- 主题：自适应噪声对消
- 数据：类语音 + 相关参考噪声
- 关键 DSP / 算法：NLMS、自适应 FIR、频谱分析
- 当前效果：
  - `SNR_in ≈ 6.12 dB`
  - `SNR_out ≈ 11.01 dB`
- 备注：非常适合对应课程中的“自适应滤波”

### 2.5 02_gcc_tdoa

- 主题：广义互相关时延估计
- 数据：双通道延迟 burst 信号
- 关键 DSP / 算法：相关、FFT/GCC、峰值搜索
- 当前效果：
  - `MAE ≈ 0.25 samples`
  - `exact accuracy = 0.75`
- 备注：非常适合对应“相关与卷积”

### 2.6 03_dtmf_goertzel

- 主题：DTMF 双音多频检测
- 数据：标准 DTMF 按键序列
- 关键 DSP / 算法：Goertzel、定点频点检测、门限判决
- 当前效果：
  - `accuracy = 1.0`
- 备注：非常适合对应“FFT 实现”和频域检测应用

### 2.7 04_vibration_fft

- 主题：振动信号 FFT 诊断
- 数据：模拟正常/故障振动信号
- 关键 DSP / 算法：FFT、频带能量、阈值分类
- 当前效果：
  - `accuracy = 1.0`
  - `fault_peak_mae_hz = 0.0`
- 备注：工程应用性很强，适合工业诊断类展示

### 2.8 05_spline_interpolation

- 主题：三次样条插值重建
- 数据：MIT-BIH ECG 下采样后重建
- 关键 DSP / 算法：样条插值、重采样、误差分析
- 当前效果：
  - `RMSE ≈ 0.02097`
  - `reconstruction SNR ≈ 24.75 dB`
  - `corr ≈ 0.9924`
- 备注：直接对应课程中的“样条插补”

## 3. 推荐使用顺序

### 如果只做一个主项目

优先推荐：

1. `ecg_anc_qrs_system`
2. `ecg_pan_tompkins`
3. `01_anc_nlms`

### 如果做课程实验集展示

推荐顺序：

1. `03_dtmf_goertzel`
2. `02_gcc_tdoa`
3. `01_anc_nlms`
4. `04_vibration_fft`
5. `05_spline_interpolation`

## 4. 复杂度对比

### 4.1 复杂度评分说明

- 算法复杂度：主要看数学链路、参数数量、实现难度
- 工程复杂度：主要看输入输出组织、板端部署、半仿真联调复杂度
- 课程契合度：主要看与 FFT、滤波、相关、卷积、自适应滤波、样条插补的匹配程度
- 推荐级别：综合考虑可交付性、展示效果和研究生课程大作业适配度

评分采用 `1~10`，数值越高表示复杂度或适配度越高。

### 4.2 8 个实验复杂度总表

| 项目 | 算法复杂度 | 工程复杂度 | 课程契合度 | 推荐级别 | 说明 |
|---|---:|---:|---:|---:|---|
| `blind_source_separation` | 8.5 | 7.5 | 6.5 | 7.5 | 偏研究型，矩阵分离和 FastICA 味道浓，展示性强但课程贴合度略低 |
| `ecg_pan_tompkins` | 7.0 | 6.5 | 9.5 | 9.5 | 最稳的主项目，滤波、检测、指标、板端部署都清楚 |
| `ecg_anc_qrs_system` | 8.5 | 8.0 | 10.0 | 10.0 | 主项目 + 附加模块的最佳组合，系统性最强 |
| `01_anc_nlms` | 6.5 | 6.0 | 9.0 | 9.0 | 自适应滤波最典型的课程实验，工程实现也比较稳 |
| `02_gcc_tdoa` | 7.0 | 6.5 | 9.0 | 8.5 | 相关与 FFT 结合得很好，定位/同步类场景明确 |
| `03_dtmf_goertzel` | 5.5 | 5.0 | 8.5 | 8.5 | 结构最清楚，频域检测经典，但整体深度略低于综合项目 |
| `04_vibration_fft` | 6.5 | 6.0 | 8.5 | 8.5 | FFT 工业应用直观，适合做工程展示 |
| `05_spline_interpolation` | 6.0 | 5.5 | 9.0 | 8.0 | 与样条插补课程内容最贴合，但展示冲击力略弱 |

### 4.3 复杂度排序

按综合复杂度从高到低大致可排为：

1. `ecg_anc_qrs_system`
2. `blind_source_separation`
3. `ecg_pan_tompkins`
4. `02_gcc_tdoa`
5. `01_anc_nlms`
6. `04_vibration_fft`
7. `05_spline_interpolation`
8. `03_dtmf_goertzel`

### 4.4 选题建议

- 如果追求“系统最完整、最像研究生大作业”：选 `ecg_anc_qrs_system`
- 如果追求“最稳、最容易答辩”：选 `ecg_pan_tompkins`
- 如果想突出“自适应滤波”：选 `01_anc_nlms`
- 如果想突出“相关与时延估计”：选 `02_gcc_tdoa`
- 如果想突出“FFT 工程应用”：选 `04_vibration_fft`
- 如果想突出“样条插补课程内容”：选 `05_spline_interpolation`

## 5. 当前整体审查结论

- 8 个实验的目录结构已经分离清楚
- 8 个实验均具备明确的主题和对应的文献依据
- 8 个实验均具有至少一套 Python demo
- 7 个实验具有明确的半仿真/runner 输出
- 8 个实验均有 STM32F407 DSP 骨架或 CubeMX 风格处理入口
- 当前最适合作为研究生课程大作业主项目的是：
  - `ecg_anc_qrs_system`

## 6. 维护建议

- 后续新增实验时，优先保持统一目录结构：
  - `demo/`
  - `docs/`
  - `stm32/`
  - `outputs/`
  - `runner_outputs/`
- 每个实验至少保留：
  - 一个 `README.md`
  - 一个报告 `docs/*_report.md`
  - 一个板端 `stm32/*_main.c` 或 pipeline 文件
  - 一个 `metrics.json`
