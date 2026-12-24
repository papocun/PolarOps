"""The only way to ask the fleet a question: a named query with typed parameters."""

from polarops.fleet.queries import FleetQueries, QueryFailed, QueryRejected, QueryResult

__all__ = ["FleetQueries", "QueryFailed", "QueryRejected", "QueryResult"]
