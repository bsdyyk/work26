# ECG Pan-Tompkins Submission

## Recommended Submission Files

### Source

- `README.md`
- `demo/ecg_pan_tompkins_shared.py`
- `demo/ecg_pan_tompkins_demo.py`
- `demo/ecg_pan_tompkins_runner.py`
- `docs/ecg_pan_tompkins_report.md`
- `docs/ecg_cubemx_hal_checklist.md`
- `stm32/ecg_pan_tompkins_pipeline.h`
- `stm32/ecg_pan_tompkins_pipeline.c`
- `stm32/ecg_main.c`

### Key Results

- `outputs/metrics.json`
- `outputs/ecg_overview.png`
- `outputs/ecg_detection_zoom.png`
- `outputs/ecg_spectrum.png`
- `runner_outputs/runner_metrics.json`
- `runner_outputs/runner_overview.png`
- `outputs/ecg_input_meta.json`
- `outputs/cmsis_biquad_coeffs.csv`
- `outputs/derivative_taps.csv`

### Optional Demonstration Assets

- `outputs/ecg_input_q15.bin`
- `outputs/ecg_input_stream.bin`
- `outputs/board_result_stream.bin`

## Intentionally Excluded From Submission Package

这些文件保留在开发目录中，但默认不放入提交压缩包：

- `outputs/*.npy`
- `runner_outputs/*.npy`
- `outputs/ecg_input_float32.bin`

原因：

- 文件主要用于开发过程中的中间分析
- 提交时不是必须展示材料
- 可以显著减小压缩包体积
