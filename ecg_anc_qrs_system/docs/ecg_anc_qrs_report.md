# ECG 去噪 + ANC + QRS 检测综合项目报告

## 1. 项目定位

本项目以 **ECG 去噪 + QRS 检测** 为主项目，在此基础上引入 **ANC / NLMS 自适应噪声对消** 作为附加模块，构成一个面向 STM32F407 半实物半仿真的综合 DSP 课程大作业。

选择 ANC 的原因是：

- 与 ECG 去噪任务天然耦合
- 能覆盖课程中的自适应滤波内容
- 可与 Pan-Tompkins 检测链形成前后级完整系统
- 便于构建“主输入 + 参考输入”的半仿真双通道实验

## 2. 参考文献与理论依据

### 2.1 ECG/QRS 检测

Pan, J., Tompkins, W. J.  
*A Real-Time QRS Detection Algorithm*.  
IEEE Transactions on Biomedical Engineering, 1985.  
参考链接：[PubMed](https://pubmed.ncbi.nlm.nih.gov/3997178/)

### 2.2 自适应噪声对消

Widrow, B., Glover, J. R., McCool, J. M., et al.  
*Adaptive Noise Cancelling: Principles and Applications*.  
Proceedings of the IEEE, 1975.  
参考链接：[Stanford PDF](https://isl.stanford.edu/people/widrow/papers/j1975adaptivenoise.pdf)

### 2.3 数据集

PhysioNet.  
*MIT-BIH Arrhythmia Database*.  
参考链接：[PhysioNet](https://physionet.org/content/mitdb/1.0.0/)

### 2.4 嵌入式 DSP 实现

ARM.  
*CMSIS-DSP Software Library Documentation*.  
参考链接：[CMSIS-DSP](https://arm-software.github.io/CMSIS_6/latest/DSP/index.html)

STMicroelectronics.  
*STM32F407/417 Product Page*.  
参考链接：[STM32F407](https://www.st.com/en/microcontrollers-microprocessors/stm32f407-417.html)

## 3. 原理说明

## 3.1 系统核心思想

本系统不是单纯做 ECG 检测，也不是单纯做 ANC，而是将二者组合成完整处理链：

1. 主通道输入：`d[n] = s[n] + v_p[n]`
2. 参考通道输入：`x[n] = v_r[n]`
3. ANC 用参考噪声 `x[n]` 估计主通道中的噪声分量
4. 得到增强输出 `e[n]`
5. 对 `e[n]` 再执行 Pan-Tompkins QRS 检测

这样，ANC 负责提升输入信号质量，Pan-Tompkins 负责完成功能检测，前后逻辑完整。

## 3.2 ANC / NLMS 原理

在 ANC 中，目标是让自适应滤波器输出 `y[n]` 尽可能逼近主通道中的噪声分量，从而使误差信号：

`e[n] = d[n] - y[n]`

尽量接近纯净信号 `s[n]`。

本项目采用 NLMS，而不是普通 LMS，原因是：

- ECG 噪声参考通道的能量会随时间变化
- NLMS 对输入功率归一化后，收敛性更稳定
- 更适合板端流式处理

## 3.3 Pan-Tompkins 检测原理

Pan-Tompkins 检测链由以下步骤组成：

1. 带通滤波：突出 QRS 主频段
2. 微分：增强斜率信息
3. 平方：放大尖峰
4. 滑动窗积分：形成能量包络
5. 阈值与峰值检测：确定 R 峰位置

在本项目中，这一检测链不直接作用于原始噪声 ECG，而是作用于 ANC 输出信号，因此能更直观体现“前级去噪对后级检测的促进作用”。

## 4. 数据情况

### 4.1 主信号数据

主信号采用 MIT-BIH Arrhythmia Database 中的 `record 100` 单导联 ECG 片段。

本项目默认使用：

- 采样率：`360 Hz`
- 时长：`30 s`
- 通道：`MLII`

### 4.2 噪声数据

为了构造 ANC 场景，噪声数据并非简单白噪声，而是刻意设计为：

- 参考通道：`8~20 Hz` 带限相关噪声
- 主通道噪声：参考噪声经短噪声路径变换后的相关干扰
- 少量工频残留

其中：

- 参考通道 `x[n]` 主要由带限相关噪声组成
- 主通道中的噪声 `v_p[n]` 是参考噪声通过噪声路径变换后的结果
- 该噪声频段会直接干扰 QRS 频带附近特征，因此非常适合作为 ANC 教学场景

这样可形成符合 ANC 假设的双通道半仿真输入。

## 5. 系统设计

## 5.1 总体流程图

```mermaid
flowchart TD
    A["MIT-BIH ECG"] --> B["构造主输入 d[n] = s[n] + v_p[n]"]
    A --> C["构造参考输入 x[n] = v_r[n]"]
    B --> D["ANC / NLMS 去噪"]
    C --> D
    D --> E["增强 ECG e[n]"]
    E --> F["带通滤波"]
    F --> G["微分"]
    G --> H["平方"]
    H --> I["滑动窗积分"]
    I --> J["阈值与峰值检测"]
    J --> K["QRS / HR 输出"]
    B --> L["导出 STM32 输入流"]
    L --> M["STM32F407 串口 DMA 接收"]
    M --> N["板端 ANC + QRS 检测"]
    N --> O["结果回传与评估"]
```

## 5.2 软件系统划分

### Python 端

- 读取 ECG 数据
- 构造双通道噪声场景
- 离线 ANC + QRS 检测
- 生成板端输入帧
- 实现板端处理协议仿真
- 生成图像与指标

### STM32F407 端

- 串口 DMA 收双通道输入帧
- ANC / NLMS 逐样本去噪
- 带通、微分、平方、积分
- R 峰检测与心率估计
- 回传增强 ECG 和检测结果

## 6. 目标效果

本项目的目标效果分为两层：

### 6.1 去噪目标

- ANC 后 ECG 信号信噪比提高
- 主通道中的基线漂移和相关干扰得到抑制
- 参考通道信息被有效利用

### 6.2 检测目标

- QRS 检测的 `Sensitivity` 和 `PPV` 优于直接在噪声 ECG 上检测
- 心率估计更稳定
- 板端流式检测结果接近 Python 离线结果

## 7. 效果评估指标

本项目采用以下指标评估：

### 7.1 去噪指标

- `SNR_noisy`
- `SNR_anc`
- `SNR_board`

### 7.2 检测指标

- `TP`
- `FP`
- `FN`
- `Sensitivity`
- `PPV`
- `F1`
- `Mean Absolute Error (ms)`

### 7.3 系统指标

- 板端与离线结果的一致性
- 板端最终心率输出
- 帧级协议完整性

## 8. 半实物半仿真方案

## 8.1 半仿真输入

PC 端生成双通道输入：

- 通道 1：主输入 ECG
- 通道 2：参考噪声

然后按帧打包为：

`0x55AA + frame_id + payload_len + payload + crc16`

发送给 STM32F407。

## 8.2 板端处理

STM32 每收到一帧，就执行：

1. 解析数据包
2. ANC 去噪
3. QRS 检测
4. 结果打包返回

返回包中至少包含：

- `beat_count`
- `latest_hr_bpm`
- `denoised_ecg`
- `beat_flags`

## 8.3 半实物扩展

如果需要提升“实物感”，可以采用以下方式：

- PC 播放或发送噪声 ECG 数据流
- STM32 通过串口接收
- 板端完成处理
- PC 再实时显示结果

这属于“输入由上位机模拟、处理由下位机完成、结果由上位机评估”的典型半实物半仿真系统。

## 9. 实验流程

1. 读取 MIT-BIH ECG 数据
2. 构造参考噪声和主通道噪声
3. 执行直接 QRS 检测，得到 baseline
4. 执行 ANC，再做 QRS 检测
5. 导出 STM32 输入流
6. 用板端仿真器流式执行 ANC + QRS
7. 与离线结果进行比较
8. 输出图像和指标文件

## 10. 当前实验效果

在当前实现中，Python 离线实验得到的典型效果如下：

- 噪声 ECG：`SNR ≈ 5.14 dB`
- ANC 后：`SNR ≈ 8.99 dB`
- 直接在噪声 ECG 上检测：
  - `Sensitivity ≈ 0.838`
  - `PPV ≈ 0.689`
  - `F1 ≈ 0.756`
- ANC 后再检测：
  - `Sensitivity ≈ 0.946`
  - `PPV ≈ 0.897`
  - `F1 ≈ 0.921`
- 板端流式仿真：
  - `Sensitivity ≈ 0.973`
  - `PPV ≈ 0.837`
  - `F1 ≈ 0.900`

说明：

- ANC 对主通道相关噪声抑制有效
- ANC 明显改善了 QRS 检测质量
- 板端流式仿真与离线结果保持同一量级，具备半实物半仿真展示价值

## 11. 当前实验输出

项目当前应生成以下关键文件：

- `outputs/metrics.json`
- `outputs/ecg_anc_overview.png`
- `outputs/ecg_anc_spectrum.png`
- `outputs/input_q15.bin`
- `outputs/input_stream.bin`
- `outputs/board_result_stream.bin`
- `runner_outputs/runner_metrics.json`

## 12. 结论

该项目将 ANC 与 Pan-Tompkins QRS 检测组合成一个完整系统，使其同时满足：

- ECG 信号处理的应用背景
- 自适应滤波的课程覆盖
- QRS 检测的功能完整性
- STM32F407 上的嵌入式可部署性
- 半实物半仿真的工程展示性

因此，它比单独的 ECG 或单独的 ANC 实验更系统，也更适合作为研究生课程大作业主项目。
