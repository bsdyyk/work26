# DTMF / Goertzel 检测实验报告

## 1. 参考文献

- Lin-Shan Lee, et al. *Efficient Detection Approach for DTMF Signal Detection*. Applied Sciences, 2019.  
  参考链接：[MDPI](https://www.mdpi.com/2076-3417/9/3/422)
- ARM. *CMSIS-DSP Software Library Documentation*.  
  参考链接：[CMSIS-DSP](https://arm-software.github.io/CMSIS_6/latest/DSP/index.html)

## 2. 原理

DTMF 由两组固定频率组成：一组低频行频率，一组高频列频率。每个按键由一对频率唯一表示。

Goertzel 算法本质上是针对少数指定频点的高效 DFT 计算方法。相比整帧 FFT，当只关心固定几个频率时，Goertzel 更节省计算量，尤其适合微控制器部署。

## 3. 数据情况

- 采样率：`8 kHz`
- 每个按键帧长：`320 samples`
- 测试序列：`123A456B789C*0#D`

## 4. 实验流程

1. 合成标准 DTMF 音
2. 对 8 个标准频点分别执行 Goertzel
3. 在行频率和列频率中分别寻找最大能量
4. 映射为按键符号
5. 比较目标序列与检测序列

## 5. 半实物半仿真方案

- PC 端生成 DTMF 音帧
- STM32F407 按帧执行 Goertzel
- 板端返回识别符号
- PC 对比识别率与混淆情况

## 6. 评估指标

- 序列识别准确率
- 单帧按键识别率
- 低信噪比下的误检/漏检情况

## 7. 实验意义

该实验是“FFT/DFT 在嵌入式场景下的经典应用”，非常适合展示频域分析、固定频点检测和低复杂度实现。
