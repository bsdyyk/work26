/*
 * STM32F407 DTMF / Goertzel demo skeleton
 *
 * 输入：
 * - 单通道 Q15 DTMF 音帧
 *
 * 处理：
 * - 对 8 个 DTMF 频点执行 Goertzel
 * - 选择最大行频率与最大列频率
 * - 输出键值
 */

#include <math.h>
#include <stdint.h>

#define DTMF_FRAME_LEN 320U
#define DTMF_FS        8000U

static const float k_row_freqs[4] = {697.0f, 770.0f, 852.0f, 941.0f};
static const float k_col_freqs[4] = {1209.0f, 1336.0f, 1477.0f, 1633.0f};
static const char k_keypad[4][4] = {
    {'1','2','3','A'},
    {'4','5','6','B'},
    {'7','8','9','C'},
    {'*','0','#','D'}
};

static float q15_to_float(int16_t x) {
    return (float)x / 32768.0f;
}

static float goertzel_power(const int16_t *frame, float freq_hz) {
    uint32_t n = DTMF_FRAME_LEN;
    uint32_t i;
    float s0 = 0.0f;
    float s1 = 0.0f;
    float s2 = 0.0f;
    uint32_t k = (uint32_t)(0.5f + ((float)n * freq_hz / (float)DTMF_FS));
    float omega = 2.0f * 3.1415926f * (float)k / (float)n;
    float coeff = 2.0f * cosf(omega);
    for (i = 0U; i < n; ++i) {
        s0 = q15_to_float(frame[i]) + coeff * s1 - s2;
        s2 = s1;
        s1 = s0;
    }
    return s1 * s1 + s2 * s2 - coeff * s1 * s2;
}

char DTMF_DetectKeyQ15(const int16_t *frame) {
    uint32_t i;
    uint32_t row_idx = 0U;
    uint32_t col_idx = 0U;
    float row_best = -1.0f;
    float col_best = -1.0f;
    for (i = 0U; i < 4U; ++i) {
        float p = goertzel_power(frame, k_row_freqs[i]);
        if (p > row_best) { row_best = p; row_idx = i; }
    }
    for (i = 0U; i < 4U; ++i) {
        float p = goertzel_power(frame, k_col_freqs[i]);
        if (p > col_best) { col_best = p; col_idx = i; }
    }
    return k_keypad[row_idx][col_idx];
}
