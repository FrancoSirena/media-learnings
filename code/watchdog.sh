#!/bin/bash
# Watchdog: restart a service only after 2 consecutive failed health checks (cron every 5 min),
# so a momentary slowdown never restarts Jellyfin in the middle of a movie. Emails on restart.
STATE=/home/franco_sirena/streamnico/.watchdog-state; mkdir -p /home/franco_sirena/streamnico/.watchdog-state
LOG=/home/franco_sirena/streamnico/watchdog.log
check() { # name url
  f="$STATE/$1.fails"
  if curl -fs -o /dev/null --max-time 25 "$2"; then echo 0 > "$f"; return; fi
  n=$(( $(cat "$f" 2>/dev/null || echo 0) + 1 )); echo $n > "$f"
  echo "$(date): $1 health check failed ($n/2)" >> "$LOG"
  if [ "$n" -ge 2 ]; then
    echo "$(date): $1 unresponsive twice, restarting" >> "$LOG"
    docker restart "$1" >/dev/null; echo 0 > "$f"
    python3 /home/franco_sirena/streamnico/notify.py "Streamnico alert: $1 restarted" "$1 failed two health checks in a row and was restarted at $(date)" 2>> "$LOG"
  fi
}
check jellyfin http://127.0.0.1:8096/health
check recs-web http://127.0.0.1:8090/
check music http://127.0.0.1:8091/api/state
check watch http://127.0.0.1:8092/api/health
check grafana http://127.0.0.1:3001/api/health
check prometheus http://127.0.0.1:9090/-/ready
check loki http://127.0.0.1:3100/ready
