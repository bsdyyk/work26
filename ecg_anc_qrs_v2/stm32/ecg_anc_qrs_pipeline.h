#ifndef ECG_ANC_QRS_PIPELINE_H
#define ECG_ANC_QRS_PIPELINE_H

/**
 * @file    ecg_anc_qrs_pipeline.h
 * @brief   ECG 自适应噪声消除 + QRS 检测 DSP 流水线
 *
 * 信号处理流程:
 *   Q15 输入 → float32 → ANC(NLMS) → 带通(IIR) → 微分(FIR)
 *   → 平方 → 移动窗积分(FIR) → 峰值检测
 *
 * 依赖: CMSIS-DSP 库 (arm_math.h)
 */

#include "arm_math.h"
#include <stdint.h>

/* ----- 系统参数 (与 Python pc/ecg_common.py 保持一致) ----- */

#define ECG_ANC_FS                360U    /* 采样率 (Hz) */
#define ECG_ANC_FRAME_LEN         64U     /* 每帧样本数 */
#define ECG_ANC_FILTER_LEN        32U     /* NLMS 自适应滤波器阶数 */
#define ECG_ANC_MU                0.01f   /* NLMS 步长因子 (与 Python 端统一) */
#define ECG_ANC_EPS               1e-6f   /* NLMS 正则化常数 */
#define ECG_ANC_BIQUAD_STAGES     2U      /* IIR 带通级联段数 */
#define ECG_ANC_DERIV_TAPS        5U      /* 微分 FIR 阶数 */
#define ECG_ANC_MWI_TAPS          54U     /* 移动窗积分 FIR 阶数 (~150 ms) */
#define ECG_ANC_RR_HISTORY_LEN    8U      /* RR 间期历史深度 */

/**
 * DSP 流水线上下文结构体。
 *
 * 所有中间缓冲区和滤波器状态均包含在内，确保无全局依赖。
 * sizeof(ecg_anc_qrs_pipeline_t) ≈ 1.8 KB (ARM Cortex-M4 对齐)。
 */
typedef struct {
    /* — 帧缓冲区 — */
    float32_t primary_norm[ECG_ANC_FRAME_LEN];    /* 主通道 float 缓冲 */
    float32_t reference_norm[ECG_ANC_FRAME_LEN];  /* 参考通道 float 缓冲 */
    float32_t denoised[ECG_ANC_FRAME_LEN];        /* ANC 输出 */
    float32_t bandpassed[ECG_ANC_FRAME_LEN];      /* 带通滤波输出 */
    float32_t derivative[ECG_ANC_FRAME_LEN];      /* 微分输出 */
    float32_t squared[ECG_ANC_FRAME_LEN];         /* 平方输出 */
    float32_t integrated[ECG_ANC_FRAME_LEN];      /* MWI 输出 */
    uint8_t   beat_flags[ECG_ANC_FRAME_LEN];      /* QRS 标记 (0 或 1) */

    /* — ANC 滤波器状态 — */
    float32_t anc_weights[ECG_ANC_FILTER_LEN];    /* 自适应权值 */
    float32_t anc_ref_buf[ECG_ANC_FILTER_LEN];    /* 参考信号延迟线 */

    /* — CMSIS 滤波器系数 & 状态 — */
    float32_t bandpass_coeffs[ECG_ANC_BIQUAD_STAGES * 5U];
    float32_t bandpass_state[ECG_ANC_BIQUAD_STAGES * 2U];
    float32_t deriv_coeffs[ECG_ANC_DERIV_TAPS];
    float32_t deriv_state[ECG_ANC_FRAME_LEN + ECG_ANC_DERIV_TAPS - 1U];
    float32_t mwi_coeffs[ECG_ANC_MWI_TAPS];
    float32_t mwi_state[ECG_ANC_FRAME_LEN + ECG_ANC_MWI_TAPS - 1U];

    /* — CMSIS 实例 — */
    arm_biquad_cascade_df2T_instance_f32 bandpass;
    arm_fir_instance_f32 deriv_fir;
    arm_fir_instance_f32 mwi_fir;

    /* — 检测器状态 — */
    uint32_t  sample_index;           /* 全局样本计数 */
    int32_t   last_peak_index;        /* 上一个检测到的 QRS 位置 */
    float32_t prev2;                  /* integrated[n-2] */
    float32_t prev1;                  /* integrated[n-1] */
    float32_t signal_level;           /* 信号水平 (自适应) */
    float32_t noise_level;            /* 噪声水平 (自适应) */
    float32_t threshold;              /* 检测阈值 */
    uint16_t  refractory_samples;     /* 不应期样本数 */
    uint16_t  warmup_samples;         /* 预热期样本数 */
    float32_t latest_hr_bpm;          /* 最新心率 (BPM) */
    uint16_t  rr_history[ECG_ANC_RR_HISTORY_LEN]; /* RR 间期历史 (样本) */
    uint16_t  rr_count;               /* 已记录的 RR 间期数 */
    uint16_t  rr_cursor;              /* 环形缓冲游标 */
    uint16_t  beat_count;             /* 本帧检测到的心跳数 */
} ecg_anc_qrs_pipeline_t;

/* ----- 公共 API ----- */

/**
 * 初始化流水线（清零状态，设置滤波器系数）。
 * 调用一次即可，后续通过 process_q15_frame 逐帧处理。
 */
void ecg_anc_qrs_pipeline_init(ecg_anc_qrs_pipeline_t *ctx);

/**
 * 处理一帧 Q15 数据。
 *
 * @param ctx           流水线上下文
 * @param primary_q15   主通道 Q15 数据 (FRAME_LEN 个 int16_t)
 * @param reference_q15 参考通道 Q15 数据 (FRAME_LEN 个 int16_t)
 */
void ecg_anc_qrs_process_q15_frame(
    ecg_anc_qrs_pipeline_t *ctx,
    const int16_t *primary_q15,
    const int16_t *reference_q15
);

/** 获取本帧降噪后信号（float32，FRAME_LEN 个样本）。 */
const float32_t *ecg_anc_qrs_get_denoised(const ecg_anc_qrs_pipeline_t *ctx);

/** 获取本帧 QRS 标记数组（uint8，FRAME_LEN 个元素）。 */
const uint8_t *ecg_anc_qrs_get_beat_flags(const ecg_anc_qrs_pipeline_t *ctx);

/** 获取本帧检测到的心跳计数。 */
uint16_t ecg_anc_qrs_get_beat_count(const ecg_anc_qrs_pipeline_t *ctx);

/** 获取最新心率估计 (BPM)。 */
float32_t ecg_anc_qrs_get_latest_hr_bpm(const ecg_anc_qrs_pipeline_t *ctx);

#endif /* ECG_ANC_QRS_PIPELINE_H */
