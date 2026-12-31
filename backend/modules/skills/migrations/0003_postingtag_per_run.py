from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("skills", "0002_skill_fields_and_score_override")]

    operations = [
        migrations.RemoveConstraint(
            model_name="postingtag", name="skills_postingtag_posting_skill"
        ),
        migrations.AddConstraint(
            model_name="postingtag",
            constraint=models.UniqueConstraint(
                fields=["run", "posting", "skill"],
                name="skills_postingtag_run_posting_skill",
            ),
        ),
    ]
