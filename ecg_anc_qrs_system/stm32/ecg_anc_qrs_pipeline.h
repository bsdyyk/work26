#ifndef ECG_ANC_QRS_PIPELINE_H
#define ECG_ANC_QRS_PIPELINE_H

#include "arm_math.h"
#include <stdint.h>

#define ECG_ANC_FS                360U
#define ECG_ANC_FRAME_LEN         64U
#define ECG_ANC_FILTER_LEN        32U
#define ECG_ANC_BIQUAD_STAGES     2U
#define ECG_ANC_DERIV_TAPS        5U
#define ECG_ANC_MWI_TAPS          54U
#define ECG_ANC_RR_HISTORY_LEN    8U

typedef struct {
    float32_t primary_norm[ECG_ANC_FRAME_LEN];
    float32_t reference_norm[ECG_ANC_FRAME_LEN];
    float32_t denoised[ECG_ANC_FRAME_LEN];
    float32_t bandpassed[ECG_ANC_FRAME_LEN];
    float32_t derivative[ECG_ANC_FRAME_LEN];
    float32_t squared[ECG_ANC_FRAME_LEN];
    float32_t integrated[ECG_ANC_FRAME_LEN];
    uint8_t beat_flags[ECG_ANC_FRAME_LEN];

    float32_t anc_weights[ECG_ANC_FILTER_LEN];
    float32_t anc_ref_buf[ECG_ANC_FILTER_LEN];

    float32_t bandpass_coeffs[ECG_ANC_BIQUAD_STAGES * 5U];
    float32_t bandpass_state[ECG_ANC_BIQUAD_STAGES * 2U];
    float32_t deriv_coeffs[ECG_ANC_DERIV_TAPS];
    float32_t deriv_state[ECG_ANC_FRAME_LEN + ECG_ANC_DERIV_TAPS - 1U];
    float32_t mwi_coeffs[ECG_ANC_MWI_TAPS];
    float32_t mwi_state[ECG_ANC_FRAME_LEN + ECG_ANC_MWI_TAPS - 1U];

    arm_biquad_cascade_df2T_instance_f32 bandpass;
    arm_fir_instance_f32 deriv_fir;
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
    uint16_t rr_history[ECG_ANC_RR_HISTORY_LEN];
    uint16_t rr_count;
    uint16_t rr_cursor;
    uint16_t beat_count;
} ecg_anc_qrs_pipeline_t;

void ecg_anc_qrs_pipeline_init(ecg_anc_qrs_pipeline_t *ctx);
void ecg_anc_qrs_process_q15_frame(
    ecg_anc_qrs_pipeline_t *ctx,
    const int16_t *primary_q15,
    const int16_t *reference_q15
);
const float32_t *ecg_anc_qrs_get_denoised(const ecg_anc_qrs_pipeline_t *ctx);
const uint8_t *ecg_anc_qrs_get_beat_flags(const ecg_anc_qrs_pipeline_t *ctx);
uint16_t ecg_anc_qrs_get_beat_count(const ecg_anc_qrs_pipeline_t *ctx);
float32_t ecg_anc_qrs_get_latest_hr_bpm(const ecg_anc_qrs_pipeline_t *ctx);

#endif
