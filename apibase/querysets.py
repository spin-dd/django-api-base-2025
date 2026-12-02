"""QuerySet inspection helpers shared by API transports."""

from functools import reduce

from django.core.exceptions import FieldError
from django.db.models import ForeignObjectRel, QuerySet
from django.db.models.constants import LOOKUP_SEP
from django.db.models.expressions import Col
from django.db.models.sql.datastructures import Join


def duplicating_join_aliases(queryset: QuerySet) -> set[str]:
    """Return aliases of JOINs that can repeat a queryset's base row.

    A GenericRelation uses ``GenericRel`` and can report itself as many-to-one,
    so reverse relations are also checked explicitly. The caller decides how
    to handle inspection errors; GraphQL conservatively applies DISTINCT.
    """
    return {
        alias
        for alias, join in queryset.query.alias_map.items()
        if isinstance(join, Join)
        and queryset.query.alias_refcount[alias] > 0
        and join.join_field
        and (
            getattr(join.join_field, "many_to_many", False)
            or getattr(join.join_field, "one_to_many", False)
            or (isinstance(join.join_field, ForeignObjectRel) and not join.join_field.one_to_one)
        )
    }


def keeps_one_row_per_object(queryset: QuerySet, name: str) -> bool:
    """Return whether ``queryset.order_by(name)`` keeps one row per object.

    ``name`` is an ``order_by()`` term without its leading ``-``. An annotation
    qualifies as it is. A field path qualifies when every relation it crosses
    is single-valued; a path through a reverse FK, M2M or GenericRelation
    repeats rows, and ``distinct()`` cannot remove them because the ordering
    column joins the ``SELECT`` list. A name, lookup or transform that does
    not resolve does not qualify.
    """
    query = queryset.query
    if name in query.annotations:
        return True
    try:
        path, final_field, _, transforms = query.names_to_path(name.split(LOOKUP_SEP), queryset.model._meta)
        if any(info.m2m for info in path):
            return False
        reduce(query.try_transform, transforms, Col(None, final_field))
    except FieldError:
        return False
    return True
