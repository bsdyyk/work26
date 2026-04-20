/*
 * STM32F407 GCC/TDOA demo skeleton
 *
 * 输入：
 * - 两路同步 Q15 帧
 *
 * 处理：
 * - 转换为 float
 * - 执行互相关或 GCC-PHAT
 * - 查找峰值滞后
 *
 * 输出：
 * - 每帧时延估计 delay_samples
 */

#include "arm_math.h"
#include <stdint.h>

#define GCC_FRAME_LEN  1024U
#define GCC_MAX_DELAY  48U

static float32_t g_x[GCC_FRAME_LEN];
static float32_t g_y[GCC_FRAME_LEN];
static float32_t g_corr[(GCC_FRAME_LEN * 2U) - 1U];

static void q15_to_float(const int16_t *src, float32_t *dst, uint32_t len) {
    uint32_t i;
    for (i = 0U; i < len; ++i) {
        dst[i] = (float32_t)src[i] / 32768.0f;
    }
}

int16_t GCC_EstimateDelayQ15(const int16_t *x_q15, const int16_t *y_q15) {
    uint32_t i;
    uint32_t best_idx = 0U;
    float32_t best_val;
    int16_t delay;

    q15_to_float(x_q15, g_x, GCC_FRAME_LEN);
    q15_to_float(y_q15, g_y, GCC_FRAME_LEN);
    arm_correlate_f32(g_x, GCC_FRAME_LEN, g_y, GCC_FRAME_LEN, g_corr);

    best_val = g_corr[0];
    for (i = 1U; i < (GCC_FRAME_LEN * 2U - 1U); ++i) {
        if (g_corr[i] > best_val) {
            best_val = g_corr[i];
            best_idx = i;
        }
    }
    delay = (int16_t)best_idx - (int16_t)(GCC_FRAME_LEN - 1U);
    return delay;
}
