"""Analisis statis (Slither) sebagai penyaring kandidat, bukan penentu verdict."""

from reflscan.static_analysis.slither_runner import (
    DETECTORS,
    DetectorNotFound,
    SlitherRunError,
    run_detector,
)

__all__ = ["DETECTORS", "DetectorNotFound", "SlitherRunError", "run_detector"]
