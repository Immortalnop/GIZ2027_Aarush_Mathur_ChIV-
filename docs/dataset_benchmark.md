# Guardrail-Benchmark auf öffentlichen Daten

Erzeugt mit `python scripts/benchmark_datasets.py` (Daten: `python scripts/fetch_datasets.py`).

## 1. Fehlalarme auf Tickets ohne Geheimnisse

| Korpus | Tickets | mit Fund | Fehlalarm-Quote | Funde | Laufzeit |
|---|---|---|---|---|---|
| tickets_de (13k, Deutsch, synthetisch) | 13178 | 0 | 0.00% | 0 | 16.0 s |
| zenodo_it (300, echt, gemischt) | 300 | 0 | 0.00% | 0 | 0.2 s |

## 2. Erkennung echter Hersteller-Standardpasswörter (DefaultCreds, MIT)

Jedes Paar Benutzer/Passwort wird in eine typische Notiz-Formulierung eingesetzt.

| Formulierung | Art | erkannt | Quote | verpasst (Art des Passworts) |
|---|---|---|---|---|
| `Router-Login: {u}/{p}` | Login-Paar | 963/1527 | 63.1% | Wort: 551, Zahl: 4, gemischt: 9 |
| `Zugang {u} / {p}` | Login-Paar | 961/1527 | 62.9% | Wort: 553, Zahl: 4, gemischt: 9 |
| `Zugangsdaten: {u} / {p}` | Schlüsselwort + Doppelpunkt | 1527/1527 | 100.0% | – |
| `Passwort: {p}` | Schlüsselwort + Doppelpunkt | 1513/1527 | 99.1% | Wort: 14 |
| `Kennwort lautet {p}` | Schlüsselwort + Verb | 1513/1527 | 99.1% | Wort: 14 |
| `Admin-Passwort - {p}` | Schlüsselwort + Gedankenstrich | 559/1527 | 36.6% | Wort: 954, Zahl: 9, gemischt: 5 |

**Lesart.** Nach einem klaren Schlüsselwort mit Doppelpunkt oder Verb wird fast jedes
Standardpasswort erkannt; die Lücken sind Passwörter, die zugleich Füllwörter sind (`manager`, `mail`).
In Login-Paaren und nach einem Gedankenstrich sind die Verpassten fast nur gewöhnliche Wörter
(`friend`, `access`, `operator`) mit anderem Benutzernamen: absichtlich nicht erkannt, weil
`Account admin/user` oder `Passwort - Test erfolgreich` sonst Fehlalarme würden.
Paare mit gleichem Benutzer und Passwort (`admin/admin`) und Passwörter mit Ziffern oder
Sonderzeichen (`admin/1234`, `!admin`) werden erkannt.

Lizenzen: DefaultCreds MIT; tickets_de CC BY-NC 4.0 (Tobi-Bueck/customer-support-tickets);
zenodo_it CC BY 4.0 (doi:10.5281/zenodo.7426225). Rohdaten werden nicht eingecheckt.
