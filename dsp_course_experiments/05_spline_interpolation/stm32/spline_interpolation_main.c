/*
 * STM32F407 spline interpolation demo skeleton
 *
 * 输入：
 * - 低采样率 Q15 节点序列
 *
 * 处理：
 * - 使用 CMSIS-DSP spline 接口做三次样条插值
 * - 输出恢复后的高采样率序列
 */

#include "arm_math.h"
#include <stdint.h>

#define SPLINE_NODE_COUNT   64U
#define SPLINE_OUTPUT_COUNT 256U

static float32_t g_x[SPLINE_NODE_COUNT];
static float32_t g_y[SPLINE_NODE_COUNT];
static float32_t g_out_x[SPLINE_OUTPUT_COUNT];
static float32_t g_out_y[SPLINE_OUTPUT_COUNT];
static float32_t g_coeffs[SPLINE_NODE_COUNT];

void SPLINE_InitAxis(void) {
    uint32_t i;
    for (i = 0U; i < SPLINE_NODE_COUNT; ++i) {
        g_x[i] = (float32_t)i;
    }
    for (i = 0U; i < SPLINE_OUTPUT_COUNT; ++i) {
        g_out_x[i] = ((float32_t)i * (float32_t)(SPLINE_NODE_COUNT - 1U)) / (float32_t)(SPLINE_OUTPUT_COUNT - 1U);
    }
}

void SPLINE_ReconstructQ15(const int16_t *nodes_q15, float32_t *out) {
    arm_spline_instance_f32 spline;
    uint32_t i;
    for (i = 0U; i < SPLINE_NODE_COUNT; ++i) {
        g_y[i] = (float32_t)nodes_q15[i] / 32768.0f;
    }
    arm_spline_init_f32(&spline, ARM_SPLINE_NATURAL, g_x, g_y, SPLINE_NODE_COUNT, g_coeffs);
    arm_spline_f32(&spline, g_out_x, out, SPLINE_OUTPUT_COUNT);
}
