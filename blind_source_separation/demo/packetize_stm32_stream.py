from __future__ import annotations

import argparse
import struct
from pathlib import Path


FRAME_HEAD = 0x55AA
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def crc16_ccitt(data: bytes, poly: int = 0x1021, init: int = 0xFFFF) -> int:
    crc = init
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ poly) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Wrap interleaved Q15 input into UART-friendly frames."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=PROJECT_ROOT / "outputs" / "stm32_input_q15.bin",
        help="Interleaved Q15 signal exported by fastica_demo.py",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "outputs" / "uart_stream.bin",
        help="Packetized binary stream with header and CRC16",
    )
    parser.add_argument(
        "--samples-per-frame",
        type=int,
        default=256,
        help="Per-channel samples inside each STM32 processing frame.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    raw = args.input.read_bytes()
    bytes_per_sample_pair = 4
    payload_bytes = args.samples_per_frame * bytes_per_sample_pair

    if len(raw) % bytes_per_sample_pair != 0:
        raise ValueError("Input size is not aligned to interleaved Q15 stereo samples.")

    args.output.parent.mkdir(parents=True, exist_ok=True)

    frame_id = 0
    chunks: list[bytes] = []
    for offset in range(0, len(raw), payload_bytes):
        payload = raw[offset : offset + payload_bytes]
        if len(payload) < payload_bytes:
            payload = payload + b"\x00" * (payload_bytes - len(payload))

        header = struct.pack("<HHH", FRAME_HEAD, frame_id & 0xFFFF, len(payload))
        crc = crc16_ccitt(header + payload)
        packet = header + payload + struct.pack("<H", crc)
        chunks.append(packet)
        frame_id += 1

    args.output.write_bytes(b"".join(chunks))
    print(f"Packets written: {frame_id}")
    print(f"Output file: {args.output.resolve()}")
    print(f"Bytes per packet: {len(chunks[0]) if chunks else 0}")


if __name__ == "__main__":
    main()
