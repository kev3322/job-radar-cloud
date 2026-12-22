#!/bin/bash
# Builds the API image from the checked-out code and (re)starts the API container, then waits until it
# answers. Used twice:
#   - by user-data.sh on the first boot;
#   - by the CD job in GitHub Actions on every push to main, through Session Manager (aws ssm send-command).
# Runs as root on the instance. The database container is never restarted;
# only pending changes to its tables are applied (db/migrations).
set -euo pipefail

APP_DIR=/opt/job-radar-cloud
SECRET_FILE=/root/.jobradar-db-password
DB_PASSWORD=$(cat "$SECRET_FILE")

echo "Deploying commit $(git -C "$APP_DIR" rev-parse --short HEAD)"

# Build first: if the build fails, the API that is running now keeps running
docker build -t jobradar-api "$APP_DIR"

# Then update the tables (each file is safe to run again and keeps the data the running API needs)
for file in "$APP_DIR"/db/migrations/*.sql; do
  docker exec -i db psql -U jobradar -d jobradar -q -v ON_ERROR_STOP=1 < "$file" > /dev/null
done

docker rm -f api > /dev/null 2>&1 || true
docker run -d --name api --network jobradar --restart unless-stopped \
  -e DATABASE_URL="postgresql://jobradar:${DB_PASSWORD}@db:5432/jobradar" \
  -p 8010:8010 \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  jobradar-api

for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8010/health; then
    echo
    # Green code: old image layers would otherwise fill the 8 GiB disk after a few deploys
    docker image prune -f > /dev/null
    echo "API is up"
    exit 0
  fi
  sleep 2
done

echo "The API did not answer /health in 60 s"
docker logs --tail 50 api
exit 1
