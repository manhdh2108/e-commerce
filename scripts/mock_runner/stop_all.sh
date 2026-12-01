#!/usr/bin/env bash
# Dừng pipeline, worker và server (trong WSL). Chạy lại start_all.sh để tiếp tục.
pkill -f '[p]ipeline.py'; pkill -f '[s]cripts.mock_platform (serve|worker|crawl-worker)'; echo stopped
