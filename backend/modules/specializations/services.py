def get_specialization(specialization_id: int) -> dict:
    """One specialization with its modules and skills; Http404 if missing."""
    from . import queries

    return queries.get_specialization(specialization_id)


def confirmed(department_id: int) -> list[dict]:
    """The department's confirmed specializations, by id."""
    from . import queries

    return queries.confirmed(department_id)
