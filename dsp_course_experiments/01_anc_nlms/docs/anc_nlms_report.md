# ANC / NLMS 自适应噪声对消实验报告

## 1. 参考文献

- Widrow, B., Glover, J. R., McCool, J. M., et al. *Adaptive Noise Cancelling: Principles and Applications*. Proceedings of the IEEE, 1975.  
  参考链接：[Stanford PDF](https://isl.stanford.edu/people/widrow/papers/j1975adaptivenoise.pdf)
- ARM. *CMSIS-DSP Software Library Documentation*.  
  参考链接：[CMSIS-DSP](https://arm-software.github.io/CMSIS_6/latest/DSP/index.html)
- STMicroelectronics. *STM32F407/417 Product Page*.  
  参考链接：[STM32F407](https://www.st.com/en/microcontrollers-microprocessors/stm32f407-417.html)

## 2. 原理

自适应噪声对消的目标是在主输入 `d[n] = s[n] + v_p[n]` 中恢复目标信号 `s[n]`。系统同时获得一个与噪声相关的参考输入 `x[n] = v_r[n]`，再利用自适应滤波器对噪声路径进行逼近。

滤波器输出为：

`y[n] = w^T[n] x[n]`

误差信号为：

`e[n] = d[n] - y[n]`

其中 `e[n]` 既是优化目标，也是去噪输出。

本实验采用 **NLMS** 而不是普通 LMS，其原因是参考噪声能量会变化，NLMS 在更新时用输入向量能量归一化，更利于数值稳定和嵌入式实时实现。

## 3. 数据情况

- 采样率：`8 kHz`
- 目标信号：类语音谐波信号
- 主输入：`clean + correlated noise`
- 参考输入：与主输入噪声相关但不完全相同的参考噪声

该数据不是纯随机白噪声，而是设计为符合 ANC 假设的“主通道含噪 + 参考噪声”结构，适合做半仿真。

## 4. 实验流程

1. Python 生成目标信号与参考噪声
2. 构造主输入与参考输入
3. 执行离线 NLMS 去噪
4. 生成 STM32 输入流
5. 通过 runner 执行板端仿真
6. 比较输入/输出 SNR 和频谱

## 5. 半实物半仿真方案

- PC 端生成双通道帧：主输入 + 参考输入
- STM32F407 接收一帧后逐样本执行 NLMS
- 板端回传增强输出
- PC 显示去噪波形和前后频谱

## 6. 评估指标

- `SNR_in`
- `SNR_out`
- `ERLE`
- 收敛后的滤波器权重稳定性

## 7. 实验意义

该实验直接覆盖课程中的“自适应滤波”部分，同时还能结合 FFT 观察频谱抑噪效果，是一个典型且实用的 DSP 工程问题。
