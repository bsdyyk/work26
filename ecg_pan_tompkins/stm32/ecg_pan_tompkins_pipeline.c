#include "ecg_pan_tompkins_pipeline.h"
#include <string.h>


static void ecg_pipeline_reset_outputs(ecg_pipeline_t *ctx) {
    memset(ctx->beat_flags, 0, sizeof(ctx->beat_flags));
    ctx->beat_count = 0U;
}


void ecg_pipeline_init(ecg_pipeline_t *ctx) {
    static const float32_t k_bandpass_coeffs[ECG_BIQUAD_STAGES * 5U] = {
        0.006765413f,  0.013530827f,  0.006765413f,  1.791933894f, -0.841222048f,
        1.000000000f, -2.000000000f,  1.000000000f,  1.919372559f, -0.928744674f,
    };
    static const float32_t k_derivative_coeffs[ECG_DERIVATIVE_TAPS] = {
        -45.0f, -90.0f, 0.0f, 90.0f, 45.0f,
    };

    uint32_t i;

    memset(ctx, 0, sizeof(*ctx));
    memcpy(ctx->bandpass_coeffs, k_bandpass_coeffs, sizeof(k_bandpass_coeffs));
    memcpy(ctx->derivative_coeffs, k_derivative_coeffs, sizeof(k_derivative_coeffs));

    for (i = 0U; i < ECG_MWI_TAPS; ++i) {
        ctx->mwi_coeffs[i] = 1.0f / (float32_t)ECG_MWI_TAPS;
    }

    arm_biquad_cascade_df2T_init_f32(
        &ctx->bandpass,
        ECG_BIQUAD_STAGES,
        ctx->bandpass_coeffs,
        ctx->bandpass_state
    );
    arm_fir_init_f32(
        &ctx->derivative_fir,
        ECG_DERIVATIVE_TAPS,
        ctx->derivative_coeffs,
        ctx->derivative_state,
        ECG_FRAME_LEN
    );
    arm_fir_init_f32(
        &ctx->mwi_fir,
        ECG_MWI_TAPS,
        ctx->mwi_coeffs,
        ctx->mwi_state,
        ECG_FRAME_LEN
    );

    ctx->refractory_samples = (uint16_t)(0.2f * (float32_t)ECG_SAMPLE_RATE_HZ);
    ctx->warmup_samples = ECG_SAMPLE_RATE_HZ;
    ctx->last_peak_index = -1000000;
}


static void ecg_convert_q15_to_float(const int16_t *src, float32_t *dst, uint32_t len) {
    const float32_t scale = 1.0f / 32768.0f;
    uint32_t i;
    for (i = 0U; i < len; ++i) {
        dst[i] = (float32_t)src[i] * scale;
    }
}


static void ecg_square_frame(const float32_t *src, float32_t *dst, uint32_t len) {
    uint32_t i;
    for (i = 0U; i < len; ++i) {
        dst[i] = src[i] * src[i];
    }
}


static float32_t ecg_compute_rr_mean(const ecg_pipeline_t *ctx) {
    float32_t sum = 0.0f;
    uint32_t i;
    if (ctx->rr_count == 0U) {
        return 0.0f;
    }
    for (i = 0U; i < ctx->rr_count; ++i) {
        sum += (float32_t)ctx->rr_history[i];
    }
    return sum / (float32_t)ctx->rr_count;
}


static void ecg_update_peak_detector(
    ecg_pipeline_t *ctx,
    float32_t current_value,
    uint32_t current_index,
    uint32_t frame_start
) {
    uint32_t candidate_index;
    float32_t candidate_value;
    uint8_t is_local_peak;

    if (current_index < 2U) {
        ctx->prev2 = ctx->prev1;
        ctx->prev1 = current_value;
        return;
    }

    candidate_index = current_index - 1U;
    candidate_value = ctx->prev1;
    is_local_peak = (uint8_t)((ctx->prev1 > ctx->prev2) && (ctx->prev1 >= current_value));

    if (current_index < ctx->warmup_samples) {
        if (is_local_peak != 0U) {
            ctx->noise_level = 0.125f * candidate_value + 0.875f * ctx->noise_level;
        }
        if (current_index == (uint32_t)(ctx->warmup_samples - 1U)) {
            ctx->signal_level = 0.35f * candidate_value;
            ctx->threshold = ctx->noise_level + 0.25f * (ctx->signal_level - ctx->noise_level);
        }
    } else if (is_local_peak != 0U) {
        if ((candidate_value > ctx->threshold) &&
            ((int32_t)candidate_index - ctx->last_peak_index > (int32_t)ctx->refractory_samples)) {
            uint32_t flag_index = candidate_index - frame_start;
            ctx->signal_level = 0.125f * candidate_value + 0.875f * ctx->signal_level;

            if (ctx->last_peak_index > 0) {
                uint16_t rr = (uint16_t)(candidate_index - (uint32_t)ctx->last_peak_index);
                ctx->rr_history[ctx->rr_cursor] = rr;
                if (ctx->rr_count < ECG_RR_HISTORY_LEN) {
                    ctx->rr_count++;
                }
                ctx->rr_cursor = (uint16_t)((ctx->rr_cursor + 1U) % ECG_RR_HISTORY_LEN);
                ctx->latest_hr_bpm = 60.0f * (float32_t)ECG_SAMPLE_RATE_HZ / ecg_compute_rr_mean(ctx);
            }

            ctx->last_peak_index = (int32_t)candidate_index;
            if (flag_index < ECG_FRAME_LEN) {
                ctx->beat_flags[flag_index] = 1U;
                ctx->beat_count++;
            } else {
                ctx->beat_flags[0] = 1U;
                ctx->beat_count++;
            }
        } else {
            ctx->noise_level = 0.125f * candidate_value + 0.875f * ctx->noise_level;
        }
        ctx->threshold = ctx->noise_level + 0.25f * (ctx->signal_level - ctx->noise_level);
    }

    ctx->prev2 = ctx->prev1;
    ctx->prev1 = current_value;
}


void ecg_pipeline_process_q15_frame(ecg_pipeline_t *ctx, const int16_t *frame_q15) {
    uint32_t i;
    uint32_t frame_start = ctx->sample_index;

    ecg_pipeline_reset_outputs(ctx);
    ecg_convert_q15_to_float(frame_q15, ctx->input_norm, ECG_FRAME_LEN);
    arm_biquad_cascade_df2T_f32(&ctx->bandpass, ctx->input_norm, ctx->bandpassed, ECG_FRAME_LEN);
    arm_fir_f32(&ctx->derivative_fir, ctx->bandpassed, ctx->derivative, ECG_FRAME_LEN);
    ecg_square_frame(ctx->derivative, ctx->squared, ECG_FRAME_LEN);
    arm_fir_f32(&ctx->mwi_fir, ctx->squared, ctx->integrated, ECG_FRAME_LEN);

    for (i = 0U; i < ECG_FRAME_LEN; ++i) {
        ecg_update_peak_detector(ctx, ctx->integrated[i], ctx->sample_index + i, frame_start);
    }
    ctx->sample_index += ECG_FRAME_LEN;
}


const float32_t *ecg_pipeline_get_bandpassed(const ecg_pipeline_t *ctx) {
    return ctx->bandpassed;
}


const float32_t *ecg_pipeline_get_integrated(const ecg_pipeline_t *ctx) {
    return ctx->integrated;
}


const uint8_t *ecg_pipeline_get_beat_flags(const ecg_pipeline_t *ctx) {
    return ctx->beat_flags;
}


float32_t ecg_pipeline_get_latest_hr_bpm(const ecg_pipeline_t *ctx) {
    return ctx->latest_hr_bpm;
}


uint16_t ecg_pipeline_get_beat_count(const ecg_pipeline_t *ctx) {
    return ctx->beat_count;
}
