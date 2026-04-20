#include "cmsis_dsp_pipeline.h"
#include <stdint.h>
#include <string.h>


static void build_hann_window(float32_t *window, uint32_t len) {
    for (uint32_t i = 0; i < len; ++i) {
        window[i] = 0.5f - 0.5f * arm_cos_f32((2.0f * PI * i) / (len - 1U));
    }
}


void dsp_pipeline_init(dsp_pipeline_t *ctx) {
    static const float32_t k_pre_emphasis[DSP_FIR_TAPS] = {
        0.120f, -0.080f, 0.060f, -0.045f,
        0.035f, -0.020f, 0.010f, 0.000f,
        0.000f, 0.010f, -0.020f, 0.035f,
        -0.045f, 0.060f, -0.080f, 0.120f,
    };
    static const float32_t k_default_separation[4] = {
        1.150f, -0.410f,
        -0.520f, 1.080f,
    };

    memset(ctx, 0, sizeof(*ctx));
    memcpy(ctx->fir_coeffs, k_pre_emphasis, sizeof(k_pre_emphasis));
    memcpy(ctx->separation_data, k_default_separation, sizeof(k_default_separation));

    build_hann_window(ctx->window, DSP_FRAME_LEN);
    arm_fir_init_f32(&ctx->fir_ch1, DSP_FIR_TAPS, ctx->fir_coeffs, ctx->fir_state_ch1, DSP_FRAME_LEN);
    arm_fir_init_f32(&ctx->fir_ch2, DSP_FIR_TAPS, ctx->fir_coeffs, ctx->fir_state_ch2, DSP_FRAME_LEN);
    arm_rfft_fast_init_f32(&ctx->rfft, DSP_FRAME_LEN);

    arm_mat_init_f32(&ctx->matrix_x, DSP_CHANNEL_COUNT, DSP_FRAME_LEN, ctx->matrix_x_data);
    arm_mat_init_f32(&ctx->matrix_xt, DSP_FRAME_LEN, DSP_CHANNEL_COUNT, ctx->matrix_xt_data);
    arm_mat_init_f32(&ctx->matrix_covariance, DSP_CHANNEL_COUNT, DSP_CHANNEL_COUNT, ctx->covariance_data);
    arm_mat_init_f32(&ctx->matrix_separation, DSP_CHANNEL_COUNT, DSP_CHANNEL_COUNT, ctx->separation_data);
    arm_mat_init_f32(&ctx->matrix_output, DSP_CHANNEL_COUNT, DSP_FRAME_LEN, ctx->separated_data);
}


void dsp_pipeline_set_separation_matrix(dsp_pipeline_t *ctx, const float32_t *matrix_2x2) {
    memcpy(ctx->separation_data, matrix_2x2, sizeof(float32_t) * DSP_CHANNEL_COUNT * DSP_CHANNEL_COUNT);
}


void dsp_load_interleaved_frame_f32(
    dsp_pipeline_t *ctx,
    const float32_t *interleaved,
    uint32_t sample_count
) {
    for (uint32_t i = 0; i < sample_count && i < DSP_FRAME_LEN; ++i) {
        ctx->ch1[i] = interleaved[2U * i];
        ctx->ch2[i] = interleaved[2U * i + 1U];
    }
}


void dsp_load_interleaved_frame_q15(
    dsp_pipeline_t *ctx,
    const int16_t *interleaved,
    uint32_t sample_count
) {
    const float32_t scale = 1.0f / 32768.0f;

    for (uint32_t i = 0; i < sample_count && i < DSP_FRAME_LEN; ++i) {
        ctx->ch1[i] = interleaved[2U * i] * scale;
        ctx->ch2[i] = interleaved[2U * i + 1U] * scale;
    }
}


static float32_t mean_value(const float32_t *x, uint32_t len) {
    float32_t acc = 0.0f;
    for (uint32_t i = 0; i < len; ++i) {
        acc += x[i];
    }
    return acc / len;
}


static void remove_dc(float32_t *x, uint32_t len) {
    float32_t mean = mean_value(x, len);
    for (uint32_t i = 0; i < len; ++i) {
        x[i] -= mean;
    }
}


static void apply_window(float32_t *dst, const float32_t *src, const float32_t *window, uint32_t len) {
    for (uint32_t i = 0; i < len; ++i) {
        dst[i] = src[i] * window[i];
    }
}


static void packed_rfft_to_magnitude(
    const float32_t *fft_packed,
    float32_t *magnitude,
    uint32_t fft_len
) {
    magnitude[0] = fabsf(fft_packed[0]);

    for (uint32_t k = 1; k < fft_len / 2U; ++k) {
        float32_t real = fft_packed[2U * k];
        float32_t imag = fft_packed[2U * k + 1U];
        float32_t power = real * real + imag * imag;
        arm_sqrt_f32(power, &magnitude[k]);
    }
}


void dsp_preprocess_frame(dsp_pipeline_t *ctx) {
    remove_dc(ctx->ch1, DSP_FRAME_LEN);
    remove_dc(ctx->ch2, DSP_FRAME_LEN);

    arm_fir_f32(&ctx->fir_ch1, ctx->ch1, ctx->ch1_filtered, DSP_FRAME_LEN);
    arm_fir_f32(&ctx->fir_ch2, ctx->ch2, ctx->ch2_filtered, DSP_FRAME_LEN);

    apply_window(ctx->fft_in_ch1, ctx->ch1_filtered, ctx->window, DSP_FRAME_LEN);
    apply_window(ctx->fft_in_ch2, ctx->ch2_filtered, ctx->window, DSP_FRAME_LEN);
}


void dsp_compute_fft_features(dsp_pipeline_t *ctx) {
    arm_rfft_fast_f32(&ctx->rfft, ctx->fft_in_ch1, ctx->fft_out_ch1, 0U);
    arm_rfft_fast_f32(&ctx->rfft, ctx->fft_in_ch2, ctx->fft_out_ch2, 0U);

    packed_rfft_to_magnitude(ctx->fft_out_ch1, ctx->mag_ch1, DSP_FRAME_LEN);
    packed_rfft_to_magnitude(ctx->fft_out_ch2, ctx->mag_ch2, DSP_FRAME_LEN);
}


static void dsp_build_matrix_x(dsp_pipeline_t *ctx) {
    memcpy(&ctx->matrix_x_data[0], ctx->ch1_filtered, sizeof(float32_t) * DSP_FRAME_LEN);
    memcpy(&ctx->matrix_x_data[DSP_FRAME_LEN], ctx->ch2_filtered, sizeof(float32_t) * DSP_FRAME_LEN);
}


void dsp_compute_covariance(dsp_pipeline_t *ctx) {
    dsp_build_matrix_x(ctx);
    arm_mat_trans_f32(&ctx->matrix_x, &ctx->matrix_xt);
    arm_mat_mult_f32(&ctx->matrix_x, &ctx->matrix_xt, &ctx->matrix_covariance);

    for (uint32_t i = 0; i < DSP_CHANNEL_COUNT * DSP_CHANNEL_COUNT; ++i) {
        ctx->covariance_data[i] /= DSP_FRAME_LEN;
    }
}


void dsp_apply_fixed_separation(dsp_pipeline_t *ctx) {
    dsp_build_matrix_x(ctx);
    arm_mat_mult_f32(&ctx->matrix_separation, &ctx->matrix_x, &ctx->matrix_output);
}


const float32_t *dsp_get_covariance(const dsp_pipeline_t *ctx) {
    return ctx->covariance_data;
}


const float32_t *dsp_get_separated_output(const dsp_pipeline_t *ctx) {
    return ctx->separated_data;
}


const float32_t *dsp_get_magnitude_ch1(const dsp_pipeline_t *ctx) {
    return ctx->mag_ch1;
}


const float32_t *dsp_get_magnitude_ch2(const dsp_pipeline_t *ctx) {
    return ctx->mag_ch2;
}
