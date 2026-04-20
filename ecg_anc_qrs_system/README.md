# ECG + ANC + QRS System

主项目：ECG 去噪 + QRS 检测  
附加模块：ANC / NLMS 自适应噪声对消

## Quick Start

```powershell
python .\demo\ecg_anc_qrs_demo.py
python .\demo\ecg_anc_qrs_runner.py --mode emulate
```

如果接入实板：

```powershell
python .\demo\ecg_anc_qrs_runner.py --mode serial --port COMx
```

## Structure

- `demo/ecg_anc_qrs_shared.py`：共享算法、协议、板端仿真器
- `demo/ecg_anc_qrs_demo.py`：Python 全流程实验
- `demo/ecg_anc_qrs_runner.py`：PC 半实物/半仿真 runner
- `docs/ecg_anc_qrs_report.md`：完整原理、系统设计、目标效果与评估
- `stm32/`：STM32F407 上 ANC + QRS 的 DSP 骨架
- `outputs/`：算法主输出与板端输入流
- `runner_outputs/`：板端协议仿真或串口回传结果
