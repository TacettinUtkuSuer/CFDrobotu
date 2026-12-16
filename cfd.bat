@echo off
REM CFD_ENGINE terminal/AI koprusu (TTY bagimsiz). Ornek: cfd run geometries\test_pipe_internal.step --vel 2
@chcp 65001 >nul
@docker compose exec -T cfd /usr/local/bin/cfd-entrypoint.sh python cfd_tool.py %*
