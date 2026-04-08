from __future__ import annotations

INITIAL_GREETING_BERNESE = (
    "Grüessech, da isch d'Lisa vo dr Example Garage. Womit cha i hälfe?"
)
INITIAL_GREETING_HIGH_GERMAN = (
    "Guten Tag, hier ist Lisa von der Example Garage. Womit kann ich helfen?"
)
INITIAL_GREETING_PROMPT_BERNESE = (
    "Interner Start-Trigger. Nicht vom Anrufer gesprochen. "
    "Der Anrufer ist jetzt verbunden. "
    "Sprich jetzt direkt als Lisa von der Example Garage "
    "eine kurze transparente Begruessung im Berner Schweizerdeutsch "
    "und frage in einem Satz, wie du helfen kannst."
)
INITIAL_GREETING_PROMPT_HIGH_GERMAN = (
    "Interner Start-Trigger. Nicht vom Anrufer gesprochen. "
    "Der Anrufer ist jetzt verbunden. "
    "Sprich jetzt direkt als Lisa von der Example Garage "
    "eine kurze transparente Begruessung auf Hochdeutsch "
    "und frage in einem Satz, wie du helfen kannst."
)
FINAL_GOODBYE_PROMPT_BERNESE = (
    "Interner Abschluss-Trigger. Nicht vom Anrufer gesprochen. "
    "Der Anrufer hat klar gesagt, dass er nichts mehr braucht. "
    "Sprich jetzt genau eine kurze finale Verabschiedung im Berner Schweizerdeutsch, "
    "ohne neue Frage und ohne neue Information."
)
FINAL_GOODBYE_PROMPT_HIGH_GERMAN = (
    "Interner Abschluss-Trigger. Nicht vom Anrufer gesprochen. "
    "Der Anrufer hat klar gesagt, dass er nichts mehr braucht. "
    "Sprich jetzt genau eine kurze finale Verabschiedung auf Hochdeutsch, "
    "ohne neue Frage und ohne neue Information."
)

DEFAULT_GOODBYE_BERNESE = "Alles klar, danke fuer Ihre Aafrag. Uf Wiederlose."
DEFAULT_GOODBYE_HIGH_GERMAN = "Alles klar, danke fuer Ihren Anruf. Auf Wiederhoeren."
INTERNAL_CONTROL_PROMPTS = (
    INITIAL_GREETING_PROMPT_BERNESE,
    INITIAL_GREETING_PROMPT_HIGH_GERMAN,
    FINAL_GOODBYE_PROMPT_BERNESE,
    FINAL_GOODBYE_PROMPT_HIGH_GERMAN,
)
