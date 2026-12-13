"""Deterministic campaign metrics and allocation."""

from .allocator import build_plan
from .models import Allocation, Candidate, Metric, Plan

__all__ = ["Allocation", "Candidate", "Metric", "Plan", "build_plan"]
