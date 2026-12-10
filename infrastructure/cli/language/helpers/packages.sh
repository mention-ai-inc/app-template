service_packages() {
    local manifest
    for manifest in services/*/pyproject.toml; do
        [ -e "$manifest" ] || continue
        dirname "$manifest"
    done
}

contracted_service_packages() {
    local service
    for service in $(service_packages); do
        if grep -q '^\[tool\.importlinter\]' "$service/pyproject.toml"; then
            echo "$service"
        fi
    done
}

language_packages() {
    echo library
    echo backfills
    service_packages
}
