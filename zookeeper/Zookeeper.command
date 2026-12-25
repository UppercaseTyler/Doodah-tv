#!/bin/bash
cd "$(dirname "$0")/.." || exit 1
if [ ! -x .venv/bin/python ]; then
    echo "Set up the desktop dependencies first. See Zookeeper in README.md."
    exit 1
fi
exec .venv/bin/python -m zookeeper
