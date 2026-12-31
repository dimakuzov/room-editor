#!/bin/zsh
# The bridge in the background: start, status, qr, restart, stop, remove and more. See service.py, or run it without a word.
RV_PROGRAM=service.py exec /bin/zsh "${0:A:h}/start_bridge.command" "$@"
