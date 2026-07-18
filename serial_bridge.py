import serial
import json
import time
import paho.mqtt.client as mqtt

# Configuration
SERIAL_PORT = 'COM8'
BAUD_RATE = 115200
MQTT_BROKER = 'localhost'
MQTT_PORT = 1883

print(f"Connecting to MQTT broker at {MQTT_BROKER}:{MQTT_PORT}...")
mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION1, "esp32_serial_bridge")
try:
    mqtt_client.connect(MQTT_BROKER, MQTT_PORT, 60)
    mqtt_client.loop_start()
    print("Connected to MQTT broker.")
except Exception as e:
    print(f"Failed to connect to MQTT broker: {e}")
    exit(1)

print(f"Opening serial port {SERIAL_PORT} at {BAUD_RATE} baud...")
try:
    ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=1)
except Exception as e:
    print(f"Failed to open serial port: {e}")
    print("Please make sure the PlatformIO Serial Monitor is closed before running this script.")
    exit(1)

print("Listening for ESP32 sensor readings...")
while True:
    try:
        if ser.in_waiting > 0:
            line = ser.readline().decode('utf-8').strip()
            
            # The ESP32 prints "Published: {"segment_id": ...}"
            # We want to extract the JSON part.
            if line.startswith("Published:"):
                json_str = line.replace("Published: ", "").strip()
                try:
                    payload = json.loads(json_str)
                    segment_id = payload.get("segment_id", "segment_01")
                    topic = f"pipeline/{segment_id}/raw/signals"
                    
                    # Publish to the local pipeline's MQTT broker
                    mqtt_client.publish(topic, json_str)
                    print(f"Bridged to {topic}: {json_str}")
                except json.JSONDecodeError:
                    print(f"Failed to parse JSON: {json_str}")
            elif line.startswith("{") and line.endswith("}"):
                 # Raw JSON fallback
                try:
                    payload = json.loads(line)
                    segment_id = payload.get("segment_id", "segment_01")
                    topic = f"pipeline/{segment_id}/raw/signals"
                    mqtt_client.publish(topic, line)
                    print(f"Bridged to {topic}: {line}")
                except:
                    pass
    except KeyboardInterrupt:
        print("\nStopping serial bridge...")
        break
    except Exception as e:
        print(f"Error reading serial: {e}")
        time.sleep(1)

ser.close()
mqtt_client.loop_stop()
mqtt_client.disconnect()
