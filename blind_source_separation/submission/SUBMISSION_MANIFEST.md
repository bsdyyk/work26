# Blind Source Separation Submission

## Recommended Submission Files

### Source

- `README.md`
- `demo/fastica_demo.py`
- `demo/packetize_stm32_stream.py`
- `docs/project_report_material.md`
- `docs/stm32f407_half_sim_design.md`
- `stm32/cmsis_dsp_pipeline.h`
- `stm32/cmsis_dsp_pipeline.c`
- `stm32/main.c`

### Key Results

- `outputs/metrics.json`
- `outputs/overview.png`
- `outputs/spectrograms.png`
- `outputs/mixing_matrix.csv`
- `outputs/separation_matrix.csv`
- `outputs/stm32_input_meta.json`

### Optional Demonstration Assets

- `outputs/source_voice.wav`
- `outputs/source_music.wav`
- `outputs/observed_ch1.wav`
- `outputs/observed_ch2.wav`
- `outputs/recovered_voice.wav`
- `outputs/recovered_music.wav`
- `outputs/stm32_input_q15.bin`
- `outputs/uart_stream.bin`

## Intentionally Excluded From Submission Package

这些文件保留在开发目录中，但默认不放入提交压缩包：

- `outputs/*.npy`
- `outputs/stm32_input_float32.bin`
- `outputs_review/`

原因：

- 文件体积较大
- 主要属于中间调试或复核产物
- 对课程提交不是必需材料
