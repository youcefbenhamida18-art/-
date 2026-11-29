"""Curated, licence-gated asset library + local disk indexing."""
from .library import CATALOGUE, coverage, load_index, query, scan, validate_catalogue

__all__ = ["CATALOGUE", "coverage", "load_index", "query", "scan", "validate_catalogue"]
