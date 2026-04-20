#include "ecg_anc_qrs_pipeline.h"
#include <string.h>


static void q15_to_float(const int16_t *src, float32_t *dst, uint32_t len) {
    uint32_t i;
    for (i = 0U; i < len; ++i) {
        dst[i] = (float32_t)src[i] / 32768.0f;
    }
}


static void square_frame(const float32_t *src, float32_t *dst, uint32_t len) {
    uint32_t i;
    for (i = 0U; i < len; ++i) {
        dst[i] = src[i] * src[i];
    }
}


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


static void anc_process(ecg_anc_qrs_pipeline_t *ctx) {
    uint32_t i;
    for (i = 0U; i < ECG_ANC_FRAME_LEN; ++i) {
        float32_t y;
        float32_t e;
        float32_t norm;
        uint32_t k;
        for (k = ECG_ANC_FILTER_LEN - 1U; k > 0U; --k) {
            ctx->anc_ref_buf[k] = ctx->anc_ref_buf[k - 1U];
        }
        ctx->anc_ref_buf[0] = ctx->reference_norm[i];
        y = 0.0f;
        norm = 1e-6f;
        for (k = 0U; k < ECG_ANC_FILTER_LEN; ++k) {
            y += ctx->anc_weights[k] * ctx->anc_ref_buf[k];
            norm += ctx->anc_ref_buf[k] * ctx->anc_ref_buf[k];
        }
        e = ctx->primary_norm[i] - y;
        for (k = 0U; k < ECG_ANC_FILTER_LEN; ++k) {
            ctx->anc_weights[k] += (0.6f / norm) * e * ctx->anc_ref_buf[k];
        }
        ctx->denoised[i] = e;
    }
}


static void update_detector(ecg_anc_qrs_pipeline_t *ctx, float32_t value, uint32_t global_index, uint32_t frame_start) {
    uint32_t candidate_idx;
    float32_t candidate_val;
    uint8_t is_peak;

    if (global_index < 2U) {
        ctx->prev2 = ctx->prev1;
        ctx->prev1 = value;
        return;
    }

    candidate_idx = global_index - 1U;
    candidate_val = ctx->prev1;
    is_peak = (uint8_t)((ctx->prev1 > ctx->prev2) && (ctx->prev1 >= value));

    if (global_index < ctx->warmup_samples) {
        if (is_peak != 0U) {
            ctx->noise_level = 0.125f * candidate_val + 0.875f * ctx->noise_level;
        }
        if (global_index == (uint32_t)(ctx->warmup_samples - 1U)) {
            ctx->signal_level = 0.35f * candidate_val;
            ctx->threshold = ctx->noise_level + 0.25f * (ctx->signal_level - ctx->noise_level);
        }
    } else if (is_peak != 0U) {
        if ((candidate_val > ctx->threshold) &&
            ((int32_t)candidate_idx - ctx->last_peak_index > (int32_t)ctx->refractory_samples)) {
            uint32_t flag_idx = candidate_idx - frame_start;
            ctx->signal_level = 0.125f * candidate_val + 0.875f * ctx->signal_level;
            if (ctx->last_peak_index > 0) {
                uint16_t rr = (uint16_t)(candidate_idx - (uint32_t)ctx->last_peak_index);
                ctx->rr_history[ctx->rr_cursor] = rr;
                if (ctx->rr_count < ECG_ANC_RR_HISTORY_LEN) {
                    ctx->rr_count++;
                }
                ctx->rr_cursor = (uint16_t)((ctx->rr_cursor + 1U) % ECG_ANC_RR_HISTORY_LEN);
                ctx->latest_hr_bpm = 60.0f * (float32_t)ECG_ANC_FS / rr_mean(ctx);
            }
            ctx->last_peak_index = (int32_t)candidate_idx;
            if (flag_idx < ECG_ANC_FRAME_LEN) {
                ctx->beat_flags[flag_idx] = 1U;
                ctx->beat_count++;
            }
        } else {
            ctx->noise_level = 0.125f * candidate_val + 0.875f * ctx->noise_level;
        }
        ctx->threshold = ctx->noise_level + 0.25f * (ctx->signal_level - ctx->noise_level);
    }

    ctx->prev2 = ctx->prev1;
    ctx->prev1 = value;
}


void ecg_anc_qrs_pipeline_init(ecg_anc_qrs_pipeline_t *ctx) {
    static const float32_t k_bandpass[ECG_ANC_BIQUAD_STAGES * 5U] = {
        0.006765413f, 0.013530827f, 0.006765413f, 1.791933894f, -0.841222048f,
        1.000000000f, -2.000000000f, 1.000000000f, 1.919372559f, -0.928744674f,
    };
    static const float32_t k_deriv[ECG_ANC_DERIV_TAPS] = {-45.0f, -90.0f, 0.0f, 90.0f, 45.0f};
    uint32_t i;
    memset(ctx, 0, sizeof(*ctx));
    memcpy(ctx->bandpass_coeffs, k_bandpass, sizeof(k_bandpass));
    memcpy(ctx->deriv_coeffs, k_deriv, sizeof(k_deriv));
    for (i = 0U; i < ECG_ANC_MWI_TAPS; ++i) {
        ctx->mwi_coeffs[i] = 1.0f / (float32_t)ECG_ANC_MWI_TAPS;
    }
    arm_biquad_cascade_df2T_init_f32(&ctx->bandpass, ECG_ANC_BIQUAD_STAGES, ctx->bandpass_coeffs, ctx->bandpass_state);
    arm_fir_init_f32(&ctx->deriv_fir, ECG_ANC_DERIV_TAPS, ctx->deriv_coeffs, ctx->deriv_state, ECG_ANC_FRAME_LEN);
    arm_fir_init_f32(&ctx->mwi_fir, ECG_ANC_MWI_TAPS, ctx->mwi_coeffs, ctx->mwi_state, ECG_ANC_FRAME_LEN);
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
    memset(ctx->beat_flags, 0, sizeof(ctx->beat_flags));
    ctx->beat_count = 0U;

    q15_to_float(primary_q15, ctx->primary_norm, ECG_ANC_FRAME_LEN);
    q15_to_float(reference_q15, ctx->reference_norm, ECG_ANC_FRAME_LEN);
    anc_process(ctx);
    arm_biquad_cascade_df2T_f32(&ctx->bandpass, ctx->denoised, ctx->bandpassed, ECG_ANC_FRAME_LEN);
    arm_fir_f32(&ctx->deriv_fir, ctx->bandpassed, ctx->derivative, ECG_ANC_FRAME_LEN);
    square_frame(ctx->derivative, ctx->squared, ECG_ANC_FRAME_LEN);
    arm_fir_f32(&ctx->mwi_fir, ctx->squared, ctx->integrated, ECG_ANC_FRAME_LEN);

    for (i = 0U; i < ECG_ANC_FRAME_LEN; ++i) {
        update_detector(ctx, ctx->integrated[i], ctx->sample_index + i, frame_start);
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
