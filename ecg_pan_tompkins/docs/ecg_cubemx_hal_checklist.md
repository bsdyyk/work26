# STM32CubeMX + HAL 工程清单

## 1. 目标

本清单用于把当前仓库中的 ECG 项目代码落到一个真正可编译的 `STM32CubeMX + HAL` 工程中。目标工程对应：

- 芯片：`STM32F407VGTx` 或同系列 `STM32F407`
- 功能：ECG 去噪、Pan-Tompkins QRS 检测、串口 DMA 收发
- 通信：`USART1 + DMA`
- 上位机：`demo/ecg_pan_tompkins_runner.py`

## 2. 需要加入工程的本地文件

把以下文件加入 CubeMX 生成的工程：

- `stm32/ecg_pan_tompkins_pipeline.h`
- `stm32/ecg_pan_tompkins_pipeline.c`
- `stm32/ecg_main.c`

建议做法：

1. 先由 CubeMX 生成一个空白 HAL 工程
2. 保留 CubeMX 生成的 `main.c`
3. 以 `stm32/ecg_main.c` 为参考，把 `USER CODE` 区块内容合并到生成工程

原因是：

- `ecg_main.c` 是“接近 CubeMX 风格的主程序”
- 真正可编译的工程仍需要 CubeMX 自动生成的时钟、GPIO、DMA、UART 初始化代码

## 3. CubeMX 新建工程配置

### 3.1 新建项目

- 打开 `STM32CubeMX`
- 选择 `MCU/MPU Selector`
- 搜索并选择 `STM32F407VGTx`
- 点击 `Start Project`

### 3.2 Project Manager

- Toolchain / IDE：`STM32CubeIDE`
- Project Name：建议使用 `ecg_f407_demo`
- Code Generator：
  - 勾选 `Generate peripheral initialization as a pair of '.c/.h' files per peripheral`
  - 勾选 `Keep User Code when re-generating`
  - 勾选 `Set all free pins as analog`

## 4. Pinout & Configuration

### 4.1 RCC

- `High Speed Clock (HSE)`：`Crystal/Ceramic Resonator`

如果你用的是开发板板载晶振，也可以直接保持与板卡一致。

### 4.2 SYS

- Debug：`Serial Wire`

### 4.3 USART1

在 `Pinout` 中启用：

- `USART1_TX`
- `USART1_RX`

默认建议引脚：

- `PA9 -> USART1_TX`
- `PA10 -> USART1_RX`

`USART1` 参数建议：

- Mode：`Asynchronous`
- Baud Rate：`921600`
- Word Length：`8 Bits`
- Parity：`None`
- Stop Bits：`1`
- Hardware Flow Control：`Disable`
- Over Sampling：`16`

### 4.4 DMA

在 `USART1` 的 DMA 设置中添加：

- `USART1_RX`
- `USART1_TX`

对于 STM32F407，参考 RM0090 中的 DMA 映射，可使用：

- `USART1_RX -> DMA2 Stream2 Channel4`
- `USART1_TX -> DMA2 Stream7 Channel4`

如果 CubeMX 自动分配为等价可用映射，也可采用其自动结果，但建议优先保持上述组合，便于和当前代码清单一致。

### 4.5 NVIC

勾选中断：

- `USART1 global interrupt`
- `DMA2 Stream2 global interrupt`
- `DMA2 Stream7 global interrupt`

## 5. Clock Configuration

建议时钟：

- HSE：`8 MHz`
- SYSCLK：`168 MHz`
- AHB：`168 MHz`
- APB1：`42 MHz`
- APB2：`84 MHz`

这与 STM32F407 常规高性能配置一致，也适合 CMSIS-DSP 浮点处理。

## 6. 工程生成后需要检查的文件

CubeMX 生成后，应至少包含：

- `Core/Src/main.c`
- `Core/Src/usart.c`
- `Core/Src/dma.c`
- `Core/Src/gpio.c`
- `Core/Inc/main.h`
- `Core/Inc/usart.h`
- `Core/Inc/dma.h`
- `Core/Inc/gpio.h`

如果这些文件不存在，说明工程没有按 HAL 标准方式生成。

## 7. 把 ecg_main.c 合并进 Cube 工程

## 7.1 推荐方式

不要直接用仓库中的 `ecg_main.c` 覆盖 CubeMX 生成的 `main.c`。推荐做法是：

1. 打开 CubeMX 生成的 `Core/Src/main.c`
2. 对照仓库中的 `stm32/ecg_main.c`
3. 将以下内容合并到对应 `USER CODE` 区块中

需要合并的内容：

- `#include "ecg_pan_tompkins_pipeline.h"`
- 协议相关宏
- 全局变量
- 辅助函数：
  - `ReadLeU16`
  - `ReadLeS16`
  - `WriteLeU16`
  - `WriteLeFloat`
  - `Crc16Ccitt`
  - `FloatToQ15`
- 应用逻辑函数：
  - `App_Init`
  - `StartUartDmaReception`
  - `ProcessReceivedBytes`
  - `ParseRxAccumulator`
  - `HandleInputPacket`
  - `SendResultPacket`
- 回调函数：
  - `HAL_UARTEx_RxEventCallback`
  - `HAL_UART_TxCpltCallback`
  - `HAL_UART_ErrorCallback`

## 7.2 main 函数中的初始化顺序

Cube 生成的 `main()` 中，初始化顺序建议保持为：

1. `HAL_Init()`
2. `SystemClock_Config()`
3. `MX_GPIO_Init()`
4. `MX_DMA_Init()`
5. `MX_USART1_UART_Init()`
6. `App_Init()`

其中 `App_Init()` 是 ECG 项目逻辑的入口，用于：

- 初始化 `ecg_pipeline_t`
- 启动 `HAL_UARTEx_ReceiveToIdle_DMA`

## 8. 头文件与源文件放置建议

建议放到 Cube 工程中如下位置：

- `Core/Inc/ecg_pan_tompkins_pipeline.h`
- `Core/Src/ecg_pan_tompkins_pipeline.c`

如果你坚持保留独立目录，也至少要把该目录加入 include path。

## 9. 编译器与 CMSIS-DSP 配置

### 9.1 编译器宏

需要确认工程定义了：

- `USE_HAL_DRIVER`
- `STM32F407xx`
- `ARM_MATH_CM4`

### 9.2 FPU 设置

STM32F407 是 Cortex-M4F，需要确认编译器已启用硬件浮点：

- FPU type：`FPv4-SP-D16`
- Float ABI：`hard`

在 CubeIDE 中通常会自动配置，但仍建议手动确认。

### 9.3 优化等级

建议：

- Debug：`-Og`
- Release：`-O2`

如果你主要跑实验演示，也可以统一用 `-O2` 测试板端性能。

## 10. HAL_UARTEx_ReceiveToIdle_DMA 兼容性检查

当前 `ecg_main.c` 依赖：

- `HAL_UARTEx_ReceiveToIdle_DMA`
- `HAL_UARTEx_RxEventCallback`

如果你的 `STM32CubeF4` HAL 版本较旧，没有这两个接口，可以采用下面的替代方案：

1. 用 `HAL_UART_Receive_DMA()` 启动定长 DMA 接收
2. 手动打开 UART `IDLE` 中断
3. 在 UART IRQ 中检测 `IDLE flag`
4. 计算 DMA 已接收字节数
5. 调用与 `ProcessReceivedBytes()` 等价的逻辑

也就是说，协议层代码可以保留，只是接收触发方式需要替换。

## 11. 串口硬件连接清单

如果用 USB 转串口模块连接 PC：

- `PA9 (USART1_TX)` -> 串口模块 `RX`
- `PA10 (USART1_RX)` -> 串口模块 `TX`
- `GND` -> `GND`

注意：

- 必须使用 `3.3V TTL` 串口模块
- 不要直接接 `RS232` 电平
- 如果开发板供电来自 USB，通常不需要额外给串口模块供电

## 12. 上位机联调顺序

建议联调步骤：

1. 在 CubeIDE 中编译并烧录工程
2. 打开串口终端或逻辑分析仪，确认板端串口无异常占线
3. 在 PC 端先运行：

   `python .\demo\ecg_pan_tompkins_demo.py --output-dir .\outputs`

4. 然后运行：

   `python .\demo\ecg_pan_tompkins_runner.py --mode serial --port COMx --reference-dir .\outputs --meta .\outputs\ecg_input_meta.json --input-stream .\outputs\ecg_input_stream.bin --output-dir .\runner_outputs`

5. 检查：
   - 是否正常生成 `board_result_stream.bin`
   - 是否生成 `runner_overview.png`
   - `runner_metrics.json` 中是否有合理的 `Se / PPV / F1`

## 13. 烧录前自检清单

在烧录前，逐项确认：

- CubeMX 已启用 `USART1`
- CubeMX 已启用 `DMA RX/TX`
- CubeMX 已启用相关中断
- 工程中已加入 `ecg_pan_tompkins_pipeline.c/.h`
- `main.c` 已合入 ECG 项目逻辑
- 编译宏中存在 `ARM_MATH_CM4`
- FPU 设置为 `hard`
- PC 串口波特率与板端一致
- 串口线连接正确

## 14. 如果编译失败，优先检查

### 14.1 找不到头文件

通常是以下原因：

- `ecg_pan_tompkins_pipeline.h` 没复制到 `Core/Inc`
- include path 未加入该文件所在目录

### 14.2 HAL_UARTEx_ReceiveToIdle_DMA 未定义

说明 HAL 版本不匹配，需要：

- 升级 `STM32CubeF4`
- 或改成 `HAL_UART_Receive_DMA + IDLE interrupt`

### 14.3 arm_biquad_cascade_df2T_f32 未定义

说明 CMSIS-DSP 头文件或编译宏没有配置好，应检查：

- 是否包含 `arm_math.h`
- 是否定义 `ARM_MATH_CM4`
- 是否使用了 STM32Cube 自带 CMSIS 目录

### 14.4 串口能收不能发

优先检查：

- TX DMA 是否启用
- `DMA2 Stream7` 中断是否打开
- `HAL_UART_TxCpltCallback()` 是否进入

## 15. 建议的工程目录结构

建议最终工程中保持如下结构：

- `Core/Inc/main.h`
- `Core/Inc/usart.h`
- `Core/Inc/dma.h`
- `Core/Inc/gpio.h`
- `Core/Inc/ecg_pan_tompkins_pipeline.h`
- `Core/Src/main.c`
- `Core/Src/usart.c`
- `Core/Src/dma.c`
- `Core/Src/gpio.c`
- `Core/Src/ecg_pan_tompkins_pipeline.c`

这样最容易与 CubeMX 的再生成机制兼容。
