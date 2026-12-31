#!/bin/zsh
# Starts the bridge in this window, for developers. Without a window and at every login: bridge/service.sh start
cd "${0:A:h}" || exit 1
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin"
program="${RV_PROGRAM:-bridge.py}" python="" code=1
unset RV_PROGRAM
for p in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if "$p" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then python="$p"; break; fi
done
if [[ -z "$python" ]]; then
  echo "Python 3.9 or newer is not installed. Run:  xcode-select --install"
elif [[ $# -gt 0 || "$program" != bridge.py || ! -t 0 ]]; then
  exec "$python" -B "$program" "$@"     # signals must reach the program itself
else
  "$python" -B "$program"
  code=$?
fi
if [[ $# -eq 0 && -t 0 ]]; then
  echo
  read -k 1 "?Press any key to close this window."
fi
exit $code
