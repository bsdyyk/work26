/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : ecg_anc_main.c
  * @brief          : STM32F407 ECG + ANC + QRS 检测主程序 (v2 改进版)
  *
  * 改进说明 (相对 v1):
  * 1. UART 解析: 游标扫描替代逐字节 memmove，避免 O(N^2)
  * 2. DMA 发送: 双缓冲机制，避免丢帧
  * 3. Q15 编码: 统一使用 32768 缩放因子
  * 4. 结果帧: 增加 valid_samples 字段
  * 5. 丢帧计数: 可通过统计查看
  *
  * 输入协议:
  * - 0x55AA + frame_id + payload_len + stereo_q15[64 x 2] + crc16
  * - stereo 顺序: primary_0, reference_0, primary_1, reference_1, ...
  *
  * 输出协议:
  * - 0xA55A + frame_id + payload_len + beat_count + latest_hr_bpm
  *   + valid_samples + denoised_q15[64] + beat_flags[64] + crc16
  ******************************************************************************
  */
/* USER CODE END Header */

#include "main.h"
#include "dma.h"
#include "gpio.h"
#include "usart.h"

/* USER CODE BEGIN Includes */
#include "ecg_anc_qrs_pipeline.h"
#include <string.h>
/* USER CODE END Includes */

/* USER CODE BEGIN PD */
#define ECG_ANC_INPUT_SYNC_WORD          0x55AAU
#define ECG_ANC_RESULT_SYNC_WORD         0xA55AU
#define ECG_ANC_UART_RX_DMA_BUFFER_SIZE  512U
#define ECG_ANC_UART_HEADER_SIZE         6U      /* sync(2) + frame_id(2) + payload_len(2) */
#define ECG_ANC_UART_CRC_SIZE            2U
#define ECG_ANC_INPUT_PAYLOAD_BYTES      (ECG_ANC_FRAME_LEN * 2U * sizeof(int16_t))  /* 256 */
/* 结果 payload: beat_count(2) + hr(4) + valid(1) + denoised(128) + flags(64) = 199 */
#define ECG_ANC_RESULT_PAYLOAD_BYTES     (2U + 4U + 1U + (ECG_ANC_FRAME_LEN * 2U) + ECG_ANC_FRAME_LEN)
#define ECG_ANC_MAX_PACKET               (ECG_ANC_UART_HEADER_SIZE + ECG_ANC_INPUT_PAYLOAD_BYTES + ECG_ANC_UART_CRC_SIZE)
#define ECG_ANC_TX_BUF_SIZE              512U
#define ECG_ANC_TX_BUF_COUNT             2U      /* 双缓冲 */
/* USER CODE END PD */

/* USER CODE BEGIN PV */
static ecg_anc_qrs_pipeline_t g_pipeline;

/* 接收缓冲区 */
static uint8_t g_rx_dma_buffer[ECG_ANC_UART_RX_DMA_BUFFER_SIZE];
static uint8_t g_rx_accum_buffer[ECG_ANC_MAX_PACKET * 2U];
static uint16_t g_rx_accum_len = 0U;

/* 发送双缓冲 */
static uint8_t g_tx_buffer[ECG_ANC_TX_BUF_COUNT][ECG_ANC_TX_BUF_SIZE];
static uint8_t g_tx_active = 0U;          /* 当前正在 DMA 发送的缓冲区索引 */
static volatile uint8_t g_tx_busy = 0U;   /* DMA 发送状态标志 */
static uint32_t g_tx_drop_count = 0U;     /* 丢帧统计 */

/* 帧处理暂存 */
static int16_t g_primary_q15[ECG_ANC_FRAME_LEN];
static int16_t g_reference_q15[ECG_ANC_FRAME_LEN];
/* USER CODE END PV */

void SystemClock_Config(void);

/* USER CODE BEGIN PFP */
static void App_Init(void);
static void StartRxDma(void);
static void ProcessBytes(const uint8_t *data, uint16_t length);
static void ParseAccumulator(void);
static void HandlePacket(uint16_t frame_id, const uint8_t *payload, uint16_t payload_len);
static void SendResult(uint16_t frame_id);
static uint16_t ReadLeU16(const uint8_t *src);
static int16_t ReadLeS16(const uint8_t *src);
static void WriteLeU16(uint8_t *dst, uint16_t value);
static void WriteLeFloat(uint8_t *dst, float32_t value);
static uint16_t Crc16Ccitt(const uint8_t *data, uint32_t length);
static int16_t FloatToQ15(float32_t x);
static uint16_t FindSyncWord(const uint8_t *buf, uint16_t len, uint16_t sync);
/* USER CODE END PFP */

/* USER CODE BEGIN 0 */

/* ---------- 字节序工具 ---------- */

static uint16_t ReadLeU16(const uint8_t *src) {
    return (uint16_t)((uint16_t)src[0] | ((uint16_t)src[1] << 8));
}

static int16_t ReadLeS16(const uint8_t *src) {
    return (int16_t)ReadLeU16(src);
}

static void WriteLeU16(uint8_t *dst, uint16_t value) {
    dst[0] = (uint8_t)(value & 0xFFU);
    dst[1] = (uint8_t)((value >> 8) & 0xFFU);
}

static void WriteLeFloat(uint8_t *dst, float32_t value) {
    memcpy(dst, &value, sizeof(value));
}

/* ---------- CRC-16-CCITT ---------- */

static uint16_t Crc16Ccitt(const uint8_t *data, uint32_t length) {
    uint16_t crc = 0xFFFFU;
    uint32_t i;
    uint32_t bit;
    for (i = 0U; i < length; ++i) {
        crc ^= (uint16_t)data[i] << 8;
        for (bit = 0U; bit < 8U; ++bit) {
            if ((crc & 0x8000U) != 0U) {
                crc = (uint16_t)((crc << 1U) ^ 0x1021U);
            } else {
                crc <<= 1U;
            }
        }
    }
    return crc;
}

/* ---------- Q15 编码 (修复: 使用 32768) ---------- */

/**
 * float32 → Q15 转换。
 * 编码公式: clip(x, -1, 1) * 32768，结果裁剪到 [-32768, 32767]
 * 与 Python 端 float_to_q15 一致。
 */
static int16_t FloatToQ15(float32_t x) {
    int32_t val;
    if (x > 1.0f) {
        x = 1.0f;
    } else if (x < -1.0f) {
        x = -1.0f;
    }
    val = (int32_t)(x * 32768.0f);
    if (val > 32767) {
        val = 32767;
    } else if (val < -32768) {
        val = -32768;
    }
    return (int16_t)val;
}

/* ---------- 同步字搜索 (优化: 不再逐字节 memmove) ---------- */

/**
 * 在缓冲区中搜索同步字位置。
 * @return 同步字起始偏移，或 len 表示未找到。
 */
static uint16_t FindSyncWord(const uint8_t *buf, uint16_t len, uint16_t sync) {
    uint16_t i;
    uint8_t lo = (uint8_t)(sync & 0xFFU);
    uint8_t hi = (uint8_t)((sync >> 8) & 0xFFU);
    if (len < 2U) {
        return len;
    }
    for (i = 0U; i <= len - 2U; ++i) {
        if (buf[i] == lo && buf[i + 1U] == hi) {
            return i;
        }
    }
    return len;
}

/* ---------- 初始化 ---------- */

static void App_Init(void) {
    ecg_anc_qrs_pipeline_init(&g_pipeline);
    g_tx_active = 0U;
    g_tx_busy = 0U;
    g_tx_drop_count = 0U;
    StartRxDma();
}

static void StartRxDma(void) {
    if (HAL_UARTEx_ReceiveToIdle_DMA(&huart1, g_rx_dma_buffer,
                                      ECG_ANC_UART_RX_DMA_BUFFER_SIZE) != HAL_OK) {
        Error_Handler();
    }
    if (huart1.hdmarx != NULL) {
        __HAL_DMA_DISABLE_IT(huart1.hdmarx, DMA_IT_HT);
    }
}

/* ---------- 接收处理 ---------- */

static void ProcessBytes(const uint8_t *data, uint16_t length) {
    if ((data == NULL) || (length == 0U)) {
        return;
    }
    /* 防溢出 */
    if ((uint32_t)g_rx_accum_len + length > sizeof(g_rx_accum_buffer)) {
        g_rx_accum_len = 0U;
    }
    memcpy(&g_rx_accum_buffer[g_rx_accum_len], data, length);
    g_rx_accum_len = (uint16_t)(g_rx_accum_len + length);
    ParseAccumulator();
}

/**
 * 解析累积缓冲区中的帧。
 *
 * 改进: 使用 FindSyncWord 定位同步字后批量跳转，
 * 仅在成功解包后做一次 memmove，避免 O(N^2)。
 */
static void ParseAccumulator(void) {
    uint16_t pos = 0U;

    while (pos + ECG_ANC_UART_HEADER_SIZE <= g_rx_accum_len) {
        uint16_t sync_pos;
        uint16_t sync_word;
        uint16_t frame_id;
        uint16_t payload_len;
        uint16_t packet_size;
        uint16_t crc_recv;
        uint16_t crc_calc;

        /* 1. 搜索同步字 */
        sync_pos = FindSyncWord(&g_rx_accum_buffer[pos],
                                (uint16_t)(g_rx_accum_len - pos),
                                ECG_ANC_INPUT_SYNC_WORD);
        if (sync_pos >= (uint16_t)(g_rx_accum_len - pos)) {
            /* 未找到同步字，丢弃已扫描部分 */
            pos = g_rx_accum_len;
            break;
        }
        pos += sync_pos;

        /* 2. 检查是否有完整帧头 */
        if (pos + ECG_ANC_UART_HEADER_SIZE > g_rx_accum_len) {
            break;
        }

        sync_word = ReadLeU16(&g_rx_accum_buffer[pos]);
        frame_id = ReadLeU16(&g_rx_accum_buffer[pos + 2U]);
        payload_len = ReadLeU16(&g_rx_accum_buffer[pos + 4U]);

        /* 3. 校验 payload 大小 */
        if (payload_len != ECG_ANC_INPUT_PAYLOAD_BYTES) {
            pos += 1U;  /* 跳过本字节继续搜索 */
            continue;
        }

        packet_size = (uint16_t)(ECG_ANC_UART_HEADER_SIZE + payload_len
                                 + ECG_ANC_UART_CRC_SIZE);

        /* 4. 检查是否有完整帧 */
        if (pos + packet_size > g_rx_accum_len) {
            break;  /* 数据不足，等待更多数据 */
        }

        /* 5. CRC 校验 */
        crc_recv = ReadLeU16(&g_rx_accum_buffer[pos + ECG_ANC_UART_HEADER_SIZE
                                                + payload_len]);
        crc_calc = Crc16Ccitt(&g_rx_accum_buffer[pos],
                              ECG_ANC_UART_HEADER_SIZE + payload_len);
        if (crc_recv != crc_calc) {
            pos += 1U;  /* CRC 错误，跳过继续搜索 */
            continue;
        }

        /* 6. 处理帧 */
        HandlePacket(frame_id,
                    &g_rx_accum_buffer[pos + ECG_ANC_UART_HEADER_SIZE],
                    payload_len);
        pos += packet_size;
    }

    /* 移除已处理的数据 (只做一次 memmove) */
    if (pos > 0U && pos < g_rx_accum_len) {
        memmove(&g_rx_accum_buffer[0],
                &g_rx_accum_buffer[pos],
                g_rx_accum_len - pos);
        g_rx_accum_len -= pos;
    } else if (pos >= g_rx_accum_len) {
        g_rx_accum_len = 0U;
    }
}

/* ---------- 帧处理 ---------- */

static void HandlePacket(uint16_t frame_id, const uint8_t *payload,
                         uint16_t payload_len) {
    uint32_t i;
    if (payload_len != ECG_ANC_INPUT_PAYLOAD_BYTES) {
        return;
    }
    /* 解交织 stereo Q15: [pri_0, ref_0, pri_1, ref_1, ...] */
    for (i = 0U; i < ECG_ANC_FRAME_LEN; ++i) {
        g_primary_q15[i] = ReadLeS16(&payload[i * 4U]);
        g_reference_q15[i] = ReadLeS16(&payload[i * 4U + 2U]);
    }
    ecg_anc_qrs_process_q15_frame(&g_pipeline, g_primary_q15, g_reference_q15);
    SendResult(frame_id);
}

/* ---------- 发送结果 (双缓冲) ---------- */

static void SendResult(uint16_t frame_id) {
    const float32_t *denoised = ecg_anc_qrs_get_denoised(&g_pipeline);
    const uint8_t *beat_flags = ecg_anc_qrs_get_beat_flags(&g_pipeline);
    uint16_t beat_count = ecg_anc_qrs_get_beat_count(&g_pipeline);
    float32_t latest_hr = ecg_anc_qrs_get_latest_hr_bpm(&g_pipeline);
    uint8_t *tx_buf;
    uint16_t idx = 0U;
    uint16_t crc;
    uint32_t i;

    /*
     * 双缓冲策略:
     *   tx_active 是当前正在 DMA 发送的缓冲索引；
     *   备用缓冲 (1 - tx_active) 用于本帧组帧。
     *   若上一发送尚未完成 (g_tx_busy != 0)，先组帧到备用缓冲，
     *   然后短忙等 TxCplt；超时则丢帧并计数。
     */
    tx_buf = g_tx_buffer[1U - g_tx_active];

    /* 构造结果帧 */
    WriteLeU16(&tx_buf[idx], ECG_ANC_RESULT_SYNC_WORD);
    idx += 2U;
    WriteLeU16(&tx_buf[idx], frame_id);
    idx += 2U;
    WriteLeU16(&tx_buf[idx], ECG_ANC_RESULT_PAYLOAD_BYTES);
    idx += 2U;
    WriteLeU16(&tx_buf[idx], beat_count);
    idx += 2U;
    WriteLeFloat(&tx_buf[idx], latest_hr);
    idx += 4U;
    /* valid_samples: 通常为 FRAME_LEN (末帧由 PC 端按 input_meta 处理) */
    tx_buf[idx] = (uint8_t)ECG_ANC_FRAME_LEN;
    idx += 1U;
    for (i = 0U; i < ECG_ANC_FRAME_LEN; ++i) {
        WriteLeU16(&tx_buf[idx], (uint16_t)FloatToQ15(denoised[i]));
        idx += 2U;
    }
    memcpy(&tx_buf[idx], beat_flags, ECG_ANC_FRAME_LEN);
    idx += ECG_ANC_FRAME_LEN;
    crc = Crc16Ccitt(tx_buf, idx);
    WriteLeU16(&tx_buf[idx], crc);
    idx += 2U;

    /* 等待上一次发送完成（短忙等，正常情况下 < 一帧处理时间） */
    if (g_tx_busy != 0U) {
        uint32_t timeout = 100000U;
        while ((g_tx_busy != 0U) && (timeout > 0U)) {
            --timeout;
        }
        if (g_tx_busy != 0U) {
            /* 超时，丢帧并计数（仅在此处累加） */
            g_tx_drop_count++;
            return;
        }
    }

    /* 发起 DMA 发送 */
    g_tx_active = (uint8_t)(1U - g_tx_active);
    g_tx_busy = 1U;
    if (HAL_UART_Transmit_DMA(&huart1, tx_buf, idx) != HAL_OK) {
        g_tx_busy = 0U;
        g_tx_drop_count++;
    }
}

/* USER CODE END 0 */

/* ---------- main ---------- */

int main(void)
{
    HAL_Init();
    SystemClock_Config();
    MX_GPIO_Init();
    MX_DMA_Init();
    MX_USART1_UART_Init();
    App_Init();

    while (1)
    {
        /* 主循环：处理在中断回调中完成 */
    }
}

/* ---------- UART 中断回调 ---------- */

void HAL_UARTEx_RxEventCallback(UART_HandleTypeDef *huart, uint16_t Size) {
    if (huart->Instance == USART1) {
        ProcessBytes(g_rx_dma_buffer, Size);
        StartRxDma();
    }
}

void HAL_UART_TxCpltCallback(UART_HandleTypeDef *huart) {
    if (huart->Instance == USART1) {
        g_tx_busy = 0U;
    }
}

void HAL_UART_ErrorCallback(UART_HandleTypeDef *huart) {
    if (huart->Instance == USART1) {
        g_tx_busy = 0U;
        g_rx_accum_len = 0U;  /* 错误时清空接收缓冲 */
        StartRxDma();
    }
}

/* ---------- 系统时钟配置 (由 CubeMX 生成) ---------- */

void SystemClock_Config(void)
{
    /*
     * 推荐配置:
     * - HSE: 8 MHz 晶振
     * - PLL: PLLM=8, PLLN=336, PLLP=2, PLLQ=7 → SYSCLK=168 MHz
     * - AHB=168 MHz, APB1=42 MHz, APB2=84 MHz
     * - 开启 FPU (Cortex-M4F 单精度硬件浮点)
     *
     * 请使用 STM32CubeMX 生成完整实现并替换此函数。
     */
}

void Error_Handler(void)
{
    __disable_irq();
    while (1)
    {
    }
}
