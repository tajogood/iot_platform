import os

SITE = "demo"
GATEWAY = "gw-01"
POINT = "mediaart.exhibition1.hvac.power_kw"
ROOT = f"sites/{SITE}/gateways/{GATEWAY}/"
DATA, ACK = ROOT + "readings", ROOT + "ack"


def start(identity, topic, handler):
    import paho.mqtt.client as mqtt
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=identity)
    client.tls_set("certs/ca.crt", f"certs/{identity}.crt", f"certs/{identity}.key")

    def connected(c, userdata, flags, reason_code, properties):
        if not reason_code.is_failure:
            c.subscribe(topic, qos=1) if isinstance(topic, str) else c.subscribe([(t, 1) for t in topic])

    client.on_connect = connected
    client.on_message = handler
    client.connect_async(os.getenv("MQTT_HOST", "broker"), 8883)
    client.loop_start()
    return client

STATUS = ROOT + "status"
CONTACT = "mediaart.exhibition1.safety.leak"
TEMP = "mediaart.exhibition1.env.temp_c"
ENERGY = "mediaart.exhibition1.hvac.energy_kwh"

CONFIG = ROOT + "config"
