import sys

from get_service_components import SERVICES_ROOT, get_service_components


def find_problem(*, service: str, component: str) -> str | None:
    manifests = {manifest.parent.name: manifest for manifest in SERVICES_ROOT.glob("*/pyproject.toml")}
    if service not in manifests:
        return f"No service named {service} under services/."
    components = {
        f"run-{component_type}-{name}"
        for component_type, names in get_service_components(manifest=manifests[service]).items()
        for name in names
    }
    if component not in components:
        return f"services/{service} has no component named {component}."
    return None


def main() -> None:
    _, service, component = sys.argv
    problem = find_problem(service=service, component=component)
    if problem is not None:
        print(problem, file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
