# ECG+ANC+QRS 综合系统审查报告

> 审查日期：2026-04-22
> 审查范围：`ecg_anc_qrs_system/` 全部源码、文档、输出产物

---

## 一、总体评价

项目结构完整，Python 离线实验 + STM32 板端流式处理 + 半实物协议通信三大模块均已实现，技术报告覆盖了原理、设计、数据、评估指标和实验效果。系统整体具备可展示性和课程交付水准。

以下按 **A. 代码正确性**、**B. Python ↔ C 一致性**、**C. 文档/报告完整性**、**D. 输出产物一致性** 四个维度逐项列出已发现问题与改进建议。

---

## 二、A. 代码正确性

### A-1 ⚠️ ANC 步长因子 mu 不一致（Python 0.05 vs C 0.6）

| 位置 | 值 |
|------|----|
| `ecg_anc_qrs_shared.py:150` `nlms()` 默认参数 | `mu=0.05` |
| `ecg_anc_qrs_shared.py:259` `StreamingANC.__init__` | `mu=0.05` |
| `ecg_anc_qrs_pipeline.c:53` | `0.6f` |

**问题**：C 端步长是 Python 端的 12 倍，两者收敛行为和稳态误差显著不同。这不是"C 优化"，而是参数不一致——板端仿真和离线实验无法对齐，用户也无法判断哪个值更合理。

**建议**：统一 mu 值，或在报告中明确解释差异原因并分别给出两组参数下的指标对比。

### A-2 ⚠️ Q15 缩放系数不对称（编码 ×32767 / 解码 ÷32768）

| 位置 | 编码 | 解码 |
|------|------|------|
| `ecg_anc_qrs_shared.py:216` | `clip(x) * 32767` | — |
| `ecg_anc_qrs_shared.py:220` | — | `x / 32768.0` |
| `ecg_anc_qrs_pipeline.c:5-9` | — | `src[i] / 32768.0f` |
| `ecg_anc_main.c:108` | `x * 32767.0f` | — |

**问题**：编码乘 32767，解码除 32768，相差 1 LSB。对于 ±1.0 范围内的值，往返误差 ≤ 1/32768 ≈ 3×10⁻⁵，数值影响极小，但属于概念性不一致。标准 Q15 定义中，编码和解码应使用同一缩放因子 2¹⁵ = 32768。

**建议**：统一编码为 `round(x * 32768)` 配合 `[-32768, 32767]` 裁剪，或在报告中注明此非对称性及其影响可忽略。

### A-3 ⚠️ bandpass biquad 系数符号差异

Python `BANDPASS_SOS` 中 a 系数为负号（标准直接 II 型）：

```
a1 = -1.7919...,  a2 = 0.8412...
```

`CMSIS_BIQUAD_COEFFS` 和 C 端 `k_bandpass` 中 a 系数翻转符号（CMSIS 格式）：

```
a1 = +1.7919...,  a2 = -0.8412...
```

**评价**：这是 CMSIS-DSP 的正确约定（系数数组存储 `-a1, -a2`），符号翻转是**正确**的。但报告中未提及这一转换，容易引起审查者疑虑。

**建议**：在报告 §5 或 §3 中增加一句话说明"CMSIS biquad 系数中 a1/a2 已按库约定取负"。

### A-4 ✅ CRC-16-CCITT 实现一致

Python `crc16_ccitt()` 与 C `Crc16Ccitt()` 均使用 poly=0x1021、init=0xFFFF、bit-by-bit 计算，实现完全一致。

### A-5 ⚠️ `FloatToQ15` 对 ±1.0 的边界处理

```c
// ecg_anc_main.c:102-109
if (x > 1.0f) x = 1.0f;
else if (x < -1.0f) x = -1.0f;
return (int16_t)(x * 32767.0f);
```

**问题**：当 `x = 1.0` 时，结果为 `32767`；当 `x = -1.0` 时，结果为 `-32767`，但 Q15 的负满量程应为 `-32768`。此外，`1.0f * 32767.0f = 32767.0f` 转 int16_t 安全，但如果中间计算由于浮点精度产生 32767.5，则会截断为 32767 仍安全——此处无溢出风险。

**建议**：若要严格对称，编码应使用 `32768.0f` 并裁剪到 `[-32768, 32767]`，与 A-2 合并处理。

### A-6 ⚠️ `ParseAccumulator` 逐字节滑窗效率

```c
// ecg_anc_main.c:147-149
memmove(&g_rx_accum_buffer[0], &g_rx_accum_buffer[1], g_rx_accum_len - 1U);
--g_rx_accum_len;
```

**问题**：当 sync word 不匹配时，每次丢弃 1 字节并对整个缓冲区做 memmove，最坏情况 O(N²)。对于 921600 baud 串口，数据到达快，可能导致处理延迟。

**评价**：对于课程项目/演示场景，帧间不会频繁出现大量垃圾字节，实际影响有限。但如果用于长时间运行或噪声环境，这是瓶颈。

**建议**：在报告中注明此为简化实现，或改为搜索 sync word 位置后批量跳转。

### A-7 ⚠️ `g_tx_busy` 丢帧风险

```c
// ecg_anc_main.c:199-201
if (g_tx_busy != 0U) {
    return;  // 静默丢弃本帧结果
}
```

**问题**：若上一帧 DMA 发送尚未完成，新帧结果直接被丢弃，PC 端不会收到任何通知。由于 921600 baud 下发送一帧约需 ~0.7ms，而接收+处理一帧约需 1-2ms（取决于 ANC 32 阶 × 64 样本），理论上后处理比前发送快，存在积压风险。

**建议**：增加发送缓冲队列，或至少在丢弃时记录统计信息。

### A-8 ✅ ANC 参考缓冲区移位实现正确

`ecg_anc_qrs_pipeline.c:41-43` 中从后向前移位，避免覆盖，逻辑正确。

### A-9 ⚠️ MWI FIR 系数精度

```c
// ecg_anc_qrs_pipeline.c:123-125
for (i = 0U; i < ECG_ANC_MWI_TAPS; ++i) {
    ctx->mwi_coeffs[i] = 1.0f / (float32_t)ECG_ANC_MWI_TAPS;
}
```

Python 端 `MWI_TAPS = np.ones(54) / 54` 使用 float64 精度。

**评价**：`1/54 ≈ 0.0185185...` 在 float32 中有约 10⁻⁸ 量级舍入，54 个系数求和约为 `1.0 ± 1e-6`，对 QRS 检测阈值几乎无影响。可接受。

### A-10 ⚠️ 最后一帧零填充

```python
# ecg_anc_qrs_shared.py:236-238
if payload.size < frame_samples:
    padded = np.zeros(frame_samples, dtype=np.int16)
    padded[: payload.size] = payload
    payload = padded
```

**问题**：当总样本数不是 FRAME_LEN×2 的整数倍时，末帧用零填充。C 端会对这些零样本执行 ANC 和 QRS 检测，可能在尾部产生虚检。`parse_result_stream` 中用 `min(sample_count, start + FRAME_LEN)` 截断了 denoised 信号，但 beat_flags 中若尾部帧检测到伪峰，仍会被收入 board_qrs。

**建议**：在 `parse_result_stream` 中对超出 `sample_count` 的 beat_flags 位置做过滤，或在 C 端传入实际有效样本数。

### A-11 ✅ evaluate() 匹配逻辑正确

`evaluate()` 中贪心匹配（取最近未用参考峰）逻辑正确，tolerance=±150ms 符合通用标准。

### A-12 ⚠️ `snr_db` 中 board SNR 不可直接比较

```python
# ecg_anc_qrs_shared.py:145-147
def snr_db(reference, estimate):
    noise = estimate - reference
    return 10 * log10(sum(reference**2) / (sum(noise**2) + 1e-12))
```

**问题**：board_signal 经过了 Q15 量化往返 + 不同的 ANC 步长，其 SNR(10.6 dB) 高于离线 ANC SNR(9.0 dB) 看似"板端更好"，实际是因为 mu=0.6 导致更快收敛（但可能稳态更差），且 Q15 量化噪声恰好与残余噪声部分抵消。SNR 指标存在误导性。

**建议**：在报告 §10 中增加说明，解释 board SNR 偏高的原因（mu 差异 + 量化效应），并强调不应直接比较。

---

## 三、B. Python ↔ C 一致性

| 项目 | Python | C (STM32) | 一致？ | 备注 |
|------|--------|-----------|--------|------|
| 采样率 | 360 | 360 | ✅ | |
| 帧长 | 64 | 64 | ✅ | |
| ANC 滤波器长度 | 32 | 32 | ✅ | |
| ANC 步长 mu | 0.05 | 0.6 | ❌ | **A-1** |
| ANC epsilon | 1e-6 | 1e-6f | ✅ | |
| 带通级数 | 2 | 2 | ✅ | |
| 带通系数 | BANDPASS_SOS → CMSIS 格式 | k_bandpass | ✅ | 符号翻转正确，需文档说明 |
| 微分 taps | `[-1,-2,0,2,1] * (360/8)` = `[-45,-90,0,90,45]` | `{-45,-90,0,90,45}` | ✅ | |
| MWI 长度 | 54 | 54 | ✅ | |
| MWI 系数 | 1/54 (float64) | 1/54 (float32) | ⚠️ | A-9，影响可忽略 |
| 不应期 | int(0.2*360)=72 | uint16_t(0.2*360)=72 | ✅ | |
| 预热期 | 360 (1s) | 360 (1s) | ✅ | |
| 阈值更新 | `noise + 0.25*(signal-noise)` | 同 | ✅ | |
| signal_level 更新系数 | 0.125 / 0.875 | 0.125f / 0.875f | ✅ | |
| warmup 末尾 signal_level | `0.35 * candidate_val` | `0.35f * candidate_val` | ✅ | |
| RR 历史 | 列表, 最多 8 | 环形缓冲, 8 | ✅ | |
| Q15 编码 | ×32767 | ×32767 | ✅ | 但解码 ÷32768，见 A-2 |
| CRC | CRC-16-CCITT | 同 | ✅ | |
| 协议帧格式 | struct `<HHH` | 手工 LE 读写 | ✅ | |
| 峰值检测逻辑 | `prev1 > prev2 and prev1 >= value` | `(prev1 > prev2) && (prev1 >= value)` | ✅ | |

**总结**：除 ANC mu 值不一致（A-1）和 Q15 编解码不对称（A-2）外，算法逻辑高度一致。

---

## 四、C. 文档/报告完整性

### C-1 ⚠️ 报告缺少 CMSIS biquad 系数格式说明

报告 §3 和 §5 中未提及 CMSIS-DSP biquad 系数与标准 SOS 格式的符号差异，容易引起审查困惑。

### C-2 ⚠️ 报告缺少 mu 差异说明

报告 §3.2 提到使用 NLMS，但未说明 Python 端和 C 端使用了不同的步长因子，也未给出各自的收敛行为分析。

### C-3 ⚠️ 报告 §10 中 board SNR 偏高未解释

board SNR (10.6 dB) > ANC SNR (9.0 dB)，直觉上应更低（因量化损失），报告中未解释此反常现象。

### C-4 ⚠️ 报告缺少噪声路径的数学描述

§4.2 中提到"参考噪声经短噪声路径变换"，但未给出噪声路径 `[0.9, 0.15]` 的数学表达或 z 变换。

### C-5 ⚠️ 报告缺少 frame_count 计算说明

169 帧 × 64 样本/帧 = 10816 样本，而实际 30s × 360Hz = 10800 样本，末帧有 16 个零填充样本。报告未提及此处理。

### C-6 ⚠️ baseline 心率异常未讨论

`metrics.json` 显示 `baseline_mean_hr_bpm = 135.6`，约为正常心率的两倍，说明噪声 ECG 上的 QRS 检测产生大量伪峰（FP=14），导致心率翻倍。报告中未讨论此现象。

### C-7 ✅ 参考文献覆盖完整

Pan-Tompkins 1985、Widrow 1975、MIT-BIH、CMSIS-DSP、STM32F407 均已列出。

### C-8 ✅ 系统流程图清晰

§5.1 的 Mermaid 流程图正确反映了系统架构。

### C-9 ⚠️ 报告缺少带宽/资源分析

作为嵌入式项目，报告未给出 STM32F407 上的：
- 每帧处理时间估算
- RAM 占用量（pipeline 结构体大小）
- CPU 利用率

### C-10 ⚠️ 报告缺少误差/限制讨论

未讨论：
- 固定点量化的信噪比损失理论值
- ANC 对非相关噪声（如肌电）的局限性
- 仅使用单条记录 (record 100) 的泛化性限制

---

## 五、D. 输出产物一致性

### D-1 ✅ metrics.json 数据与报告 §10 一致

| 指标 | 报告 §10 | metrics.json | 一致 |
|------|----------|-------------|------|
| SNR_noisy | ~5.14 dB | 5.139 | ✅ |
| SNR_anc | ~8.99 dB | 8.989 | ✅ |
| Baseline Se | ~0.838 | 0.8378 | ✅ |
| Baseline PPV | ~0.689 | 0.6889 | ✅ |
| Baseline F1 | ~0.756 | 0.7561 | ✅ |
| ANC Se | ~0.946 | 0.9459 | ✅ |
| ANC PPV | ~0.897 | 0.8974 | ✅ |
| ANC F1 | ~0.921 | 0.9210 | ✅ |
| Board Se | ~0.973 | 0.9730 | ✅ |
| Board PPV | ~0.837 | 0.8372 | ✅ |
| Board F1 | ~0.900 | 0.9000 | ✅ |

### D-2 ✅ runner_metrics.json 与 metrics.json 的 board_detection 一致

| 指标 | metrics.json board | runner_metrics | 一致 |
|------|-------------------|----------------|------|
| tp | 36 | 36 | ✅ |
| fp | 7 | 7 | ✅ |
| fn | 1 | 1 | ✅ |
| Se | 0.9730 | 0.9730 | ✅ |
| PPV | 0.8372 | 0.8372 | ✅ |
| F1 | 0.9000 | 0.9000 | ✅ |

### D-3 ⚠️ 报告 §11 列出的输出文件缺少部分

报告列出：
- `outputs/metrics.json` ✅
- `outputs/ecg_anc_overview.png` ✅
- `outputs/ecg_anc_spectrum.png` ✅
- `outputs/input_q15.bin` ✅
- `outputs/input_stream.bin` ✅
- `outputs/board_result_stream.bin` ✅
- `runner_outputs/runner_metrics.json` ✅

**缺少**：
- `outputs/input_meta.json` — 存在但未列出
- `outputs/clean_ecg_mv.npy` 等 8 个 .npy 文件 — 存在但未列出
- `runner_outputs/board_ecg_mv.npy`、`board_qrs.npy`、`board_output_overview.png` — 存在但未列出

### D-4 ✅ input_meta.json 数据合理

10800 样本 / 64 帧长 = 168.75 → 169 帧，正确。增益 0.623 对应 ECG 峰值约 1.44 mV，合理。

---

## 六、问题汇总

### 严重（建议必须修复）

| 编号 | 问题 | 类型 |
|------|------|------|
| A-1 | ANC mu 不一致 (0.05 vs 0.6) | 算法参数 |
| A-12 | board SNR 偏高误导 | 指标解释 |

### 中等（建议修复）

| 编号 | 问题 | 类型 |
|------|------|------|
| A-2 | Q15 编解码缩放因子不对称 | 数值精度 |
| A-5 | FloatToQ15 边界处理 | 数值精度 |
| A-7 | g_tx_busy 丢帧无通知 | 通信可靠性 |
| A-10 | 末帧零填充可能导致伪峰 | 检测准确性 |
| C-1 | 报告缺少 CMSIS 系数格式说明 | 文档 |
| C-2 | 报告缺少 mu 差异说明 | 文档 |
| C-3 | 报告未解释 board SNR 偏高 | 文档 |
| C-6 | 报告未讨论 baseline HR 异常 | 文档 |
| C-9 | 报告缺少嵌入式资源分析 | 文档 |
| C-10 | 报告缺少误差/限制讨论 | 文档 |
| D-3 | 报告未列出全部输出文件 | 文档 |

### 轻微（可接受但建议标注）

| 编号 | 问题 | 类型 |
|------|------|------|
| A-3 | biquad 系数符号翻转需文档 | 可维护性 |
| A-6 | 逐字节滑窗效率低 | 性能 |
| A-9 | MWI float32 精度差异 | 数值精度 |
| C-4 | 噪声路径缺少数学描述 | 文档 |
| C-5 | 末帧零填充未说明 | 文档 |

---

## 七、改进建议优先级

1. **统一 mu 值**（A-1）：这是最影响可复现性的问题。建议 Python 和 C 统一为 0.05 或 0.6，并在报告中给出两组参数的对比数据。
2. **补充报告说明**（C-1/C-2/C-3/C-6/C-9/C-10）：这些文档缺失会影响审查完整性。建议在报告相应章节补充。
3. **修正 Q15 缩放因子**（A-2/A-5）：统一为 32768，工作量小，收益清晰。
4. **末帧伪峰过滤**（A-10）：在 parse_result_stream 中过滤超出 sample_count 的检测结果。
5. **补充输出文件列表**（D-3）：在报告 §11 中补全。

---

## 八、结论

项目在**结构完整性、算法正确性、协议一致性**方面表现良好，Python 离线与 C 端流式实现高度对齐。主要问题集中在：

1. **ANC 步长不一致**——这是唯一的算法参数硬伤
2. **报告缺少若干关键解释**——影响审查者对结果的信任度
3. **Q15 缩放因子细微不对称**——影响可忽略但概念上应统一

修复以上 3 类问题后，项目完成度可评为 **优秀**。
