/*
 * STM32F407 ANC / NLMS demo skeleton
 *
 * 输入：
 * - 0x55AA + frame_id + payload_len + [primary_q15, reference_q15] * FRAME_LEN + crc16
 *
 * 处理：
 * - Q15 转 float
 * - 逐样本执行 NLMS
 * - 输出增强信号 error[n]
 *
 * 输出：
 * - 0xA55A + frame_id + payload_len + enhanced_q15[FRAME_LEN] + crc16
 */

#include "arm_math.h"
#include <stdint.h>
#include <string.h>

#define ANC_FRAME_LEN     256U
#define ANC_FILTER_LEN    48U

static float32_t g_weights[ANC_FILTER_LEN];
static float32_t g_ref_buf[ANC_FILTER_LEN];
static float32_t g_primary[ANC_FRAME_LEN];
static float32_t g_reference[ANC_FRAME_LEN];
static float32_t g_enhanced[ANC_FRAME_LEN];

static void q15_to_float(const int16_t *src, float32_t *dst, uint32_t len) {
    uint32_t i;
    for (i = 0U; i < len; ++i) {
        dst[i] = (float32_t)src[i] / 32768.0f;
    }
}

static int16_t float_to_q15(float32_t x) {
    if (x > 1.0f) x = 1.0f;
    if (x < -1.0f) x = -1.0f;
    return (int16_t)(x * 32767.0f);
}

void ANC_ProcessFrameQ15(const int16_t *primary_q15, const int16_t *reference_q15, int16_t *enhanced_q15) {
    uint32_t i;
    uint32_t k;
    q15_to_float(primary_q15, g_primary, ANC_FRAME_LEN);
    q15_to_float(reference_q15, g_reference, ANC_FRAME_LEN);

    for (i = 0U; i < ANC_FRAME_LEN; ++i) {
        float32_t y = 0.0f;
        float32_t e;
        float32_t norm = 1e-6f;
        for (k = ANC_FILTER_LEN - 1U; k > 0U; --k) {
            g_ref_buf[k] = g_ref_buf[k - 1U];
        }
        g_ref_buf[0] = g_reference[i];
        for (k = 0U; k < ANC_FILTER_LEN; ++k) {
            y += g_weights[k] * g_ref_buf[k];
            norm += g_ref_buf[k] * g_ref_buf[k];
        }
        e = g_primary[i] - y;
        for (k = 0U; k < ANC_FILTER_LEN; ++k) {
            g_weights[k] += (0.8f / norm) * e * g_ref_buf[k];
        }
        g_enhanced[i] = e;
        enhanced_q15[i] = float_to_q15(e);
    }
}
