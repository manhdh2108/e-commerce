#!/usr/bin/env bash
# Đo hiệu năng: tạm dừng worker mock (SIGSTOP), chạy bench, rồi cho mock chạy tiếp (kể cả khi bench lỗi).
#   bash bench/run.sh            # setup + run
#   bash bench/run.sh run        # chỉ đo lại (dữ liệu bench đã có)
cd "$(dirname "$0")/.." || exit 1
mkdir -p data/logs bench/results
resume() { pkill -CONT -f '[s]cripts.mock_platform worker' && echo "mock worker: tiếp tục (SIGCONT)"; }
trap resume EXIT
pkill -STOP -f '[s]cripts.mock_platform worker' && echo "mock worker: tạm dừng (SIGSTOP) lúc $(date +%T)"
sleep 3
.venv/bin/python -m bench.run_bench "${1:-all}" "${@:2}" 2>&1 | tee -a data/logs/bench.log
