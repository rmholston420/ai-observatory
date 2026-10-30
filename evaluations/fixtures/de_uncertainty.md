# Messung der Kontextfenster-Nutzung (berechtigte lokale Testquelle)

Die Messung hat ergeben, dass der Kontextverbrauch **nicht** linear mit der
Anzahl der Tool-Aufrufe wächst. Im Gegenteil: Bei 20 Aufrufen blieb der
Tokenverbrauch unter 40 000, **obwohl** die Summe der einzelnen Antworten
höher war. Wir können **nicht** ausschließen, dass ein Cache-Verhalten
vorliegt. Es ist **unbestätigt**, ob der Effekt bei anderen Modellen
reproduzierbar ist.

**Wichtig:** Die Aussage, dass das System bei 30 Aufrufen abstürzt, ist
**falsch** — es gab keinen Absturz, nur eine Verlangsamung um 23 %.

Die Unsicherheit dieser Werte beträgt ± 5 %, gemessen über drei Wiederholungen.
