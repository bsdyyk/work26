# DSP Course Experiments

本目录包含 5 个面向《DSP 原理及应用》研究生课程大作业的实验：

1. `01_anc_nlms`：自适应噪声对消 ANC / NLMS
2. `02_gcc_tdoa`：广义互相关时延估计 GCC / TDOA
3. `03_dtmf_goertzel`：DTMF 检测与 Goertzel 算法
4. `04_vibration_fft`：振动信号 FFT 诊断
5. `05_spline_interpolation`：三次样条插值重建

每个实验目录均包含：

- `demo/`：Python 全流程 demo
- `docs/`：实验报告材料
- `stm32/`：STM32F407 上的 DSP 骨架
- `outputs/`：运行结果

建议先进入对应实验目录，再运行该实验的 `demo` 脚本。
