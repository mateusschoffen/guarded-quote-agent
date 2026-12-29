# Latest eval results

Not run yet. The 24 conversations call the Claude API, so the first run happens once an API key is configured:

```bash
python -m evals.run_evals --runs 3
```

The runner overwrites this file, and saves a chart and a JSON file next to it.
