"""Analytics MCP server: governed KPI queries over DuckDB/Delta for AI agents."""

from .engine import AnalyticsEngine
from .semantic import Catalog, CatalogError, QueryValidationError

__all__ = ["AnalyticsEngine", "Catalog", "CatalogError", "QueryValidationError"]
__version__ = "0.1.0"
