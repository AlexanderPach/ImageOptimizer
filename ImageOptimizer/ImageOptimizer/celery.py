"""Celery app wrapper so `ImageOptimizer.celery` is importable.

This forwards to the nested celery module where the real app lives.
"""
from .ImageOptimizer.celery import app

__all__ = ("app",)
