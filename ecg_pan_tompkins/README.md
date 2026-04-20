# ECG Pan-Tompkins

## Structure

- `demo/ecg_pan_tompkins_demo.py`：MIT-BIH ECG 去噪与离线 QRS 检测
- `demo/ecg_pan_tompkins_runner.py`：PC 半仿真 runner，支持 `emulate` 和 `serial`
- `demo/ecg_pan_tompkins_shared.py`：共享算法与协议工具
- `docs/`：实验报告与 CubeMX + HAL 清单
- `stm32/`：ECG DSP 管线与 `ecg_main.c`
- `outputs/`：算法输出与 STM32 输入流
- `runner_outputs/`：板端协议仿真或串口回传结果

## Quick Start

在本目录下运行：

```powershell
python .\demo\ecg_pan_tompkins_demo.py
python .\demo\ecg_pan_tompkins_runner.py --mode emulate
```

如果接入实板：

```powershell
python .\demo\ecg_pan_tompkins_runner.py --mode serial --port COMx
```

默认输出会写到本项目自己的 `outputs/` 和 `runner_outputs/` 目录。
