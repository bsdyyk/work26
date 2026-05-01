/**
 * @file    ecg_anc_qrs_pipeline.c
 * @brief   ECG ANC + QRS 检测 DSP 流水线实现
 *
 * 改进说明 (相对 v1):
 * - ANC 步长 mu 使用宏定义 ECG_ANC_MU，与 Python 端统一为 0.01
 * - Q15 解码统一使用 32768.0f
 * - 所有魔数提取为宏或常量
 */

#include "ecg_anc_qrs_pipeline.h"
#include <string.h>


/* --------------- 内部工具函数 --------------- */

/**
 * Q15 定点 → float32 转换。
 * 解码公式: x / 32768.0 (与编码的 x * 32768 对称)
 */
static void q15_to_float(const int16_t *src, float32_t *dst, uint32_t len) {
    uint32_t i;
    for (i = 0U; i < len; ++i) {
        dst[i] = (float32_t)src[i] / 32768.0f;
    }
}


/** 逐元素平方。 */
static void square_frame(const float32_t *src, float32_t *dst, uint32_t len) {
    uint32_t i;
    for (i = 0U; i < len; ++i) {
        dst[i] = src[i] * src[i];
    }
}


/** 计算 RR 间期历史的均值。 */
static float32_t rr_mean(const ecg_anc_qrs_pipeline_t *ctx) {
    uint32_t i;
    float32_t sum = 0.0f;
    if (ctx->rr_count == 0U) {
        return 0.0f;
    }
    for (i = 0U; i < ctx->rr_count; ++i) {
        sum += (float32_t)ctx->rr_history[i];
    }
    return sum / (float32_t)ctx->rr_count;
}


/* --------------- ANC: NLMS 自适应滤波 --------------- */

/**
 * NLMS 自适应噪声消除，逐样本处理。
 *
 * 算法:
 *   y[n] = w^T * x_buf          (噪声估计)
 *   e[n] = d[n] - y[n]          (误差 = 降噪信号)
 *   w[n+1] = w[n] + mu/(eps + ||x||^2) * e[n] * x_buf
 *
 * 步长因子 mu:
 *   使用宏 ECG_ANC_MU (= 0.01)，与 Python 端统一。
 *   较小的 mu 确保稳定收敛，适合 ECG 信号的缓变特性。
 */
static void anc_process(ecg_anc_qrs_pipeline_t *ctx) {
    uint32_t i;
    for (i = 0U; i < ECG_ANC_FRAME_LEN; ++i) {
        float32_t y;
        float32_t e;
        float32_t norm;
        uint32_t k;

        /* 移位参考缓冲区（从后向前，避免覆盖） */
        for (k = ECG_ANC_FILTER_LEN - 1U; k > 0U; --k) {
            ctx->anc_ref_buf[k] = ctx->anc_ref_buf[k - 1U];
        }
        ctx->anc_ref_buf[0] = ctx->reference_norm[i];

        /* 计算滤波输出和输入能量 */
        y = 0.0f;
        norm = ECG_ANC_EPS;
        for (k = 0U; k < ECG_ANC_FILTER_LEN; ++k) {
            y += ctx->anc_weights[k] * ctx->anc_ref_buf[k];
            norm += ctx->anc_ref_buf[k] * ctx->anc_ref_buf[k];
        }

        /* 计算误差 */
        e = ctx->primary_norm[i] - y;

        /* NLMS 权值更新 (使用统一的 mu 宏) */
        for (k = 0U; k < ECG_ANC_FILTER_LEN; ++k) {
            ctx->anc_weights[k] += (ECG_ANC_MU / norm) * e * ctx->anc_ref_buf[k];
        }

        ctx->denoised[i] = e;
    }
}


/* --------------- Pan-Tompkins 峰值检测 --------------- */

/**
 * 逐样本检测：判断 integrated[n-1] 是否为局部峰值，
 * 并应用自适应阈值和不应期逻辑。
 *
 * 检测器状态机:
 * 1. 预热阶段 (sample < warmup): 仅更新噪声水平
 * 2. 正常检测: 峰 > 阈值 且 距上次检测 > 不应期
 *    → 更新信号水平，记录 RR 间期，标记 beat_flag
 * 3. 非 QRS 峰: 更新噪声水平
 * 4. 阈值: threshold = noise + 0.25 * (signal - noise)
 */
static void update_detector(
    ecg_anc_qrs_pipeline_t *ctx,
    float32_t value,
    uint32_t global_index,
    uint32_t frame_start
) {
    uint32_t candidate_idx;
    float32_t candidate_val;
    uint8_t is_peak;

    /* 前 2 个样本不足以判断局部极值 */
    if (global_index < 2U) {
        ctx->prev2 = ctx->prev1;
        ctx->prev1 = value;
        return;
    }

    candidate_idx = global_index - 1U;
    candidate_val = ctx->prev1;
    is_peak = (uint8_t)((ctx->prev1 > ctx->prev2) && (ctx->prev1 >= value));

    if (global_index < ctx->warmup_samples) {
        /* 预热阶段 */
        if (is_peak != 0U) {
            ctx->noise_level = 0.125f * candidate_val + 0.875f * ctx->noise_level;
        }
        if (global_index == (uint32_t)(ctx->warmup_samples - 1U)) {
            ctx->signal_level = 0.35f * candidate_val;
            ctx->threshold = ctx->noise_level
                + 0.25f * (ctx->signal_level - ctx->noise_level);
        }
    } else if (is_peak != 0U) {
        /* 正常检测阶段 */
        if ((candidate_val > ctx->threshold) &&
            ((int32_t)candidate_idx - ctx->last_peak_index
                > (int32_t)ctx->refractory_samples)) {
            /* 检测到 QRS */
            uint32_t flag_idx = candidate_idx - frame_start;
            ctx->signal_level = 0.125f * candidate_val
                + 0.875f * ctx->signal_level;

            if (ctx->last_peak_index > 0) {
                uint16_t rr = (uint16_t)(
                    candidate_idx - (uint32_t)ctx->last_peak_index
                );
                ctx->rr_history[ctx->rr_cursor] = rr;
                if (ctx->rr_count < ECG_ANC_RR_HISTORY_LEN) {
                    ctx->rr_count++;
                }
                ctx->rr_cursor = (uint16_t)(
                    (ctx->rr_cursor + 1U) % ECG_ANC_RR_HISTORY_LEN
                );
                ctx->latest_hr_bpm = 60.0f * (float32_t)ECG_ANC_FS / rr_mean(ctx);
            }
            ctx->last_peak_index = (int32_t)candidate_idx;

            if (flag_idx < ECG_ANC_FRAME_LEN) {
                ctx->beat_flags[flag_idx] = 1U;
                ctx->beat_count++;
            }
        } else {
            /* 非 QRS 峰，更新噪声水平 */
            ctx->noise_level = 0.125f * candidate_val
                + 0.875f * ctx->noise_level;
        }
        /* 更新阈值 */
        ctx->threshold = ctx->noise_level
            + 0.25f * (ctx->signal_level - ctx->noise_level);
    }

    ctx->prev2 = ctx->prev1;
    ctx->prev1 = value;
}


/* --------------- 公共 API 实现 --------------- */

void ecg_anc_qrs_pipeline_init(ecg_anc_qrs_pipeline_t *ctx) {
    /*
     * 带通 IIR 系数 (CMSIS 格式: [b0, b1, b2, -a1, -a2])
     * 注: a 系数已按 CMSIS-DSP 约定取负
     * 对应 SOS: [0.00677, 0.01353, 0.00677, 1.0, -1.7919, 0.8412]
     *           [1.0,    -2.0,     1.0,     1.0, -1.9194, 0.9287]
     */
    static const float32_t k_bandpass[ECG_ANC_BIQUAD_STAGES * 5U] = {
        0.006765413f, 0.013530827f, 0.006765413f, 1.791933894f, -0.841222048f,
        1.000000000f, -2.000000000f, 1.000000000f, 1.919372559f, -0.928744674f,
    };

    /* 微分 FIR: [-1, -2, 0, 2, 1] * (fs/8) = [-45, -90, 0, 90, 45] */
    static const float32_t k_deriv[ECG_ANC_DERIV_TAPS] = {
        -45.0f, -90.0f, 0.0f, 90.0f, 45.0f
    };

    uint32_t i;

    /* 清零整个上下文 */
    memset(ctx, 0, sizeof(*ctx));

    /* 设置滤波器系数 */
    memcpy(ctx->bandpass_coeffs, k_bandpass, sizeof(k_bandpass));
    memcpy(ctx->deriv_coeffs, k_deriv, sizeof(k_deriv));

    /* MWI 均匀窗: 每个系数 = 1/54 */
    for (i = 0U; i < ECG_ANC_MWI_TAPS; ++i) {
        ctx->mwi_coeffs[i] = 1.0f / (float32_t)ECG_ANC_MWI_TAPS;
    }

    /* 初始化 CMSIS 滤波器实例 */
    arm_biquad_cascade_df2T_init_f32(
        &ctx->bandpass, ECG_ANC_BIQUAD_STAGES,
        ctx->bandpass_coeffs, ctx->bandpass_state
    );
    arm_fir_init_f32(
        &ctx->deriv_fir, ECG_ANC_DERIV_TAPS,
        ctx->deriv_coeffs, ctx->deriv_state, ECG_ANC_FRAME_LEN
    );
    arm_fir_init_f32(
        &ctx->mwi_fir, ECG_ANC_MWI_TAPS,
        ctx->mwi_coeffs, ctx->mwi_state, ECG_ANC_FRAME_LEN
    );

    /* 初始化检测器参数 */
    ctx->refractory_samples = (uint16_t)(0.2f * (float32_t)ECG_ANC_FS);
    ctx->warmup_samples = ECG_ANC_FS;
    ctx->last_peak_index = -1000000;
}


void ecg_anc_qrs_process_q15_frame(
    ecg_anc_qrs_pipeline_t *ctx,
    const int16_t *primary_q15,
    const int16_t *reference_q15
) {
    uint32_t i;
    uint32_t frame_start = ctx->sample_index;

    /* 重置本帧输出 */
    memset(ctx->beat_flags, 0, sizeof(ctx->beat_flags));
    ctx->beat_count = 0U;

    /* 1. Q15 → float32 */
    q15_to_float(primary_q15, ctx->primary_norm, ECG_ANC_FRAME_LEN);
    q15_to_float(reference_q15, ctx->reference_norm, ECG_ANC_FRAME_LEN);

    /* 2. NLMS 自适应噪声消除 */
    anc_process(ctx);

    /* 3. 带通滤波 (CMSIS biquad IIR, ~5-15 Hz) */
    arm_biquad_cascade_df2T_f32(
        &ctx->bandpass, ctx->denoised, ctx->bandpassed, ECG_ANC_FRAME_LEN
    );

    /* 4. 微分 (5 点 FIR) */
    arm_fir_f32(
        &ctx->deriv_fir, ctx->bandpassed, ctx->derivative, ECG_ANC_FRAME_LEN
    );

    /* 5. 平方 */
    square_frame(ctx->derivative, ctx->squared, ECG_ANC_FRAME_LEN);

    /* 6. 移动窗积分 (54 点 FIR) */
    arm_fir_f32(
        &ctx->mwi_fir, ctx->squared, ctx->integrated, ECG_ANC_FRAME_LEN
    );

    /* 7. 逐样本峰值检测 */
    for (i = 0U; i < ECG_ANC_FRAME_LEN; ++i) {
        update_detector(ctx, ctx->integrated[i],
                       ctx->sample_index + i, frame_start);
    }

    ctx->sample_index += ECG_ANC_FRAME_LEN;
}


const float32_t *ecg_anc_qrs_get_denoised(const ecg_anc_qrs_pipeline_t *ctx) {
    return ctx->denoised;
}


const uint8_t *ecg_anc_qrs_get_beat_flags(const ecg_anc_qrs_pipeline_t *ctx) {
    return ctx->beat_flags;
}


uint16_t ecg_anc_qrs_get_beat_count(const ecg_anc_qrs_pipeline_t *ctx) {
    return ctx->beat_count;
}


float32_t ecg_anc_qrs_get_latest_hr_bpm(const ecg_anc_qrs_pipeline_t *ctx) {
    return ctx->latest_hr_bpm;
}
