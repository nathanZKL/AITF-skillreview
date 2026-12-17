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

The loader validates every file before it writes anything. It creates new skills and updates changed ones, bumping the version and logging the change. It never deletes a skill and never changes a skill's status.
