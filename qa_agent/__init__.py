"""QA application API; managed production admission remains a separate gate."""

from .application import APIError, TaskAPI

__all__ = ['APIError', 'TaskAPI']
