#!/bin/bash
# First-boot script for one small EC2 instance (Amazon Linux 2023, arm64, t4g.micro).
# Runs PostgreSQL and the read-only API in Docker, the same images as docker-compose.yml, without Kafka.
#
# Terraform (infra/aws) passes it as the instance's user data. EC2 runs it once, as root, on the first
# boot. Output: /var/log/cloud-init-output.log. Later code changes arrive through deploy-api.sh (CD).
#
# Security choices:
# - No SSH: the instance is reached with Session Manager (no port 22, no key files).
# - PostgreSQL publishes no port: only the API container can reach it, on a private Docker network.
# - The database password is random, created on the instance and readable only by root.
# - The API port is open on the instance; the security group decides who may reach it.
set -euxo pipefail

REPO_URL=https://github.com/kev3322/job-radar-cloud.git
APP_DIR=/opt/job-radar-cloud
SECRET_FILE=/root/.jobradar-db-password

# 1 GB of RAM is tight for PostgreSQL plus a Docker build: add 1 GB of swap
if [ ! -f /swapfile ]; then
  dd if=/dev/zero of=/swapfile bs=1M count=1024
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# Session Manager replaces SSH: turn the SSH server off too (defense in depth, port 22 is already closed)
systemctl disable --now sshd.socket sshd.service || true

dnf install -y docker git
systemctl enable --now docker

if [ ! -d "$APP_DIR" ]; then
  git clone --depth 1 "$REPO_URL" "$APP_DIR"
fi

if [ ! -f "$SECRET_FILE" ]; then
  (umask 077 && openssl rand -hex 24 > "$SECRET_FILE")
fi
DB_PASSWORD=$(cat "$SECRET_FILE")

docker network inspect jobradar > /dev/null 2>&1 || docker network create jobradar

if ! docker container inspect db > /dev/null 2>&1; then
  docker run -d --name db --network jobradar --restart unless-stopped \
    -e POSTGRES_USER=jobradar -e POSTGRES_DB=jobradar -e POSTGRES_PASSWORD="$DB_PASSWORD" \
    -v pgdata:/var/lib/postgresql/data \
    -v "$APP_DIR/db/schema.sql:/docker-entrypoint-initdb.d/01_schema.sql:ro" \
    postgres:17
fi

# Wait until PostgreSQL accepts connections (same check as the compose healthcheck)
for _ in $(seq 1 60); do
  docker exec db pg_isready -U jobradar -d jobradar && break
  sleep 2
done

bash "$APP_DIR/deploy/aws/deploy-api.sh"
