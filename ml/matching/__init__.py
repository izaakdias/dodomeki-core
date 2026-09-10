"""Model training and inference primitives for the generic match API."""

from .model import MatchModel, fit_match_model, score_pair

__all__ = ["MatchModel", "fit_match_model", "score_pair"]
