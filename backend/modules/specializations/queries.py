"""Reads of specializations with their modules and skills."""

from django.http import Http404

from modules.skills.services import skill_labels

from .models import Specialization

FIELDS = (
    "id",
    "department_id",
    "type",
    "name",
    "summary",
    "reason",
    "level",
    "depth",
    "status",
    "source",
    "basis",
    "replaced_by",
    "version",
    "created_at",
    "updated_at",
)
MODULE = {
    "modules__id": "id",
    "modules__position": "position",
    "modules__title": "title",
}
PLACED = {
    "modules__skills__skill": "id",
    "modules__skills__position": "position",
    "modules__skills__level": "level",
    "modules__skills__depth": "depth",
}


def specialization_dicts(queryset):
    """The rows with their modules and skills, in id order.

    One statement reads the rows, modules and placements, so a write between
    reads can never show a state that never existed. Skill details come from
    the skills module, one call per department.
    """
    lines = queryset.order_by(
        "id",
        "modules__position",
        "modules__id",
        "modules__skills__position",
        "modules__skills__id",
    ).values(*FIELDS, *MODULE, *PLACED)
    specs, modules = {}, {}
    for line in lines:
        spec = specs.get(line["id"])
        if spec is None:
            spec = specs[line["id"]] = {field: line[field] for field in FIELDS}
            spec["created_at"] = spec["created_at"].isoformat()
            spec["updated_at"] = spec["updated_at"].isoformat()
            spec["modules"] = []
        if line["modules__id"] is None:
            continue
        module = modules.get(line["modules__id"])
        if module is None:
            module = modules[line["modules__id"]] = {
                name: line[column] for column, name in MODULE.items()
            }
            module["skills"] = []
            spec["modules"].append(module)
        if line["modules__skills__skill"] is not None:
            module["skills"].append(
                {name: line[column] for column, name in PLACED.items()}
            )
    wanted = {}
    for spec in specs.values():
        wanted.setdefault(spec["department_id"], set()).update(
            skill["id"] for module in spec["modules"] for skill in module["skills"]
        )
    labels = {}
    for department_id, ids in wanted.items():
        if ids:
            labels.update(skill_labels(department_id, ids))
    for spec in specs.values():
        for module in spec["modules"]:
            for skill in module["skills"]:
                skill.update(labels[skill["id"]])
    return list(specs.values())


def get_specialization(specialization_id):
    found = specialization_dicts(Specialization.objects.filter(pk=specialization_id))
    if not found:
        raise Http404
    return found[0]


def confirmed(department_id):
    rows = Specialization.objects.filter(
        department_id=department_id, status="confirmed"
    )
    return specialization_dicts(rows)
