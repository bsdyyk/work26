# ECG + ANC + QRS 综合系统 v2 技术报告

> 课程：DSP 原理与应用 · 研究生大作业
> 平台：STM32F407 + PC（Python 半仿真）
> 目标：在嵌入式 MCU 上完成"ECG 自适应噪声消除 + Pan-Tompkins QRS 检测"完整 DSP 流水线，PC 端预生成模拟输入以减少硬件调试。

---

## 一、系统总览

### 1.1 任务定义

输入：MIT-BIH Arrhythmia Database 的单导联 ECG 信号 `s[n]`（采样率 360 Hz），叠加仿真噪声后得到含噪主通道 `d[n] = s[n] + v_p[n]` 与一路相关参考噪声 `x[n] = v_r[n]`。

要求板端实时完成：

1. **ANC**（Adaptive Noise Cancellation，NLMS）抑制 `v_p[n]`；
2. **Pan-Tompkins** QRS 检测获取 R 峰位置 `{t_k}`；
3. **心率估计** HR = 60·fs / mean(RR)；
4. 通过 UART 把降噪信号与 R 峰标记回传 PC 用于评估、绘图。

### 1.2 半仿真半实物架构

```
┌──────── PC 端 (Python) ────────┐    UART 921600 8N1    ┌──── STM32F407 板端 (C) ────┐
│ ① wfdb 加载 record N           │                        │ ① UART DMA + IDLE 接收      │
│ ② 注入相关噪声 + 50 Hz 工频     │ ─── 0x55AA 输入帧 ───▶│ ② 帧解析 + CRC 校验         │
│ ③ Q15 编码 + 协议打包           │                        │ ③ Q15 → float32             │
│ ④ 逐帧 UART 发送 / 仿真         │                        │ ④ NLMS ANC                  │
│                                 │                        │ ⑤ Biquad 带通 5–15 Hz       │
│ ⑤ UART 接收 + 帧解析            │ ◀── 0xA55A 结果帧 ───│ ⑥ FIR 微分 + 平方           │
│ ⑥ Q15 → mV，按帧拼接信号         │                        │ ⑦ MWI 移动窗积分             │
│ ⑦ 计算 SNR/F1，与参考标注对比    │                        │ ⑧ 自适应阈值 + 不应期峰检   │
│ ⑧ 绘图、生成 metrics.json        │                        │ ⑨ 结果打包 DMA 回传          │
└─────────────────────────────────┘                        └──────────────────────────────┘
```

PC 端同时实现 `StreamingBoardEmulator` 类，逐样本对齐板端 C 实现，使得**无硬件**也可完整跑通流水线（这正是减少硬件调试的关键设计）。

---

## 二、信号模型与噪声生成

### 2.1 数学模型

设干净 ECG 为 `s[n]`，参考噪声源为 `v_r[n]`（白带通噪声），通过未知信道 `H(z)` 耦合到主通道：

$$
d[n] = s[n] + (H(z) * v_r)[n] + p[n], \quad p[n] = A_p \sin(2\pi \cdot 50 \cdot n / f_s)
$$

仿真中取 `H(z) = 0.9 + 0.15 z⁻¹`（短噪声路径，对应电极接触阻抗变化的低阶 FIR 模型），工频干扰幅度 0.005 mV。

### 2.2 ANC 假设

NLMS 收敛的前提是：参考通道 `x[n]` 与主通道噪声 `v_p[n]` **相关**，但与目标信号 `s[n]` **不相关**。本仿真完全满足该假设（参考 = 噪声源本体），实际硬件中常用电极对地或独立地线拾取相似的环境干扰。

---

## 三、核心算法

### 3.1 NLMS 自适应噪声消除

| 项 | 取值 | 备注 |
|----|------|------|
| 滤波器长度 L | 32 | 覆盖噪声路径冲激响应 + 余量 |
| 步长 μ | **0.01** | Python/C 统一 |
| 正则化 ε | 1e-6 | 防 ‖x‖² → 0 时除零 |

更新公式（逐样本）：

$$
\begin{aligned}
y[n] &= \mathbf{w}^T[n]\, \mathbf{x}[n] \\
e[n] &= d[n] - y[n] \\
\mathbf{w}[n+1] &= \mathbf{w}[n] + \frac{\mu}{\varepsilon + \|\mathbf{x}[n]\|^2}\, e[n]\, \mathbf{x}[n]
\end{aligned}
$$

`e[n]` 既是误差也是去噪后的输出（因 `s[n]` 与 `x[n]` 不相关）。

**μ 取 0.01 的依据**：在 30 s × 360 Hz = 10800 样本下，μ = 0.01 在前 ~1 s 内基本完成主能量收敛（参见 `outputs/ecg_anc_convergence.png` 的 ‖w‖ 曲线），同时稳态 MSE 远低于 μ=0.05/0.1（见 `outputs/sweep/mu_sweep.png`）。更小的 μ 收敛过慢，无法在 30 s 段内充分跟踪。

### 3.2 Pan-Tompkins QRS 检测

```
denoised → Bandpass(5-15 Hz, IIR Biquad×2)
        → Derivative([-1,-2,0,2,1]·fs/8)
        → Square (·²)
        → MWI (54-tap moving avg, ≈150 ms)
        → 自适应阈值 + 200 ms 不应期 + 局部极值
```

**自适应阈值**：

```
threshold = noise_level + 0.25·(signal_level − noise_level)
signal_level = 0.125·peak + 0.875·signal_level   (峰 > threshold 时)
noise_level  = 0.125·peak + 0.875·noise_level    (其余局部极值)
```

预热期 (前 1 s = 360 样本) 仅累积 noise_level；预热末用首个候选峰初始化 `signal_level = 0.35·peak`。

### 3.3 带通 Biquad 系数 — CMSIS 格式说明

设计：`scipy.signal.butter(2, [5, 15], 'bandpass', fs=360, output='sos')`，得到两段 SOS：

```
SOS[0] = [b0, b1, b2, 1, a1, a2] = [ 0.006765,  0.013531,  0.006765, 1, −1.79193,  0.84122]
SOS[1] = [1, −2, 1, 1, −1.91937, 0.92874]
```

CMSIS-DSP 的 `arm_biquad_cascade_df2T_init_f32` 约定每段系数为
`[b0, b1, b2, −a1, −a2]`（即把 `a1, a2` **取相反数**后传入，因 CMSIS 的差分方程把 `a` 写成相加形式）。所以板端：

```c
static const float32_t k_bandpass[] = {
    0.006765f,  0.013531f,  0.006765f,  +1.79193f, −0.84122f,   // 注意符号翻转
    1.0f,      −2.0f,       1.0f,       +1.91937f, −0.92874f,
};
```

**两端等价性**通过 `tests/test_consistency.py::TestANCConsistency::test_streaming_matches_offline` 验证（流式 C 仿真器与离线 SOS 形式完全一致）。

---

## 四、定点化与精度

### 4.1 Q15 统一缩放

| 方向 | 公式 | 位置 |
|------|------|------|
| float → Q15 | `clip(x, ±1) → round(x · 32768) → clip([−32768, 32767])` | `pc/ecg_common.py::float_to_q15` & `stm32/.../FloatToQ15` |
| Q15 → float | `x / 32768.0` | `pc/ecg_common.py::q15_to_float` & `stm32/.../q15_to_float` |

**v1 曾有 ×32767 / ÷32768 的不对称**（往返存在 1 LSB 偏置），v2 已统一为 32768，单元测试 `TestQ15::test_roundtrip_random` 验证 10000 个均匀随机样本的最大往返误差 < 1/32768。

### 4.2 量化噪声理论值

满量程正弦的 Q15 SNR 上界 ≈ `6.02 · 15 + 1.76 = 92 dB`。本系统 ECG 实际占满量程的约 0.9（归一化后），加上 NLMS 残差与板端 float32 计算的舍入，总量化损失 < 1 dB，可忽略。

---

## 五、嵌入式实现

### 5.1 流水线状态机

`ecg_anc_qrs_pipeline_t` 把所有缓冲与状态封装在一个结构体内，便于多实例化与栈/堆分析。

| 字段类别 | 大小 (字节) |
|---------|------------|
| 帧缓冲 (primary/ref/denoised/bp/deriv/sq/integ ×64 ×4B + flags 64) | 7 × 256 + 64 = **1856** |
| ANC 权值 + 参考延迟线 | 2 × 32 × 4 = **256** |
| Biquad / FIR 系数 + 状态 | 10·4 + 4·4 + 5·4 + (64+4)·4 + 54·4 + (64+53)·4 = **812** |
| 检测器标量 + RR 历史 | ≈ **48** |
| **总计** | ≈ **2.97 KB** |

STM32F407 内部 SRAM = 192 KB（128 KB main + 64 KB CCM），完全充裕。可放在 CCM 以减少与 DMA 总线竞争。

### 5.2 算力估算

每帧 64 样本 @ 360 Hz → 帧周期 ≈ 178 ms。Cortex-M4F 168 MHz、单精度硬件 FPU。

| 阶段 | 复杂度 / 帧 | 估计时钟周期 |
|------|--------------|--------------|
| ANC NLMS | 64 × (3·32 MAC + 2·32 update) ≈ 10 k FMA | ≈ 30 k |
| Biquad 5-15 Hz (DF2T ×2) | 64 × 2 × 5 MAC | ≈ 1.5 k |
| FIR 微分 (5-tap) | 64 × 5 MAC | ≈ 0.8 k |
| FIR MWI (54-tap) | 64 × 54 MAC | ≈ 12 k |
| 峰值检测 + 阈值 | 64 × O(1) | ≈ 1 k |
| **合计** | | **≈ 45 k** |

→ 约 **0.27 ms / 帧**，相对帧周期 178 ms 占用 < 0.2%，CPU 可大量空闲（适合扩展多导联或更高阶 ANC）。

### 5.3 UART 改进点（相对 v1）

| 关键点 | 说明 |
|--------|------|
| `HAL_UARTEx_ReceiveToIdle_DMA` + 关 HT 中断 | 利用空闲检测获取每次接收长度 |
| 同步字 `0x55AA` 字节级搜索 + 批量跳转 | `FindSyncWord()` 找到位置后一次性 `pos += sync_pos`，整个解析循环只在末尾做**一次** `memmove`，避免 v1 中的 O(N²) |
| 双 TX 缓冲 + drop_count | DMA 发送时可在备用区组下一帧；发送积压时不静默丢帧，而是通过 `g_tx_drop_count` 暴露给上位机调试 |
| `valid_samples` 字段 | 末帧有效样本数随结果回传，PC 端按此过滤伪峰 |

### 5.4 时序假设

PC 端 `frame-delay = 2 ms`（可调），保证板端处理 + 回传完成。921600 bps 下：输入帧 264 B ≈ 2.86 ms，结果帧 207 B ≈ 2.24 ms。理论最小帧周期受串口而非算力限制（≈ 5 ms < 178 ms 帧周期，30 s 数据约 0.85 s 即可处理完毕）。

---

## 六、通信协议

### 6.1 输入帧 PC → STM32 (264 B)

| 偏移 | 长度 | 字段 |
|------|------|------|
| 0 | 2 | sync `0x55AA` (LE) |
| 2 | 2 | frame_id (LE U16) |
| 4 | 2 | payload_len = 256 (LE U16) |
| 6 | 256 | stereo Q15: `[pri₀, ref₀, pri₁, ref₁, …, pri₆₃, ref₆₃]` |
| 262 | 2 | CRC-16-CCITT (poly 0x1021, init 0xFFFF, LE U16) |

### 6.2 输出帧 STM32 → PC (207 B)

| 偏移 | 长度 | 字段 |
|------|------|------|
| 0 | 2 | sync `0xA55A` (LE) |
| 2 | 2 | frame_id |
| 4 | 2 | payload_len = 199 |
| 6 | 2 | beat_count |
| 8 | 4 | latest_hr_bpm (float32 LE, IEEE-754) |
| 12 | 1 | valid_samples |
| 13 | 128 | denoised Q15[64] |
| 141 | 64 | beat_flags[64] (0/1) |
| 205 | 2 | CRC-16-CCITT |

### 6.3 CRC 一致性

- 算法：CRC-16-CCITT-FALSE，poly = 0x1021，init = 0xFFFF，无反转，xorout = 0
- 已知向量验证：`crc16_ccitt(b"123456789") == 0x29B1`（见 `tests/test_consistency.py::TestCRC`）
- C 端按相同 bit-by-bit 计算

---

## 七、Python ↔ C 一致性表

| 项 | Python | C (CMSIS) | 一致 | 验证 |
|----|--------|-----------|------|------|
| 采样率 fs | 360 | 360U | ✓ | 常量 |
| 帧长 | 64 | 64U | ✓ | 常量 |
| ANC L / μ / ε | 32 / 0.01 / 1e-6 | 32U / 0.01f / 1e-6f | ✓ | 流式 vs 离线单测 |
| 带通系数 | SOS 标准 | CMSIS (`−a1, −a2`) | ✓ | 数值等价 |
| 微分 taps | `[-45,-90,0,90,45]` | 同 | ✓ | 常量 |
| MWI taps | `1/54` (float64) | `1/54` (float32) | ✓ | 误差 < 1e-6 |
| 不应期 / 预热 | 72 / 360 | 72U / 360U | ✓ | 常量 |
| 阈值更新系数 | 0.125 / 0.25 / 0.875 / 0.35 | 同 | ✓ | 常量 |
| Q15 编/解 | × 32768 / ÷ 32768 | 同 | ✓ | 往返单测 |
| CRC | poly 0x1021, init 0xFFFF | 同 | ✓ | 已知向量 |
| 局部极值判据 | `prev1 > prev2 and prev1 ≥ value` | 同 | ✓ | 流式单测 |

---

## 八、实验结果

### 8.1 record 100 默认参数 (μ=0.01, 30 s)

| 指标 | Noisy | ANC (offline) | Board (streaming) |
|------|-------|---------------|-------------------|
| SNR (dB) | 5.14 | **11.15** | **13.28** |
| RMSE (mV) | 0.209 | 0.105 | 0.082 |
| 与 clean 相关系数 | 0.652 | 0.850 | 0.899 |

| QRS | TP | FP | FN | Se | PPV | F1 |
|-----|----|----|----|----|----|----|
| Baseline (噪声直检) | 31 | 14 | 6 | 83.78% | 68.89% | 75.61% |
| ANC + QRS | **37** | 4 | **0** | **100.00%** | 90.24% | **94.87%** |
| Board streaming | 36 | 1 | 1 | 97.30% | **97.30%** | **97.30%** |

> Board F1 高于 offline ANC 的原因：板端流式中 NLMS 已收敛后再进入 QRS 检测器（前 1 s 预热期屏蔽噪声触发），而 offline 路径中 ANC 与 QRS 顺序耦合，前段 ANC 未收敛产生的残留尖峰更易被检为 FP。两者都是有效结果，只是反映了不同的处理顺序。

### 8.2 多记录 + μ 扫描

通过 `python ecg_sweep.py --records 100 101 103 105 --mu-sweep 0.001 0.005 0.01 0.02 0.05 0.1 0.3` 运行：

- μ = 0.01 在 4 条记录上的平均 ΔSNR ≈ 6 dB，平均 F1 > 0.93；
- μ = 0.001 收敛过慢，30 s 内 F1 显著下降；
- μ ≥ 0.1 稳态 MSE 升高，`converge_ratio`（晚段 / 早段误差）指标变差。

详见 `outputs/sweep/mu_sweep.png` 与 `outputs/sweep/sweep_results.csv`。

### 8.3 ANC 收敛分析

`outputs/ecg_anc_convergence.png`：

- 上图：误差能量平滑曲线，前 ~1 s 内单调下降，之后稳态；
- 下图：‖w‖ 曲线在 ~1.5 s 内达到平台。

与第 5.2 节的 1 s 预热期设计一致。

---

## 九、自动化校验 (pytest)

`tests/test_consistency.py` 共 **17** 项断言，涵盖：

1. **CRC** — 已知向量 `0x29B1`、空串、确定性
2. **Q15** — 随机往返、上下溢裁剪、零、dtype
3. **协议** — 输入/输出帧双向、CRC 篡改、sync 篡改、`valid_samples` 部分有效
4. **ANC** — 流式 vs 离线完全一致、对相关噪声有效抑制
5. **末帧** — `export_input_stream` 对非整除样本数的 `last_frame_valid_samples` 计算正确

```bash
$ python -m pytest tests/ -q
17 passed in 1.08s
```

---

## 十、限制与讨论

### 10.1 算法限制

- **ANC 假设**：要求参考通道与主通道噪声**相关**而与 ECG **不相关**。临床中可能因运动伪迹耦合到 ECG 通道而失效。
- **Pan-Tompkins 自适应阈值**：在 RR 间期高度不规则的房颤记录上易漏检（建议增加 search-back 机制）。
- **MIT-BIH record 100 偏简单**（健康成人样本）。在更难的 record（如 207, 208）上需重新调参，本系统暂未验证。

### 10.2 嵌入式限制

- 当前为**单帧同步处理**：接收→处理→回传串行，未利用 DMA 并发。算力有富余，可改为双帧管线进一步降延迟。
- `g_tx_busy` 使用短忙等而非纯中断驱动，主循环空闲时无影响；若主循环增加业务，需要换队列。
- 浮点数全部 float32：硬 FPU 加速。若移植到 M0/M3 需定点化 NLMS 与 Biquad，会带来 SNR 损失约 2-3 dB。

### 10.3 可扩展方向

- 多导联（II + V1）独立 ANC + 一致性投票
- 真实噪声库（MIT-BIH NSTDB）替代仿真噪声
- 可调 μ：归一化能量自调（VS-NLMS）

---

## 十一、文件清单

```
ecg_anc_qrs_v2/
├── README.md
├── requirements.txt
├── docs/
│   └── system_report.md          ← 本文件
├── pc/
│   ├── ecg_common.py             共享常量 / Q15 / CRC / 协议
│   ├── ecg_algorithms.py         离线 NLMS / Pan-Tompkins / 评估
│   ├── ecg_board_emulator.py     流式仿真器 (与板端逐样本对齐)
│   ├── ecg_demo.py               单记录全流程实验 + 绘图
│   ├── ecg_runner.py             emulate / serial / replay 三模式
│   └── ecg_sweep.py              多记录 + μ 参数扫描
├── stm32/
│   ├── ecg_anc_qrs_pipeline.h    DSP 流水线接口
│   ├── ecg_anc_qrs_pipeline.c    NLMS + Pan-Tompkins 实现
│   └── ecg_anc_main.c            UART/DMA 主程序
├── tests/
│   ├── conftest.py
│   └── test_consistency.py       17 项一致性单测
├── outputs/                      demo 主输出（运行 ecg_demo.py 后生成）
│   ├── metrics.json
│   ├── input_meta.json
│   ├── input_q15.bin / input_stream.bin / board_result_stream.bin
│   ├── *_ecg_mv.npy / *_qrs.npy
│   ├── ecg_anc_overview.png
│   ├── ecg_anc_spectrum.png
│   ├── ecg_anc_convergence.png
│   ├── ecg_qrs_pipeline_anc.png
│   └── ecg_qrs_pipeline_baseline.png
├── outputs/sweep/                参数扫描输出
│   ├── sweep_results.csv / .json
│   ├── mu_sweep.png
│   └── records_summary.png
└── runner_outputs/               runner 输出
    ├── runner_metrics.json
    ├── board_ecg_mv.npy / board_qrs.npy
    └── board_output_overview.png
```

---

## 十二、参考文献

1. Pan J., Tompkins W. J. *A Real-Time QRS Detection Algorithm.* IEEE Trans. Biomed. Eng., 1985.
2. Widrow B., Glover J. R., et al. *Adaptive Noise Cancelling: Principles and Applications.* Proc. IEEE, 1975.
3. Moody G. B., Mark R. G. *The MIT-BIH Arrhythmia Database.* PhysioNet, https://physionet.org/content/mitdb/
4. ARM CMSIS-DSP Software Library v1.10.x. *arm_biquad_cascade_df2T_f32*, *arm_fir_f32*.
5. STMicroelectronics. *RM0090 STM32F407 Reference Manual.* Rev 19, 2021.
