python_deployables() {
    local manifest
    for manifest in internal/*/pyproject.toml apps/*/pyproject.toml; do
        [ -e "$manifest" ] || continue
        dirname "$manifest"
    done
}
