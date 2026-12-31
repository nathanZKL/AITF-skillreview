"""What the latest scored run was based on; services.py wraps this."""

from modules.ingest.services import get_run, latest_finished_run

from .models import RunSkills


def latest_basis(department_id):
    run_id = latest_finished_run(department_id)
    if run_id is None:
        return {"run_id": None, "settings_version": None, "syllabus_state": None}
    state = RunSkills.objects.filter(run_id=run_id).values_list(
        "syllabus_state", flat=True
    )
    return {
        "run_id": run_id,
        "settings_version": get_run(run_id)["settings"].get("version"),
        "syllabus_state": state.first() or None,
    }
