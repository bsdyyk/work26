# 三次样条插值重建实验报告

## 1. 参考文献

- Unser, M. *Splines: A Perfect Fit for Signal and Image Processing*. IEEE Signal Processing Magazine, 1999.  
  参考链接：[IEEE Xplore](https://ieeexplore.ieee.org/document/799930/)
- ARM. *CMSIS-DSP Software Library Documentation*.  
  参考链接：[arm_spline_f32](https://arm-software.github.io/CMSIS-DSP/v1.14.4/group__SplineInterpolate.html)

## 2. 原理

样条插值是一种平滑重建方法。对下采样后的离散样本，利用三次样条可以构造分段三次多项式，使其在节点处函数值、导数和二阶导数保持连续。

与线性插值相比，三次样条具有更好的平滑性和重建精度，适合处理 ECG 这类平滑但含尖峰结构的生理信号。

## 3. 数据情况

- 数据源：MIT-BIH ECG
- 采样率：`360 Hz`
- 下采样倍数：`4`
- 重建目标：恢复到原始采样率

## 4. 实验流程

1. 读取 ECG 原始信号
2. 按固定因子下采样
3. 用三次样条对低采样率点进行重建
4. 与原始信号进行比较
5. 计算误差和相关性

## 5. 半实物半仿真方案

- PC 端将低采样率数据按帧发送到 STM32F407
- 板端执行样条插值或简化插值重建
- 板端回传恢复后的高采样率结果
- PC 端进行误差与波形比较

## 6. 评估指标

- `RMSE`
- 重建后 `SNR`
- 相关系数
- 波峰位置偏差

## 7. 实验意义

该实验直接覆盖课程中的“样条插补”，并能展示重采样与信号恢复在工程中的实际意义。
