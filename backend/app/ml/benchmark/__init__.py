"""Real-data benchmark track: the training pipeline on a public de-identified dataset.

Separate from the live demo: nothing here is imported by app.ml.train, the API or the
scheduled jobs, and no data file is stored in the repository.

    python -I backend/scripts/uci_diabetes.py fetch --dest DATA_DIR   # download, verify sha256, extract
    python -I backend/scripts/uci_diabetes.py run --data DATA_DIR     # train, write docs/benchmark/

`-I` keeps the current directory and PYTHON* variables off the import path, so nothing
next to the downloaded files can be imported. See docs/benchmark/uci-diabetes.md.
"""
