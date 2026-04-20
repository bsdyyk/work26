#ifndef ECG_PAN_TOMPKINS_PIPELINE_H
#define ECG_PAN_TOMPKINS_PIPELINE_H

#include "arm_math.h"
#include <stdint.h>

#define ECG_SAMPLE_RATE_HZ         360U
#define ECG_FRAME_LEN              64U
#define ECG_BIQUAD_STAGES          2U
#define ECG_DERIVATIVE_TAPS        5U
#define ECG_MWI_TAPS               54U
#define ECG_RR_HISTORY_LEN         8U

typedef struct {
    float32_t input_norm[ECG_FRAME_LEN];
    float32_t bandpassed[ECG_FRAME_LEN];
    float32_t derivative[ECG_FRAME_LEN];
    float32_t squared[ECG_FRAME_LEN];
    float32_t integrated[ECG_FRAME_LEN];
    uint8_t beat_flags[ECG_FRAME_LEN];

    float32_t bandpass_coeffs[ECG_BIQUAD_STAGES * 5U];
    float32_t bandpass_state[ECG_BIQUAD_STAGES * 2U];
    float32_t derivative_coeffs[ECG_DERIVATIVE_TAPS];
    float32_t derivative_state[ECG_FRAME_LEN + ECG_DERIVATIVE_TAPS - 1U];
    float32_t mwi_coeffs[ECG_MWI_TAPS];
    float32_t mwi_state[ECG_FRAME_LEN + ECG_MWI_TAPS - 1U];

    arm_biquad_cascade_df2T_instance_f32 bandpass;
    arm_fir_instance_f32 derivative_fir;
    arm_fir_instance_f32 mwi_fir;

    uint32_t sample_index;
    int32_t last_peak_index;
    float32_t prev2;
    float32_t prev1;
    float32_t signal_level;
    float32_t noise_level;
    float32_t threshold;
    uint16_t refractory_samples;
    uint16_t warmup_samples;
    float32_t latest_hr_bpm;
    uint16_t rr_history[ECG_RR_HISTORY_LEN];
    uint16_t rr_count;
    uint16_t rr_cursor;
    uint16_t beat_count;
} ecg_pipeline_t;

void ecg_pipeline_init(ecg_pipeline_t *ctx);
void ecg_pipeline_process_q15_frame(ecg_pipeline_t *ctx, const int16_t *frame_q15);
const float32_t *ecg_pipeline_get_bandpassed(const ecg_pipeline_t *ctx);
const float32_t *ecg_pipeline_get_integrated(const ecg_pipeline_t *ctx);
const uint8_t *ecg_pipeline_get_beat_flags(const ecg_pipeline_t *ctx);
float32_t ecg_pipeline_get_latest_hr_bpm(const ecg_pipeline_t *ctx);
uint16_t ecg_pipeline_get_beat_count(const ecg_pipeline_t *ctx);

#endif
