# pevo
PEVO, professionelle Eigenverbrauchsoptimierung

Das initiale Upload der Applikation ist in Vorbereitung und wird zwischen dem 30.11.2026 und dem 6.12.2026 erfolgen.

Es wird dazu zwei Branches geben:


- 0.9 Initiale Version für Sofar Wechselrichter (Funktional)
- 1.0 Version (HEAD) mit neuem Plugin-System (Beta, in Entwicklung)

## Tests

```
python3 -m venv .venv
.venv/bin/pip install -r tests/requirements.txt
.venv/bin/pytest
```

`rrdtool` wird für die Tests nicht benötigt (es wird durch einen Stub ersetzt).
