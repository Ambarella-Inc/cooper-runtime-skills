# Pipeline recipes (runtime)

YAML definitions for deployable pipeline topologies under this directory.

## List available recipes

```bash
/path/to/cooper-pipeline/scripts/list_recipes.sh
/path/to/cooper-pipeline/scripts/list_recipes.sh --json
```

Do not maintain a duplicate recipe table here — `list_recipes.sh` reads `*.yaml` in this directory.

Every recipe includes at least one **display** node (one per inference stage).

Deploy with `--recipe RECIPE_ID` where `RECIPE_ID` matches a file `{id}.yaml` in this folder.
