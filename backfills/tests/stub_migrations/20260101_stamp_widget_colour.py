from backfills.registry import Backfill


def run(*, environment: str, apply: bool, organization_id: str | None) -> None:
    del environment, apply, organization_id


BACKFILL = Backfill(
    name="stamp-widget-colour",
    description="Stamp colour onto every stored widget.",
    run=run,
)
