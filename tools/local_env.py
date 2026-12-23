"""Generate private local Compose settings without replacing an existing file."""
import os
import secrets
from pathlib import Path


def generate(root: Path) -> None:
    template = (root / "src" / ".env.example").read_text(encoding="utf-8")
    fields = {
        "APP_CONFIG__JWT__SECRET_KEY": secrets.token_hex(32),
        "DEMO_PASSWORD": secrets.token_hex(20) + "Aa1!",
        "POSTGRES_PASSWORD": secrets.token_hex(32),
        "GRAFANA_PASSWORD": secrets.token_hex(32),
        "PGADMIN_PASSWORD": secrets.token_hex(32),
        "BOOTSTRAP_ADMIN_PASSWORD": secrets.token_hex(24) + "Aa1!",
    }
    lines = []
    for line in template.splitlines():
        key, _, value = line.partition("=")
        if key in fields:
            if value:
                raise ValueError(f"{key} must be empty in .env.example")
            line = f"{key}={fields.pop(key)}"
        lines.append(line)
    if fields:
        raise ValueError(f"Missing settings in .env.example: {sorted(fields)}")

    fd = os.open(root / ".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        output.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    generate(Path(__file__).resolve().parents[1])
    print("Created .env for local HTTP. Keep it private.")
