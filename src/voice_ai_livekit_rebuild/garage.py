from __future__ import annotations

import json
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path


def _read_package_text(relative_path: str) -> str:
    package_root = resources.files("voice_ai_livekit_rebuild")
    return package_root.joinpath(relative_path).read_text(encoding="utf-8").strip()


def _format_business_hours(hours: dict[str, str | None]) -> str:
    labels = {
        "mon": "Mo",
        "tue": "Di",
        "wed": "Mi",
        "thu": "Do",
        "fri": "Fr",
        "sat": "Sa",
        "sun": "So",
    }
    rendered: list[str] = []
    for key in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"):
        rendered.append(f"{labels[key]} {hours.get(key) or 'geschlossen'}")
    return "; ".join(rendered)


@dataclass(slots=True)
class GarageConfig:
    garage_id: str
    name: str
    public_name: str
    twilio_number: str
    timezone: str
    services: list[str]
    transfer_numbers: dict[str, str]
    emergency_number: str | None
    address: str
    business_hours: dict[str, str | None]
    special_notes: list[str] = field(default_factory=list)
    prompt_file: str = "prompts/garage_system_prompt.md"

    @classmethod
    def from_dict(cls, payload: dict[str, object]) -> GarageConfig:
        return cls(
            garage_id=str(payload["garage_id"]),
            name=str(payload["name"]),
            public_name=str(payload.get("public_name") or payload["name"]),
            twilio_number=str(payload.get("twilio_number") or ""),
            timezone=str(payload.get("timezone") or "Europe/Zurich"),
            services=[str(item) for item in payload.get("services", [])],
            transfer_numbers={
                str(key): str(value)
                for key, value in dict(payload.get("transfer_numbers", {})).items()
            },
            emergency_number=str(payload.get("emergency_number") or "") or None,
            address=str(payload.get("address") or ""),
            business_hours={
                str(key): (str(value) if value is not None else None)
                for key, value in dict(payload.get("business_hours", {})).items()
            },
            special_notes=[str(item) for item in payload.get("special_notes", [])],
            prompt_file=str(payload.get("prompt_file") or "prompts/garage_system_prompt.md"),
        )

    def build_system_prompt(self, runtime_addendum: str = "") -> str:
        if self.prompt_file.startswith("prompts/"):
            base_prompt = _read_package_text(self.prompt_file)
        else:
            base_prompt = Path(self.prompt_file).read_text(encoding="utf-8").strip()

        facts = "\n".join(
            [
                "## Garage Facts",
                "",
                f"Garage: {self.public_name}",
                f"Adresse: {self.address}",
                f"Telefon: {self.twilio_number}",
                f"Oeffnungszeiten: {_format_business_hours(self.business_hours)}",
                f"Services: {', '.join(self.services)}",
                f"Notfall-Nummer: {self.emergency_number or 'keine'}",
                "Besonderheiten:",
                *[
                    f"- {note}"
                    for note in (
                        self.special_notes
                        or [
                            "Versteht Schweizerdeutsch gut.",
                            "Antwortet standardmaessig in natuerlichem Schweizerdeutsch mit leichtem Berner Einschlag.",
                        ]
                    )
                ],
            ]
        )
        if not runtime_addendum:
            return f"{base_prompt}\n\n{facts}".strip()
        return f"{base_prompt}\n\n{facts}\n\n## Runtime Guidance\n\n{runtime_addendum}".strip()


def load_garage(project_root: Path, garage_config_path: str, default_garage_id: str) -> GarageConfig:
    if garage_config_path:
        config_path = Path(garage_config_path)
        if not config_path.is_absolute():
            config_path = (project_root / config_path).resolve()
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    else:
        payload = json.loads(_read_package_text("data/garage.json"))

    garages = [GarageConfig.from_dict(item) for item in payload]
    if not garages:
        raise ValueError("Garage configuration is empty.")

    by_id = {garage.garage_id: garage for garage in garages}
    return by_id.get(default_garage_id) or garages[0]
