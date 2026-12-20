"""Publish MediaMailer's status to MQTT, with Home Assistant discovery.

Sensors appear in Home Assistant under one "MediaMailer" device.
"""
import json

from . import __version__, db
from .status import summary

SENSORS = [
    # key, name, icon, unit
    ("next_send_at", "Next send", "mdi:email-fast-outline", None),
    ("next_send", "Next email", "mdi:email-outline", None),
    ("held", "Held emails", "mdi:email-lock-outline", None),
    ("bounced", "Bounced addresses", "mdi:email-remove-outline", None),
    ("failed_7d", "Failed emails (7 days)", "mdi:email-alert-outline", None),
    ("sent_today", "Emails sent today", "mdi:email-check-outline", None),
]


def _flat(cfg: dict) -> dict:
    s = summary(cfg)
    ns = s.get("next_send") or {}
    return {"next_send_at": ns.get("at"), "next_send": ns.get("name"),
            "held": s["held"], "bounced": s["bounced"], "failed_7d": s["failed_7d"],
            "sent_today": s["sent_today"], "version": s["version"]}


def publish(cfg: dict) -> tuple[bool, str]:
    mc = cfg.get("mqtt") or {}
    if not mc.get("enabled") or not mc.get("host"):
        return False, "MQTT is off."
    try:
        import paho.mqtt.publish as pub
    except ImportError:
        return False, "paho-mqtt is not installed."
    base = (mc.get("topic") or "mediamailer").strip("/")
    state_topic = f"{base}/state"
    msgs = [{"topic": state_topic, "payload": json.dumps(_flat(cfg)), "retain": True}]
    if mc.get("discovery", True):
        device = {"identifiers": ["mediamailer"], "name": "MediaMailer", "manufacturer": "MediaMailer",
                  "sw_version": __version__}
        for key, name, icon, unit in SENSORS:
            conf = {"name": name, "unique_id": f"mediamailer_{key}", "state_topic": state_topic,
                    "value_template": f"{{{{ value_json.{key} }}}}", "icon": icon, "device": device}
            if key == "next_send_at":
                conf["device_class"] = "timestamp"
            if unit:
                conf["unit_of_measurement"] = unit
            msgs.append({"topic": f"homeassistant/sensor/mediamailer/{key}/config",
                         "payload": json.dumps(conf), "retain": True})
    auth = {"username": mc["username"], "password": mc.get("password", "")} if mc.get("username") else None
    try:
        pub.multiple(msgs, hostname=mc["host"], port=int(mc.get("port") or 1883), auth=auth,
                     client_id="mediamailer")
        return True, f"Published {len(msgs)} messages."
    except Exception as e:  # noqa: BLE001
        db.applog("warn", f"MQTT publish failed: {e}")
        return False, f"MQTT publish failed: {e}"
