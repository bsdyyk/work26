/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : ecg_main.c
  * @brief          : STM32F407 ECG denoising and QRS detection demo
  *
  * 集成说明：
  * 1. 在 CubeMX 中选择 STM32F407VGTx，并打开 USART1 + DMA RX/TX
  * 2. 建议引脚：PA9 = USART1_TX, PA10 = USART1_RX
  * 3. 建议 DMA：USART1_RX -> DMA2 Stream2 Channel4, USART1_TX -> DMA2 Stream7 Channel4
  * 4. 打开 USART1 中断和对应 DMA 中断
  * 5. 使用 HAL_UARTEx_ReceiveToIdle_DMA 接收 PC 发来的 ECG 帧
  * 6. 将本文件与 ecg_pan_tompkins_pipeline.c/.h 合并到 CubeMX 工程
  *
  * 协议说明：
  * - 输入包：0x55AA + frame_id + payload_len + ECG_Q15[64] + crc16
  * - 输出包：0xA55A + frame_id + payload_len + beat_count + hr + filtered_q15[64]
  *           + integrated_q15[64] + beat_flags[64] + crc16
  ******************************************************************************
  */
/* USER CODE END Header */

#include "main.h"
#include "dma.h"
#include "gpio.h"
#include "usart.h"

/* USER CODE BEGIN Includes */
#include "ecg_pan_tompkins_pipeline.h"
#include <string.h>
/* USER CODE END Includes */

/* USER CODE BEGIN PD */
#define ECG_INPUT_SYNC_WORD             0x55AAU
#define ECG_RESULT_SYNC_WORD            0xA55AU
#define ECG_UART_RX_DMA_BUFFER_SIZE     512U
#define ECG_UART_HEADER_SIZE            6U
#define ECG_UART_CRC_SIZE               2U
#define ECG_UART_INPUT_PAYLOAD_BYTES    (ECG_FRAME_LEN * sizeof(int16_t))
#define ECG_UART_RESULT_PAYLOAD_BYTES   (2U + 4U + (ECG_FRAME_LEN * 2U) + (ECG_FRAME_LEN * 2U) + ECG_FRAME_LEN)
#define ECG_UART_MAX_INPUT_PACKET       (ECG_UART_HEADER_SIZE + ECG_UART_INPUT_PAYLOAD_BYTES + ECG_UART_CRC_SIZE)
#define ECG_UART_RX_ACCUM_BUFFER_SIZE   (ECG_UART_MAX_INPUT_PACKET * 2U)
/* USER CODE END PD */

/* USER CODE BEGIN PV */
static ecg_pipeline_t g_ecg_pipeline;
static uint8_t g_uart_rx_dma_buffer[ECG_UART_RX_DMA_BUFFER_SIZE];
static uint8_t g_uart_rx_accum_buffer[ECG_UART_RX_ACCUM_BUFFER_SIZE];
static uint16_t g_uart_rx_accum_len = 0U;
static uint8_t g_uart_tx_buffer[512];
static int16_t g_input_frame_q15[ECG_FRAME_LEN];
static volatile uint8_t g_uart_tx_busy = 0U;
/* USER CODE END PV */

void SystemClock_Config(void);

/* USER CODE BEGIN PFP */
static void App_Init(void);
static void StartUartDmaReception(void);
static void ProcessReceivedBytes(const uint8_t *data, uint16_t length);
static void ParseRxAccumulator(void);
static void HandleInputPacket(uint16_t frame_id, const uint8_t *payload, uint16_t payload_len);
static void SendResultPacket(uint16_t frame_id);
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
    ecg_pipeline_init(&g_ecg_pipeline);
    StartUartDmaReception();
}


static void StartUartDmaReception(void) {
    if (HAL_UARTEx_ReceiveToIdle_DMA(&huart1, g_uart_rx_dma_buffer, ECG_UART_RX_DMA_BUFFER_SIZE) != HAL_OK) {
        Error_Handler();
    }
    if (huart1.hdmarx != NULL) {
        __HAL_DMA_DISABLE_IT(huart1.hdmarx, DMA_IT_HT);
    }
}


static void ProcessReceivedBytes(const uint8_t *data, uint16_t length) {
    if ((data == NULL) || (length == 0U)) {
        return;
    }
    if ((uint32_t)g_uart_rx_accum_len + length > ECG_UART_RX_ACCUM_BUFFER_SIZE) {
        g_uart_rx_accum_len = 0U;
    }
    memcpy(&g_uart_rx_accum_buffer[g_uart_rx_accum_len], data, length);
    g_uart_rx_accum_len = (uint16_t)(g_uart_rx_accum_len + length);
    ParseRxAccumulator();
}


static void ParseRxAccumulator(void) {
    while (g_uart_rx_accum_len >= ECG_UART_HEADER_SIZE) {
        uint16_t sync_word = ReadLeU16(&g_uart_rx_accum_buffer[0]);
        uint16_t frame_id;
        uint16_t payload_len;
        uint16_t packet_size;
        uint16_t crc_recv;
        uint16_t crc_calc;

        if (sync_word != ECG_INPUT_SYNC_WORD) {
            memmove(&g_uart_rx_accum_buffer[0], &g_uart_rx_accum_buffer[1], g_uart_rx_accum_len - 1U);
            --g_uart_rx_accum_len;
            continue;
        }

        frame_id = ReadLeU16(&g_uart_rx_accum_buffer[2]);
        payload_len = ReadLeU16(&g_uart_rx_accum_buffer[4]);
        if (payload_len != ECG_UART_INPUT_PAYLOAD_BYTES) {
            memmove(&g_uart_rx_accum_buffer[0], &g_uart_rx_accum_buffer[1], g_uart_rx_accum_len - 1U);
            --g_uart_rx_accum_len;
            continue;
        }

        packet_size = (uint16_t)(ECG_UART_HEADER_SIZE + payload_len + ECG_UART_CRC_SIZE);
        if (g_uart_rx_accum_len < packet_size) {
            break;
        }

        crc_recv = ReadLeU16(&g_uart_rx_accum_buffer[ECG_UART_HEADER_SIZE + payload_len]);
        crc_calc = Crc16Ccitt(&g_uart_rx_accum_buffer[0], ECG_UART_HEADER_SIZE + payload_len);
        if (crc_recv != crc_calc) {
            memmove(&g_uart_rx_accum_buffer[0], &g_uart_rx_accum_buffer[1], g_uart_rx_accum_len - 1U);
            --g_uart_rx_accum_len;
            continue;
        }

        HandleInputPacket(frame_id, &g_uart_rx_accum_buffer[ECG_UART_HEADER_SIZE], payload_len);
        if (g_uart_rx_accum_len > packet_size) {
            memmove(&g_uart_rx_accum_buffer[0], &g_uart_rx_accum_buffer[packet_size], g_uart_rx_accum_len - packet_size);
        }
        g_uart_rx_accum_len = (uint16_t)(g_uart_rx_accum_len - packet_size);
    }
}


static void HandleInputPacket(uint16_t frame_id, const uint8_t *payload, uint16_t payload_len) {
    uint32_t i;
    if (payload_len != ECG_UART_INPUT_PAYLOAD_BYTES) {
        return;
    }

    for (i = 0U; i < ECG_FRAME_LEN; ++i) {
        g_input_frame_q15[i] = ReadLeS16(&payload[i * 2U]);
    }
    ecg_pipeline_process_q15_frame(&g_ecg_pipeline, g_input_frame_q15);
    SendResultPacket(frame_id);
}


static void SendResultPacket(uint16_t frame_id) {
    const float32_t *filtered = ecg_pipeline_get_bandpassed(&g_ecg_pipeline);
    const float32_t *integrated = ecg_pipeline_get_integrated(&g_ecg_pipeline);
    const uint8_t *beat_flags = ecg_pipeline_get_beat_flags(&g_ecg_pipeline);
    uint16_t beat_count = ecg_pipeline_get_beat_count(&g_ecg_pipeline);
    float32_t latest_hr_bpm = ecg_pipeline_get_latest_hr_bpm(&g_ecg_pipeline);
    uint16_t idx = 0U;
    uint16_t payload_len = ECG_UART_RESULT_PAYLOAD_BYTES;
    uint16_t crc;
    uint32_t i;

    if (g_uart_tx_busy != 0U) {
        return;
    }

    WriteLeU16(&g_uart_tx_buffer[idx], ECG_RESULT_SYNC_WORD);
    idx += 2U;
    WriteLeU16(&g_uart_tx_buffer[idx], frame_id);
    idx += 2U;
    WriteLeU16(&g_uart_tx_buffer[idx], payload_len);
    idx += 2U;

    WriteLeU16(&g_uart_tx_buffer[idx], beat_count);
    idx += 2U;
    WriteLeFloat(&g_uart_tx_buffer[idx], latest_hr_bpm);
    idx += 4U;

    for (i = 0U; i < ECG_FRAME_LEN; ++i) {
        int16_t q = FloatToQ15(filtered[i]);
        WriteLeU16(&g_uart_tx_buffer[idx], (uint16_t)q);
        idx += 2U;
    }
    for (i = 0U; i < ECG_FRAME_LEN; ++i) {
        int16_t q = FloatToQ15(integrated[i]);
        WriteLeU16(&g_uart_tx_buffer[idx], (uint16_t)q);
        idx += 2U;
    }
    memcpy(&g_uart_tx_buffer[idx], beat_flags, ECG_FRAME_LEN);
    idx += ECG_FRAME_LEN;

    crc = Crc16Ccitt(g_uart_tx_buffer, idx);
    WriteLeU16(&g_uart_tx_buffer[idx], crc);
    idx += 2U;

    g_uart_tx_busy = 1U;
    if (HAL_UART_Transmit_DMA(&huart1, g_uart_tx_buffer, idx) != HAL_OK) {
        g_uart_tx_busy = 0U;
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

/* USER CODE BEGIN 4 */
void HAL_UARTEx_RxEventCallback(UART_HandleTypeDef *huart, uint16_t Size) {
    if (huart->Instance != USART1) {
        return;
    }
    ProcessReceivedBytes(g_uart_rx_dma_buffer, Size);
    StartUartDmaReception();
}


void HAL_UART_TxCpltCallback(UART_HandleTypeDef *huart) {
    if (huart->Instance == USART1) {
        g_uart_tx_busy = 0U;
    }
}


void HAL_UART_ErrorCallback(UART_HandleTypeDef *huart) {
    if (huart->Instance == USART1) {
        g_uart_tx_busy = 0U;
        StartUartDmaReception();
    }
}
/* USER CODE END 4 */

void SystemClock_Config(void)
{
  /*
   * 留给 CubeMX 生成。
   * 推荐：
   * - HSE 8MHz
   * - SYSCLK 168MHz
   * - APB1 42MHz
   * - APB2 84MHz
   * - 开启硬件 FPU
   */
}


void Error_Handler(void)
{
  __disable_irq();
  while (1)
  {
  }
}

#ifdef  USE_FULL_ASSERT
void assert_failed(uint8_t *file, uint32_t line)
{
  (void)file;
  (void)line;
}
#endif
