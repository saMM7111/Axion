"""Route and prioritize ambulances inside the SUMO experiment."""

from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

import networkx as nx
from traci._vehicle import VehicleDomain

AMBULANCE_ID = "ambulance"
ARRIVAL_WINDOW_SECONDS = 30
BLOCKED_OCCUPANCY = 0.60


def ambulance_route(network: Path, start: str, destination: str, *, closed_edges: set[str] | None = None) -> list[str]:
    root = ElementTree.parse(network).getroot()
    travel_times = {}
    for edge in root.findall("edge[@from]"):
        lane = edge.find("lane")
        if lane is not None and edge.attrib["id"] not in (closed_edges or ()):
            travel_times[edge.attrib["id"]] = float(lane.attrib["length"]) / float(lane.attrib["speed"])
    routes = nx.DiGraph()
    routes.add_nodes_from(travel_times)
    for movement in root.findall("connection"):
        inbound, outbound = movement.attrib["from"], movement.attrib["to"]
        if inbound in travel_times and outbound in travel_times:
            routes.add_edge(inbound, outbound, seconds=travel_times[outbound])
    try:
        return nx.shortest_path(routes, start, destination, weight="seconds")
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        raise ValueError("No open ambulance route connects the requested grid edges") from None


@dataclass(frozen=True)
class PriorityRequest:
    vehicle_id: str
    approach: str
    eta_seconds: float


def priority_request(
    vehicles: VehicleDomain, junction: str, approaches: tuple[str, ...], served: set[str],
    blocked: set[str],
) -> PriorityRequest | None:
    candidates = []
    for vehicle_id in vehicles.getIDList():
        if vehicle_id != AMBULANCE_ID and not vehicle_id.startswith(f"{AMBULANCE_ID}."):
            continue
        if vehicle_id in served or vehicles.isStopped(vehicle_id):
            continue
        arrival_speed = max(1.0, vehicles.getAllowedSpeed(vehicle_id))
        for signal, index, distance, _ in vehicles.getNextTLS(vehicle_id):
            if signal != junction:
                continue
            approach = approaches[index]
            eta = distance / arrival_speed
            if approach not in blocked and 0 <= eta <= ARRIVAL_WINDOW_SECONDS:
                candidates.append(PriorityRequest(vehicle_id, approach, eta))
    return min(candidates, key=lambda request: (request.eta_seconds, request.vehicle_id), default=None)
