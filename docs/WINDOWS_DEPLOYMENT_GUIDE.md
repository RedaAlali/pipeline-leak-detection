# Progress Dashboard - Windows Deployment Guide

This guide outlines the simplest way to deploy the Progress Dashboard pipeline on a new Windows device without relying on Linux `.sh` scripts.

## Prerequisites

1. **Docker Desktop:** Download and install [Docker Desktop for Windows](https://www.docker.com/products/docker-desktop/). Ensure the Docker engine is running.
2. **Python 3.x (Optional):** Only required if you intend to run the `serial_bridge.py` script to stream real-time data from an ESP32 via a physical COM port.

---

## Deployment Steps

### 1. Initialize Docker Swarm
The pipeline uses Docker Swarm for networking. Open PowerShell and run:
```cmd
docker swarm init
```
*(If you get an error saying "This node is already part of a swarm", you can skip this step).*

### 2. Build the Docker Images
You need to build the three custom images used in the pipeline. Make sure your PowerShell is open in the **Progress Dashboard** directory, then run these commands one by one:

```cmd
docker build -t adaptor_image ./adaptor
docker build -t generator_image ./generator
docker build -t ml_service_image -f ml-service/Dockerfile .
```

### 3. Deploy the Pipeline
Once the images are built, you can start the entire stack (InfluxDB, MQTT Broker, Grafana, ML Service, Adaptor, and Generator) using this command:

```cmd
docker stack deploy -c stack.yml scd3
```

### 4. Access the Dashboard
The services will take a few seconds to start up. 
- Open your web browser and navigate to: **http://localhost**
- Log in to Grafana using the credentials specified in your `.env` file (default: `asistent` / `grafanaSCD2024`).
- The `Pipeline Operations` and `Pipeline Analytics` dashboards will be pre-provisioned and visible.

---

## Optional: Live ESP32 Sensor Ingestion

If you plan to connect the physical ESP32 to this new device, follow these steps:

1. Connect the ESP32 via USB.
2. Install the bridge dependencies:
   ```cmd
   pip install pyserial paho-mqtt
   ```
3. Update `scripts/serial_bridge.py` to match the new `COM` port assigned by Windows (e.g., `COM3`, `COM4`).
4. Run the bridge script:
   ```cmd
   python scripts/serial_bridge.py
   ```

## Troubleshooting & Maintenance

- **View Running Services:** `docker ps` or `docker service ls`
- **Shut Down Pipeline:** `docker stack rm scd3`
- **Clean Old Data:** If you ever need to factory-reset the dashboard data, run:
  ```cmd
  docker volume rm scd3_influxdb_data scd3_grafana_data
  ```
