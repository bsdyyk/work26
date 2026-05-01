# ECG + ANC + QRS 综合系统 v2（改进版）

基于 **STM32F407** 的心电信号自适应噪声消除与 QRS 检测系统，采用半仿真半实物架构。

## 系统架构

```
┌───────────────┐          UART 921600         ┌────────────────────┐
│   PC 端       │ ◄──── 串口 / USB-TTL ────►  │   STM32F407 板端   │
│               │                              │                    │
│ 1. 加载 ECG   │    输入：0x55AA 帧协议       │ 1. UART DMA 接收   │
│ 2. 加噪声     │    （primary+reference Q15） │ 2. ANC (NLMS)      │
│ 3. 打包发送   │                              │ 3. 带通滤波        │
│ 4. 接收结果   │    输出：0xA55A 结果帧       │ 4. 微分 + 平方     │
│ 5. 评估绘图   │    （denoised + beat_flags） │ 5. 移动窗积分      │
└───────────────┘                              │ 6. 峰值检测        │
                                               └────────────────────┘
```

## 目录结构

```
ecg_anc_qrs_v2/
├── README.md              本文件
├── requirements.txt       Python 依赖
├── pc/                    PC 端 Python 代码
│   ├── ecg_common.py      共享常量、Q15 工具、CRC、协议
│   ├── ecg_algorithms.py  NLMS ANC、Pan-Tompkins QRS、评估函数
│   ├── ecg_board_emulator.py  板端流式仿真器
│   ├── ecg_demo.py        离线全流程实验
│   ├── ecg_runner.py      PC-Board 通信工具
│   └── ecg_sweep.py       多记录 + μ 参数扫描
├── stm32/                 STM32F407 C 源码
│   ├── ecg_anc_qrs_pipeline.h
│   ├── ecg_anc_qrs_pipeline.c
│   └── ecg_anc_main.c
├── tests/                 pytest 一致性单测
│   ├── conftest.py
│   └── test_consistency.py
├── docs/                  文档
│   └── system_report.md   完整技术报告
├── outputs/               demo 输出（运行后生成）
└── runner_outputs/        runner 输出（运行后生成）
```

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 运行离线实验

```bash
cd pc
python ecg_demo.py --record 100 --duration 30 --mu 0.01
```

### 3. 运行仿真模式（无需硬件）

```bash
cd pc
python ecg_runner.py --mode emulate
```

### 4. 运行实物串口模式（需连接 STM32 板）

```bash
cd pc
python ecg_runner.py --mode serial --port COM3 --baud 921600
```

### 5. 回放已有结果

```bash
cd pc
python ecg_runner.py --mode replay --result-stream ../outputs/board_result_stream.bin
```

### 6. 多记录 + μ 参数扫描

```bash
cd pc
python ecg_sweep.py --records 100 101 103 105 --mu-sweep 0.001 0.005 0.01 0.02 0.05 0.1 0.3
```

输出 `outputs/sweep/sweep_results.csv`、`mu_sweep.png`、`records_summary.png`。

### 7. 运行单元测试

```bash
python -m pytest tests/ -q
```

覆盖 CRC、Q15、协议、ANC 流式 vs 离线一致性、末帧 valid_samples 等 17 项断言。

## 相比 v1 的主要改进

| 改进项 | v1 | v2 |
|--------|----|----|
| ANC 步长 mu | Python 0.05 / C 0.6（不一致） | 统一为 0.01 |
| Q15 编解码 | 编码 ×32767 / 解码 ÷32768 | 统一 ×32768 / ÷32768 |
| 末帧处理 | 零填充可能导致伪峰 | 记录有效样本数，过滤伪峰 |
| UART 解析 | 逐字节 memmove O(N^2) | 游标扫描 + 批量跳转 |
| DMA 发送 | 单缓冲，丢帧无通知 | 双缓冲 + 丢帧计数 |
| 代码组织 | 单文件 414 行 | 3 模块拆分 |
| 实验功能 | 单记录 | 多记录批量 + 参数扫描 |
| 绘图 | 基础波形 + 频谱 | 增加收敛曲线、中间步骤 |
| 串口通信 | 一次性写入 | 逐帧发送 + 超时 + 进度 |

## 协议格式

### 输入帧（PC → STM32）

| 偏移 | 长度 | 内容 |
|------|------|------|
| 0 | 2 | 同步字 0x55AA (LE) |
| 2 | 2 | frame_id (LE U16) |
| 4 | 2 | payload_len = 256 (LE U16) |
| 6 | 256 | stereo Q15 数据：[pri_0, ref_0, pri_1, ref_1, ...] |
| 262 | 2 | CRC-16-CCITT (LE U16) |

### 输出帧（STM32 → PC）

| 偏移 | 长度 | 内容 |
|------|------|------|
| 0 | 2 | 同步字 0xA55A (LE) |
| 2 | 2 | frame_id (LE U16) |
| 4 | 2 | payload_len (LE U16) |
| 6 | 2 | beat_count (LE U16) |
| 8 | 4 | latest_hr_bpm (float32 LE) |
| 12 | 1 | valid_samples (U8) |
| 13 | 128 | denoised Q15[64] (LE S16) |
| 141 | 64 | beat_flags[64] (U8) |
| 205 | 2 | CRC-16-CCITT (LE U16) |

## 技术参数

- 采样率：360 Hz（MIT-BIH 标准）
- 帧长：64 样本
- ANC 滤波器：32 阶 NLMS，mu = 0.01
- 带通滤波：5-15 Hz（2 级 biquad IIR）
- 微分器：5 点 FIR [-45, -90, 0, 90, 45]
- 移动窗积分：54 点（~150 ms）
- QRS 不应期：72 样本（200 ms）
- 串口波特率：921600 bps
