/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : ecg_anc_main.c
  * @brief          : STM32F407 ECG + ANC + QRS detection demo
  *
  * 输入协议：
  * - 0x55AA + frame_id + payload_len + stereo_q15[64 x 2] + crc16
  * - stereo 顺序：primary_0, reference_0, primary_1, reference_1, ...
  *
  * 输出协议：
  * - 0xA55A + frame_id + payload_len + beat_count + latest_hr_bpm
  *   + denoised_q15[64] + beat_flags[64] + crc16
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
#define ECG_ANC_UART_HEADER_SIZE         6U
#define ECG_ANC_UART_CRC_SIZE            2U
#define ECG_ANC_INPUT_PAYLOAD_BYTES      (ECG_ANC_FRAME_LEN * 2U * sizeof(int16_t))
#define ECG_ANC_RESULT_PAYLOAD_BYTES     (2U + 4U + (ECG_ANC_FRAME_LEN * 2U) + ECG_ANC_FRAME_LEN)
#define ECG_ANC_MAX_PACKET               (ECG_ANC_UART_HEADER_SIZE + ECG_ANC_INPUT_PAYLOAD_BYTES + ECG_ANC_UART_CRC_SIZE)
/* USER CODE END PD */

/* USER CODE BEGIN PV */
static ecg_anc_qrs_pipeline_t g_pipeline;
static uint8_t g_rx_dma_buffer[ECG_ANC_UART_RX_DMA_BUFFER_SIZE];
static uint8_t g_rx_accum_buffer[ECG_ANC_MAX_PACKET * 2U];
static uint16_t g_rx_accum_len = 0U;
static uint8_t g_tx_buffer[512];
static int16_t g_primary_q15[ECG_ANC_FRAME_LEN];
static int16_t g_reference_q15[ECG_ANC_FRAME_LEN];
static volatile uint8_t g_tx_busy = 0U;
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
/* USER CODE END PFP */

/* USER CODE BEGIN 0 */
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

static int16_t FloatToQ15(float32_t x) {
    if (x > 1.0f) {
        x = 1.0f;
    } else if (x < -1.0f) {
        x = -1.0f;
    }
    return (int16_t)(x * 32767.0f);
}

static void App_Init(void) {
    ecg_anc_qrs_pipeline_init(&g_pipeline);
    StartRxDma();
}

static void StartRxDma(void) {
    if (HAL_UARTEx_ReceiveToIdle_DMA(&huart1, g_rx_dma_buffer, ECG_ANC_UART_RX_DMA_BUFFER_SIZE) != HAL_OK) {
        Error_Handler();
    }
    if (huart1.hdmarx != NULL) {
        __HAL_DMA_DISABLE_IT(huart1.hdmarx, DMA_IT_HT);
    }
}

static void ProcessBytes(const uint8_t *data, uint16_t length) {
    if ((data == NULL) || (length == 0U)) {
        return;
    }
    if ((uint32_t)g_rx_accum_len + length > sizeof(g_rx_accum_buffer)) {
        g_rx_accum_len = 0U;
    }
    memcpy(&g_rx_accum_buffer[g_rx_accum_len], data, length);
    g_rx_accum_len = (uint16_t)(g_rx_accum_len + length);
    ParseAccumulator();
}

static void ParseAccumulator(void) {
    while (g_rx_accum_len >= ECG_ANC_UART_HEADER_SIZE) {
        uint16_t sync_word = ReadLeU16(&g_rx_accum_buffer[0]);
        uint16_t frame_id;
        uint16_t payload_len;
        uint16_t packet_size;
        uint16_t crc_recv;
        uint16_t crc_calc;

        if (sync_word != ECG_ANC_INPUT_SYNC_WORD) {
            memmove(&g_rx_accum_buffer[0], &g_rx_accum_buffer[1], g_rx_accum_len - 1U);
            --g_rx_accum_len;
            continue;
        }
        frame_id = ReadLeU16(&g_rx_accum_buffer[2]);
        payload_len = ReadLeU16(&g_rx_accum_buffer[4]);
        if (payload_len != ECG_ANC_INPUT_PAYLOAD_BYTES) {
            memmove(&g_rx_accum_buffer[0], &g_rx_accum_buffer[1], g_rx_accum_len - 1U);
            --g_rx_accum_len;
            continue;
        }
        packet_size = (uint16_t)(ECG_ANC_UART_HEADER_SIZE + payload_len + ECG_ANC_UART_CRC_SIZE);
        if (g_rx_accum_len < packet_size) {
            break;
        }
        crc_recv = ReadLeU16(&g_rx_accum_buffer[ECG_ANC_UART_HEADER_SIZE + payload_len]);
        crc_calc = Crc16Ccitt(&g_rx_accum_buffer[0], ECG_ANC_UART_HEADER_SIZE + payload_len);
        if (crc_recv != crc_calc) {
            memmove(&g_rx_accum_buffer[0], &g_rx_accum_buffer[1], g_rx_accum_len - 1U);
            --g_rx_accum_len;
            continue;
        }
        HandlePacket(frame_id, &g_rx_accum_buffer[ECG_ANC_UART_HEADER_SIZE], payload_len);
        if (g_rx_accum_len > packet_size) {
            memmove(&g_rx_accum_buffer[0], &g_rx_accum_buffer[packet_size], g_rx_accum_len - packet_size);
        }
        g_rx_accum_len = (uint16_t)(g_rx_accum_len - packet_size);
    }
}

static void HandlePacket(uint16_t frame_id, const uint8_t *payload, uint16_t payload_len) {
    uint32_t i;
    if (payload_len != ECG_ANC_INPUT_PAYLOAD_BYTES) {
        return;
    }
    for (i = 0U; i < ECG_ANC_FRAME_LEN; ++i) {
        g_primary_q15[i] = ReadLeS16(&payload[i * 4U]);
        g_reference_q15[i] = ReadLeS16(&payload[i * 4U + 2U]);
    }
    ecg_anc_qrs_process_q15_frame(&g_pipeline, g_primary_q15, g_reference_q15);
    SendResult(frame_id);
}

static void SendResult(uint16_t frame_id) {
    const float32_t *denoised = ecg_anc_qrs_get_denoised(&g_pipeline);
    const uint8_t *beat_flags = ecg_anc_qrs_get_beat_flags(&g_pipeline);
    uint16_t beat_count = ecg_anc_qrs_get_beat_count(&g_pipeline);
    float32_t latest_hr = ecg_anc_qrs_get_latest_hr_bpm(&g_pipeline);
    uint16_t idx = 0U;
    uint16_t crc;
    uint32_t i;

    if (g_tx_busy != 0U) {
        return;
    }
    WriteLeU16(&g_tx_buffer[idx], ECG_ANC_RESULT_SYNC_WORD);
    idx += 2U;
    WriteLeU16(&g_tx_buffer[idx], frame_id);
    idx += 2U;
    WriteLeU16(&g_tx_buffer[idx], ECG_ANC_RESULT_PAYLOAD_BYTES);
    idx += 2U;
    WriteLeU16(&g_tx_buffer[idx], beat_count);
    idx += 2U;
    WriteLeFloat(&g_tx_buffer[idx], latest_hr);
    idx += 4U;
    for (i = 0U; i < ECG_ANC_FRAME_LEN; ++i) {
        WriteLeU16(&g_tx_buffer[idx], (uint16_t)FloatToQ15(denoised[i]));
        idx += 2U;
    }
    memcpy(&g_tx_buffer[idx], beat_flags, ECG_ANC_FRAME_LEN);
    idx += ECG_ANC_FRAME_LEN;
    crc = Crc16Ccitt(g_tx_buffer, idx);
    WriteLeU16(&g_tx_buffer[idx], crc);
    idx += 2U;
    g_tx_busy = 1U;
    if (HAL_UART_Transmit_DMA(&huart1, g_tx_buffer, idx) != HAL_OK) {
        g_tx_busy = 0U;
    }
}
/* USER CODE END 0 */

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
  }
}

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
        StartRxDma();
    }
}

void SystemClock_Config(void)
{
  /*
   * 由 CubeMX 生成。
   * 推荐 168 MHz、HSE 8 MHz、开启硬件 FPU。
   */
}

void Error_Handler(void)
{
  __disable_irq();
  while (1)
  {
  }
}
