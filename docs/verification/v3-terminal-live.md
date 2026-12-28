# Single controlled V3 run

From the checkout root, use the existing `.venv` and locked
`desktop/acquisition` dependencies. Node 24 is recommended. If these are
already installed, skip the setup below. For a fresh checkout on macOS, follow
the [repository setup](../../README.md) for Python and local retrieval, then
install the acquisition dependencies and browser.

```zsh
npm ci --prefix desktop/acquisition
node desktop/acquisition/node_modules/playwright/cli.js install chromium
```

These installation commands require network access. Preview the run without network access,
credential prompts or file creation.

```zsh
.venv/bin/python scripts/run_v3_controlled.py --dry-run 'Nuclear war is existential'
```

To authorize one live run, use the following command. It may incur provider
charges and sends the public claim to the selected services.

```zsh
.venv/bin/python scripts/run_v3_controlled.py --live 'Nuclear war is existential'
```

The launcher prompts without echo for any missing `LUNA_API_KEY`,
`EXA_API_KEY` and `OPENALEX_API_KEY`. Already exported values are reused.
Keys are passed to the research process through its environment and are never
written to the details file or command line. The Wigolo process receives no
provider keys. Unrelated credentials and paid content permissions are excluded.

The run uses support-only research, Exa and OpenAlex discovery, five target
sources per direction per round, metadata depth 20, no seed expansion, and no
paid Firecrawl or OpenAlex Content. Model ceilings are $0.20, 1,000,000 tokens
and 160 calls. Provider fees are separate. A ceiling does not guarantee a
released brief.

The launcher probes Wigolo on `127.0.0.1:8000`, reuses a verified service if
available, and otherwise starts the locked checkout version. It stops only the
service it started. The launcher prints a private `details.txt` path under
`.researchassistant/controlled-runs/<run-id>/`. That file contains the database
path, run ID and executable inspection, cancellation and export commands.

Run inspection or cooperative cancellation from a second terminal using the
commands in `details.txt`. Export is available only after release and refuses to
overwrite an existing file. For PDF or Word, change the destination suffix and
use `--format pdf` or `--format docx`. Do not automatically retry a stopped run.
