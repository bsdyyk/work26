"""Pytest configuration: 让测试能 import pc/ 下模块。"""
import sys
from pathlib import Path

PC_DIR = Path(__file__).resolve().parents[1] / "pc"
if str(PC_DIR) not in sys.path:
    sys.path.insert(0, str(PC_DIR))
