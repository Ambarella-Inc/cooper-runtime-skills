# Pipeline recipes (runtime catalog)

Synced YAML from cooper-pipeline-dev. Do not author recipes here.

```bash
/path/to/cooper-pipeline/scripts/list_recipes.sh
```

Every recipe includes at least one **display** node (one per inference stage).

To add or change a recipe, edit YAML under cooper-pipeline-dev `assets/recipes/`,
update that skill’s recipe docs if topology changed, then run its
`scripts/sync_to_runtime.sh` (or `sync_recipes_to_runtime.sh`).
