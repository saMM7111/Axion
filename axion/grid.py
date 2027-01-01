"""Demand and coordination settings for the simulated 2×2 grid."""

from pathlib import Path
from random import Random
from xml.etree import ElementTree

from .emergency import AMBULANCE_ID, ambulance_route

GRID_OFFSETS = {"nw": 0, "ne": 9, "sw": 9, "se": 18}
GRID_PROFILES = ("balanced", "light", "morning_peak", "evening_peak", "surge", "obstruction", "emergency", "outage")
AMBULANCE_DEPARTURE = 75


def write_grid_demand(
    template: Path, output: Path, network: Path, seed: int, seconds: int, scale: float, profile: str,
) -> None:
    demand = ElementTree.parse(template)
    root = demand.getroot()
    distribution = root.find("vTypeDistribution")
    if distribution is None or not len(distribution):
        raise ValueError("Grid demand requires a vehicle type distribution")
    vehicle_types = [entry.attrib["id"] for entry in distribution]
    weights = [float(entry.attrib["probability"]) for entry in distribution]
    for index, entry in enumerate(distribution):
        entry.attrib.pop("probability")
        root.insert(index, entry)
    root.remove(distribution)
    flows = root.findall("flow")
    for flow in flows:
        root.remove(flow)
    if profile == "emergency":
        root.insert(0, ElementTree.Element("vType", id=AMBULANCE_ID, vClass="emergency", speedFactor="1.0"))
        route = ambulance_route(network, "west_north_in", "east_north_out")
        ElementTree.SubElement(root, "route", id=AMBULANCE_ID, edges=" ".join(route))

    random = Random(seed)
    for second in range(seconds):
        if profile == "emergency" and second == AMBULANCE_DEPARTURE:
            ElementTree.SubElement(root, "vehicle", {
                "id": AMBULANCE_ID, "type": AMBULANCE_ID, "route": AMBULANCE_ID,
                "depart": str(second), "departSpeed": "max",
            })
        if profile == "obstruction" and second == 45:
            blocker = ElementTree.SubElement(root, "vehicle", {
                "id": "obstruction", "type": "bus", "depart": str(second), "departPos": "75",
            })
            ElementTree.SubElement(blocker, "route", edges="nw_to_ne east_north_out")
            ElementTree.SubElement(blocker, "stop", lane="nw_to_ne_0", endPos="85", duration="150")
        for flow in flows:
            flow_id = flow.attrib["id"]
            probability = float(flow.attrib["probability"]) * scale
            if profile == "light":
                probability *= 0.5
            elif profile in ("morning_peak", "evening_peak"):
                peak = ("north", "west") if profile == "morning_peak" else ("south", "east")
                probability *= 1.6 if flow_id.startswith(peak) else 0.65
            elif profile == "surge" and 60 <= second < 180:
                probability *= 2.5
            draw = random.random()
            vehicle_type = random.choices(vehicle_types, weights=weights)[0]
            if draw < probability:
                ElementTree.SubElement(root, "vehicle", {
                    "id": f"{flow_id}.{second}", "type": vehicle_type, "route": flow.attrib["route"],
                    "depart": str(second), "departSpeed": flow.attrib["departSpeed"],
                })
    demand.write(output, encoding="utf-8", xml_declaration=True)
