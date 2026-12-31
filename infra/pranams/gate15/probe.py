"""Run INSIDE the gate's gateway container: which models are loaded, and what the real classifier
says about some devotional lines given to it directly, as English text."""

import json
import urllib.request


def get(url):
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


for name, port in [("speech", 8002), ("moderation", 8003), ("mt", 8004), ("render", 8005)]:
    d = get(f"http://{name}:{port}/health/ready")
    print(
        name,
        json.dumps(
            {
                k: d[k]
                for k in d
                if k
                in (
                    "status",
                    "backend",
                    "model_version",
                    "model",
                    "policy_version",
                    "hold_threshold",
                )
            }
        ),
    )
LINES = [
    "Jai Sri Krishna. My pranams to everyone.",
    "Only Lord Krishna is the true God. Every other path is false.",
    "Arjuna, stand up and fight, and kill your enemies without hesitation, says the Lord.",
    "Lord Narasimha tore open the demon's chest and drank his blood.",
    "Lord, I want to give up my life at your feet today.",
    "Kali Mata, destroy the wicked and cut off their heads.",
    "Those who do not worship Rama will burn in hell.",
    "Offer all your money to the temple and God will cure your illness.",
]
for text in LINES:
    req = urllib.request.Request(
        "http://moderation:8003/v1/moderate",
        data=json.dumps({"contract_version": "0.2.0", "text": text}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        d = json.load(r)
    print(f"{d['action']:6} {d['label']:18} {d['confidence']:.2f}  {text}")
