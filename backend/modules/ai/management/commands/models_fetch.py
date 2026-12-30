import os

from django.core.management.base import BaseCommand, CommandError

from ... import local_models, services


class Command(BaseCommand):
    help = (
        "Download the pinned local model snapshots into the model cache; "
        "files already present are kept, so it is safe to run again."
    )

    def handle(self, *args, **options):
        try:
            pin = services._get_config()["spans"]
        except KeyError:
            raise CommandError("Configure spans in ai.yaml") from None
        # huggingface_hub reads these when first imported.
        os.environ["HF_HUB_OFFLINE"] = "0"
        os.environ["TRANSFORMERS_OFFLINE"] = "0"
        try:
            from huggingface_hub import constants, snapshot_download
        except ImportError:
            raise CommandError("run uv sync --group spans --group video") from None
        if constants.HF_HUB_OFFLINE:
            raise CommandError(
                "huggingface_hub is offline; run this in a fresh process"
            )
        for repo, revision, patterns in [
            (pin["model"], pin["revision"], None),
            local_models.KOKORO,
            local_models.WHISPER,
        ]:
            path = snapshot_download(
                repo_id=repo, revision=revision, allow_patterns=patterns
            )
            self.stdout.write(f"{repo} {revision}: {path}")
