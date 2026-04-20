#ifndef CMSIS_DSP_PIPELINE_H
#define CMSIS_DSP_PIPELINE_H

#include "arm_math.h"
#include <stdint.h>

#define DSP_CHANNEL_COUNT 2U
#define DSP_FRAME_LEN 256U
#define DSP_FIR_TAPS 16U

typedef struct {
    float32_t fir_coeffs[DSP_FIR_TAPS];
    float32_t fir_state_ch1[DSP_FRAME_LEN + DSP_FIR_TAPS - 1U];
    float32_t fir_state_ch2[DSP_FRAME_LEN + DSP_FIR_TAPS - 1U];
    float32_t window[DSP_FRAME_LEN];

    float32_t ch1[DSP_FRAME_LEN];
    float32_t ch2[DSP_FRAME_LEN];
    float32_t ch1_filtered[DSP_FRAME_LEN];
    float32_t ch2_filtered[DSP_FRAME_LEN];

    float32_t fft_in_ch1[DSP_FRAME_LEN];
    float32_t fft_in_ch2[DSP_FRAME_LEN];
    float32_t fft_out_ch1[DSP_FRAME_LEN];
    float32_t fft_out_ch2[DSP_FRAME_LEN];
    float32_t mag_ch1[DSP_FRAME_LEN / 2U];
    float32_t mag_ch2[DSP_FRAME_LEN / 2U];

    float32_t matrix_x_data[DSP_CHANNEL_COUNT * DSP_FRAME_LEN];
    float32_t matrix_xt_data[DSP_FRAME_LEN * DSP_CHANNEL_COUNT];
    float32_t covariance_data[DSP_CHANNEL_COUNT * DSP_CHANNEL_COUNT];
    float32_t separation_data[DSP_CHANNEL_COUNT * DSP_CHANNEL_COUNT];
    float32_t separated_data[DSP_CHANNEL_COUNT * DSP_FRAME_LEN];

    arm_fir_instance_f32 fir_ch1;
    arm_fir_instance_f32 fir_ch2;
    arm_rfft_fast_instance_f32 rfft;
    arm_matrix_instance_f32 matrix_x;
    arm_matrix_instance_f32 matrix_xt;
    arm_matrix_instance_f32 matrix_covariance;
    arm_matrix_instance_f32 matrix_separation;
    arm_matrix_instance_f32 matrix_output;
} dsp_pipeline_t;

void dsp_pipeline_init(dsp_pipeline_t *ctx);
void dsp_pipeline_set_separation_matrix(dsp_pipeline_t *ctx, const float32_t *matrix_2x2);
void dsp_load_interleaved_frame_f32(dsp_pipeline_t *ctx, const float32_t *interleaved, uint32_t sample_count);
void dsp_load_interleaved_frame_q15(dsp_pipeline_t *ctx, const int16_t *interleaved, uint32_t sample_count);
void dsp_preprocess_frame(dsp_pipeline_t *ctx);
void dsp_compute_fft_features(dsp_pipeline_t *ctx);
void dsp_compute_covariance(dsp_pipeline_t *ctx);
void dsp_apply_fixed_separation(dsp_pipeline_t *ctx);

const float32_t *dsp_get_covariance(const dsp_pipeline_t *ctx);
const float32_t *dsp_get_separated_output(const dsp_pipeline_t *ctx);
const float32_t *dsp_get_magnitude_ch1(const dsp_pipeline_t *ctx);
const float32_t *dsp_get_magnitude_ch2(const dsp_pipeline_t *ctx);

#endif
