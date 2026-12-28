"""Resolve common helpers for standalone CloudFormation commands."""
import sys
from pathlib import Path

COMMON = Path(__file__).resolve().parents[2] / "common"
sys.path.insert(1, str(COMMON))
