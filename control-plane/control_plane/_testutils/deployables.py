from control_plane.domain.value_objects.common import App, Service


def a_service() -> Service:
    return next(iter(Service))


def deployables() -> list[Service | App]:
    return [*Service, *App]
