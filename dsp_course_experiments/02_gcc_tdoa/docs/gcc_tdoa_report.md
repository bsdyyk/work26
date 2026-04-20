# GCC / TDOA 时延估计实验报告

## 1. 参考文献

- Knapp, C., Carter, G. *The Generalized Correlation Method for Estimation of Time Delay*. IEEE Transactions on Acoustics, Speech, and Signal Processing, 1976.  
  参考链接：[IEEE Xplore](https://ieeexplore.ieee.org/document/1162830/)
- ARM. *CMSIS-DSP Software Library Documentation*.  
  参考链接：[CMSIS-DSP](https://arm-software.github.io/CMSIS_6/latest/DSP/index.html)

## 2. 原理

两路同源信号存在传播延迟时，可通过互相关峰值位置估计时延。广义互相关（GCC）在频域中利用：

`R_xy(f) = X(f)Y*(f)`

再经过加权后做逆变换得到相关函数。

本实验采用 GCC-PHAT：

`R_phat(f) = X(f)Y*(f) / |X(f)Y*(f)|`

PHAT 权重可降低幅度影响，使时延峰值更加突出，适合噪声条件下的到达时间差估计。

## 3. 数据情况

- 采样率：`16 kHz`
- 信号类型：线性调频 burst
- 两路输入：相同 burst，一路附加已知样本延迟
- 延迟范围：`±48 samples`

## 4. 实验流程

1. 生成双通道延迟信号
2. 对每帧执行 GCC-PHAT
3. 在滞后范围内寻找主峰
4. 得到时延估计值
5. 与已知延迟进行比较

## 5. 半实物半仿真方案

- PC 生成双通道输入帧
- STM32F407 端通过 FFT 或相关函数估计时延
- 板端回传每帧的 `delay_estimate`
- PC 对比真值与估计值

## 6. 评估指标

- 时延估计平均绝对误差 `MAE`
- 精确命中率
- 不同噪声和不同帧长下的稳定性

## 7. 实验意义

该实验覆盖课程中的“相关与卷积”以及“FFT 实现”，同时与阵列信号处理、声源定位和多传感器同步等应用直接相关。
