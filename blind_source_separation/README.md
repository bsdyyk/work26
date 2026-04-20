# Blind Source Separation

## Structure

- `demo/fastica_demo.py`：Python 端双通道盲源分离 demo
- `demo/packetize_stm32_stream.py`：生成 STM32 输入串口流
- `docs/`：报告材料与半仿真设计说明
- `stm32/`：CMSIS-DSP 与 CubeMX 风格主程序
- `outputs/`：当前主输出
- `outputs_review/`：复核运行输出

## Quick Start

在本目录下运行：

```powershell
python .\demo\fastica_demo.py
python .\demo\packetize_stm32_stream.py
```

默认输出会写到本项目自己的 `outputs/` 目录。
