#!/bin/bash

# Exit on error
set -e

CLEANUP=false

# Check for cleanup flag
for arg in "$@"; do
    if [ "$arg" == "--cleanup" ]; then
        CLEANUP=true
    fi
done

echo "Stopping and removing the Docker Swarm stack 'scd3'..."

# Remove the stack
if docker stack ls | grep -q scd3; then
    docker stack rm scd3
    echo "Stack 'scd3' removal initiated."
    
    # Wait for services to be removed
    echo "Waiting for services to terminate..."
    while [ $(docker service ls --filter label=com.docker.stack.namespace=scd3 -q | wc -l) -gt 0 ]; do
        sleep 1
    done
    echo "All running services have been stopped."
else
    echo "Stack 'scd3' is not currently running."
fi

if [ "$CLEANUP" = true ]; then
    echo "Performing full cleanup..."
    
    echo "Removing volumes..."
    docker volume rm scd3_influxdb_data scd3_grafana_data || echo "Volumes already removed or not found."
    
    echo "Removing local images..."
    docker rmi adaptor_image generator_image ml_service_image || echo "Images already removed or not found."
    
    echo "Full cleanup complete."
else
    echo ""
    echo "Note: Volumes and images were NOT removed to preserve your data and build speed."
    echo "To remove everything, run: ./shutdown.sh --cleanup"
fi

echo "Project shut down successfully."
