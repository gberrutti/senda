"""Tests de la Capa de Seguridad Peatonal y Exclusión de Cementerios / Zonas Inseguras."""

from app.services.osm_foot_router import _build_loop_waypoints, _select_best_anchor
from app.services.safety_zones import (
    audit_route_safety,
    find_violated_zone,
    is_forbidden_street_name,
    push_point_outside_exclusions,
)


def test_cemeteries_and_unsafe_areas_detected():
    # Cementerio de la Recoleta
    z1 = find_violated_zone(-34.5877, -58.3930)
    assert z1 is not None and z1.category == "CEMETERY"

    # Cementerio de la Chacarita
    z2 = find_violated_zone(-34.5898, -58.4585)
    assert z2 is not None and z2.category == "CEMETERY"

    # Sector Retiro / Barrio 31
    z3 = find_violated_zone(-34.5832, -58.3782)
    assert z3 is not None and z3.category == "UNSAFE_AREA"

    # Bosques de Palermo (zona segura!)
    assert find_violated_zone(-34.5665, -58.4195) is None


def test_semantic_street_filter_nationwide():
    assert is_forbidden_street_name("Acceso Cementerio La Piedad")
    assert is_forbidden_street_name("Pasillo 4 Villa 31")
    assert is_forbidden_street_name("Autopista 25 de Mayo")
    assert not is_forbidden_street_name("Avenida Figueroa Alcorta")
    assert not is_forbidden_street_name("Costanera de Posadas")


def test_waypoints_pushed_outside_recoleta_cemetery_and_bajo_flores():
    # Empuja cualquier punto dentro del Cementerio de la Recoleta hacia zona segura
    safe_lat, safe_lon = push_point_outside_exclusions(-34.5877, -58.3930)
    assert find_violated_zone(safe_lat, safe_lon) is None

    # Waypoints generados saliendo de Parque Chacabuco (5 km y 8.5 km) deben proyectar hacia el NORTE (Pedro Goyena/Rivadavia)
    # y JAMÁS cruzar al sur de Av. Castañares (lat < -34.6406) hacia 1-11-14 ni Cementerio de Flores
    for km in (5.0, 8.5):
        anchor, dist = _select_best_anchor(-34.6358, -58.4426, km, False, False, False)
        assert anchor is not None
        assert anchor.lat > -34.6358  # hacia el norte ("para arriba")
        wps = _build_loop_waypoints(-34.6358, -58.4426, (km * 1000) / 6.8, anchor, dist)
        for lat, lon in wps[1:-1]:
            assert lat > -34.6402, f"Waypoint cruzó al sur de Chacabuco: {(lat, lon)}"
            assert find_violated_zone(lat, lon) is None


def test_route_safety_auditor_rejects_cemetery_segment():
    bad_coords = [[-34.5835, -58.4068], [-34.5877, -58.3930], [-34.5835, -58.4068]]
    is_safe, reasons = audit_route_safety(bad_coords, ["Av. Las Heras", "Cementerio de la Recoleta"])
    assert is_safe is False
    assert len(reasons) >= 1

    good_coords = [[-34.5665, -58.4195], [-34.5608, -58.4244], [-34.5665, -58.4195]]
    ok, no_reasons = audit_route_safety(good_coords, ["Av. Figueroa Alcorta", "Av. Tornquist"])
    assert ok is True
    assert no_reasons == []
