/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : STM32F407 HAL + USART DMA demo main loop
  *
  * 适用场景：
  * - STM32CubeMX / STM32CubeIDE 生成的 HAL 工程
  * - PC 通过 USART1 或 USB 转串口发送 packetize_stm32_stream.py 生成的数据流
  * - F407 使用 CMSIS-DSP 执行双通道预处理、FFT、协方差与固定分离矩阵运算
  *
  * 集成说明：
  * 1. 在 CubeMX 中开启 USART1 + DMA RX/TX
  * 2. 勾选 NVIC 中 USART1 global interrupt
  * 3. 若 HAL 版本支持，优先使用 HAL_UARTEx_ReceiveToIdle_DMA
  * 4. 将本文件和 cmsis_dsp_pipeline.c/.h 加入工程
  ******************************************************************************
  */
/* USER CODE END Header */

/* Includes ------------------------------------------------------------------*/
#include "main.h"
#include "dma.h"
#include "gpio.h"
#include "usart.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */
#include "cmsis_dsp_pipeline.h"
#include <string.h>
/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */
/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */
#define UART_SYNC_WORD               0x55AAU
#define RESULT_SYNC_WORD             0xA55AU
#define UART_RX_DMA_BUFFER_SIZE      2048U
#define UART_PACKET_HEADER_SIZE      6U
#define UART_PACKET_CRC_SIZE         2U
#define UART_AUDIO_PAYLOAD_BYTES     (DSP_FRAME_LEN * DSP_CHANNEL_COUNT * sizeof(int16_t))
#define UART_PACKET_MAX_SIZE         (UART_PACKET_HEADER_SIZE + UART_AUDIO_PAYLOAD_BYTES + UART_PACKET_CRC_SIZE)
#define UART_RX_ACCUM_BUFFER_SIZE    (UART_PACKET_MAX_SIZE * 2U)
#define RESULT_SEND_INTERVAL_FRAMES  4U
/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */
/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/
/* USER CODE BEGIN PV */
static dsp_pipeline_t g_dsp;

static uint8_t g_uart_rx_dma_buffer[UART_RX_DMA_BUFFER_SIZE];
static uint8_t g_uart_rx_accum_buffer[UART_RX_ACCUM_BUFFER_SIZE];
static uint16_t g_uart_rx_accum_len = 0U;

static uint8_t g_uart_tx_dma_buffer[64];
static int16_t g_q15_interleaved_frame[DSP_FRAME_LEN * DSP_CHANNEL_COUNT];
static volatile uint8_t g_uart_tx_busy = 0U;
static uint32_t g_frame_counter = 0U;

/*
 * 这里填入 Python demo 输出的 separation_matrix.csv 数值。
 * 这组默认值对应当前仓库 fastica_demo.py 在固定 seed 下的一次运行结果。
 */
static const float32_t k_python_separation_matrix[4] = {
    4.907604f, -1.760582f,
    2.966470f, -5.335014f,
};
/* USER CODE END PV */

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
/* USER CODE BEGIN PFP */
static void App_Init(void);
static void StartUartDmaReception(void);
static void ProcessReceivedBytes(const uint8_t *data, uint16_t length);
static void ParseRxAccumulator(void);
static void HandleAudioPacket(uint16_t frame_id, const uint8_t *payload, uint16_t payload_len);
static void TrySendResultPacket(uint16_t frame_id);
static uint16_t ReadLeU16(const uint8_t *src);
static int16_t ReadLeS16(const uint8_t *src);
static void WriteLeU16(uint8_t *dst, uint16_t value);
static void WriteLeFloat(uint8_t *dst, float32_t value);
static uint16_t Crc16Ccitt(const uint8_t *data, uint32_t length);
static uint16_t FindPeakBin(const float32_t *x, uint16_t length);
/* USER CODE END PFP */

/* Private user code ---------------------------------------------------------*/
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

    for (uint32_t i = 0; i < length; ++i) {
        crc ^= (uint16_t)data[i] << 8;
        for (uint32_t bit = 0; bit < 8U; ++bit) {
            if ((crc & 0x8000U) != 0U) {
                crc = (uint16_t)((crc << 1U) ^ 0x1021U);
            } else {
                crc <<= 1U;
            }
        }
    }

    return crc;
}


static uint16_t FindPeakBin(const float32_t *x, uint16_t length) {
    uint16_t best_idx = 0U;
    float32_t best_val = x[0];

    for (uint16_t i = 1U; i < length; ++i) {
        if (x[i] > best_val) {
            best_val = x[i];
            best_idx = i;
        }
    }

    return best_idx;
}


static void App_Init(void) {
    dsp_pipeline_init(&g_dsp);
    dsp_pipeline_set_separation_matrix(&g_dsp, k_python_separation_matrix);
    StartUartDmaReception();
}


static void StartUartDmaReception(void) {
    if (HAL_UARTEx_ReceiveToIdle_DMA(&huart1, g_uart_rx_dma_buffer, UART_RX_DMA_BUFFER_SIZE) != HAL_OK) {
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

    if ((uint32_t)g_uart_rx_accum_len + length > UART_RX_ACCUM_BUFFER_SIZE) {
        g_uart_rx_accum_len = 0U;
    }

    memcpy(&g_uart_rx_accum_buffer[g_uart_rx_accum_len], data, length);
    g_uart_rx_accum_len = (uint16_t)(g_uart_rx_accum_len + length);
    ParseRxAccumulator();
}


static void ParseRxAccumulator(void) {
    while (g_uart_rx_accum_len >= UART_PACKET_HEADER_SIZE) {
        uint16_t sync_word = ReadLeU16(&g_uart_rx_accum_buffer[0]);
        uint16_t payload_len;
        uint16_t packet_size;
        uint16_t frame_id;
        uint16_t crc_recv;
        uint16_t crc_calc;

        if (sync_word != UART_SYNC_WORD) {
            memmove(&g_uart_rx_accum_buffer[0], &g_uart_rx_accum_buffer[1], g_uart_rx_accum_len - 1U);
            --g_uart_rx_accum_len;
            continue;
        }

        frame_id = ReadLeU16(&g_uart_rx_accum_buffer[2]);
        payload_len = ReadLeU16(&g_uart_rx_accum_buffer[4]);

        if (payload_len > UART_AUDIO_PAYLOAD_BYTES) {
            memmove(&g_uart_rx_accum_buffer[0], &g_uart_rx_accum_buffer[1], g_uart_rx_accum_len - 1U);
            --g_uart_rx_accum_len;
            continue;
        }

        packet_size = (uint16_t)(UART_PACKET_HEADER_SIZE + payload_len + UART_PACKET_CRC_SIZE);
        if (g_uart_rx_accum_len < packet_size) {
            break;
        }

        crc_recv = ReadLeU16(&g_uart_rx_accum_buffer[UART_PACKET_HEADER_SIZE + payload_len]);
        crc_calc = Crc16Ccitt(&g_uart_rx_accum_buffer[0], UART_PACKET_HEADER_SIZE + payload_len);
        if (crc_recv != crc_calc) {
            memmove(&g_uart_rx_accum_buffer[0], &g_uart_rx_accum_buffer[1], g_uart_rx_accum_len - 1U);
            --g_uart_rx_accum_len;
            continue;
        }

        HandleAudioPacket(frame_id, &g_uart_rx_accum_buffer[UART_PACKET_HEADER_SIZE], payload_len);

        if (g_uart_rx_accum_len > packet_size) {
            memmove(&g_uart_rx_accum_buffer[0], &g_uart_rx_accum_buffer[packet_size], g_uart_rx_accum_len - packet_size);
        }
        g_uart_rx_accum_len = (uint16_t)(g_uart_rx_accum_len - packet_size);
    }
}


static void HandleAudioPacket(uint16_t frame_id, const uint8_t *payload, uint16_t payload_len) {
    uint16_t i;

    if (payload_len != UART_AUDIO_PAYLOAD_BYTES) {
        return;
    }

    for (i = 0U; i < DSP_FRAME_LEN * DSP_CHANNEL_COUNT; ++i) {
        g_q15_interleaved_frame[i] = ReadLeS16(&payload[2U * i]);
    }

    dsp_load_interleaved_frame_q15(&g_dsp, g_q15_interleaved_frame, DSP_FRAME_LEN);
    dsp_preprocess_frame(&g_dsp);
    dsp_compute_fft_features(&g_dsp);
    dsp_compute_covariance(&g_dsp);
    dsp_apply_fixed_separation(&g_dsp);

    ++g_frame_counter;
    if ((g_frame_counter % RESULT_SEND_INTERVAL_FRAMES) == 0U) {
        TrySendResultPacket(frame_id);
    }
}


static void TrySendResultPacket(uint16_t frame_id) {
    const float32_t *cov = dsp_get_covariance(&g_dsp);
    const float32_t *mag_ch1 = dsp_get_magnitude_ch1(&g_dsp);
    const float32_t *mag_ch2 = dsp_get_magnitude_ch2(&g_dsp);
    uint16_t peak_bin_ch1;
    uint16_t peak_bin_ch2;
    uint16_t crc;
    uint16_t idx = 0U;

    if (g_uart_tx_busy != 0U) {
        return;
    }

    peak_bin_ch1 = FindPeakBin(mag_ch1, DSP_FRAME_LEN / 2U);
    peak_bin_ch2 = FindPeakBin(mag_ch2, DSP_FRAME_LEN / 2U);

    WriteLeU16(&g_uart_tx_dma_buffer[idx], RESULT_SYNC_WORD);
    idx += 2U;
    WriteLeU16(&g_uart_tx_dma_buffer[idx], frame_id);
    idx += 2U;

    WriteLeFloat(&g_uart_tx_dma_buffer[idx], cov[0]);
    idx += 4U;
    WriteLeFloat(&g_uart_tx_dma_buffer[idx], cov[1]);
    idx += 4U;
    WriteLeFloat(&g_uart_tx_dma_buffer[idx], cov[2]);
    idx += 4U;
    WriteLeFloat(&g_uart_tx_dma_buffer[idx], cov[3]);
    idx += 4U;

    WriteLeU16(&g_uart_tx_dma_buffer[idx], peak_bin_ch1);
    idx += 2U;
    WriteLeU16(&g_uart_tx_dma_buffer[idx], peak_bin_ch2);
    idx += 2U;

    WriteLeFloat(&g_uart_tx_dma_buffer[idx], mag_ch1[peak_bin_ch1]);
    idx += 4U;
    WriteLeFloat(&g_uart_tx_dma_buffer[idx], mag_ch2[peak_bin_ch2]);
    idx += 4U;

    crc = Crc16Ccitt(g_uart_tx_dma_buffer, idx);
    WriteLeU16(&g_uart_tx_dma_buffer[idx], crc);
    idx += 2U;

    g_uart_tx_busy = 1U;
    if (HAL_UART_Transmit_DMA(&huart1, g_uart_tx_dma_buffer, idx) != HAL_OK) {
        g_uart_tx_busy = 0U;
    }
}
/* USER CODE END 0 */

/**
  * @brief  The application entry point.
  * @retval int
  */
int main(void)
{
  /* USER CODE BEGIN 1 */

  /* USER CODE END 1 */

  /* MCU Configuration--------------------------------------------------------*/

  /* Reset of all peripherals, Initializes the Flash interface and the Systick. */
  HAL_Init();

  /* USER CODE BEGIN Init */

  /* USER CODE END Init */

  /* Configure the system clock */
  SystemClock_Config();

  /* USER CODE BEGIN SysInit */

  /* USER CODE END SysInit */

  /* Initialize all configured peripherals */
  MX_GPIO_Init();
  MX_DMA_Init();
  MX_USART1_UART_Init();
  /* USER CODE BEGIN 2 */
  App_Init();
  /* USER CODE END 2 */

  /* Infinite loop */
  /* USER CODE BEGIN WHILE */
  while (1)
  {
    /* USER CODE END WHILE */

    /* USER CODE BEGIN 3 */
  }
  /* USER CODE END 3 */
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

/**
  * @brief System Clock Configuration
  * @retval None
  */
void SystemClock_Config(void)
{
  /*
   * 保留给 CubeMX 生成。
   * F407 上建议：
   * - HSE 8MHz
   * - SYSCLK 168MHz
   * - APB1 42MHz
   * - APB2 84MHz
   * - 打开 FPU 与 I-Cache
   */
}

/**
  * @brief  This function is executed in case of error occurrence.
  * @retval None
  */
void Error_Handler(void)
{
  __disable_irq();
  while (1)
  {
  }
}

#ifdef  USE_FULL_ASSERT
/**
  * @brief  Reports the name of the source file and the source line number
  *         where the assert_param error has occurred.
  * @param  file: pointer to the source file name
  * @param  line: assert_param error line source number
  * @retval None
  */
void assert_failed(uint8_t *file, uint32_t line)
{
  (void)file;
  (void)line;
}
#endif /* USE_FULL_ASSERT */
