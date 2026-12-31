"""Reads of specializations with their modules and skills."""

from django.db.models import Prefetch
from django.http import Http404

from .models import Module, ModuleSkill, Specialization


def with_modules(queryset):
    skills = ModuleSkill.objects.select_related("skill")
    modules = Module.objects.prefetch_related(Prefetch("skills", skills))
    return queryset.prefetch_related(Prefetch("modules", modules))


def specialization_dict(spec):
    return {
        "id": spec.id,
        "department_id": spec.department_id,
        "type": spec.type,
        "name": spec.name,
        "summary": spec.summary,
        "reason": spec.reason,
        "level": spec.level,
        "depth": spec.depth,
        "status": spec.status,
        "source": spec.source,
        "basis": spec.basis,
        "replaced_by": spec.replaced_by,
        "version": spec.version,
        "created_at": spec.created_at.isoformat(),
        "updated_at": spec.updated_at.isoformat(),
        "modules": [
            {
                "id": module.id,
                "position": module.position,
                "title": module.title,
                "skills": [
                    {
                        "id": ms.skill_id,
                        "key": ms.skill.key,
                        "name": ms.skill.name,
                        "status": ms.skill.status,
                        "position": ms.position,
                        "level": ms.level,
                        "depth": ms.depth,
                    }
                    for ms in module.skills.all()
                ],
            }
            for module in spec.modules.all()
        ],
    }


def get_specialization(specialization_id):
    spec = with_modules(Specialization.objects.filter(pk=specialization_id)).first()
    if spec is None:
        raise Http404
    return specialization_dict(spec)


def confirmed(department_id):
    rows = Specialization.objects.filter(
        department_id=department_id, status="confirmed"
    )
    return [specialization_dict(spec) for spec in with_modules(rows)]
