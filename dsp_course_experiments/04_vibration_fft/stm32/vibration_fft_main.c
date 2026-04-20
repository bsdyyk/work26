/*
 * STM32F407 vibration FFT demo skeleton
 *
 * 输入：
 * - 单通道振动 Q15 帧
 *
 * 处理：
 * - 窗函数
 * - RFFT
 * - 故障频带与轴频带能量统计
 * - 根据能量比进行阈值判决
 */

#include "arm_math.h"
#include <stdint.h>

#define VIB_FRAME_LEN 1024U

static float32_t g_input[VIB_FRAME_LEN];
static float32_t g_window[VIB_FRAME_LEN];
static float32_t g_fft_out[VIB_FRAME_LEN];

static void init_hann_window(void) {
    uint32_t i;
    for (i = 0U; i < VIB_FRAME_LEN; ++i) {
        g_window[i] = 0.5f - 0.5f * arm_cos_f32((2.0f * PI * i) / (VIB_FRAME_LEN - 1U));
    }
}

uint8_t VIB_ClassifyQ15Frame(const int16_t *frame_q15) {
    arm_rfft_fast_instance_f32 fft;
    uint32_t i;
    float32_t shaft_energy = 0.0f;
    float32_t fault_energy = 0.0f;
    arm_rfft_fast_init_f32(&fft, VIB_FRAME_LEN);
    for (i = 0U; i < VIB_FRAME_LEN; ++i) {
        g_input[i] = ((float32_t)frame_q15[i] / 32768.0f) * g_window[i];
    }
    arm_rfft_fast_f32(&fft, g_input, g_fft_out, 0U);
    for (i = 0U; i < VIB_FRAME_LEN / 2U; ++i) {
        float32_t freq = ((float32_t)i * 2048.0f) / (float32_t)VIB_FRAME_LEN;
        float32_t re = g_fft_out[2U * i];
        float32_t im = g_fft_out[2U * i + 1U];
        float32_t p = re * re + im * im;
        if (freq >= 20.0f && freq <= 40.0f) shaft_energy += p;
        if (freq >= 90.0f && freq <= 150.0f) fault_energy += p;
    }
    return (fault_energy / (shaft_energy + 1e-6f) > 0.10f) ? 1U : 0U;
}
