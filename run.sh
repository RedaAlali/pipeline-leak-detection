#!/bin/bash

set -euo pipefail

export SCD_DVP=/var/lib/docker/volumes

echo "Building Docker images..."
docker build -t adaptor_image ./server
docker build -t generator_image ./generator
docker build -t ml_service_image -f ml-service/Dockerfile .

echo "Deploying Docker Swarm stack..."
docker stack deploy -c stack.yml scd3

echo "Stack deployed!"
