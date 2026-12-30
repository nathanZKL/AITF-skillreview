# Skill definitions

These files define the skills each department tracks. They are a draft starter list that the departments' AI fluency files replace.

- `core.yaml` is loaded into every active department.
- `<department code>.yaml` (for example `CS.yaml`) is loaded into that department only.

Each file holds a `skills` list. An entry has this shape:

```yaml
skills:
  - id: pytorch
    name: PyTorch
    core: false
    aliases: [PyTorch Lightning]
    description: Builds and trains models with the PyTorch framework.
```

- `id` is lowercase words joined by hyphens, and is the skill's key.
- Tagging matches the `name` and every alias, ignoring case, on word boundaries. Choose aliases that are not common words.
- An `id` may appear once per department, counting `core.yaml`. It may appear in several department files.

An entry may also set these optional keys. Leave a key out, or set a string to `null`, to mean "not set".

```yaml
    dimension: application
    target_level: applied
    target_depth: compose
    actions: [formulate, validate]
```

- `dimension` is one of `application`, `technical_depth`, `judgment_validation`.
- `target_level` is one of `aware`, `applied`, `integrated`, `specialist`.
- `target_depth` is one of `encounter`, `replicate`, `compose`, `originate`.
- `actions` is a list, without duplicates, of `formulate`, `validate`, `interrogate`, `recognize_failure_modes`.
- Any other key is an error.

The loader validates every file before it writes anything. It creates new skills and updates changed ones, bumping the version and logging the change. It never deletes a skill and never changes a skill's status. A skill that someone has created or changed on screen is marked as edited. The loader leaves an edited skill alone from then on: later changes to its entry in these files are ignored and not logged.
