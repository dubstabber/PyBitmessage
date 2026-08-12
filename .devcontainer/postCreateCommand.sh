#!/bin/sh

# Project environment: hard deps + dev group (pytest, coverage, linters)
# from pyproject.toml/uv.lock.
pip3 install --user uv
uv sync --group dev

# PyQt4 stubs, for better linter/autocomplete (the GUI is still PyQt4
# until its Qt6 port)
git clone https://github.com/TheKewlStore/PyQt4-Stubs.git /tmp/pyqt4-stubs
P3DIR=$(python3 -c "import site; print(site.getusersitepackages())")/
cp -r /tmp/pyqt4-stubs/* "${P3DIR}"

# Linter tools needed by the VS Code extensions (ms-python.flake8,
# ms-python.pylint, nwgh.bandit) when not using the project venv.
pip3 install flake8 pylint bandit
