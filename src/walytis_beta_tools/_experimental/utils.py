from abc import ABCMeta

from docstring_inheritance._internal import (  # type: ignore
    GoogleDocstringInheritanceMeta,
)


class AbstractClassMeta(GoogleDocstringInheritanceMeta, ABCMeta):
    """Metaclass for abstract classes with docstring inheritance."""

    pass
