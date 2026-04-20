# 振动信号 FFT 诊断实验报告

## 1. 参考文献

- Lin, H.-C., Ye, Y.-C., Huang, B.-J., Su, J.-L. *Bearing vibration detection and analysis using enhanced fast Fourier transform algorithm*. Advances in Mechanical Engineering, 2016.  
  参考链接：[SAGE](https://journals.sagepub.com/doi/10.1177/1687814016675080)
- ARM. *CMSIS-DSP Software Library Documentation*.  
  参考链接：[CMSIS-DSP](https://arm-software.github.io/CMSIS_6/latest/DSP/index.html)

## 2. 原理

机械振动信号中的故障特征通常表现为特定频率分量和边带结构。通过 FFT 可将时域振动波形映射到频域，从而识别故障频率及其附近的能量集中情况。

本实验采用：

- 轴频 `shaft frequency`
- 故障特征频率 `fault frequency`
- 频带能量比 `fault band / shaft band`

作为诊断依据。

## 3. 数据情况

- 采样率：`2048 Hz`
- 帧长：`1024 samples`
- 数据类型：模拟正常与故障两类振动信号
- 故障频率：`120 Hz`

## 4. 实验流程

1. 合成正常/故障振动信号
2. 执行 FFT
3. 计算轴频带与故障频带能量
4. 构造能量比并作阈值判决
5. 输出正常/故障分类结果

## 5. 半实物半仿真方案

- PC 端生成振动帧
- STM32F407 端执行 FFT 和频带能量计算
- 板端回传特征比值与分类标签
- PC 显示频谱和诊断结果

## 6. 评估指标

- 分类准确率
- 故障频率识别误差
- 不同噪声条件下的稳健性

## 7. 实验意义

该实验将 FFT 与工业振动诊断场景结合，能清楚体现频域分析在预测性维护中的应用价值。
