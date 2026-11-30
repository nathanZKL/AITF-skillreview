from django.conf import settings
from django.db import models


class UserDepartment(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    department = models.ForeignKey(
        "departments.Unit",
        on_delete=models.PROTECT,
        limit_choices_to={"kind": "department"},
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("user", "department"), name="identity_user_department_unique"
            )
        ]
