"""
Render Golden Cisco IOS / IOS-XE Configurations from Source-of-Truth YAML
=========================================================================
Validates all host_vars/*.yaml files via Pydantic first, then renders each
device's Jinja2 template into rendered_configs/<device>.cfg.
"""

import sys
from pathlib import Path
from jinja2 import Environment, FileSystemLoader, StrictUndefined

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate_sot import load_and_validate_all


def render_all(project_root: Path) -> dict[str, Path]:
    models = load_and_validate_all(project_root / "host_vars")
    env = Environment(
        loader=FileSystemLoader(str(project_root / "templates")),
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
        undefined=StrictUndefined,
    )
    out_dir = project_root / "rendered_configs"
    out_dir.mkdir(parents=True, exist_ok=True)

    rendered_paths: dict[str, Path] = {}
    for device_id, model in models.items():
        template_name = "core_rr.j2" if model.role == "core_rr" else "provider_edge.j2"
        template = env.get_template(template_name)
        config_text = template.render(**model.model_dump()).strip() + "\n"
        out_path = out_dir / f"{device_id}.cfg"
        out_path.write_text(config_text, encoding="utf-8", newline="\n")
        rendered_paths[device_id] = out_path
    return rendered_paths


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    paths = render_all(root)
    print(f"[OK] Rendered {len(paths)} golden device configs to rendered_configs/:")
    for dev_id, p in paths.items():
        lines = len(p.read_text(encoding="utf-8").splitlines())
        print(f"  - {p.name:<12} ({lines} lines)")
